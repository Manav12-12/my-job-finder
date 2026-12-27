"""Run the private local jobs and internships workspace or manage sources and resumes."""

import argparse
import os
from pathlib import Path

from .backup import export_backup
from .resumes import RESUME_TRACKS, TRACK_LABELS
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
    server = commands.add_parser("serve", help="start the local workspace on loopback (127.0.0.1)")
    server.add_argument("--port", type=int, default=8765)
    refresh = commands.add_parser("refresh", help="refresh sources once and exit")
    refresh.add_argument("--due", action="store_true", help="skip if refreshed within the last 10 hours")
    imp = commands.add_parser(
        "import-resumes",
        help="extract PDF, DOCX, or TXT resumes into private local state",
    )
    imp.add_argument("path", type=Path, help="folder containing resumes or a single resume file")
    imp.add_argument(
        "--track",
        choices=RESUME_TRACKS,
        default=None,
        help="explicit resume track when importing a single file",
    )
    backup = commands.add_parser("export-backup", help="export local resumes, saved, and applied state as JSON")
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
        if args.command == "import-resumes":
            imported = product.import_resumes(args.path.expanduser(), track=args.track)
            for track_key, record in imported.items():
                skills_count = len(record.get("skills", []))
                print(
                    f"Imported {TRACK_LABELS[track_key]} ({track_key}): "
                    f"{record.get('filename') or 'text'} ({skills_count} extracted skills)."
                )
            return 0
        if args.command == "export-backup":
            summary = export_backup(product, args.output.expanduser())
            print(
                f"Exported private backup to {summary['output']} "
                f"({summary['saved']} saved, {summary['applied']} applied, "
                f"{summary['resume_slots']} resume tracks)."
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
