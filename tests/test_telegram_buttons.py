import asyncio
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.main import background_iteration
from app.telegram import BotHandler, TelegramClient, TelegramError, reminder_buttons

WAIVER, CHARGED, WAIVED, PAID = "I’ve asked for a waiver", "It’s been charged", "They waived it", "I paid it"


class Chat:
    """A pretend Telegram chat: records what the bot sends and taps its buttons."""
    def __init__(self, tracker, fail=None):
        self.tracker, self.calls, self.fail, self.updates = tracker, [], fail or {}, 100
        self.client = TelegramClient("fake", frozenset({"42"}), self.transport)
        self.handler = BotHandler(tracker, self.client)
        self.today = datetime.now(tracker.timezone).date()

    def transport(self, method, payload):
        self.calls.append((method, payload))
        if method in self.fail:
            raise TelegramError(self.fail[method])

    def last(self, method):
        return next((payload for name, payload in reversed(self.calls) if name == method), None)

    def buttons(self, method="editMessageText"):
        markup = json.loads(self.last(method).get("reply_markup", "{}"))
        return {button["text"]: button["callback_data"] for row in markup.get("inline_keyboard", []) for button in row}

    def tap(self, data, update_id=None, chat=42, **message):
        self.updates += 1
        return self.handler.handle({"update_id": update_id or self.updates, "callback_query": {"id": "tap", "data": data, "message": {"message_id": 9, "chat": {"id": chat}, **message}}})

    def remind(self, day=None):
        day = day or self.today
        self.tracker.schedule_reminders(day)
        return self.tracker.deliver_due(day, lambda _: None, send_reminder=lambda row, text: self.client.send_reminder(self.tracker.db, row, text))


@pytest.fixture
def chat(tracker):
    return Chat(tracker)


def add_fee(chat, days=7, **values):
    tracker = chat.tracker
    tracker.save_telegram_preferences({"fee_lead_enabled": True, "fee_lead_days": [7], "waiver_enabled": True, "points_enabled": True})
    card = tracker.save_card({"bank": "UOB", "name": "PRVI", "annual_fee": "100", "fee_anchor_date": (chat.today + timedelta(days=days)).isoformat(), **values})
    return card, tracker.ensure_fee_cycle(card, chat.today)["id"]


def fee(chat, cycle):
    with chat.tracker.db.connect() as conn:
        return dict(conn.execute("SELECT * FROM fee_cycles WHERE id=?", (cycle,)).fetchone())


def test_a_fee_reminder_can_be_answered_from_the_chat(chat):
    _, cycle = add_fee(chat)
    assert chat.remind() == 1
    buttons = chat.buttons("sendMessage")
    assert list(buttons) == [WAIVER, CHARGED, WAIVED, PAID, "Remind me later"]
    assert all(len(data.encode()) <= 64 for data in buttons.values())
    assert chat.tap(buttons[WAIVER]) and fee(chat, cycle)["status"] == "waiver_requested"
    shown = chat.last("editMessageText")
    assert shown["message_id"] == 9 and "You’ve asked for a waiver. I’ll remind you on" in shown["text"]
    assert list(chat.buttons()) == [WAIVED, "Still waiting", PAID]
    assert chat.last("answerCallbackQuery") == {"callback_query_id": "tap", "text": "Saved."}


@pytest.mark.parametrize("choice,status,confirm", [(WAIVED, "waived", "Yes, they waived it"), (PAID, "paid", "Yes, I paid it")])
def test_final_answers_are_confirmed_first(chat, choice, status, confirm):
    _, cycle = add_fee(chat); chat.remind()
    original = chat.buttons("sendMessage")
    chat.tap(original[choice])
    assert fee(chat, cycle)["status"] == "upcoming" and list(chat.buttons()) == [confirm, "Go back"]
    yes = chat.buttons()[confirm]
    chat.tap(chat.buttons()["Go back"])
    assert chat.buttons() == original and fee(chat, cycle)["status"] == "upcoming"
    chat.tap(yes)
    assert fee(chat, cycle)["status"] == status and chat.buttons() == {}
    # The old message may still be open on another phone.
    chat.tap(original[CHARGED])
    assert fee(chat, cycle)["status"] == status and "Already recorded" in chat.last("answerCallbackQuery")["text"]


def test_remind_me_later_sends_the_reminder_again(chat):
    _, cycle = add_fee(chat); chat.remind()
    chat.tap(chat.buttons("sendMessage")["Remind me later"])
    assert list(chat.buttons()) == ["In 3 days", "In a week", "In 2 weeks", "Go back"]
    chat.tap(chat.buttons()["In 3 days"])
    assert "I’ll remind you on" in chat.last("editMessageText")["text"]
    assert [chat.remind(chat.today + timedelta(days=day)) for day in range(1, 7)] == [0, 0, 1, 0, 0, 0]
    assert "annual fee date is" in chat.last("sendMessage")["text"] and WAIVER in chat.buttons("sendMessage")
    # It can be put off again, past the fee date.
    chat.tap(f"fee:{cycle}:snooze:14")
    assert chat.remind(chat.today + timedelta(days=14)) == 1 and "annual fee date was" in chat.last("sendMessage")["text"]


