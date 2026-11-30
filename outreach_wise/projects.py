"""Projects (company -> project -> campaign) and sending stats per campaign, project and overall.

Definitions: counters count messages (live: sending, sent, failed, unknown; dry_run separately);
replied = live messages with replied_at; bounced = live messages with bounced_at; enrolled =
enrollments (one lead in two campaigns counts twice); leads (overall only) = distinct leads.
Campaigns without a project form a group with id None, so the project groups add up to "all".
"""

import json
import sqlite3

from . import db

COUNTERS = ("sending", "sent", "failed", "unknown", "dry_run", "replied", "bounced", "enrolled")


def create(conn: sqlite3.Connection, company: str, name: str, fields: dict | None = None) -> int:
    """Return the id of the project, creating it if (company, name) is new; an existing one is not changed."""
    if fields is not None and not isinstance(fields, dict):
        raise ValueError("fields must be a dict")
    row = conn.execute("SELECT id FROM projects WHERE company = ? AND name = ?", (company, name)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute(
        "INSERT INTO projects (company, name, fields, created_at) VALUES (?, ?, ?, ?)",
        (company, name, json.dumps(fields or {}, ensure_ascii=False), db.iso(db.now())),
    )
    return cur.lastrowid


def assign(conn: sqlite3.Connection, campaign_id: int, project_id: int | None) -> None:
    if project_id is not None and not conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone():
        raise ValueError(f"No project {project_id}")
    if not conn.execute("SELECT 1 FROM campaigns WHERE id = ?", (campaign_id,)).fetchone():
        raise ValueError(f"No campaign {campaign_id}")
    conn.execute("UPDATE campaigns SET project_id = ? WHERE id = ?", (project_id, campaign_id))


def list_all(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT p.*, (SELECT COUNT(*) FROM campaigns c WHERE c.project_id = p.id) AS campaigns"
        " FROM projects p ORDER BY p.company, p.name"
    )
    return [
        {
            "id": r["id"],
            "company": r["company"],
            "name": r["name"],
            "fields": json.loads(r["fields"] or "{}"),
            "campaigns": r["campaigns"],
        }
        for r in rows
    ]


def _zero() -> dict:
    return dict.fromkeys(COUNTERS, 0)


def _campaign_stats(conn: sqlite3.Connection, campaign_id: int) -> tuple[dict, dict]:
    totals = _zero()
    for r in conn.execute(
        "SELECT mode, status, COUNT(*) AS n, COUNT(replied_at) AS replied, COUNT(bounced_at) AS bounced"
        " FROM messages WHERE campaign_id = ? GROUP BY mode, status",
        (campaign_id,),
    ):
        if r["mode"] == "dry_run":
            totals["dry_run"] += r["n"]
            continue
        if r["status"] in ("sending", "sent", "failed", "unknown"):
            totals[r["status"]] += r["n"]
        totals["replied"] += r["replied"]
        totals["bounced"] += r["bounced"]
    enrollments = {
        r["status"]: r["n"]
        for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM enrollments WHERE campaign_id = ? GROUP BY status ORDER BY status",
            (campaign_id,),
        )
    }
    totals["enrolled"] = sum(enrollments.values())
    return totals, enrollments


def _add(into: dict, more: dict) -> None:
    for key in COUNTERS:
        into[key] += more[key]


def _group(project: sqlite3.Row | None) -> dict:
    return {
        "id": project["id"] if project else None,
        "company": project["company"] if project else None,
        "name": project["name"] if project else None,
        "totals": _zero(),
        "campaigns": [],
    }


def stats(conn: sqlite3.Connection) -> dict:
    """Overall totals, then per project with its campaigns (projects without campaigns show zeros)."""
    overall = _zero()
    groups = {p["id"]: _group(p) for p in conn.execute("SELECT * FROM projects ORDER BY company, name")}
    for c in conn.execute("SELECT id, name, status, mode, project_id FROM campaigns ORDER BY id"):
        totals, enrollments = _campaign_stats(conn, c["id"])
        group = groups.setdefault(c["project_id"], _group(None))
        group["campaigns"].append(
            {
                "id": c["id"],
                "name": c["name"],
                "status": c["status"],
                "mode": c["mode"],
                "totals": totals,
                "enrollments": enrollments,
            }
        )
        _add(group["totals"], totals)
        _add(overall, totals)
    overall["leads"] = conn.execute("SELECT COUNT(DISTINCT lead_id) FROM enrollments").fetchone()[0]
    return {"all": overall, "projects": list(groups.values())}
