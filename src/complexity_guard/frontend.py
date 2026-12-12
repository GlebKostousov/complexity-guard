"""Run the optional frontend hook with the checked project's Node dependencies."""

import argparse
import json
import subprocess
import sys
from pathlib import Path


def main() -> int:
    """Pass the selected paths to the bundled analysis without scanning the project."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend-root", type=Path, default=Path("."))
    parser.add_argument("--api-prefix", action="append", default=[])
    parser.add_argument("--ignore-api-export", action="append", default=[])
    parser.add_argument("files", nargs="*")
    args = parser.parse_args()
    if not args.files:
        return 0

    script = Path(__file__).with_name("frontend_check.mjs")
    try:
        return subprocess.run(
            [
                "node",
                str(script),
                str(args.frontend_root.resolve()),
                json.dumps(
                    {"prefixes": args.api_prefix, "ignored": args.ignore_api_export}
                ),
                *args.files,
            ],
            check=False,
        ).returncode
    except OSError as error:
        print(f"CGF000: Не удалось запустить Node.js: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
