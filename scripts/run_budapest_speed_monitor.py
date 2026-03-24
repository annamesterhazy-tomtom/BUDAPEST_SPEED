from __future__ import annotations

import argparse
import pathlib
import sys


PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from budapest_speed_monitor import invoke_monitor


def main() -> int:
    parser = argparse.ArgumentParser(description="Budapest district speed-limit monitor")
    parser.add_argument(
        "--settings",
        default=str(PROJECT_ROOT / "config" / "monitor.settings.json"),
        help="Path to monitor.settings.json",
    )
    parser.add_argument(
        "--mode",
        choices=("weekly", "backfill"),
        default="weekly",
        help="Use weekly for recent articles or backfill for historical collection.",
    )
    args = parser.parse_args()
    invoke_monitor(args.settings, mode=args.mode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
