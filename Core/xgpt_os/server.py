"""Uvicorn entry point shared by every XGPT launch path.

Keeping server startup here means ``Xgpt serve``, ``python -m xgpt_os serve``,
``request.py``, and the runit service all execute the exact same code path.
"""

from __future__ import annotations

from pathlib import Path

from xgpt_os.config import Settings


def run_server(settings: Settings | None = None) -> None:
    import uvicorn
    from dotenv import load_dotenv

    # Every launch path (Xgpt serve, python -m xgpt_os, request.py, runit) must
    # see the same Core/.env configuration.
    load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
    settings = settings or Settings.from_env()
    uvicorn.run(
        "xgpt_os.app:app",
        app_dir=str(Path(__file__).resolve().parent.parent),
        host=settings.host,
        port=settings.port,
        log_level="info",
        access_log=False,
        reload=settings.is_development,
    )


if __name__ == "__main__":
    run_server()
