"""Run with PYTHONPATH=. python tests/benchmark_relay.py from the project root."""

import asyncio
import base64
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy import event
from test_app import login, settings_for, with_client

from backend.app.main import create_app
from backend.app.models import RelaySettings


async def benchmark(directory: Path):
    settings = settings_for(directory)
    app = create_app(settings)
    runtime = app.state.runtime
    body = b"".join(
        f"vless://id@node{i}.example.com:443#Server{i}\n".encode() for i in range(1000)
    )
    expected = base64.b64encode(body)
    statements = 0

    @event.listens_for(runtime.database.engine.sync_engine, "before_cursor_execute")
    def count(*args):
        nonlocal statements
        statements += 1

    async def fetch(*args, **kwargs):
        return body, httpx.Headers()

    async def scenario(client):
        await login(client)
        public = f"/s/{settings.relay_token}"
        assert (await client.get(public)).content == expected
        profile = (await client.get("/api/profiles")).json()[0]
        for label, path in (
            ("refresh", public),
            ("stored", public),
            ("nodes", f"/api/profiles/{profile['id']}/nodes"),
            ("dashboard", "/api/dashboard"),
        ):
            if label == "stored":
                async with runtime.database.sessions() as session:
                    relay = await session.get(RelaySettings, 1)
                    relay.auto_refresh_enabled = False
                    await session.commit()
            samples = []
            cpu = []
            for _ in range(11):
                before = statements
                start = time.perf_counter()
                cpu_start = time.process_time()
                response = await client.get(path)
                cpu.append((time.process_time() - cpu_start) * 1000)
                samples.append((time.perf_counter() - start) * 1000)
                response.raise_for_status()
                if path == public:
                    assert response.content == expected
                if label == "nodes":
                    assert len(response.json()) == 1000
            print(
                label,
                round(statistics.median(samples[1:]), 2),
                "ms",
                round(statistics.median(cpu[1:]), 2),
                "ms CPU",
                statements - before,
                "SQL",
                flush=True,
            )

    with patch("backend.app.services.subscriptions.fetch_subscription", fetch):
        await with_client(app, scenario)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(benchmark(Path(directory)))
