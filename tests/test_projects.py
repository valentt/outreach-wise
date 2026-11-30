"""Projects level (company -> project -> campaign) and stats per campaign, project and overall."""

import json
import sqlite3

import pytest

from outreach_wise import campaigns, cli, db, projects


def _msg(conn, campaign_id, lead_id, step_id, variant_id, enrollment_id, mode, status, replied=False):
    conn.execute(
        "INSERT INTO messages (enrollment_id, campaign_id, lead_id, step_id, variant_id, mode, status, to_email,"
        " subject, body, created_at, replied_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (enrollment_id, campaign_id, lead_id, step_id, variant_id, mode, status, "x@example.com", "s", "b",
         db.iso(db.now()), db.iso(db.now()) if replied else None),
    )


def _lead(conn, email):
    return conn.execute(
        "INSERT INTO leads (email, created_at, updated_at) VALUES (?, ?, ?)", (email, db.iso(db.now()), db.iso(db.now()))
    ).lastrowid


def _enroll(conn, campaign_id, lead_id, status="active"):
    return conn.execute(
        "INSERT INTO enrollments (campaign_id, lead_id, status, next_send_at, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?)",
        (campaign_id, lead_id, status, db.iso(db.now()), db.iso(db.now()), db.iso(db.now())),
    ).lastrowid


def _first_step(conn, campaign_id):
    row = conn.execute(
        "SELECT s.id AS sid, v.id AS vid FROM steps s JOIN variants v ON v.step_id = s.id"
        " WHERE s.campaign_id = ? ORDER BY s.position LIMIT 1",
        (campaign_id,),
    ).fetchone()
    return row["sid"], row["vid"]


def test_migration_keeps_existing_campaigns(tmp_path, monkeypatch):
    path = str(tmp_path / "old.db")
    full = list(db.MIGRATIONS)
    monkeypatch.setattr(db, "MIGRATIONS", full[:-1])
    conn = db.connect(path)
    db.migrate(conn)
    old_id = campaigns.create(conn, "Stara kampanja")
    conn.commit()
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    dump_before = {t: [dict(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables}
    monkeypatch.setattr(db, "MIGRATIONS", full)
    db.migrate(conn)
    dump_after = {t: [dict(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables}
    for t in tables:
        assert len(dump_after[t]) == len(dump_before[t]), t
        for old, new in zip(dump_before[t], dump_after[t], strict=True):
            assert {k: new[k] for k in old} == old, t
    after = dict(conn.execute("SELECT * FROM campaigns WHERE id = ?", (old_id,)).fetchone())
    assert after["project_id"] is None
    assert json.loads(after["fields"]) == {}
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(full)
    conn.close()


def test_create_is_idempotent_and_assign(conn):
    p1 = projects.create(conn, "3D Tvornica", "Muzeji EU", {"jezik": "en"})
    assert projects.create(conn, "3D Tvornica", "Muzeji EU") == p1
    p2 = projects.create(conn, "MeshPoint", "Općine")
    assert p2 != p1
    cid = campaigns.create(conn, "Val 1")
    projects.assign(conn, cid, p1)
    assert campaigns.get(conn, cid)["project_id"] == p1
    rows = projects.list_all(conn)
    assert [(r["company"], r["name"]) for r in rows] == [("3D Tvornica", "Muzeji EU"), ("MeshPoint", "Općine")]
    assert rows[0]["fields"] == {"jezik": "en"}
    projects.create(conn, "3D Tvornica", "Muzeji EU", {"jezik": "de"})
    assert projects.list_all(conn)[0]["fields"] == {"jezik": "en"}
    with pytest.raises(ValueError):
        projects.assign(conn, cid, 9999)
    with pytest.raises(ValueError):
        projects.assign(conn, 9999, p1)
    with pytest.raises(ValueError):
        projects.create(conn, "X", "Y", ["nije", "dict"])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE projects SET fields = 'nije json' WHERE id = ?", (p1,))


def test_stats_three_levels(conn):
    p1 = projects.create(conn, "3D Tvornica", "Muzeji EU")
    p2 = projects.create(conn, "MeshPoint", "Općine")
    c1, c2, c3 = (campaigns.create(conn, n) for n in ("A", "B", "Bez projekta"))
    projects.assign(conn, c1, p1)
    projects.assign(conn, c2, p2)
    plan = {
        c1: [("live", "sent", True, "replied"), ("live", "sent", False, "active"), ("live", "failed", False, "active")],
        c2: [("dry_run", "dry_run", False, "active")],
        c3: [("live", "sent", False, "stopped")],
    }
    n = 0
    for cid, rows in plan.items():
        sid, vid = _first_step(conn, cid)
        for mode, status, replied, est in rows:
            n += 1
            lead = _lead(conn, f"l{n}@example.com")
            eid = _enroll(conn, cid, lead, est)
            _msg(conn, cid, lead, sid, vid, eid, mode, status, replied)
    conn.commit()

    s = projects.stats(conn)
    assert s["all"]["sent"] == 3
    assert s["all"]["failed"] == 1
    assert s["all"]["dry_run"] == 1
    assert s["all"]["replied"] == 1
    assert s["all"]["enrolled"] == 5
    by_name = {(p["company"], p["name"]): p for p in s["projects"]}
    muzeji = by_name[("3D Tvornica", "Muzeji EU")]
    assert muzeji["totals"]["sent"] == 2 and muzeji["totals"]["replied"] == 1
    assert muzeji["campaigns"][0]["id"] == c1
    assert muzeji["campaigns"][0]["enrollments"] == {"replied": 1, "active": 2}
    assert by_name[("MeshPoint", "Općine")]["totals"]["dry_run"] == 1
    none_group = by_name[(None, None)]
    assert none_group["id"] is None and none_group["totals"]["sent"] == 1
    for key in projects.COUNTERS:
        assert sum(p["totals"][key] for p in s["projects"]) == s["all"][key], key
    for p in s["projects"]:
        for c in p["campaigns"]:
            assert sum(c["enrollments"].values()) == c["totals"]["enrolled"]
    assert s["all"]["leads"] == 5
    empty = projects.create(conn, "Firma", "Prazan projekt")
    assert {p["id"]: p for p in projects.stats(conn)["projects"]}[empty]["totals"] == dict.fromkeys(projects.COUNTERS, 0)


def test_cli_projects_and_stats(tmp_path, capsys):
    path = str(tmp_path / "ow.db")
    db.init_db(path)
    conn = db.connect(path)
    pid = projects.create(conn, "3D Tvornica", "Muzeji EU")
    projects.assign(conn, campaigns.create(conn, "Val 1"), pid)
    conn.commit()
    conn.close()
    assert cli.main(["--db", path, "projects", "list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data[0]["name"] == "Muzeji EU" and data[0]["campaigns"] == 1
    assert cli.main(["--db", path, "stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["all"]["sent"] == 0
    assert data["projects"][0]["campaigns"][0]["name"] == "Val 1"
    assert cli.main(["--db", path, "campaigns", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["project_id"] == pid


def test_cli_refuses_old_schema(tmp_path, monkeypatch):
    path = str(tmp_path / "old.db")
    monkeypatch.setattr(db, "MIGRATIONS", list(db.MIGRATIONS)[:-1])
    db.init_db(path)
    monkeypatch.undo()
    with pytest.raises(SystemExit, match="never migrates"):
        cli.main(["--db", path, "stats", "--json"])
