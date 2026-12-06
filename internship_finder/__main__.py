"""Run the private jobs, internships and apprenticeships workspace or refresh its sources once."""

import argparse
import os
from pathlib import Path

from .static_export import export_backup, export_static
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
    refresh.add_argument("--due", action="store_true", help="skip if refreshed within the last 10 hours")
    static = commands.add_parser("export-static", help="build a static site bundle for GitHub Pages / Cloudflare Pages")
    static.add_argument("--output", type=Path, default=Path("dist"), help="output directory for static assets")
    static.add_argument("--refresh", action="store_true", help="refresh sources before exporting")
    static.add_argument("--repo", default="", help="GitHub repository slug (owner/name) for Actions link")
    backup = commands.add_parser("export-backup", help="export local resume, saved, and applied state as JSON")
    backup.add_argument("--output", type=Path, default=Path("internship-finder-backup.json"),
                        help="destination JSON backup file")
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
        if args.command == "export-static":
            summary = export_static(
                product,
                args.output.expanduser(),
                refresh=args.refresh,
                repo=args.repo,
            )
            print(
                f"Exported static site to {summary['output']} "
                f"({summary['listings']} listings, {summary['sources']} sources)."
            )
            return 0
        if args.command == "export-backup":
            summary = export_backup(product, args.output.expanduser())
            print(
                f"Exported private backup to {summary['output']} "
                f"({summary['saved']} saved, {summary['applied']} applied)."
            )
            return 0
        serve(product, port)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
