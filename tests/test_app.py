import asyncio
import base64
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from backend.app.config import Settings, _normalize_database_url
from backend.app.main import create_app
from backend.app.models import SubscriptionUsage
from backend.app.services.proxies import validate_proxy_url
from backend.app.services.subscriptions import (
    UPSTREAM_HEADERS,
    UPSTREAM_USER_AGENT,
    fetch_subscription,
    parse_subscription,
    parse_subscription_userinfo,
)
from backend.app.services.traffic import (
    aggregate_profile_traffic,
    subscription_userinfo_header,
)


def settings_for(tmp_path: Path) -> Settings:
    return Settings(
        upstream_url="https://provider.example/sub?id=secret",
        relay_token="test-relay-token-at-least-16",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'relay.db'}",
        app_encryption_key="test-encryption-key",
        admin_username="admin",
        admin_password="correct-horse-battery-staple",
        session_secret="test-session-secret",
        secure_cookies=False,
        timeout_seconds=5,
        max_response_bytes=1024 * 1024,
        refresh_seconds=900,
        allow_insecure_http=False,
        frontend_dist=tmp_path / "missing-dist",
    )


async def with_client(app, scenario):
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://relay.test"
        ) as client:
            return await scenario(client)


async def login(client: httpx.AsyncClient) -> str:
    response = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "correct-horse-battery-staple"},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def test_parses_plain_base64_and_vmess_metadata():
    vmess_payload = base64.b64encode(
        b'{"ps":"Amsterdam 01","add":"nl.example.com","port":"443"}'
    ).decode()
    plain = f"vless://id@example.com:443#Paris\nvmess://{vmess_payload}\n"
    encoded = base64.b64encode(plain.encode())

    nodes = parse_subscription(encoded)

    assert [node.name for node in nodes] == ["Paris", "Amsterdam 01"]
    assert [node.host for node in nodes] == ["example.com", "nl.example.com"]


def test_parses_and_aggregates_subscription_userinfo():
    parsed = parse_subscription_userinfo(
        " Upload = 10.9 ; download=20; total=1000; expire=2000000000; ignored=x "
    )
    assert parsed is not None
    assert parsed.upload == 10
    assert parsed.download == 20
    assert parsed.total == 1000
    assert parsed.expire == 2_000_000_000
    assert parse_subscription_userinfo("upload=-1; total=nan") is None

    finite = SubscriptionUsage(
        subscription_id="finite",
        upload=10,
        download=20,
        total=1000,
        expire=2_000_000_000,
    )
    unlimited = SubscriptionUsage(
        subscription_id="unlimited",
        upload=5,
        download=15,
        total=0,
        expire=1_900_000_000,
    )
    aggregate = aggregate_profile_traffic([finite, unlimited, None])
    assert aggregate.used == 50
    assert aggregate.total is None
    assert aggregate.remaining is None
    assert aggregate.unlimited is True
    assert aggregate.sources_reporting == 2
    assert aggregate.sources_total == 3
    assert subscription_userinfo_header(aggregate) == (
        "upload=15; download=35; total=0; expire=1900000000"
    )

    incomplete = aggregate_profile_traffic([finite, None])
    assert incomplete.total is None
    assert incomplete.unlimited is False
    assert subscription_userinfo_header(incomplete) == (
        "upload=10; download=20; expire=2000000000"
    )


def test_normalizes_neon_url_for_asyncpg():
    normalized = _normalize_database_url(
        "postgresql://user:pass@host/db?sslmode=require&channel_binding=require"
    )
    assert normalized == "postgresql+asyncpg://user:pass@host/db?ssl=require"


def test_proxy_url_validation():
    for url in (
        "http://proxy.example:8080",
        "https://user:password@proxy.example:8443",
    ):
        validate_proxy_url(url)

    for url in (
        "socks5://proxy.example:1080",
        "http://",
        "http://proxy.example:99999",
        "http://proxy.example:8080/path",
        "http://proxy.example:8080?token=secret",
        "http://proxy host:8080",
    ):
        with pytest.raises(ValueError, match="Proxy URL") as error:
            validate_proxy_url(url)
        assert "secret" not in str(error.value)


