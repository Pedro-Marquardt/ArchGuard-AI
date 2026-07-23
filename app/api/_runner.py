"""Background-thread runner for the FastAPI/uvicorn server.

This module holds a module-level sentinel so that the API server is started
at most once per Python process, regardless of how many times Streamlit
re-executes `app/main.py`.
"""
from __future__ import annotations

import os
import threading

from loguru import logger

_lock = threading.Lock()
_started = False


def ensure_started() -> None:
    """Start the uvicorn server in a daemon thread if not already running."""
    global _started
    with _lock:
        if _started:
            logger.debug("REST API runner já inicializado; ignorando nova tentativa de boot.")
            return
        _started = True

    host = os.getenv("API_HOST", "0.0.0.0")
    port = int(os.getenv("API_PORT", "8502"))

    def _run() -> None:
        try:
            import uvicorn

            from app.api.main import app as _api_app

            logger.info(f"Iniciando REST API em http://{host}:{port}")
            uvicorn.run(_api_app, host=host, port=port, log_level="warning")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"ArchGuard API REST não pôde ser iniciada: {exc}")

    thread = threading.Thread(target=_run, daemon=True, name="archguard-api")
    thread.start()
    logger.debug("Thread daemon da REST API criada com sucesso.")
