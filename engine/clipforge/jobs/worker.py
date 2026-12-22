"""Trabajador: toma trabajos de la cola y los ejecuta con su manejador.

Cada recurso tiene sus propios carriles que avanzan en paralelo: transcribir un video de una hora
en la GPU no puede retrasar una subida ni la entrega a Content Rewards (que caduca a los 30 min).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..storage.models import Job
from .queue import JobQueue

log = logging.getLogger("clipforge.worker")
Handler = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]

RESOURCE_ORDER = ("gpu", "cpu", "net")
# Un solo render a la vez: ffmpeg ya usa todos los núcleos.
LANES = {"gpu": 1, "cpu": 1, "net": 3}
HEARTBEAT_SECONDS = 60
RECOVER_SECONDS = 60

# Turno de la GPU para quien usa la IA local desde un trabajo que no es de GPU (leer briefs, inspector):
# Whisper y Qwen no caben juntos en 8 GB. None = no hace falta esperar (ya se tiene el turno o es la API).
GPU_GATE: ContextVar[asyncio.Lock | None] = ContextVar("clipforge_gpu_gate", default=None)


class PermanentError(Exception):
    """Error que no se arregla reintentando (por ejemplo, video inválido)."""


class Worker:
    def __init__(self, queue: JobQueue, data_dir: Path, min_free_gb: float) -> None:
        self.queue = queue
        self.data_dir = data_dir
        self.min_free_gb = min_free_gb
        self.handlers: dict[str, Handler] = {}
        # Qué hacer cuando un trabajo muere del todo (p. ej. soltar la publicación que no salió).
        self.on_dead: dict[str, Callable[[dict[str, Any], str], None]] = {}
        self.paused = False
        self.gpu_lock = asyncio.Lock()
        self._stop = asyncio.Event()
        self._alive: set[int] = set()
        # Lo que se está haciendo ahora mismo (para que el dashboard lo diga con palabras).
        self.current: dict[str, dict[str, Any]] = {}

    def register(self, kind: str, handler: Handler) -> None:
        self.handlers[kind] = handler

    def free_disk_gb(self) -> float:
        return shutil.disk_usage(self.data_dir).free / 1024**3

    def _claim(self, resource: str) -> Job | None:
        if self.paused:
            return None
        if resource != "net" and self.free_disk_gb() < self.min_free_gb:
            return None  # sin disco no se renderiza ni se transcribe
        return self.queue.claim(resource)

    async def run_once(self) -> int:
        """Procesa como máximo un trabajo por recurso, uno detrás de otro. Devuelve cuántos ejecutó."""
        done = 0
        for resource in RESOURCE_ORDER:
            job = self._claim(resource)
            if job is not None:
                await self._execute(job)
                done += 1
        return done

    async def _execute(self, job: Job) -> None:
        key = f"{job.resource}:{job.id}"
        self._alive.add(job.id)
        self.current[key] = {"job_id": job.id, "kind": job.kind, "resource": job.resource,
                             "payload": dict(job.payload or {}), "since": datetime.now(UTC).isoformat()}
        heartbeat = asyncio.create_task(self._heartbeat(job.id))
        try:
            handler = self.handlers.get(job.kind)
            if handler is None:
                raise PermanentError(f"No hay manejador para '{job.kind}'")
            if job.resource == "gpu":
                async with self.gpu_lock:
                    result = await handler(job.payload)
            else:
                token = GPU_GATE.set(self.gpu_lock)
                try:
                    result = await handler(job.payload)
                finally:
                    GPU_GATE.reset(token)
            self.queue.complete(job.id, result)
        except PermanentError as exc:
            self.queue.fail(job.id, str(exc))
            self.queue.kill(job.id)
            self._died(job, str(exc))
        except Exception as exc:  # noqa: BLE001 - se registra y se reintenta
            log.exception("Trabajo %s falló", job.id)
            error = f"{type(exc).__name__}: {exc}"
            if self.queue.fail(job.id, error) == "dead":
                self._died(job, error)
        finally:
            heartbeat.cancel()
            self._alive.discard(job.id)
            self.current.pop(key, None)

    def _died(self, job: Job, error: str) -> None:
        hook = self.on_dead.get(job.kind)
        if hook is None:
            return
        try:
            hook(dict(job.payload or {}), error)
        except Exception:  # noqa: BLE001 - el aviso no puede tumbar el carril
            log.exception("on_dead de %s falló", job.kind)

    async def _heartbeat(self, job_id: int) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            try:
                self.queue.renew(job_id)
            except Exception:  # noqa: BLE001 - base ocupada: se intenta en el siguiente latido
                log.warning("No se pudo renovar el trabajo %s", job_id)

    async def _sleep(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._stop.wait(), timeout=seconds)

    async def _lane(self, resource: str, idle_seconds: float) -> None:
        while not self._stop.is_set():
            try:
                job = self._claim(resource)
                if job is not None:
                    await self._execute(job)
                    continue
            except Exception:  # noqa: BLE001 - un tropiezo de la base no puede matar el carril
                log.exception("Carril %s: error al tomar trabajo", resource)
            await self._sleep(idle_seconds)

    async def _recover_loop(self) -> None:
        while not self._stop.is_set():
            try:
                n = self.queue.recover_stale(alive=self._alive)
                if n:
                    log.warning("Recuperados %s trabajos que quedaron a medias", n)
            except Exception:  # noqa: BLE001
                log.exception("No se pudieron recuperar trabajos a medias")
            await self._sleep(RECOVER_SECONDS)

    async def run_forever(self, idle_seconds: float = 2.0) -> None:
        lanes = [self._lane(res, idle_seconds) for res in RESOURCE_ORDER for _ in range(LANES[res])]
        await asyncio.gather(self._recover_loop(), *lanes)

    def stop(self) -> None:
        self._stop.set()
