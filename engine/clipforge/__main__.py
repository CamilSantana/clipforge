"""Arranque: python -m clipforge (o pythonw desde la tarea programada)."""

import logging
import sys

import uvicorn

from .api.app import create_app
from .config import Settings


def main() -> None:
    settings = Settings()
    settings.ensure_dirs()
    if sys.stdout is None or sys.stderr is None:
        # Con pythonw no hay consola: todo va a un archivo de registro.
        log_dir = settings.data_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        stream = open(log_dir / "engine.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stderr = stream
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port,
                proxy_headers=False, server_header=False, log_level="info", log_config=None)


if __name__ == "__main__":
    main()
