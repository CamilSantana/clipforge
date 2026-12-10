"""Estado compartido del motor (se crea una vez al arrancar)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings
from .jobs.queue import JobQueue
from .jobs.worker import Worker
from .security.keys import load_or_create_master_key
from .security.vault import Vault
from .storage.db import make_engine, make_sessionmaker


@dataclass
class AppState:
    settings: Settings
    engine: Engine
    sessions: sessionmaker[Session]
    vault: Vault
    queue: JobQueue
    worker: Worker

    @classmethod
    def build(cls, settings: Settings) -> AppState:
        settings.ensure_dirs()
        engine = make_engine(settings.db_path)
        sessions = make_sessionmaker(engine)
        vault = Vault(load_or_create_master_key(settings.keys_dir))
        queue = JobQueue(sessions)
        worker = Worker(queue, settings.data_dir, settings.min_free_disk_gb)
        return cls(settings, engine, sessions, vault, queue, worker)
