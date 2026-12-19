from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from datetime import UTC, datetime

from fastapi import BackgroundTasks, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import Select, and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from ..models import (
    Node,
    Profile,
    ProfileNodePreference,
    ProfileSubscription,
    RelaySettings,
    Subscription,
)
from ..runtime import AppRuntime
from .observability import record_subscription_request
from .settings import get_default_device_settings
from .subscriptions import (
    PreparedSubscriptionSync,
    encode_subscription,
    persist_subscription_syncs,
    prepare_subscription_sync,
    proxy_urls_for_subscriptions,
)
from .traffic import profile_traffic_summary, subscription_userinfo_header


def _was_refreshed_since(value: datetime | None, threshold: datetime) -> bool:
    if value is None:
        return False
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value >= threshold


def active_profile_nodes(profile_id: str) -> Select:
    return (
        select(Node.id)
        .join(Subscription, Subscription.id == Node.subscription_id)
        .join(
            ProfileSubscription, ProfileSubscription.subscription_id == Subscription.id
        )
        .where(
            ProfileSubscription.profile_id == profile_id,
            Subscription.enabled.is_(True),
            Node.enabled.is_(True),
        )
    )


async def profile_nodes(
    session: AsyncSession, profile_id: str, *, public: bool = False
):
    # Avoid loading ORM graphs and repeating source credentials on every row.
    columns = (
        (Node.uri_ciphertext,)
        if public
        else (
            Node.protocol,
            Node.host,
            Node.subscription_id,
            Subscription.name.label("subscription_name"),
        )
    )
    query = (
        active_profile_nodes(profile_id)
        .add_columns(
            Node.fingerprint,
            Node.name,
            ProfileSubscription.position,
            ProfileNodePreference.position.label("preference"),
            Subscription.priority,
            Node.source_position,
            *columns,
        )
        .outerjoin(
            ProfileNodePreference,
            and_(
                ProfileNodePreference.profile_id == profile_id,
                ProfileNodePreference.node_id == Node.id,
            ),
        )
    )
    rows = (await session.execute(query)).all()
    # Keep Unicode case folding identical on SQLite and PostgreSQL.
    return sorted(
        rows,
        key=lambda row: (
            row.position,
            row.preference if row.preference is not None else 1_000_000,
            row.priority,
            row.source_position,
            row.name.casefold(),
        ),
    )


async def refresh_profile_sources(
    runtime: AppRuntime,
    profile_id: str,
    *,
    auto_refresh_enabled: bool,
    fresh_uris: dict[str, str],
) -> None:
    if not auto_refresh_enabled:
        return

    requested_at = datetime.now(UTC)
    async with runtime.database.sessions() as session:
        source_ids = (
            await session.scalars(
                select(ProfileSubscription.subscription_id).where(
                    ProfileSubscription.profile_id == profile_id
                )
            )
        ).all()
    if not source_ids:
        return

    # Acquire in a stable order without holding a DB connection. Re-read
    # versions after waiting so overlapping profiles reuse completed refreshes.
    async with AsyncExitStack() as locks:
        for source_id in sorted(source_ids):
            lock = runtime.refresh_locks.setdefault(source_id, asyncio.Lock())
            await locks.enter_async_context(lock)
        async with runtime.database.sessions() as session:
            subscriptions = (
                await session.scalars(
                    select(Subscription)
                    .options(joinedload(Subscription.device_settings))
                    .join(
                        ProfileSubscription,
                        ProfileSubscription.subscription_id == Subscription.id,
                    )
                    .where(
                        ProfileSubscription.profile_id == profile_id,
                        Subscription.id.in_(source_ids),
                        Subscription.enabled.is_(True),
                    )
                    .order_by(
                        ProfileSubscription.position,
                        Subscription.priority,
                    )
                )
            ).all()
            subscriptions_to_refresh = [
                subscription
                for subscription in subscriptions
                if not _was_refreshed_since(subscription.last_sync_at, requested_at)
            ]
            if not subscriptions_to_refresh:
                return
            expected_versions = {
                subscription.id: subscription.updated_at
                for subscription in subscriptions_to_refresh
            }
            default_device_settings = await get_default_device_settings(session)
            proxy_urls = await proxy_urls_for_subscriptions(
                session,
                [subscription.id for subscription in subscriptions_to_refresh],
                runtime.secret_box,
            )

        # Network waits dominate synchronization, so fetch independent sources
        # concurrently. The database update remains one atomic transaction.

        async def prepare(
            subscription: Subscription,
        ) -> PreparedSubscriptionSync:
            async with runtime.fetch_slots:
                return await prepare_subscription_sync(
                    subscription,
                    runtime.settings,
                    runtime.secret_box,
                    proxy_urls.get(subscription.id),
                    default_device_settings,
                )

        results = await asyncio.gather(
            *(prepare(subscription) for subscription in subscriptions_to_refresh),
            return_exceptions=True,
        )
        prepared_syncs: list[PreparedSubscriptionSync] = []
        errors: dict[str, Exception] = {}
        for subscription, result in zip(
            subscriptions_to_refresh,
            results,
            strict=True,
        ):
            if isinstance(result, Exception):
                errors[subscription.id] = result
            else:
                prepared_syncs.append(result)

        async with runtime.database.sessions() as session:
            await persist_subscription_syncs(
                session,
                prepared_syncs,
                errors,
                runtime.secret_box,
                expected_versions,
                fresh_uris=fresh_uris,
            )