def test_proxy_assignment_controls_manual_and_auto_refresh(tmp_path):
    requests = []
    body = b"vless://id@server.example:443#FromProxy\n"

    async def proxy_handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        request = await reader.readuntil(b"\r\n\r\n")
        requests.append(request.decode("ascii"))
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: "
            + str(len(body)).encode("ascii")
            + b"\r\nConnection: close\r\n\r\n"
            + body
        )
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def scenario():
        server = await asyncio.start_server(proxy_handler, "127.0.0.1", 0)
        try:
            port = server.sockets[0].getsockname()[1]
            settings = replace(
                settings_for(tmp_path),
                upstream_url="http://provider.example/sub",
            )
            app = create_app(settings)

            async def verify(client: httpx.AsyncClient):
                csrf = await login(client)
                source = (await client.get("/api/subscriptions")).json()[0]
                assert source["proxy_id"] is None
                invalid = await client.post(
                    "/api/proxies",
                    headers={"X-CSRF-Token": csrf},
                    json={"name": "Bad", "url": "socks5://proxy.example:1080"},
                )
                assert invalid.status_code == 422
                created = await client.post(
                    "/api/proxies",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "name": "Test proxy",
                        "url": f"http://user:password@127.0.0.1:{port}",
                    },
                )
                assert created.status_code == 201
                proxy = created.json()
                assert proxy["url_hint"] == f"http://127.0.0.1:{port}"
                assert "password" not in str((await client.get("/api/proxies")).json())
                assigned = await client.patch(
                    f"/api/subscriptions/{source['id']}",
                    headers={"X-CSRF-Token": csrf},
                    json={"proxy_id": proxy["id"]},
                )
                assert assigned.status_code == 200
                assert assigned.json()["proxy_id"] == proxy["id"]
                synced = await client.post(
                    f"/api/subscriptions/{source['id']}/sync",
                    headers={"X-CSRF-Token": csrf},
                )
                assert synced.status_code == 200
                assert synced.json()["node_count"] == 1

                profile = (await client.get("/api/profiles")).json()[0]
                public = await client.get(profile["url"])
                assert public.status_code == 200
                assert base64.b64decode(public.content) == body

                extra = await client.post(
                    "/api/subscriptions",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "name": "Extra",
                        "url": "https://extra.example/sub",
                        "proxy_id": proxy["id"],
                    },
                )
                assert extra.status_code == 201
                assert extra.json()["proxy_id"] == proxy["id"]

                updated = await client.patch(
                    f"/api/proxies/{proxy['id']}",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "name": "Renamed proxy",
                        "url": f"http://new-user:new-password@127.0.0.1:{port}",
                    },
                )
                assert updated.status_code == 200
                assert updated.json()["name"] == "Renamed proxy"
                assert "new-password" not in str(updated.json())
                sources = (await client.get("/api/subscriptions")).json()
                assert all(source["status"] == "never" for source in sources)

                resynced = await client.post(
                    f"/api/subscriptions/{source['id']}/sync",
                    headers={"X-CSRF-Token": csrf},
                )
                assert resynced.status_code == 200

                removed = await client.delete(
                    f"/api/proxies/{proxy['id']}",
                    headers={"X-CSRF-Token": csrf},
                )
                assert removed.status_code == 204
                sources = (await client.get("/api/subscriptions")).json()
                assert all(source["proxy_id"] is None for source in sources)
                assert all(source["status"] == "never" for source in sources)

            await with_client(app, verify)
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    assert len(requests) == 3
    assert all(
        request.startswith("GET http://provider.example/sub HTTP/1.1\r\n")
        for request in requests
    )
    assert all(UPSTREAM_USER_AGENT in request for request in requests)
    assert base64.b64encode(b"user:password").decode() in requests[0]
    assert base64.b64encode(b"new-user:new-password").decode() in requests[2]


@pytest.mark.parametrize("route_change", ["edit", "delete", "reassign"])
def test_auto_refresh_discards_obsolete_proxy_result(
    tmp_path, monkeypatch, route_change
):
    app = create_app(settings_for(tmp_path))
    started = asyncio.Event()
    release = asyncio.Event()
    old_body = b"vless://old@server.example:443#Old\n"
    new_body = b"vless://new@server.example:443#New\n"

    async def fake_fetch(url, settings, proxy_url=None, device_settings=None):
        if proxy_url == "http://old-proxy.example:8080":
            started.set()
            await release.wait()
            return old_body, httpx.Headers()
        assert proxy_url == (
            "http://new-proxy.example:8080" if route_change != "delete" else None
        )
        return new_body, httpx.Headers()

    monkeypatch.setattr(
        "backend.app.services.subscriptions.fetch_subscription", fake_fetch
    )

    async def scenario(client: httpx.AsyncClient):
        csrf = await login(client)
        source = (await client.get("/api/subscriptions")).json()[0]
        profile = (await client.get("/api/profiles")).json()[0]
        old_proxy = await client.post(
            "/api/proxies",
            headers={"X-CSRF-Token": csrf},
            json={"name": "Old", "url": "http://old-proxy.example:8080"},
        )
        assert old_proxy.status_code == 201
        old_proxy_id = old_proxy.json()["id"]
        assigned = await client.patch(
            f"/api/subscriptions/{source['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"proxy_id": old_proxy_id},
        )
        assert assigned.status_code == 200

        pending = asyncio.create_task(client.get(profile["url"]))
        await asyncio.wait_for(started.wait(), timeout=5)
        try:
            if route_change == "edit":
                changed = await client.patch(
                    f"/api/proxies/{old_proxy_id}",
                    headers={"X-CSRF-Token": csrf},
                    json={"url": "http://new-proxy.example:8080"},
                )
            elif route_change == "delete":
                changed = await client.delete(
                    f"/api/proxies/{old_proxy_id}",
                    headers={"X-CSRF-Token": csrf},
                )
            else:
                new_proxy = await client.post(
                    "/api/proxies",
                    headers={"X-CSRF-Token": csrf},
                    json={"name": "New", "url": "http://new-proxy.example:8080"},
                )
                assert new_proxy.status_code == 201
                changed = await client.patch(
                    f"/api/subscriptions/{source['id']}",
                    headers={"X-CSRF-Token": csrf},
                    json={"proxy_id": new_proxy.json()["id"]},
                )
            assert changed.status_code in {200, 204}
        finally:
            release.set()

        stale_response = await pending
        assert stale_response.status_code == 502
        source = (await client.get("/api/subscriptions")).json()[0]
        assert source["status"] == "never"
        assert source["last_sync_at"] is None
        assert (await client.get(f"/api/profiles/{profile['id']}/nodes")).json() == []

        refreshed = await client.get(profile["url"])
        assert refreshed.status_code == 200
        assert base64.b64decode(refreshed.content) == new_body

    asyncio.run(with_client(app, scenario))


