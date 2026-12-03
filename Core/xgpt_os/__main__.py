"""``python -m xgpt_os`` — delegate to the single XGPT command surface.

Historically this module carried a smaller, divergent argument parser. It now
forwards to :mod:`xgpt_os.launcher` so every entry point (``Xgpt``,
``python -m xgpt_os``, ``request.py``, runit) exposes the same commands and
runtime semantics.
"""

from __future__ import annotations

from xgpt_os.launcher import main as launcher_main


def main(argv: list[str] | None = None) -> None:
    raise SystemExit(launcher_main(argv))


if __name__ == "__main__":
    main()
