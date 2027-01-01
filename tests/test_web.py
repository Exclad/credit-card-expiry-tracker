import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_web_boots_without_telegram_and_csrf_is_required(tmp_path):
    settings=Settings(tmp_path,tmp_path/"images",None,None,None,frozenset(),None,"http://test",ZoneInfo("Asia/Singapore"),"SGD",False,False)
    with TestClient(create_app(settings)) as client:
        assert client.get("/").status_code == 200
    with TestClient(create_app(settings)) as fresh:
        assert fresh.post("/cards",data={"bank":"UOB","name":"One","annual_fee":"1"}).status_code == 403
        fresh.get("/"); token=fresh.cookies["csrf_token"]
        response=fresh.post("/cards",data={"csrf_token":token,"bank":"UOB","name":"One","annual_fee":"1"},follow_redirects=False)
        assert response.status_code == 303


def test_cards_page_renders_empty_portfolio(tmp_path):
    settings=Settings(tmp_path,tmp_path/"images",None,None,None,frozenset(),None,"http://test",ZoneInfo("Asia/Singapore"),"SGD",False,False)
    with TestClient(create_app(settings)) as client:
        response=client.get("/cards")
        assert response.status_code == 200
        assert "No cards yet" in response.text
        assert "Add your first card" in response.text
        assert '<html lang="en" data-theme="dark" data-timezone="Asia/Singapore">' in response.text
        assert "Switch to light theme" in response.text
        assert 'role="switch"' in response.text
        assert 'aria-checked="true"' in response.text
        css_version = re.search(r'/static/app\.css\?v=([0-9a-f]{12})', response.text)
        js_version = re.search(r'/static/app\.js\?v=([0-9a-f]{12})', response.text)
        assert css_version and js_version
        assert css_version.group(1) == js_version.group(1)


def test_sqlite_backup_is_consistent(tracker, db, tmp_path):
    tracker.save_card({"bank":"DBS","name":"Altitude","annual_fee":"100"})
    backup=tmp_path/"backup.db"; db.backup(backup)
    from app.db import Database
    with Database(backup).connect() as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT count(*) FROM cards").fetchone()[0] == 1


def test_points_page_reports_unresolved_imports_and_card_detail_has_fee_actions(tmp_path):
    settings=Settings(tmp_path,tmp_path/"images",None,None,None,frozenset(),None,"http://test",ZoneInfo("Asia/Singapore"),"SGD",False,False)
    app=create_app(settings)
    with TestClient(app) as client:
        token=client.get("/").cookies["csrf_token"]
        created=client.post("/cards",data={"csrf_token":token,"bank":"UOB","name":"One","annual_fee":"1","fee_anchor_date":"2026-10-01"},follow_redirects=False)
        detail=client.get(created.headers["location"])
        assert detail.status_code == 200
        assert "It’s been charged" in detail.text
        assert "No points accounts yet" in client.get("/points").text
        with app.state.db.connect() as conn:
            conn.execute("INSERT INTO unresolved_points_imports(source_key,account_hint,balance,provenance) VALUES(?,?,?,?)",("legacy:1","UNI$",100,"{}"))
        points=client.get("/points")
        assert "1 imported balance needs a points pool" in points.text
        account_id=app.state.tracker.ensure_points_account("UNI$")
        with app.state.db.connect() as conn:
            conn.execute("UPDATE unresolved_points_imports SET resolved_account_id=? WHERE source_key='legacy:1'",(account_id,))
        assert "1 imported balance needs a points pool" not in client.get("/points").text


def test_mutation_routes_reject_missing_fields_and_external_redirects(tmp_path):
    settings=Settings(tmp_path,tmp_path/"images",None,None,None,frozenset(),None,"http://test",ZoneInfo("Asia/Singapore"),"SGD",False,False)
    app=create_app(settings)
    with TestClient(app) as client:
        token=client.get("/").cookies["csrf_token"]
        created=client.post("/cards",data={"csrf_token":token,"bank":"UOB","name":"One","annual_fee":"1","fee_anchor_date":"2026-10-01"},follow_redirects=False)
        card_id=created.headers["location"].rsplit("/",1)[-1]
        cycle=app.state.tracker.get_card(card_id)["cycles"][0]
        missing_status=client.post(f"/fee-cycles/{cycle['id']}/status",data={"csrf_token":token},follow_redirects=False)
        assert missing_status.status_code == 422
        unsafe=client.post(f"/fee-cycles/{cycle['id']}/snooze",data={"csrf_token":token,"until":(datetime.now(settings.timezone).date()+timedelta(days=1)).isoformat(),"return_to":"https://evil.example"},follow_redirects=False)
        assert unsafe.status_code == 303 and unsafe.headers["location"] == "/"
        assert client.post("/points",data={"csrf_token":token},follow_redirects=False).status_code == 422
        assert client.post("/points",data={"csrf_token":token,"account_name":"UNI$","balance":"not-a-number"},follow_redirects=False).status_code == 422