def test_manual_sync_reports_obsolete_proxy_result(tmp_path, monkeypatch):
    app = create_app(settings_for(tmp_path))
    started = asyncio.Event()
    release = asyncio.Event()

    async def fake_fetch(url, settings, proxy_url, device_settings=None):
        assert proxy_url == "http://old-proxy.example:8080"
        started.set()
        await release.wait()
        return b"vless://old@server.example:443#Old\n", httpx.Headers()

    monkeypatch.setattr(
        "backend.app.services.subscriptions.fetch_subscription", fake_fetch
    )

    async def scenario(client: httpx.AsyncClient):
        csrf = await login(client)
        source = (await client.get("/api/subscriptions")).json()[0]
        proxy = await client.post(
            "/api/proxies",
            headers={"X-CSRF-Token": csrf},
            json={"name": "Old", "url": "http://old-proxy.example:8080"},
        )
        assert proxy.status_code == 201
        assigned = await client.patch(
            f"/api/subscriptions/{source['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"proxy_id": proxy.json()["id"]},
        )
        assert assigned.status_code == 200
        pending = asyncio.create_task(
            client.post(
                f"/api/subscriptions/{source['id']}/sync",
                headers={"X-CSRF-Token": csrf},
            )
        )
        await asyncio.wait_for(started.wait(), timeout=5)
        try:
            changed = await client.patch(
                f"/api/subscriptions/{source['id']}",
                headers={"X-CSRF-Token": csrf},
                json={"proxy_id": None},
            )
            assert changed.status_code == 200
        finally:
            release.set()
        stale = await pending
        assert stale.status_code == 409
        assert "changed during sync" in stale.json()["detail"]
        source = (await client.get("/api/subscriptions")).json()[0]
        assert source["status"] == "never"
        assert source["node_count"] == 0

    asyncio.run(with_client(app, scenario))


def test_unassigned_source_ignores_environment_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:1")
    monkeypatch.delenv("NO_PROXY", raising=False)
    body = b"vless://id@server.example:443#Direct\n"

    async def origin_handler(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ):
        request = await reader.readuntil(b"\r\n\r\n")
        assert request.startswith(b"GET /sub HTTP/1.1\r\n")
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Length: "
            + str(len(body)).encode("ascii")
            + b"\r\nConnection: close\r\n\r\n"
            + body
        )
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def scenario():
        server = await asyncio.start_server(origin_handler, "127.0.0.1", 0)
        try:
            port = server.sockets[0].getsockname()[1]
            fetched, _ = await fetch_subscription(
                f"http://127.0.0.1:{port}/sub", settings_for(tmp_path)
            )
            assert fetched == body
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_https_source_uses_connect_through_http_proxy(tmp_path):
    requests = []

    async def proxy_handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        requests.append((await reader.readuntil(b"\r\n\r\n")).decode("ascii"))
        writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def scenario():
        server = await asyncio.start_server(proxy_handler, "127.0.0.1", 0)
        try:
            port = server.sockets[0].getsockname()[1]
            settings = settings_for(tmp_path)
            with pytest.raises(httpx.ProxyError):
                await fetch_subscription(
                    "https://provider.example/sub",
                    settings,
                    f"http://127.0.0.1:{port}",
                )
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    assert len(requests) == 1
    assert requests[0].startswith("CONNECT provider.example:443 HTTP/1.1\r\n")


def test_health_authentication_and_csrf(tmp_path):
    app = create_app(settings_for(tmp_path))

    async def scenario(client: httpx.AsyncClient):
        health = await client.get("/healthz")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "storage": "ephemeral"}

        readiness = await client.get("/readyz")
        assert readiness.status_code == 200
        assert readiness.json() == {"status": "ok", "storage": "ephemeral"}

        unauthorized = await client.get("/api/dashboard")
        assert unauthorized.status_code == 401

        bad_login = await client.post(
            "/api/auth/login", json={"username": "admin", "password": "wrong"}
        )
        assert bad_login.status_code == 401

        csrf = await login(client)
        dashboard = await client.get("/api/dashboard")
        assert dashboard.status_code == 200
        assert dashboard.json()["subscriptions"] == 1

        default_profile = (await client.get("/api/profiles")).json()[0]
        rotate_default = await client.patch(
            f"/api/profiles/{default_profile['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"rotate_token": True},
        )
        assert rotate_default.status_code == 409

        missing_csrf = await client.post(
            "/api/subscriptions",
            json={"name": "Other", "url": "https://other.example/sub"},
        )
        assert missing_csrf.status_code == 403

        created = await client.post(
            "/api/subscriptions",
            headers={"X-CSRF-Token": csrf},
            json={"name": "Other", "url": "https://other.example/sub"},
        )
        assert created.status_code == 201
        assert "secret" not in created.json()["url_hint"]

    asyncio.run(with_client(app, scenario))


def test_health_does_not_require_database(tmp_path, monkeypatch):
    app = create_app(settings_for(tmp_path))

    async def scenario(client: httpx.AsyncClient):
        def unavailable_sessions():
            raise RuntimeError("database unavailable")

        monkeypatch.setattr(
            app.state.runtime.database,
            "sessions",
            unavailable_sessions,
        )

        health = await client.get("/healthz")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "storage": "ephemeral"}

        readiness = await client.get("/readyz")
        assert readiness.status_code == 503
        assert readiness.json() == {"status": "database_unavailable"}

    asyncio.run(with_client(app, scenario))