def test_a_snooze_from_the_website_or_an_older_version_also_sends(chat):
    _, cycle = add_fee(chat); chat.remind()
    chat.tracker.snooze_fee(cycle, chat.today + timedelta(days=2))
    queue = chat.tracker.notification_queue(chat.tracker.telegram_preferences())
    assert [(row["kind"], row["scheduled_on"]) for row in queue] == [("fee_snooze", (chat.today + timedelta(days=2)).isoformat())]
    with chat.tracker.db.connect() as conn:
        conn.execute("DELETE FROM reminders WHERE kind='fee_snooze'")
    assert chat.remind(chat.today + timedelta(days=1)) == 0 and chat.remind(chat.today + timedelta(days=2)) == 1


def test_a_snooze_is_dropped_once_the_fee_is_answered_or_moved(chat):
    _, cycle = add_fee(chat); chat.remind()
    chat.tracker.snooze_fee(cycle, chat.today + timedelta(days=2)); chat.tracker.snooze_fee(cycle, chat.today + timedelta(days=4))
    assert [chat.remind(chat.today + timedelta(days=day)) for day in (2, 3, 4)] == [0, 0, 1]
    chat.tracker.snooze_fee(cycle, chat.today + timedelta(days=5)); chat.tracker.transition_fee(cycle, "paid", chat.today)
    assert chat.remind(chat.today + timedelta(days=5)) == 0


def test_one_message_when_a_snooze_meets_a_usual_reminder(chat):
    _, cycle = add_fee(chat, days=10)
    chat.tracker.schedule_reminders(chat.today)
    chat.tracker.snooze_fee(cycle, chat.today + timedelta(days=3))
    assert len(chat.tracker.notification_queue(chat.tracker.telegram_preferences())) == 1
    assert [chat.remind(chat.today + timedelta(days=day)) for day in range(2, 7)] == [0, 1, 0, 0, 0]


def test_still_waiting_moves_the_follow_up_without_adding_another(chat):
    _, cycle = add_fee(chat); chat.remind()
    chat.tap(f"fee:{cycle}:waiver_requested")
    assert chat.remind(chat.today + timedelta(days=7)) == 1 and list(chat.buttons("sendMessage")) == [WAIVED, "Still waiting", PAID]
    chat.tap(chat.buttons("sendMessage")["Still waiting"]); chat.tap(chat.buttons()["In 2 weeks"])
    assert fee(chat, cycle)["next_follow_up_on"] == (chat.today + timedelta(days=14)).isoformat()
    assert [chat.remind(chat.today + timedelta(days=day)) for day in range(8, 16)] == [0, 0, 0, 0, 0, 0, 1, 0]


def test_a_charged_fee_keeps_its_choices_and_says_so(chat):
    _, cycle = add_fee(chat); chat.remind()
    chat.tap(f"fee:{cycle}:charged")
    assert list(chat.buttons()) == [WAIVER, WAIVED, PAID, "Remind me later"]
    chat.tap(f"fee:{cycle}:snooze:3")
    assert chat.remind(chat.today + timedelta(days=3)) == 1 and "is on your bill" in chat.last("sendMessage")["text"]


def test_the_chat_says_when_these_reminders_are_off(chat):
    _, cycle = add_fee(chat)
    chat.tracker.save_telegram_preferences({"fee_lead_enabled": False, "fee_lead_days": [7], "waiver_enabled": False})
    chat.tap(f"fee:{cycle}:snooze:3")
    assert "reminders are off" in chat.last("editMessageText")["text"]


def test_expiring_points_can_be_answered_and_undone(chat):
    tracker = chat.tracker
    tracker.record_points("KrisFlyer", 5000, "web"); account = tracker.points_dashboard()[0][0]["id"]
    tracker.save_reward_expiry(account, 2000, chat.today + timedelta(days=7))
    assert chat.remind() == 1 and list(chat.buttons("sendMessage")) == ["I used them"]
    chat.tap(chat.buttons("sendMessage")["I used them"])
    assert "You used them. Your saved balance hasn’t changed." in chat.last("editMessageText")["text"] and tracker.pending_reward_expiries() == []
    chat.tap(chat.buttons()["Undo"])
    assert len(tracker.pending_reward_expiries()) == 1 and list(chat.buttons()) == ["I used them"]
    assert chat.remind(chat.today + timedelta(days=7)) == 1 and "They expired" in chat.buttons("sendMessage")
    assert tracker.points_dashboard()[0][0]["balance"] == 5000


