from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

from xgpt_os import __version__


def main(argv: list[str] | None = None) -> None:
    from dotenv import load_dotenv

    for shared_candidate in (
        Path("/data/data/com.termux/files/home/.config/xgpt/shared.env"),
        Path.home() / ".config" / "xgpt" / "shared.env",
    ):
        if shared_candidate.is_file():
            load_dotenv(shared_candidate, override=False)
            break
    load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)

    from xgpt_os.config import Settings

    parser = argparse.ArgumentParser(prog="xgpt")
    parser.add_argument(
        "command",
        nargs="?",
        choices=(
            "serve",
            "pairing-code",
            "doctor",
            "status",
        ),
        default="serve",
        help="run the API server, show the pairing code, run diagnostics, or check status",
    )
    args = parser.parse_args(argv)
    settings = Settings.from_env()

    if args.command == "pairing-code":
        from xgpt_os.security import read_pairing_code

        code = read_pairing_code(settings.data_dir / "pairing-code.json")
        if code is None:
            print(
                "No unexpired pairing code is available. Start or restart XGPT locally.",
                file=sys.stderr,
            )
            raise SystemExit(1)
        print("One-time XGPT pairing code (do not share):")
        print(code)
        return

    if args.command == "doctor":
        print("XGPT Doctor (runtime view)")
        print(f"  Version: {__version__}")
        print(f"  Host: {settings.host}:{settings.port}")
        print(f"  Data dir: {settings.data_dir}")
        try:
            import uvicorn  # noqa: F401

            print("  uvicorn: OK")
        except ImportError:
            print("  uvicorn: MISSING", file=sys.stderr)
        try:
            import fastapi  # noqa: F401

            print("  fastapi: OK")
        except ImportError:
            print("  fastapi: MISSING", file=sys.stderr)
        return

    if args.command == "status":
        try:
            with urllib.request.urlopen(
                f"http://{settings.host}:{settings.port}/api/v1/health", timeout=3
            ) as response:
                payload = json.loads(response.read())
            state = payload.get("status", "unknown") if isinstance(payload, dict) else "unknown"
            print(f"XGPT API: {state}")
            if state != "ok":
                raise SystemExit(1)
        except Exception as exc:
            print(f"XGPT API is not reachable: {exc}", file=sys.stderr)
            raise SystemExit(1) from exc
        return

    import uvicorn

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
    main()