def test_combines_sources_and_persists_profile_order(tmp_path, monkeypatch):
    app = create_app(settings_for(tmp_path))
    upstream = base64.b64encode(
        b"vless://one@one.example:443#One\ntrojan://two@two.example:443#Two\n"
    )

    async def fake_fetch(url, settings, proxy_url=None, device_settings=None):
        assert url == "https://provider.example/sub?id=secret"
        return upstream, httpx.Headers({"content-type": "text/plain"})

    monkeypatch.setattr(
        "backend.app.services.subscriptions.fetch_subscription", fake_fetch
    )

    async def scenario(client: httpx.AsyncClient):
        csrf = await login(client)
        subscriptions = (await client.get("/api/subscriptions")).json()
        source_id = subscriptions[0]["id"]

        synced = await client.post(
            f"/api/subscriptions/{source_id}/sync",
            headers={"X-CSRF-Token": csrf},
        )
        assert synced.status_code == 200
        assert synced.json()["node_count"] == 2

        created = await client.post(
            "/api/profiles",
            headers={"X-CSRF-Token": csrf},
            json={"name": "Phone", "subscription_ids": [source_id]},
        )
        assert created.status_code == 201
        profile = created.json()

        nodes = (await client.get(f"/api/profiles/{profile['id']}/nodes")).json()
        assert [node["name"] for node in nodes] == ["One", "Two"]

        reversed_ids = [node["id"] for node in reversed(nodes)]
        reordered = await client.put(
            f"/api/profiles/{profile['id']}/node-order",
            headers={"X-CSRF-Token": csrf},
            json={"node_ids": reversed_ids},
        )
        assert reordered.status_code == 200
        assert reordered.json() == {"updated": 2}

        public = await client.get(profile["url"])
        assert public.status_code == 200
        decoded = base64.b64decode(public.content).decode()
        assert decoded.splitlines() == [
            "trojan://two@two.example:443#Two",
            "vless://one@one.example:443#One",
        ]

    asyncio.run(with_client(app, scenario))


def test_profile_source_order_toggle_and_token_rotation(tmp_path, monkeypatch):
    app = create_app(settings_for(tmp_path))
    upstream_by_url = {
        "https://provider.example/sub?id=secret": base64.b64encode(
            b"vless://a1@first.example:443#First-1\n"
            b"vless://a2@first.example:443#First-2\n"
        ),
        "https://second.example/sub": base64.b64encode(
            b"trojan://b1@second.example:443#Second-1\n"
            b"trojan://b2@second.example:443#Second-2\n"
        ),
    }

    async def fake_fetch(url, settings, proxy_url=None, device_settings=None):
        return upstream_by_url[url], httpx.Headers({"content-type": "text/plain"})

    monkeypatch.setattr(
        "backend.app.services.subscriptions.fetch_subscription", fake_fetch
    )

    async def scenario(client: httpx.AsyncClient):
        csrf = await login(client)
        second = await client.post(
            "/api/subscriptions",
            headers={"X-CSRF-Token": csrf},
            json={"name": "Second", "url": "https://second.example/sub"},
        )
        assert second.status_code == 201

        subscriptions = (await client.get("/api/subscriptions")).json()
        source_ids = {source["name"]: source["id"] for source in subscriptions}
        for source_id in source_ids.values():
            synced = await client.post(
                f"/api/subscriptions/{source_id}/sync",
                headers={"X-CSRF-Token": csrf},
            )
            assert synced.status_code == 200

        created = await client.post(
            "/api/profiles",
            headers={"X-CSRF-Token": csrf},
            json={
                "name": "Ordered",
                "subscription_ids": [
                    source_ids["Second"],
                    source_ids["Primary subscription"],
                ],
            },
        )
        assert created.status_code == 201
        profile = created.json()
        assert profile["is_default"] is False

        nodes = (await client.get(f"/api/profiles/{profile['id']}/nodes")).json()
        assert [node["name"] for node in nodes] == [
            "Second-1",
            "Second-2",
            "First-1",
            "First-2",
        ]
        public = await client.get(profile["url"])
        assert public.status_code == 200
        assert [
            uri.split("#", 1)[1]
            for uri in base64.b64decode(public.content).decode().splitlines()
        ] == [
            "Second-1",
            "Second-2",
            "First-1",
            "First-2",
        ]

        updated = await client.patch(
            f"/api/profiles/{profile['id']}",
            headers={"X-CSRF-Token": csrf},
            json={
                "name": "First only",
                "subscription_ids": [source_ids["Primary subscription"]],
            },
        )
        assert updated.status_code == 200
        assert updated.json()["subscription_ids"] == [
            source_ids["Primary subscription"]
        ]
        nodes = (await client.get(f"/api/profiles/{profile['id']}/nodes")).json()
        assert [node["name"] for node in nodes] == ["First-1", "First-2"]

        old_url = profile["url"]
        rotated = await client.patch(
            f"/api/profiles/{profile['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"rotate_token": True},
        )
        assert rotated.status_code == 200
        assert rotated.json()["url"] != old_url
        assert (await client.get(old_url)).status_code == 404
        assert (await client.get(rotated.json()["url"])).status_code == 200

        emptied = await client.patch(
            f"/api/profiles/{profile['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"subscription_ids": []},
        )
        assert emptied.status_code == 200
        assert emptied.json()["subscription_ids"] == []
        assert (await client.get(rotated.json()["url"])).status_code == 502

        empty_profile = await client.post(
            "/api/profiles",
            headers={"X-CSRF-Token": csrf},
            json={"name": "Empty", "subscription_ids": []},
        )
        assert empty_profile.status_code == 201
        assert empty_profile.json()["subscription_ids"] == []

        third_source = await client.post(
            "/api/subscriptions",
            headers={"X-CSRF-Token": csrf},
            json={"name": "Third", "url": "https://third.example/sub"},
        )
        assert third_source.status_code == 201
        empty_after_new_source = next(
            item
            for item in (await client.get("/api/profiles")).json()
            if item["id"] == empty_profile.json()["id"]
        )
        assert empty_after_new_source["subscription_ids"] == []

        duplicate_sources = await client.patch(
            f"/api/profiles/{profile['id']}",
            headers={"X-CSRF-Token": csrf},
            json={
                "subscription_ids": [
                    source_ids["Second"],
                    source_ids["Second"],
                ]
            },
        )
        assert duplicate_sources.status_code == 422

        default_profile = next(
            item
            for item in (await client.get("/api/profiles")).json()
            if item["is_default"]
        )
        assert default_profile["token"] == "test-relay-token-at-least-16"

    asyncio.run(with_client(app, scenario))


