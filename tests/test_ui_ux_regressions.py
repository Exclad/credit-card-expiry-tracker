from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app, display_date, parse_user_date


def make_settings(tmp_path):
    return Settings(tmp_path, tmp_path / "images", None, None, None, frozenset(), None, "http://test", ZoneInfo("Asia/Singapore"), "SGD", False, False)


def test_display_and_parse_user_dates():
    assert display_date("2026-09-21") == "21 Sept 2026"
    assert parse_user_date("21 Sept 2026") == date(2026, 9, 21)
    assert parse_user_date("2026-09-21") == date(2026, 9, 21)
    assert parse_user_date("29 Feb 2028") == date(2028, 2, 29)


def test_invalid_card_rerenders_values_and_error(tmp_path):
    with TestClient(create_app(make_settings(tmp_path))) as client:
        token = client.get("/cards/new").cookies["csrf_token"]
        response = client.post("/cards", data={"csrf_token": token, "bank": "UOB", "name": "Preserve", "annual_fee": "10", "fee_anchor_date": "31 Feb 2026", "last4": "12"})
        assert response.status_code == 422
        assert 'role="alert"' in response.text
        assert "31 Feb 2026" in response.text and 'value="12"' in response.text
        assert 'id="card-preview-name">Preserve' in response.text and 'id="card-preview-bank">UOB' in response.text


def test_invalid_points_rerenders_values_and_error(tmp_path):
    with TestClient(create_app(make_settings(tmp_path))) as client:
        token = client.get("/points").cookies["csrf_token"]
        response = client.post("/points", data={"csrf_token": token, "account_name": "UNI$", "balance": "-1", "cause": "redemption", "note": "keep me"})
        assert response.status_code == 422
        assert "keep me" in response.text and 'value="-1"' in response.text
        assert "non-negative" in response.text


def test_blank_points_account_is_visible_and_preserved(tmp_path):
    with TestClient(create_app(make_settings(tmp_path))) as client:
        token = client.get("/points").cookies["csrf_token"]
        response = client.post("/points", data={"csrf_token": token, "account_name": "", "balance": "10", "note": "missing account"})
        assert response.status_code == 422 and "Points account name is required" in response.text
        assert 'value="10"' in response.text and "missing account" in response.text


def test_navigation_and_validation_attributes(tmp_path):
    with TestClient(create_app(make_settings(tmp_path))) as client:
        overview = client.get("/").text
        points = client.get("/points").text
        form = client.get("/cards/new").text
        assert 'href="/" class="is-active" aria-current="page"' in overview
        assert 'href="/points" class="is-active" aria-current="page"' in points
        assert 'name="annual_fee"' in form and 'min="0"' in form and 'step="0.01"' in form
        assert 'name="expiry_month"' in form and 'max="12"' in form
        assert 'name="balance"' in points and 'min="0"' in points


def test_fee_date_error_is_visible(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        token = client.get("/").cookies["csrf_token"]
        created = client.post("/cards", data={"csrf_token": token, "bank": "UOB", "name": "One", "annual_fee": "1", "fee_anchor_date": "2026-10-01"}, follow_redirects=False)
        cycle = app.state.tracker.get_card(created.headers["location"].rsplit("/", 1)[-1])["cycles"][0]
        response = client.post(f"/fee-cycles/{cycle['id']}/snooze", data={"csrf_token": token, "until": "31 Feb 2026", "return_to": created.headers["location"]})
        assert response.status_code == 422 and "valid snooze date" in response.text


def test_lifecycle_buttons_follow_transitions(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        token = client.get("/").cookies["csrf_token"]
        created = client.post("/cards", data={"csrf_token": token, "bank": "UOB", "name": "One", "annual_fee": "1", "fee_anchor_date": "2026-10-01"}, follow_redirects=False)
        card_id = created.headers["location"].rsplit("/", 1)[-1]
        cycle = app.state.tracker.get_card(card_id)["cycles"][0]
        app.state.tracker.transition_fee(cycle["id"], "waiver_requested", date(2026, 9, 21))
        html = client.get(created.headers["location"]).text
        assert "Mark waived" in html and "Mark paid" in html
        assert "Mark charged" not in html and "Request waiver" not in html


def test_filtered_empty_and_archive_restore_export(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        token = client.get("/").cookies["csrf_token"]
        created = client.post("/cards", data={"csrf_token": token, "bank": "UOB", "name": "One", "annual_fee": "1", "tags": "Old"}, follow_redirects=False)
        card_id = created.headers["location"].rsplit("/", 1)[-1]
        filtered = client.get("/cards?q=no-such-card")
        assert "No cards match these filters" in filtered.text and "All <span>1</span>" in filtered.text
        client.post(f"/cards/{card_id}/delete", data={"csrf_token": token})
        assert "One" not in client.get("/cards").text
        archived = client.get("/cards?archived=1")
        assert "One" in archived.text and "Edit One" not in archived.text
        exported = client.get("/export/cards.csv")
        assert "One" in exported.text
        restored = client.post(f"/cards/{card_id}/restore", data={"csrf_token": token}, follow_redirects=False)
        assert restored.status_code == 303 and "One" in client.get("/cards").text


def test_all_archived_has_readable_active_empty_state(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        token = client.get("/").cookies["csrf_token"]
        created = client.post("/cards", data={"csrf_token": token, "bank": "UOB", "name": "One", "annual_fee": "1", "tags": "Old"}, follow_redirects=False)
        card_id = created.headers["location"].rsplit("/", 1)[-1]
        client.post(f"/cards/{card_id}/delete", data={"csrf_token": token})
        active = client.get("/cards").text
        archived_detail = client.get(created.headers["location"]).text
        assert "No active cards" in active and "View archived cards" in active
        assert "tag=Old" not in active and "tag=Old" in client.get("/cards?archived=1").text
        assert "Add a date" not in archived_detail and "Fee actions are paused" in archived_detail


def test_shared_js_guards_september_and_points_focus(tmp_path):
    script = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
    assert "Septt" not in script and "event.preventDefault()" in script
    assert "history.replaceState(null, '', '#record-points')" in script
    css = (Path(__file__).parents[1] / "static" / "app.css").read_text(encoding="utf-8")
    assert css.rfind("@media (max-width: 360px) { .points-lead-summary") > css.rfind("@media (max-width: 420px) { .points-lead-summary")


def test_dashboard_latest_reward_movement_formats_timestamp(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        client.get('/')
        app.state.tracker.record_points('Citi Rewards',100,'web')
        response = client.get('/')
        assert response.context['latest_entry']['account_name']=='Citi Rewards'
        assert 'datetime="' + response.context['latest_entry']['recorded_at'] + '"' in response.text


def test_cancelled_cards_do_not_schedule_or_deliver_reminders(tracker, db):
    card_id = tracker.save_card({"bank": "UOB", "name": "One", "annual_fee": "1", "fee_anchor_date": "2026-10-01"})
    cycle = tracker.ensure_fee_cycle(card_id, date(2026, 9, 1))
    tracker.transition_fee(cycle["id"], "waiver_requested", date(2026, 9, 1))
    tracker.delete_card(card_id)
    assert tracker.schedule_reminders(date(2026, 9, 1)) == 0
    sent = []
    assert tracker.deliver_due(date(2026, 12, 1), sent.append) == 0


def test_publish_keeps_telegram_dashboard_navigation(tmp_path):
    with TestClient(create_app(make_settings(tmp_path))) as client:
        assert 'href="/telegram"' in client.get("/").text
