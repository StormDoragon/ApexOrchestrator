import argparse
import json
import sqlite3
from pathlib import Path

from . import configured_ledger, create_app
from .ledger import ChainBroken, Checkpoint
from .review_export import read_bundle, verify_bundle


def main() -> None:
    parser = argparse.ArgumentParser(description="ApexOrchestrator call recorder")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Initialize a new ledger database.")
    verify = commands.add_parser("verify", help="Verify the full ledger.")
    verify.add_argument("--checkpoint", type=Path, help="Compare with an independently saved checkpoint.")
    review = commands.add_parser("verify-review", help="Verify a weekly review against its source ledger.")
    review.add_argument("file", type=Path, help="An exported Apex weekly review JSON file.")
    for name, help_text in (
        ("serve", "Start the local dashboard and recorder."),
        ("demo", "Start a read-only dashboard with sample data."),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--host", default="127.0.0.1")
        command.add_argument("--port", default=3000, type=int)
    args = parser.parse_args()

    try:
        if args.command in ("demo", "serve"):
            create_app(demo=args.command == "demo").run(host=args.host, port=args.port)
        elif args.command == "init":
            ledger = configured_ledger()
            head = ledger.initialize()
            print(f"Ledger {head.ledger_id} ready at {ledger.path}")
        elif args.command == "verify-review":
            bundle = read_bundle(args.file.read_text(encoding="utf-8"))
            head = verify_bundle(configured_ledger(), bundle)
            print(f"Weekly review verified against ledger {head.ledger_id} through entry #{head.sequence}.")
        else:
            saved = None
            if args.checkpoint:
                saved = Checkpoint(**json.loads(args.checkpoint.read_text(encoding="utf-8")))
            head = configured_ledger().snapshot(saved).head
            print(f"Ledger verified through entry #{head.sequence} ({head.hash}).")
    except ChainBroken as exc:
        parser.exit(1, f"Chain broken. {exc}\n")
    except (OSError, ValueError, TypeError, RuntimeError, sqlite3.DatabaseError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