async def render_profile(
    request: Request,
    background_tasks: BackgroundTasks,
    runtime: AppRuntime,
    profile: Profile,
    relay_settings: RelaySettings,
    *,
    request_type: str,
) -> Response:
    if not profile.enabled:
        background_tasks.add_task(
            record_subscription_request,
            request,
            runtime,
            profile,
            request_type=request_type,
            status_code=404,
            error="Profile disabled",
            request_logging_enabled=relay_settings.request_logging_enabled,
            device_tracking_enabled=relay_settings.device_tracking_enabled,
        )
        return JSONResponse(status_code=404, content={"detail": "Profile disabled"})

    fresh_uris: dict[str, str] = {}
    await refresh_profile_sources(
        runtime,
        profile.id,
        fresh_uris=fresh_uris,
        auto_refresh_enabled=relay_settings.auto_refresh_enabled,
    )
    async with runtime.database.sessions() as session:
        rows = await profile_nodes(session, profile.id, public=True)
        traffic = await profile_traffic_summary(session, profile.id)
    uris: list[str] = []
    seen: set[str] = set()
    for node in rows:
        if relay_settings.deduplicate_servers:
            if node.fingerprint in seen:
                continue
            seen.add(node.fingerprint)
        try:
            uris.append(
                fresh_uris.get(node.uri_ciphertext)
                or runtime.secret_box.decrypt(node.uri_ciphertext)
            )
        except ValueError:
            continue

    if not uris:
        error = "No healthy nodes are available for this profile"
        background_tasks.add_task(
            record_subscription_request,
            request,
            runtime,
            profile,
            request_type=request_type,
            status_code=502,
            error=error,
            request_logging_enabled=relay_settings.request_logging_enabled,
            device_tracking_enabled=relay_settings.device_tracking_enabled,
        )
        return JSONResponse(
            status_code=502,
            content={"detail": error},
            headers={"Cache-Control": "no-store"},
        )

    background_tasks.add_task(
        record_subscription_request,
        request,
        runtime,
        profile,
        request_type=request_type,
        status_code=200,
        node_count=len(uris),
        request_logging_enabled=relay_settings.request_logging_enabled,
        device_tracking_enabled=relay_settings.device_tracking_enabled,
    )
    headers = {
        "Cache-Control": "no-store",
        "Profile-Title": profile.name,
        "Profile-Update-Interval": "15",
    }
    userinfo = subscription_userinfo_header(traffic)
    if userinfo:
        headers["subscription-userinfo"] = userinfo
    return Response(
        content=encode_subscription(uris),
        media_type="text/plain",
        headers=headers,
    )