def test_aggregates_profile_traffic_from_enabled_sources(tmp_path, monkeypatch):
    app = create_app(settings_for(tmp_path))
    usage_by_url = {
        "https://provider.example/sub?id=secret": (
            b"vless://one@first.example:443#First\n",
            "upload=100; download=200; total=1000; expire=2000000000",
        ),
        "https://second.example/sub": (
            b"trojan://two@second.example:443#Second\n",
            "upload=10; download=20; total=500; expire=1900000000",
        ),
    }

    async def fake_fetch(url, settings, proxy_url=None, device_settings=None):
        body, userinfo = usage_by_url[url]
        return base64.b64encode(body), httpx.Headers(
            {
                "content-type": "text/plain",
                "subscription-userinfo": userinfo,
            }
        )

    monkeypatch.setattr(
        "backend.app.services.subscriptions.fetch_subscription", fake_fetch
    )

    async def scenario(client: httpx.AsyncClient):
        csrf = await login(client)
        second = await client.post(
            "/api/subscriptions",
            headers={"X-CSRF-Token": csrf},
            json={"name": "Second", "url": "https://second.example/sub"},
        )
        assert second.status_code == 201

        subscriptions = (await client.get("/api/subscriptions")).json()
        source_ids = {source["name"]: source["id"] for source in subscriptions}
        for source_id in source_ids.values():
            synced = await client.post(
                f"/api/subscriptions/{source_id}/sync",
                headers={"X-CSRF-Token": csrf},
            )
            assert synced.status_code == 200

        subscriptions = (await client.get("/api/subscriptions")).json()
        primary = next(
            source
            for source in subscriptions
            if source["name"] == "Primary subscription"
        )
        assert primary["traffic"]["used"] == 300
        assert primary["traffic"]["remaining"] == 700
        assert primary["traffic"]["unlimited"] is False

        created = await client.post(
            "/api/profiles",
            headers={"X-CSRF-Token": csrf},
            json={
                "name": "Traffic",
                "subscription_ids": [
                    source_ids["Primary subscription"],
                    source_ids["Second"],
                ],
            },
        )
        assert created.status_code == 201
        profile = created.json()
        assert profile["traffic"]["upload"] == 110
        assert profile["traffic"]["download"] == 220
        assert profile["traffic"]["used"] == 330
        assert profile["traffic"]["total"] == 1500
        assert profile["traffic"]["remaining"] == 1170
        assert profile["traffic"]["sources_reporting"] == 2
        assert profile["traffic"]["sources_total"] == 2

        public = await client.get(profile["url"])
        assert public.status_code == 200
        assert public.headers["subscription-userinfo"] == (
            "upload=110; download=220; total=1500; expire=1900000000"
        )

        disabled = await client.patch(
            f"/api/subscriptions/{source_ids['Second']}",
            headers={"X-CSRF-Token": csrf},
            json={"enabled": False},
        )
        assert disabled.status_code == 200
        profiles = (await client.get("/api/profiles")).json()
        profile = next(item for item in profiles if item["id"] == profile["id"])
        assert profile["traffic"]["used"] == 300
        assert profile["traffic"]["total"] == 1000
        assert profile["traffic"]["sources_reporting"] == 1
        assert profile["traffic"]["sources_total"] == 1

        public = await client.get(profile["url"])
        assert public.headers["subscription-userinfo"] == (
            "upload=100; download=200; total=1000; expire=2000000000"
        )

    asyncio.run(with_client(app, scenario))


def test_default_profile_source_selection_survives_restart(tmp_path):
    settings = settings_for(tmp_path)

    async def disable_all_sources(client: httpx.AsyncClient):
        csrf = await login(client)
        default_profile = next(
            item
            for item in (await client.get("/api/profiles")).json()
            if item["is_default"]
        )
        updated = await client.patch(
            f"/api/profiles/{default_profile['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"subscription_ids": []},
        )
        assert updated.status_code == 200
        assert updated.json()["subscription_ids"] == []

    asyncio.run(with_client(create_app(settings), disable_all_sources))

    async def verify_sources_stay_disabled(client: httpx.AsyncClient):
        await login(client)
        default_profile = next(
            item
            for item in (await client.get("/api/profiles")).json()
            if item["is_default"]
        )
        assert default_profile["subscription_ids"] == []

    asyncio.run(with_client(create_app(settings), verify_sources_stay_disabled))


def test_refreshes_all_sources_concurrently_before_each_response(
    tmp_path,
    monkeypatch,
):
    app = create_app(settings_for(tmp_path))
    active_fetches = 0
    max_active_fetches = 0
    calls_by_url: dict[str, int] = {}

    async def fake_fetch(url, settings, proxy_url=None, device_settings=None):
        nonlocal active_fetches, max_active_fetches
        calls_by_url[url] = calls_by_url.get(url, 0) + 1
        version = calls_by_url[url]
        active_fetches += 1
        max_active_fetches = max(max_active_fetches, active_fetches)
        try:
            await asyncio.sleep(0.05)
        finally:
            active_fetches -= 1
        host = "one.example" if "provider.example" in url else "two.example"
        body = f"vless://v{version}@{host}:443#{host}\n".encode()
        return body, httpx.Headers({"content-type": "text/plain"})

    monkeypatch.setattr(
        "backend.app.services.subscriptions.fetch_subscription",
        fake_fetch,
    )

    async def scenario(client: httpx.AsyncClient):
        csrf = await login(client)
        created = await client.post(
            "/api/subscriptions",
            headers={"X-CSRF-Token": csrf},
            json={"name": "Second", "url": "https://second.example/sub"},
        )
        assert created.status_code == 201

        first = await client.get("/s/test-relay-token-at-least-16")
        assert first.status_code == 200
        assert max_active_fetches == 2
        assert all(count == 1 for count in calls_by_url.values())

        second = await client.get("/s/test-relay-token-at-least-16")
        assert second.status_code == 200
        decoded = base64.b64decode(second.content).decode().splitlines()
        assert len(decoded) == 2
        assert all("vless://v2@" in uri for uri in decoded)
        assert all(count == 2 for count in calls_by_url.values())

    asyncio.run(with_client(app, scenario))


