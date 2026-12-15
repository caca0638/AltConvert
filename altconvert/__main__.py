"""Allow running AltConvert via `python -m altconvert`."""

from __future__ import annotations

import sys

from altconvert.cli import run_cli


def _main() -> int:
    try:
        from main import main as app_main

        return app_main()
    except ImportError:
        return run_cli(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(_main())
