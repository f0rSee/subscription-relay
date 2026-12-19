from __future__ import annotations

import asyncio
from dataclasses import dataclass
from weakref import WeakValueDictionary

from .config import Settings
from .database import Database
from .security import SecretBox, SessionManager


@dataclass(frozen=True)
class AppRuntime:
    settings: Settings
    database: Database
    secret_box: SecretBox
    sessions: SessionManager
    refresh_locks: WeakValueDictionary[str, asyncio.Lock]
    fetch_slots: asyncio.Semaphore


def create_runtime(settings: Settings) -> AppRuntime:
    return AppRuntime(
        settings=settings,
        database=Database(settings),
        secret_box=SecretBox(settings.app_encryption_key),
        sessions=SessionManager(settings),
        refresh_locks=WeakValueDictionary(),
        fetch_slots=asyncio.Semaphore(8),
    )
