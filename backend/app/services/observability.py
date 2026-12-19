from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime

from fastapi import Request
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ..models import ClientDevice, Profile, RequestLog
from ..runtime import AppRuntime

logger = logging.getLogger(__name__)


def _client_identity(request: Request) -> tuple[str, str, str]:
    user_agent = request.headers.get("user-agent", "Unknown client").strip()[:512]
    ip_address = (request.client.host if request.client else "unknown")[:64]
    product = user_agent.split(" ", 1)[0].split("/", 1)[0].strip()
    return (product or "Unknown client")[:160], user_agent, ip_address


async def record_subscription_request(
    request: Request,
    runtime: AppRuntime,
    profile: Profile,
    *,
    request_type: str,
    status_code: int,
    node_count: int = 0,
    error: str | None = None,
    request_logging_enabled: bool,
    device_tracking_enabled: bool,
) -> None:
    if not request_logging_enabled and not device_tracking_enabled:
        return

    client_name, user_agent, ip_address = _client_identity(request)
    now = datetime.now(UTC)

    try:
        async with runtime.database.sessions() as session:
            device_id: str | None = None

            if device_tracking_enabled:
                device_id = hashlib.sha256(
                    (
                        f"{runtime.settings.session_secret}\0{ip_address}\0{user_agent}"
                    ).encode()
                ).hexdigest()
                insert = (
                    sqlite_insert
                    if session.get_bind().dialect.name == "sqlite"
                    else pg_insert
                )
                fields = dict(
                    name=client_name,
                    user_agent=user_agent,
                    ip_address=ip_address,
                    last_profile_name=profile.name,
                    last_status_code=status_code,
                    last_seen_at=now,
                )
                await session.execute(
                    insert(ClientDevice)
                    .values(id=device_id, request_count=1, first_seen_at=now, **fields)
                    .on_conflict_do_update(
                        index_elements=[ClientDevice.id],
                        set_=dict(fields, request_count=ClientDevice.request_count + 1),
                    )
                )

            if request_logging_enabled:
                session.add(
                    RequestLog(
                        profile_id=profile.id,
                        profile_name=profile.name,
                        request_type=request_type,
                        device_id=device_id,
                        client_name=client_name,
                        user_agent=user_agent,
                        ip_address=ip_address,
                        status_code=status_code,
                        node_count=node_count,
                        error=error[:1000] if error else None,
                        requested_at=now,
                    )
                )
            await session.commit()
    except Exception:
        logger.exception("Failed to persist subscription request metadata")
