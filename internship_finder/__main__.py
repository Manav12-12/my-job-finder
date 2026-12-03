"""Run the private jobs, internships and apprenticeships workspace or refresh its sources once."""

import argparse
import os
from pathlib import Path

from .web import Product, refresh_safely, serve


def main(argv=None):
    state_home = os.environ.get("XDG_STATE_HOME")
    default_data = (Path(state_home) if state_home and Path(state_home).is_absolute()
                    else Path.home() / ".local" / "state") / "internship-finder"

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=default_data, help="private local state directory")
    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parent.parent / "sources.json",
                        help="path to the source configuration")
    commands = parser.add_subparsers(dest="command")
    server = commands.add_parser("serve", help="start the local workspace on loopback")
    server.add_argument("--port", type=int, default=8765)
    refresh = commands.add_parser("refresh", help="refresh sources once and exit")
    refresh.add_argument("--due", action="store_true", help="skip if refreshed within the last 48 hours")
    args = parser.parse_args(argv)
    port = getattr(args, "port", 8765)
    if not 0 <= port <= 65535:
        parser.error("--port must be between 0 and 65535")

    os.umask(0o077)
    try:
        product = Product(args.data_dir.expanduser(), args.config.expanduser())
        if args.command == "refresh":
            outcome = refresh_safely(product, force=not args.due)
            print({
                "complete": "Sources refreshed.",
                "current": "Sources are current.",
                "errors": "Refresh finished with source errors. See the Sources view in the workspace.",
                "busy": "A refresh is already running.",
                "failed": "Refresh failed. See the error above.",
            }[outcome])
            return 0 if outcome in {"complete", "current"} or (args.due and outcome == "busy") else 1
        serve(product, port)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
