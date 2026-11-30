import json

import pytest

from outreach_wise import campaigns, cli, db


def test_campaigns_list_json(tmp_path, capsys):
    path = str(tmp_path / "ow.db")
    db.init_db(path)
    conn = db.connect(path)
    campaign_id = campaigns.create(conn, "Test kampanja")
    conn.commit()
    conn.close()

    assert cli.main(["--db", path, "campaigns", "list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)

    assert len(data) == 1
    assert data[0]["id"] == campaign_id
    assert data[0]["name"] == "Test kampanja"
    assert data[0]["status"] == "draft"
    assert [s["position"] for s in data[0]["steps"]] == [1, 2]
    assert data[0]["steps"][1]["delay_days"] == 3
    assert data[0]["steps"][0]["variants"][0]["label"] == "A"


def test_cli_is_read_only_and_missing_db(tmp_path):
    with pytest.raises(SystemExit):
        cli.main(["--db", str(tmp_path / "nema.db"), "campaigns", "list"])
    path = str(tmp_path / "ow.db")
    db.init_db(path)
    conn = cli.open_readonly(path)
    with pytest.raises(Exception, match="readonly"):
        conn.execute("INSERT INTO kv (key, value) VALUES ('a', 'b')")
    conn.close()