def test_backup_downloads_use_isolated_snapshots_and_clean_up(tmp_path):
    settings=Settings(tmp_path,tmp_path/"images",None,None,None,frozenset(),None,"http://test",ZoneInfo("Asia/Singapore"),"SGD",False,False)
    app=create_app(settings)
    destinations=[]
    def fake_backup(destination):
        destinations.append(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"sqlite snapshot")
        return destination
    app.state.db.backup = fake_backup
    with TestClient(app) as client:
        first = client.get("/backup/tracker.db")
        assert first.status_code == 200
        assert re.search(r"filename\*=utf-8''card-keeper-\d{2}%20[A-Z][a-z]{2,8}%20\d{4}\.db", first.headers["content-disposition"])
        assert client.get("/backup/tracker.db").status_code == 200
    assert len(destinations) == 2 and destinations[0] != destinations[1]
    assert not any(destination.exists() for destination in destinations)


def test_backup_closes_the_copy_it_writes(db, tmp_path, monkeypatch):
    """An open copy cannot be deleted on Windows, so each download would leave one behind."""
    opened, connect = [], sqlite3.connect
    def remember(*args, **kwargs):
        opened.append(connect(*args, **kwargs))
        return opened[-1]
    monkeypatch.setattr(sqlite3, "connect", remember)
    db.backup(tmp_path/"copy.db")
    assert len(opened) == 2
    for connection in opened:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")


def test_dark_is_the_default_theme_until_someone_chooses(tmp_path):
    settings=Settings(tmp_path,tmp_path/"images",None,None,None,frozenset(),None,"http://test",ZoneInfo("Asia/Singapore"),"SGD",False,False)
    with TestClient(create_app(settings)) as client:
        html = client.get("/").text
    assert '<html lang="en" data-theme="dark"' in html
    assert "localStorage.getItem('card-ledger-theme') || 'dark'" in html


def test_card_form_uses_available_art_and_has_no_broken_default(tmp_path):
    settings=Settings(tmp_path,tmp_path/"images",None,None,None,frozenset(),None,"http://test",ZoneInfo("Asia/Singapore"),"SGD",False,False)
    with TestClient(create_app(settings)) as client:
        empty=client.get("/cards/new")
        assert empty.status_code == 200
        assert "You haven’t added any pictures yet" in empty.text
        assert "/images/default.png" not in empty.text
        (tmp_path/"images"/"sample.png").write_bytes(b"png")
        available=client.get("/cards/new")
        assert available.status_code == 200
        assert 'data-image-choice="sample.png"' in available.text
        assert "Mari_Credit_Card.png" not in available.text
        token=client.cookies["csrf_token"]
        with_art=client.post("/cards",data={"csrf_token":token,"bank":"DBS","name":"With art","annual_fee":"0","image_filename":"sample.png"},follow_redirects=False)
        assert 'data-image-choice="sample.png"' in client.get(with_art.headers["location"] + "/edit").text
        created=client.post("/cards",data={"csrf_token":token,"bank":"DBS","name":"No art","annual_fee":"0"},follow_redirects=False)
        assert "/images/default.png" not in client.get(created.headers["location"]).text
        assert "/images/default.png" not in client.get("/cards").text


def test_archiving_card_keeps_card_history(tmp_path):
    settings=Settings(tmp_path,tmp_path/"images",None,None,None,frozenset(),None,"http://test",ZoneInfo("Asia/Singapore"),"SGD",False,False)
    app=create_app(settings)
    with TestClient(app) as client:
        token=client.get("/").cookies["csrf_token"]
        created=client.post("/cards",data={"csrf_token":token,"bank":"UOB","name":"One","annual_fee":"1","fee_anchor_date":"2026-10-01"},follow_redirects=False)
        card_id=created.headers["location"].rsplit("/",1)[-1]
        cycle=app.state.tracker.get_card(card_id)["cycles"][0]
        app.state.tracker.transition_fee(cycle["id"],"charged",date(2026,1,2),note="Recorded before archive")
        response=client.post(f"/cards/{card_id}/delete",data={"csrf_token":token},follow_redirects=False)
        assert response.status_code == 303
        with app.state.db.connect() as conn:
            row=conn.execute("SELECT cancelled_on FROM cards WHERE id=?",(card_id,)).fetchone()
            event_count=conn.execute("SELECT count(*) FROM fee_events WHERE cycle_id=?",(cycle["id"],)).fetchone()[0]
        assert row and row["cancelled_on"] and event_count == 1


def test_telegram_dashboard_and_settings(tmp_path):
    settings=Settings(tmp_path,tmp_path/"images",None,None,None,frozenset(),None,"http://test",ZoneInfo("Asia/Singapore"),"SGD",False,False)
    app=create_app(settings)
    with TestClient(app) as client:
        response=client.get("/telegram")
        assert response.status_code == 200
        assert 'href="/telegram" class="is-active"' in response.text
        assert "Annual fee reminders" in response.text
        assert "START_BACKGROUND_JOBS=true" in response.text
        token=client.cookies["csrf_token"]
        saved=client.post("/telegram/settings",data={"csrf_token":token,"fee_lead_enabled":"on","fee_lead_days":["60","14"],"waiver_repeat_days":"14","points_enabled":"on","points_stale_days":"60"},follow_redirects=False)
        assert saved.status_code == 303 and saved.headers["location"] == "/telegram?result=saved"
        preferences=app.state.tracker.telegram_preferences()
        assert preferences["fee_lead_days"] == (60,14)
        assert not preferences["waiver_enabled"]
        assert preferences["points_stale_days"] == 60
        assert client.post("/telegram/test",data={"csrf_token":token}).status_code == 409
