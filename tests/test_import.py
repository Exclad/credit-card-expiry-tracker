import csv

from app.services import import_legacy


def test_import_is_idempotent_and_month_only_stays_inexact(db, tmp_path):
    source = tmp_path / "legacy.csv"
    with source.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=["Card ID","Bank","Card Name","Annual Fee","Month of Annual Fee","First Charge Date","Tags","Points Balance","Points Unit"]); w.writeheader()
        w.writerow({"Card ID":"c1","Bank":"UOB","Card Name":"One","Annual Fee":"100","Month of Annual Fee":"April","First Charge Date":"","Tags":"Cashback","Points Balance":"9000","Points Unit":"UNI$"})
    first=import_legacy(db,source,None,None,tmp_path/"images"); second=import_legacy(db,source,None,None,tmp_path/"images")
    assert first["cards"] == 1 and second["skipped"] == 1
    with db.connect() as conn:
        card=conn.execute("SELECT fee_anchor_date,fee_month FROM cards").fetchone()
        assert card[0] is None and card[1] == 4
        candidate=conn.execute("SELECT account_hint,balance,resolved_account_id,provenance FROM unresolved_points_imports").fetchone()
        assert candidate[0] == "UNI$" and candidate[1] == 9000 and candidate[2] is None
        assert "9000" not in candidate[3]


def test_migration_is_repeatable(db):
    db.migrate(); db.migrate()
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 1


def test_spend_log_follows_card_when_legacy_id_collides(db, tmp_path):
    source = tmp_path / "legacy.csv"
    with source.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["Card ID", "Bank", "Card Name", "Annual Fee"])
        w.writeheader()
        w.writerow({"Card ID": "c1", "Bank": "UOB", "Card Name": "Imported", "Annual Fee": "100"})
    with db.connect() as conn:
        conn.execute("INSERT INTO cards(id,bank,name,created_at,updated_at,legacy_source_key) VALUES(?,?,?,?,?,?)", ("c1", "DBS", "Existing", "now", "now", "other.csv:c1"))
    with (tmp_path / "spend_log.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["Card ID", "Amount", "Timestamp", "Source"])
        w.writeheader()
        w.writerow({"Card ID": "c1", "Amount": "12.34", "Timestamp": "2026-09-20T10:00:00", "Source": "legacy"})
    import_legacy(db, source, None, None, tmp_path / "images")
    with db.connect() as conn:
        card = conn.execute("SELECT id FROM cards WHERE legacy_source_key=?", ("legacy.csv:c1",)).fetchone()
        spend = conn.execute("SELECT card_id FROM spend_entries").fetchone()
    assert card and spend and spend[0] == card[0]
