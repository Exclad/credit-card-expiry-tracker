import pytest

from app.telegram import TelegramClient, parse_points_command
from app.telegram import BotHandler
from datetime import date


def test_allowlist_and_mocked_transport():
    calls=[]; client=TelegramClient("fake",frozenset({"42"}),lambda method,payload: calls.append((method,payload)))
    client.send(42,"hello")
    assert calls == [("sendMessage",{"chat_id":"42","text":"hello"})]
    with pytest.raises(PermissionError): client.send(99,"no")


def test_connection_identity_uses_get_me():
    calls=[]
    client=TelegramClient("fake",frozenset({"42"}),lambda method,payload: calls.append((method,payload)) or {"ok":True,"result":{"id":7,"username":"ledger_bot"}})
    assert client.get_identity()["username"] == "ledger_bot"
    assert calls == [("getMe",{})]


def test_points_command():
    assert parse_points_command("/points UOB UNI$ 12,345") == ("UOB UNI$",12345)
    assert parse_points_command("/points UNI$ nope") is None
    assert parse_points_command(None) is None


def test_fee_callback_replay_is_idempotent(tracker, db):
    card=tracker.save_card({"bank":"UOB","name":"One","annual_fee":"100","fee_anchor_date":"2026-10-01"})
    cycle=tracker.ensure_fee_cycle(card,date(2026,9,1)); sent=[]
    client=TelegramClient("fake",frozenset({"42"}),lambda method,payload: sent.append(payload))
    handler=BotHandler(tracker,client)
    update={"update_id":77,"callback_query":{"data":f"fee:{cycle['id']}:waiver_requested","message":{"chat":{"id":42}}}}
    assert handler.handle(update) and handler.handle(update)
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM fee_events WHERE cycle_id=?",(cycle["id"],)).fetchone()[0] == 1


def test_malformed_callback_data_is_ignored(tracker):
    client = TelegramClient("fake", frozenset({"42"}), lambda method, payload: None)
    handler = BotHandler(tracker, client)
    for data in ("fee:not-an-id:charged", "fee:1:unknown", "fee:1", "points:not-an-id", "points:1:extra", 42):
        assert handler.handle({"update_id": 1, "callback_query": {"data": data, "message": {"chat": {"id": 42}}}}) is False


def test_notification_preferences_control_scheduling(tracker, db):
    card=tracker.save_card({"bank":"UOB","name":"One","annual_fee":"100","fee_anchor_date":"2026-10-01"})
    tracker.ensure_fee_cycle(card,date(2026,9,1))
    tracker.record_points("UNI$",100,"web")
    saved=tracker.save_telegram_preferences({"fee_lead_enabled":False,"fee_lead_days":["30"],"waiver_enabled":False,"waiver_repeat_days":"14","points_enabled":False,"points_stale_days":"60"})
    assert not saved["fee_lead_enabled"] and not saved["waiver_enabled"] and not saved["points_enabled"]
    assert tracker.schedule_reminders(date(2026,9,1)) == 0
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM reminders").fetchone()[0] == 0