def test_default_profile_and_empty_upstream_error(tmp_path, monkeypatch):
    app = create_app(settings_for(tmp_path))

    async def fake_fetch(url, settings, proxy_url=None, device_settings=None):
        return b"device is not supported", httpx.Headers()

    monkeypatch.setattr(
        "backend.app.services.subscriptions.fetch_subscription", fake_fetch
    )

    async def scenario(client: httpx.AsyncClient):
        response = await client.get("/s/test-relay-token-at-least-16")
        assert response.status_code == 502
        assert response.json()["detail"] == (
            "No healthy nodes are available for this profile"
        )

        subscriptions = (await login_and_list(client))[0]
        assert subscriptions["status"] == "error"
        assert "supported nodes" in subscriptions["last_error"]

    async def login_and_list(client: httpx.AsyncClient):
        await login(client)
        return (await client.get("/api/subscriptions")).json()

    asyncio.run(with_client(app, scenario))


def test_malformed_source_keeps_last_good_nodes(tmp_path, monkeypatch):
    app = create_app(settings_for(tmp_path))
    valid_uri = b"vless://one@one.example:443#One"
    body = valid_uri + b"\nvless://id@[broken:443\nvmess://W10=\n"

    async def fake_fetch(url, settings, proxy_url=None, device_settings=None):
        return body, httpx.Headers({"subscription-userinfo": "download=12"})

    monkeypatch.setattr(
        "backend.app.services.subscriptions.fetch_subscription", fake_fetch
    )

    async def scenario(client: httpx.AsyncClient):
        nonlocal body
        csrf = await login(client)
        source_id = (await client.get("/api/subscriptions")).json()[0]["id"]
        sync_url = f"/api/subscriptions/{source_id}/sync"
        headers = {"X-CSRF-Token": csrf}

        synced = await client.post(sync_url, headers=headers)
        assert synced.status_code == 200
        assert synced.json()["node_count"] == 1

        body = b"vless://id@[broken:443\nvmess://W10=\n"
        failed = await client.post(sync_url, headers=headers)
        assert failed.status_code == 502
        assert "supported nodes" in failed.json()["detail"]

        source = (await client.get("/api/subscriptions")).json()[0]
        assert source["status"] == "error"
        assert source["node_count"] == 1
        assert source["traffic"]["download"] == 12

        # Automatic refresh must also tolerate a fully broken response and
        # continue serving the previously imported nodes.
        public = await client.get("/s/test-relay-token-at-least-16")
        assert public.status_code == 200
        assert base64.b64decode(public.content).splitlines() == [valid_uri]

    asyncio.run(with_client(app, scenario))


def test_removed_legacy_route_and_missing_dashboard_assets(tmp_path):
    app = create_app(settings_for(tmp_path))
    route_paths = {route.path for route in app.routes if hasattr(route, "path")}
    assert "/api/sync-runs" not in route_paths
    assert "/subscription" not in route_paths

    async def scenario(client: httpx.AsyncClient):
        for path in (
            "/subscription?token=test-relay-token-at-least-16",
            "/subscription/?token=test-relay-token-at-least-16",
        ):
            removed_subscription = await client.get(path)
            assert removed_subscription.status_code == 404

        missing_assets = await client.get("/admin/settings")
        assert missing_assets.status_code == 503
        assert missing_assets.json() == {"detail": "Dashboard assets are not built"}

        unknown_api = await client.get("/api/unknown")
        assert unknown_api.status_code == 404

    asyncio.run(with_client(app, scenario))


def test_request_logs_devices_settings_and_deduplication(tmp_path, monkeypatch):
    app = create_app(settings_for(tmp_path))
    upstream = base64.b64encode(
        b"vless://same@same.example:443#Same\nvless://same@same.example:443#Same copy\n"
    )
    fetch_count = 0

    async def fake_fetch(url, settings, proxy_url=None, device_settings=None):
        nonlocal fetch_count
        fetch_count += 1
        return upstream, httpx.Headers({"content-type": "text/plain"})

    monkeypatch.setattr(
        "backend.app.services.subscriptions.fetch_subscription", fake_fetch
    )

    async def scenario(client: httpx.AsyncClient):
        csrf = await login(client)
        subscriptions = (await client.get("/api/subscriptions")).json()
        first_source_id = subscriptions[0]["id"]

        first_request = await client.get(
            "/s/test-relay-token-at-least-16",
            headers={
                "User-Agent": "v2rayNG/1.10.11",
            },
        )
        assert first_request.status_code == 200
        assert fetch_count == 1
        assert UPSTREAM_USER_AGENT == "VPNClient/2.0/ios/2731171157721"
        assert UPSTREAM_HEADERS == {
            "User-Agent": "VPNClient/2.0/ios/2731171157721",
            "Accept": "text/plain, */*",
            "X-HWID": "4139def9-6877-4771-b313-49e3119ba158",
            "X-Device-OS": "iOS",
            "X-Ver-OS": "27.0",
            "X-Device-Model": "iPhone 17 Pro Max",
        }

        logs = (await client.get("/api/request-logs")).json()
        assert len(logs) == 1
        assert logs[0]["client_name"] == "v2rayNG"
        assert logs[0]["request_type"] == "profile"
        assert logs[0]["status_code"] == 200
        assert logs[0]["node_count"] == 2
        assert "test-relay-token" not in str(logs[0])

        devices = (await client.get("/api/devices")).json()
        assert len(devices) == 1
        assert devices[0]["name"] == "v2rayNG"
        assert devices[0]["request_count"] == 1

        settings = (await client.get("/api/settings")).json()
        assert settings["deduplicate_servers"] is False
        assert settings["request_logging_enabled"] is True
        assert settings["device_tracking_enabled"] is True
        assert settings["auto_refresh_enabled"] is True

        second_source = await client.post(
            "/api/subscriptions",
            headers={"X-CSRF-Token": csrf},
            json={"name": "Second", "url": "https://second.example/sub"},
        )
        assert second_source.status_code == 201
        second_source_id = second_source.json()["id"]
        second_sync = await client.post(
            f"/api/subscriptions/{second_source_id}/sync",
            headers={"X-CSRF-Token": csrf},
        )
        assert second_sync.status_code == 200

        profile_response = await client.post(
            "/api/profiles",
            headers={"X-CSRF-Token": csrf},
            json={
                "name": "Duplicates",
                "subscription_ids": [first_source_id, second_source_id],
            },
        )
        profile = profile_response.json()
        duplicated = await client.get(profile["url"])
        assert len(base64.b64decode(duplicated.content).decode().splitlines()) == 4

        updated = await client.patch(
            "/api/settings",
            headers={"X-CSRF-Token": csrf},
            json={
                "deduplicate_servers": True,
                "request_logging_enabled": False,
                "device_tracking_enabled": False,
            },
        )
        assert updated.status_code == 200
        assert updated.json()["deduplicate_servers"] is True

        deduplicated = await client.get(profile["url"])
        assert len(base64.b64decode(deduplicated.content).decode().splitlines()) == 1
        assert len((await client.get("/api/request-logs")).json()) == 2
        devices_after_disable = (await client.get("/api/devices")).json()
        assert len(devices_after_disable) == 2
        assert sum(device["request_count"] for device in devices_after_disable) == 2

    asyncio.run(with_client(app, scenario))


