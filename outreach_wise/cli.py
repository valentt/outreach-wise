"""Read-only JSON command line for agents: `python -m outreach_wise.cli campaigns list --json`.

Opens the database read-only (SQLite URI mode=ro), so it can never change data or send mail.
"""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

from . import campaigns, db, projects

DEFAULT_DB = "data/outreach_wise.db"


def open_readonly(path: str) -> sqlite3.Connection:
    if not Path(path).is_file():
        raise SystemExit(f"Database not found: {path}")
    conn = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def list_campaigns(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for row in conn.execute("SELECT * FROM campaigns ORDER BY id"):
        steps = [
            {
                "position": step["position"],
                "delay_days": step["delay_days"],
                "variants": [
                    {"label": v["label"], "subject": v["subject"], "body": v["body"], "active": bool(v["active"])}
                    for v in step["variants"]
                ],
            }
            for step in campaigns.steps_with_variants(conn, row["id"])
        ]
        out.append(
            {
                "id": row["id"],
                "name": row["name"],
                "status": row["status"],
                "mode": row["mode"],
                "require_approval": bool(row["require_approval"]),
                "project_id": row["project_id"],
                "fields": json.loads(row["fields"] or "{}"),
                "steps": steps,
            }
        )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="outreach_wise.cli", description="Read-only JSON CLI for agents")
    parser.add_argument("--db", default=os.environ.get("DATABASE_PATH", DEFAULT_DB))
    sub = parser.add_subparsers(dest="group", required=True)
    camp = sub.add_parser("campaigns").add_subparsers(dest="action", required=True)
    camp.add_parser("list").add_argument("--json", action="store_true", help="JSON output (the default)")
    proj = sub.add_parser("projects").add_subparsers(dest="action", required=True)
    proj.add_parser("list").add_argument("--json", action="store_true", help="JSON output (the default)")
    sub.add_parser("stats", help="totals overall, per project and per campaign").add_argument(
        "--json", action="store_true", help="JSON output (the default)"
    )
    args = parser.parse_args(argv)

    conn = open_readonly(args.db)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < len(db.MIGRATIONS):
            raise SystemExit(
                f"Database schema is version {version}, this code expects {len(db.MIGRATIONS)}; "
                "start the app once (it migrates) and try again. The CLI never migrates."
            )
        if args.group == "projects":
            data = projects.list_all(conn)
        elif args.group == "stats":
            data = projects.stats(conn)
        else:
            data = list_campaigns(conn)
    finally:
        conn.close()
    json.dump(data, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