def test_a_balance_can_be_sent_as_a_reply(chat):
    tracker = chat.tracker
    tracker.record_points("UOB UNI$", 100, "web", recorded_at=datetime.now(tracker.timezone) - timedelta(days=31))
    assert chat.remind() == 1
    chat.tap(chat.buttons("sendMessage")["Update the balance"])
    question = chat.last("sendMessage")
    assert json.loads(question["reply_markup"])["force_reply"] is True
    def reply(text, update_id, asked=question["text"]):
        return chat.handler.handle({"update_id": update_id, "message": {"text": text, "chat": {"id": 42}, "reply_to_message": {"text": asked}}})
    assert reply("about 12k", 1) and chat.last("sendMessage")["text"] == question["text"]
    assert reply(" 12,345 ", 2) and reply(" 12,345 ", 2)
    balances, history = tracker.points_dashboard()
    assert balances[0]["balance"] == 12345 and len(history) == 2
    assert reply("5", 3, question["text"].replace("UOB UNI$", "Gone")) and "renamed or archived" in chat.last("sendMessage")["text"]
    assert reply("5", 4, "Some other message") is False


def test_the_fee_list_uses_the_same_buttons(chat):
    _, cycle = add_fee(chat)
    chat.handler.handle({"update_id": 1, "message": {"text": "/fees", "chat": {"id": 42}}})
    assert chat.last("sendMessage")["text"].startswith("UOB PRVI\nFee date: ") and WAIVER in chat.buttons("sendMessage")
    chat.tracker.transition_fee(cycle, "paid", chat.today)
    chat.handler.handle({"update_id": 2, "message": {"text": "/fees", "chat": {"id": 42}}})
    assert chat.last("sendMessage")["text"] == "No open fees."


def test_strangers_and_made_up_buttons_change_nothing(chat):
    card, cycle = add_fee(chat)
    with pytest.raises(PermissionError):
        chat.tap(f"fee:{cycle}:charged", chat=99)
    assert chat.calls == []
    for data in (f"fee:{cycle}:snooze:999", f"fee:{cycle}:snooze", f"fee:{cycle}:charged:no", f"fee:{cycle}:upcoming", "fee:9999:charged", "fee:" + "9" * 40 + ":charged",
                 "fee:²:charged", "expiry:1:corrected", "expiry:9999:redeemed", "fee:-1:charged", "", ":", "menu:other"):
        assert chat.tap(data) is False and "no longer works" in chat.last("answerCallbackQuery")["text"]
    chat.tracker.delete_card(card)
    assert chat.tap(f"fee:{cycle}:charged") is False and "archived" in chat.last("answerCallbackQuery")["text"]
    assert fee(chat, cycle)["status"] == "upcoming"


def test_a_message_too_old_to_change_gets_a_new_one(chat):
    _, cycle = add_fee(chat)
    chat.tap(f"fee:{cycle}:charged", date=0)
    assert chat.last("editMessageText") is None and "on your bill" in chat.last("sendMessage")["text"]


@pytest.mark.parametrize("fail,advances", [({"answerCallbackQuery": 400}, True), ({"answerCallbackQuery": 503}, True), ({"editMessageText": 400}, True),
                                           ({"sendMessage": 403}, True), ({"editMessageText": 503}, False)])
def test_a_refused_reply_never_blocks_the_next_tap(tracker, fail, advances):
    chat = Chat(tracker, fail); _, cycle = add_fee(chat, days=40)
    taps = [{"update_id": 5, "message": {"text": "/fees", "chat": {"id": 42}}},
            {"update_id": 6, "callback_query": {"id": "a", "data": f"fee:{cycle}:charged", "message": {"message_id": 1, "chat": {"id": 42}}}}]
    chat.client.get_updates = lambda offset, timeout=25: [tap for tap in taps if tap["update_id"] >= offset]
    async def no_wait(_): pass
    real, asyncio.sleep = asyncio.sleep, no_wait
    try:
        for _ in range(2):
            asyncio.run(background_iteration(SimpleNamespace(timezone=tracker.timezone, telegram_webhook_secret=None), tracker, chat.client, chat.handler, SimpleNamespace(held=True)))
    finally:
        asyncio.sleep = real
    with tracker.db.connect() as conn:
        assert conn.execute("SELECT value FROM app_state WHERE key='telegram_offset'").fetchone()[0] == ("7" if advances else "6")
        # A retried tap is recorded once.
        assert conn.execute("SELECT count(*) FROM fee_events").fetchone()[0] == 1


def test_reminder_buttons_survive_a_missing_record(chat):
    with chat.tracker.db.connect() as conn:
        assert reminder_buttons(conn, 12345) == []
