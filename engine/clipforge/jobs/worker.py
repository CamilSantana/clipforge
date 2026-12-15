"""Trabajador: toma trabajos de la cola y los ejecuta con su manejador."""

from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from .queue import JobQueue

log = logging.getLogger("clipforge.worker")
Handler = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]


class PermanentError(Exception):
    """Error que no se arregla reintentando (por ejemplo, video inválido)."""


class Worker:
    def __init__(self, queue: JobQueue, data_dir: Path, min_free_gb: float) -> None:
        self.queue = queue
        self.data_dir = data_dir
        self.min_free_gb = min_free_gb
        self.handlers: dict[str, Handler] = {}
        self.paused = False
        self._stop = asyncio.Event()
        # Lo que se está haciendo ahora mismo, por recurso (para que el dashboard lo diga con palabras).
        self.current: dict[str, dict[str, Any]] = {}

    def register(self, kind: str, handler: Handler) -> None:
        self.handlers[kind] = handler

    def free_disk_gb(self) -> float:
        return shutil.disk_usage(self.data_dir).free / 1024**3

    async def run_once(self) -> int:
        """Procesa como máximo un trabajo por recurso. Devuelve cuántos ejecutó."""
        if self.paused:
            return 0
        done = 0
        for resource in ("gpu", "cpu", "net"):
            if resource != "net" and self.free_disk_gb() < self.min_free_gb:
                continue  # sin disco no se renderiza ni se descarga
            job = self.queue.claim(resource)
            if job is None:
                continue
            handler = self.handlers.get(job.kind)
            from datetime import UTC, datetime
            self.current[resource] = {"job_id": job.id, "kind": job.kind, "payload": dict(job.payload or {}),
                                      "since": datetime.now(UTC).isoformat()}
            try:
                if handler is None:
                    raise PermanentError(f"No hay manejador para '{job.kind}'")
                result = await handler(job.payload)
                self.queue.complete(job.id, result)
            except PermanentError as exc:
                self.queue.fail(job.id, str(exc))
                self._kill(job.id)
            except Exception as exc:  # noqa: BLE001 - se registra y se reintenta
                log.exception("Trabajo %s falló", job.id)
                self.queue.fail(job.id, f"{type(exc).__name__}: {exc}")
            finally:
                self.current.pop(resource, None)
            done += 1
        return done

    def _kill(self, job_id: int) -> None:
        from ..storage.models import Job
        with self.queue._sessions.begin() as db:  # noqa: SLF001
            job = db.get(Job, job_id)
            job.status = "dead"

    async def run_forever(self, idle_seconds: float = 2.0) -> None:
        self.queue.recover_stale()
        while not self._stop.is_set():
            ran = await self.run_once()
            if not ran:
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=idle_seconds)
                except TimeoutError:
                    pass

    def stop(self) -> None:
        self._stop.set()