def test_device_settings_headers_inheritance_and_persistence(tmp_path):
    from backend.app.device_settings import DeviceSettings

    requests = []
    defaults = DeviceSettings().model_dump()
    custom = {
        "user_agent": "CustomClient/1.0",
        "hwid": "custom-device-id",
        "os": "Android",
        "os_version": "16",
        "model": "Pixel 10",
    }
    changed_defaults = {**custom, "hwid": "shared-device", "model": "Shared phone"}
    latest_defaults = {**changed_defaults, "hwid": "new-shared-device"}

    async def upstream(reader, writer):
        request = (await reader.readuntil(b"\r\n\r\n")).decode("ascii")
        lines = request.split("\r\n")
        requests.append(dict(line.split(": ", 1) for line in lines[1:] if line))
        body = b"vless://id@server.example:443#DeviceTest\n"
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Length: "
            + str(len(body)).encode()
            + b"\r\nConnection: close\r\n\r\n"
            + body
        )
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    def assert_headers(expected):
        actual = {key.lower(): value for key, value in requests[-1].items()}
        for key, value in DeviceSettings(**expected).headers().items():
            assert actual[key.lower()] == value

    async def scenario():
        server = await asyncio.start_server(upstream, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        settings = replace(
            settings_for(tmp_path),
            upstream_url=f"http://127.0.0.1:{port}/sub",
            allow_insecure_http=True,
        )
        app = create_app(settings)
        source_id = None
        extra_id = None

        async def verify(client):
            nonlocal source_id, extra_id
            csrf = await login(client)
            headers = {"X-CSRF-Token": csrf}
            source = (await client.get("/api/subscriptions")).json()[0]
            source_id = source["id"]
            source_url = f"/api/subscriptions/{source_id}"
            assert source["device_settings"] is None
            assert (await client.get("/api/settings")).json()[
                "default_device_settings"
            ] == defaults
            assert (
                await client.post(f"{source_url}/sync", headers=headers)
            ).status_code == 200
            assert_headers(defaults)
            updated = await client.patch(
                "/api/settings",
                headers=headers,
                json={"default_device_settings": changed_defaults},
            )
            assert updated.status_code == 200
            assert updated.json()["default_device_settings"] == changed_defaults
            extra = await client.post(
                "/api/subscriptions",
                headers=headers,
                json={
                    "name": "Custom",
                    "url": settings.upstream_url,
                    "device_settings": custom,
                },
            )
            assert extra.status_code == 201
            extra_id = extra.json()["id"]
            extra_url = f"/api/subscriptions/{extra_id}"
            assert extra.json()["device_settings"] == custom
            assert (
                await client.post(f"{source_url}/sync", headers=headers)
            ).status_code == 200
            assert_headers(changed_defaults)
            assert (
                await client.post(f"{extra_url}/sync", headers=headers)
            ).status_code == 200
            assert_headers(custom)
            renamed = await client.patch(
                extra_url, headers=headers, json={"name": "Renamed"}
            )
            assert renamed.json()["device_settings"] == custom
            changed = await client.patch(
                "/api/settings",
                headers=headers,
                json={"default_device_settings": latest_defaults},
            )
            assert changed.status_code == 200
            sources = (await client.get("/api/subscriptions")).json()
            assert next(s for s in sources if s["id"] == source_id)["status"] == "never"
            assert (
                next(s for s in sources if s["id"] == extra_id)["status"] == "healthy"
            )
            profile = (await client.get("/api/profiles")).json()[0]
            before = len(requests)
            assert (await client.get(profile["url"])).status_code == 200
            assert len(requests) == before + 2
            assert {r["X-HWID"] for r in requests[-2:]} == {
                custom["hwid"],
                latest_defaults["hwid"],
            }
            reset = await client.patch(
                extra_url, headers=headers, json={"device_settings": None}
            )
            assert reset.status_code == 200
            assert reset.json()["device_settings"] is None
            assert (
                await client.post(f"{extra_url}/sync", headers=headers)
            ).status_code == 200
            assert_headers(latest_defaults)
            restored = await client.patch(
                extra_url, headers=headers, json={"device_settings": custom}
            )
            assert restored.status_code == 200

        async def verify_restart(client):
            csrf = await login(client)
            assert (await client.get("/api/settings")).json()[
                "default_device_settings"
            ] == latest_defaults
            sources = (await client.get("/api/subscriptions")).json()
            assert (
                next(s for s in sources if s["id"] == extra_id)["device_settings"]
                == custom
            )
            deleted = await client.delete(
                f"/api/subscriptions/{extra_id}", headers={"X-CSRF-Token": csrf}
            )
            assert deleted.status_code == 204
            async with restarted.state.runtime.database.sessions() as session:
                from backend.app.models import SubscriptionDeviceSettings

                assert await session.get(SubscriptionDeviceSettings, extra_id) is None

        try:
            await with_client(app, verify)
            restarted = create_app(settings)
            await with_client(restarted, verify_restart)
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_device_settings_reject_invalid_headers(tmp_path):
    app = create_app(settings_for(tmp_path))

    async def scenario(client):
        csrf = await login(client)
        headers = {"X-CSRF-Token": csrf}
        source = (await client.get("/api/subscriptions")).json()[0]
        for value in [
            "",
            "bad\r\nInjected: yes",
            "bad\n",
            "привет",
            " leading",
            "trailing ",
            "a" * 513,
            None,
        ]:
            for field in ["user_agent", "hwid", "os", "os_version", "model"]:
                device = {field: value}
                default_update = await client.patch(
                    "/api/settings",
                    headers=headers,
                    json={"default_device_settings": device},
                )
                assert default_update.status_code == 422
                override_update = await client.patch(
                    f"/api/subscriptions/{source['id']}",
                    headers=headers,
                    json={"device_settings": device},
                )
                assert override_update.status_code == 422
        assert (
            await client.patch("/api/settings", json={"default_device_settings": {}})
        ).status_code == 403

    asyncio.run(with_client(app, scenario))


@pytest.mark.parametrize("change", ["defaults", "override", "reset"])
@pytest.mark.parametrize("manual", [True, False])
def test_device_changes_discard_inflight_results(tmp_path, monkeypatch, change, manual):
    from backend.app.device_settings import DeviceSettings

    app = create_app(settings_for(tmp_path))
    started = asyncio.Event()
    release = asyncio.Event()
    old_body = b"vless://old@server.example:443#Old\n"
    new_body = b"vless://new@server.example:443#New\n"
    calls = 0

    async def fake_fetch(url, settings, proxy_url=None, device_settings=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            await release.wait()
            return old_body, httpx.Headers()
        return new_body, httpx.Headers()

    monkeypatch.setattr(
        "backend.app.services.subscriptions.fetch_subscription", fake_fetch
    )

    async def scenario(client):
        csrf = await login(client)
        headers = {"X-CSRF-Token": csrf}
        source = (await client.get("/api/subscriptions")).json()[0]
        source_url = f"/api/subscriptions/{source['id']}"
        custom = DeviceSettings(hwid="override").model_dump()
        if change == "reset":
            assert (
                await client.patch(
                    source_url, headers=headers, json={"device_settings": custom}
                )
            ).status_code == 200
        profile = (await client.get("/api/profiles")).json()[0]
        pending = asyncio.create_task(
            client.post(f"{source_url}/sync", headers=headers)
            if manual
            else client.get(profile["url"])
        )
        await asyncio.wait_for(started.wait(), timeout=5)
        try:
            changed = await client.patch(
                "/api/settings" if change == "defaults" else source_url,
                headers=headers,
                json={"default_device_settings": custom}
                if change == "defaults"
                else {"device_settings": None if change == "reset" else custom},
            )
            assert changed.status_code == 200
        finally:
            release.set()
        response = await pending
        assert response.status_code == (409 if manual else 502)
        source = (await client.get("/api/subscriptions")).json()[0]
        assert source["status"] == "never"
        assert source["node_count"] == 0
        refreshed = await client.get(profile["url"])
        assert refreshed.status_code == 200
        assert base64.b64decode(refreshed.content) == new_body

    asyncio.run(with_client(app, scenario))


def test_independent_profiles_refresh_in_parallel(tmp_path, monkeypatch):
    from sqlalchemy import select

    from backend.app.models import (
        ClientDevice,
        Profile,
        ProfileSubscription,
        Subscription,
    )

    app = create_app(settings_for(tmp_path))
    runtime = app.state.runtime
    barrier = asyncio.Barrier(2)

    async def fetch(url, *args):
        await asyncio.wait_for(barrier.wait(), timeout=10)
        host = "second" if "second.example" in url else "first"
        return f"vless://id@{host}.example:443#Node\n".encode(), httpx.Headers()

    monkeypatch.setattr("backend.app.services.subscriptions.fetch_subscription", fetch)

    async def scenario(client):
        async with runtime.database.sessions() as session:
            source = Subscription(
                name="Second",
                url_ciphertext=runtime.secret_box.encrypt("https://second.example/sub"),
            )
            profile = Profile(name="Second", token="second-profile")
            session.add_all([source, profile])
            await session.flush()
            session.add(
                ProfileSubscription(profile_id=profile.id, subscription_id=source.id)
            )
            await session.commit()

        first, second = await asyncio.gather(
            client.get(f"/s/{runtime.settings.relay_token}"),
            client.get("/s/second-profile"),
        )
        assert first.status_code == second.status_code == 200
        assert base64.b64decode(first.content) == b"vless://id@first.example:443#Node\n"
        assert (
            base64.b64decode(second.content) == b"vless://id@second.example:443#Node\n"
        )
        async with runtime.database.sessions() as session:
            assert (
                await session.scalars(select(ClientDevice.request_count))
            ).one() == 2

    asyncio.run(with_client(app, scenario))
