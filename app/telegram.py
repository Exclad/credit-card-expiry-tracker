from __future__ import annotations

import json
import hashlib
from datetime import date, datetime, timedelta
from urllib import error, parse, request

from .domain import FEE_TRANSITIONS, display_date

BALANCE_QUESTION = ("What’s your ", " balance now? Reply with just the number.")
FEE_CHOICES = {"waiver_requested": "I’ve asked for a waiver", "charged": "It’s been charged", "waived": "They waived it", "paid": "I paid it"}
# These close the fee for good, so a stray tap has to be confirmed first.
FINAL_CHOICES = {"waived": "Yes, they waived it", "paid": "Yes, I paid it"}
SNOOZE_CHOICES = {"3": "In 3 days", "7": "In a week", "14": "In 2 weeks"}
EXPIRY_OUTCOMES = {"redeemed": "You used them.", "expired": "They expired.", "corrected": "This no longer applies."}


class TelegramError(RuntimeError):
    """Actionable error safe to store/display without request URLs or credentials."""
    def __init__(self, code: int, retry_after: int | None = None):
        descriptions = {
            400: "Telegram rejected the request. Check the chat ID and start the bot in that chat.",
            401: "Telegram rejected the bot token. Check TELEGRAM_BOT_TOKEN and restart the app.",
            403: "The bot cannot message this chat. Start or unblock the bot and check its permissions.",
            409: "Telegram polling conflicts with a webhook or another bot worker.",
            429: "Telegram rate limit reached. Delivery will retry automatically.",
        }
        super().__init__(descriptions.get(code, "Telegram is unavailable. Delivery will retry automatically."))
        self.code, self.retry_after = code, retry_after


def safe_delivery_error(exc: Exception) -> str:
    return str(exc) if isinstance(exc, TelegramError) else f"{type(exc).__name__}: delivery failed; check connectivity and configuration"


def _button(text: str, data: str) -> dict:
    return {"text": text, "callback_data": data}


def fee_buttons(cycle_id: int, status: str) -> list:
    """The same choices the website offers for a fee in this state."""
    def choice(name):
        return _button(FEE_CHOICES[name], f"fee:{cycle_id}:{name}")
    later = _button("Still waiting" if status == "waiver_requested" else "Remind me later", f"fee:{cycle_id}:later")
    return {"upcoming": [[choice("waiver_requested")], [choice("charged"), choice("waived")], [choice("paid"), later]],
            "charged": [[choice("waiver_requested")], [choice("waived"), choice("paid")], [later]],
            "waiver_requested": [[choice("waived"), later], [choice("paid")]]}.get(status, [])


def expiry_buttons(expiry_id: int, account_id: int, resolution: str | None, passed: bool) -> list:
    if resolution:
        return [[_button("Update the balance", f"points:{account_id}"), _button("Undo", f"expiry:{expiry_id}:reopen")]]
    return [[_button("I used them", f"expiry:{expiry_id}:redeemed")] + ([_button("They expired", f"expiry:{expiry_id}:expired")] if passed else [])]


def reminder_buttons(conn, reminder_id: int) -> list:
    """Buttons for a scheduled reminder, matching the record as it is now."""
    reminder = conn.execute("SELECT entity_type,entity_id,due_on FROM reminders WHERE id=?", (reminder_id,)).fetchone()
    if not reminder:
        return []
    if reminder["entity_type"] == "fee_cycle":
        fee = conn.execute("SELECT id,status FROM fee_cycles WHERE id=?", (reminder["entity_id"],)).fetchone()
        return fee_buttons(fee["id"], fee["status"]) if fee else []
    if reminder["entity_type"] == "reward_expiry":
        expiry = conn.execute("SELECT id,account_id,resolution,expires_on FROM reward_expiries WHERE id=?", (reminder["entity_id"],)).fetchone()
        return expiry_buttons(expiry["id"], expiry["account_id"], expiry["resolution"], reminder["due_on"] >= expiry["expires_on"]) if expiry else []
    return [[_button("Update the balance", f"points:{reminder['entity_id']}")]]


class TelegramClient:
    def __init__(self, token: str, allowed_chat_ids: frozenset[str], transport=None):
        self.token = token
        self.allowed_chat_ids = allowed_chat_ids
        self.transport = transport or self._transport

    def authorized(self, chat_id: str | int) -> bool:
        return str(chat_id) in self.allowed_chat_ids

    def send(self, chat_id: str | int, text: str, reply_markup: dict | None = None) -> None:
        if not self.authorized(chat_id):
            raise PermissionError("Telegram chat is not allowlisted")
        payload={"chat_id":str(chat_id),"text":text}
        if reply_markup: payload["reply_markup"]=json.dumps(reply_markup,separators=(",",":"))
        self.transport("sendMessage",payload)

    def edit(self, chat_id: str | int, message_id: int, text: str, buttons: list) -> None:
        """Change a message in place. One that is too old, or already says this, is left alone."""
        if not self.authorized(chat_id):
            raise PermissionError("Telegram chat is not allowlisted")
        try:
            self.transport("editMessageText", {"chat_id": str(chat_id), "message_id": message_id, "text": text,
                                               "reply_markup": json.dumps({"inline_keyboard": buttons}, separators=(",", ":"))})
        except TelegramError as exc:
            if exc.code == 429 or exc.code >= 500:
                raise

    def answer_tap(self, callback_id: str | None, note: str | None) -> None:
        """Telegram shows a tapped button as busy until it gets this. The record is already saved, so failing is harmless."""
        if not isinstance(callback_id, str) or not callback_id:
            return
        try:
            self.transport("answerCallbackQuery", {"callback_query_id": callback_id, **({"text": note} if note else {})})
        except TelegramError:
            pass

    def get_updates(self, offset: int, timeout: int = 25) -> list[dict]:
        result=self.transport("getUpdates",{"offset":offset,"timeout":timeout,"allowed_updates":json.dumps(["message","callback_query"])})
        updates = result.get("result",[]) if isinstance(result,dict) else []
        return [update for update in updates if isinstance(update, dict)] if isinstance(updates, list) else []

    def get_identity(self) -> dict:
        response = self.transport("getMe", {})
        identity = response.get("result", {}) if isinstance(response, dict) else {}
        if not isinstance(identity, dict) or not identity.get("id"):
            raise RuntimeError("Telegram returned an invalid bot identity")
        return identity

    def send_reminder(self, db, reminder_id: int, text: str) -> None:
        # Store a fingerprint, never the environment-only chat ID. Partial success
        # survives retries and restarts without resending to successful recipients.
        with db.connect() as conn:
            buttons = reminder_buttons(conn, reminder_id)
        for chat in sorted(self.allowed_chat_ids):
            recipient = hashlib.sha256(chat.encode()).hexdigest()
            with db.connect() as conn:
                done = conn.execute("SELECT 1 FROM reminder_deliveries WHERE reminder_id=? AND recipient=?", (reminder_id, recipient)).fetchone()
            if done:
                continue
            self.send(chat, text, {"inline_keyboard": buttons} if buttons else None)
            with db.connect() as conn:
                conn.execute("INSERT OR IGNORE INTO reminder_deliveries(reminder_id,recipient) VALUES(?,?)", (reminder_id, recipient))

    def _transport(self, method: str, payload: dict) -> dict:
        body = parse.urlencode(payload).encode()
        req = request.Request(f"https://api.telegram.org/bot{self.token}/{method}", data=body)
        # Long-poll HTTP timeout must exceed Telegram's server-side wait.
        timeout = int(payload.get("timeout", 0)) + 10 if method == "getUpdates" else 15
        try:
            with request.urlopen(req, timeout=timeout) as response:
                result = json.load(response)
        except error.HTTPError as exc:
            retry_after = None
            try:
                parameters = json.load(exc).get("parameters", {})
                retry_after = int(parameters["retry_after"]) if "retry_after" in parameters else None
            except (ValueError, TypeError, AttributeError):
                pass
            raise TelegramError(exc.code, retry_after) from None
        except (error.URLError, TimeoutError, OSError):
            raise TelegramError(503) from None
        if not isinstance(result, dict) or result.get("ok") is not True:
            code = result.get("error_code", 503) if isinstance(result, dict) else 503
            parameters = result.get('parameters', {}) if isinstance(result, dict) else {}
            retry_after = parameters.get('retry_after') if isinstance(parameters,dict) else None
            raise TelegramError(code, retry_after if isinstance(retry_after,int) and not isinstance(retry_after,bool) else None)
        return result


def parse_points_command(text: str) -> tuple[str, int] | None:
    if not isinstance(text, str):
        return None
    parts = text.strip().split()
    if len(parts) < 3 or parts[0].lower() != "/points":
        return None
    try:
        balance = int(parts[-1].replace(",", ""))
    except ValueError:
        return None
    if balance < 0:
        return None
    return " ".join(parts[1:-1]), balance


class BotHandler:
    """Pure update handler shared by polling and optional authenticated webhook."""
    def __init__(self, tracker, client: TelegramClient):
        self.tracker, self.client = tracker, client

    def handle(self, update: dict) -> bool:
        if not isinstance(update, dict):
            return False
        message = update.get("message") if isinstance(update.get("message"), dict) else {}
        callback = update.get("callback_query") if isinstance(update.get("callback_query"), dict) else {}
        callback_message = callback.get("message") if isinstance(callback.get("message"), dict) else {}
        message_chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
        callback_chat = callback_message.get("chat") if isinstance(callback_message.get("chat"), dict) else {}
        chat_id = str((message_chat or callback_chat).get("id", ""))
        if not self.client.authorized(chat_id): raise PermissionError("Telegram chat is not allowlisted")
        update_id = update.get("update_id")
        valid_update_id = isinstance(update_id, int) and not isinstance(update_id, bool)
        if callback:
            return self._tap(update_id if valid_update_id else None, callback, callback_message, chat_id)
        text = message.get("text", "")
        if not isinstance(text, str):
            text = ""
        if text in {"/start", "/help"}:
            self.client.send(chat_id, "Card Ledger: review fees or record a reward balance.",
                             {"inline_keyboard": [[_button("Fees", "menu:fees"), _button("Points", "menu:points")]]})
            return True
        if text == "/points":
            self._list_accounts(chat_id); return True
        if text == "/fees":
            self._list_fees(chat_id); return True
        points = parse_points_command(text)
        if points:
            return self._record_balance(chat_id, *points, update_id) if valid_update_id else False
        if text.startswith("/points "):
            self.client.send(chat_id, "Use /points NAME BALANCE with a non-negative whole number (for example /points UOB UNI$ 12345).")
            return True
        asked = self._asked_about(message)
        if asked and not text.startswith("/"):
            return self._answer_balance(chat_id, asked, text, update_id) if valid_update_id else False
        return False

    def _today(self) -> date:
        return datetime.now(self.tracker.timezone).date()

    def _row(self, sql: str, *values):
        with self.tracker.db.connect() as conn:
            return conn.execute(sql, values).fetchone()

    # Lists

    def _list_accounts(self, chat_id: str) -> None:
        with self.tracker.db.connect() as conn:
            accounts = conn.execute("SELECT id,name FROM points_accounts WHERE archived_on IS NULL ORDER BY name").fetchall()
        if accounts:
            self.client.send(chat_id, "Which balance do you want to update?", {"inline_keyboard": [[_button(row["name"], f"points:{row['id']}")] for row in accounts]})
        else:
            self.client.send(chat_id, "No points accounts yet. Send /points NAME BALANCE to add one.")

    def _list_fees(self, chat_id: str) -> None:
        with self.tracker.db.connect() as conn:
            fees = conn.execute("SELECT f.id FROM fee_cycles f JOIN cards c ON c.id=f.card_id WHERE c.cancelled_on IS NULL AND f.status NOT IN ('waived','paid') ORDER BY f.occurrence_date LIMIT 10").fetchall()
        if not fees:
            self.client.send(chat_id, "No open fees.")
        for fee in fees:
            self._show_fee(chat_id, {}, self._fee(fee["id"]))

    # Balances

    def _ask_balance(self, chat_id: str, name: str) -> None:
        self.client.send(chat_id, name.join(BALANCE_QUESTION), {"force_reply": True, "input_field_placeholder": "Such as 12345"})

    @staticmethod
    def _asked_about(message: dict) -> str | None:
        """The account a reply belongs to, read from the question it answers."""
        question = message.get("reply_to_message")
        text = question.get("text") if isinstance(question, dict) else None
        before, after = BALANCE_QUESTION
        return text[len(before):-len(after)] if isinstance(text, str) and text.startswith(before) and text.endswith(after) else None

    def _answer_balance(self, chat_id: str, name: str, text: str, update_id: int) -> bool:
        account = self._row("SELECT name FROM points_accounts WHERE name=? AND archived_on IS NULL", name)
        number = text.strip().replace(",", "")
        if not account:
            self.client.send(chat_id, "That account has been renamed or archived. Send /points to choose again.")
        elif not (number.isascii() and number.isdecimal()):
            self._ask_balance(chat_id, account["name"])
        else:
            return self._record_balance(chat_id, account["name"], int(number), update_id)
        return True

    def _record_balance(self, chat_id: str, name: str, balance: int, update_id: int) -> bool:
        try:
            result = self.tracker.record_points(name, balance, "telegram", idempotency_key=f"telegram:{update_id}")
        except ValueError as exc:
            self.client.send(chat_id, str(exc)); return True
        self.client.send(chat_id, f"{name}: {balance:,}; {result['classification']} ({result['delta'] if result['delta'] is not None else 'first entry'}).")
        return True

    # Buttons

    def _tap(self, update_id: int | None, callback: dict, message: dict, chat_id: str) -> bool:
        data = callback.get("data")
        handled, note = self._act(data.split(":"), update_id, message, chat_id) if isinstance(data, str) else (False, None)
        self.client.answer_tap(callback.get("id"), note if handled or note else "That button no longer works. Send /fees or /points for a fresh list.")
        return handled

    def _act(self, parts: list[str], update_id: int | None, message: dict, chat_id: str) -> tuple[bool, str | None]:
        """Do what the button says. Returns whether it was understood, and a short note to show."""
        if parts == ["menu", "fees"]:
            self._list_fees(chat_id); return True, None
        if parts == ["menu", "points"]:
            self._list_accounts(chat_id); return True, None
        # SQLite integers hold 18 digits safely. Anything else did not come from our buttons.
        if len(parts) < 2 or not (parts[1].isascii() and parts[1].isdecimal() and len(parts[1]) <= 18):
            return False, None
        kind, record_id, rest = parts[0], int(parts[1]), parts[2:]
        if kind == "points" and not rest:
            account = self._row("SELECT name FROM points_accounts WHERE id=? AND archived_on IS NULL", record_id)
            if account:
                self._ask_balance(chat_id, account["name"])
            return True, None if account else "That account is archived. Restore it on the website first."
        if update_id is None:
            return False, None
        if kind == "fee" and rest:
            return self._act_on_fee(record_id, rest, update_id, message, chat_id)
        if kind == "expiry" and len(rest) == 1:
            return self._act_on_expiry(record_id, rest[0], message, chat_id)
        return False, None

    def _fee(self, cycle_id: int):
        return self._row("SELECT f.*,c.bank,c.name,c.cancelled_on FROM fee_cycles f JOIN cards c ON c.id=f.card_id WHERE f.id=?", cycle_id)

    def _act_on_fee(self, cycle_id: int, rest: list[str], update_id: int, message: dict, chat_id: str) -> tuple[bool, str | None]:
        choice, confirmed, days = rest[0], rest[1:] == ["yes"], rest[1] if len(rest) == 2 else None
        fee = self._fee(cycle_id)
        if not fee or not (choice in FEE_CHOICES and (len(rest) == 1 or confirmed) or rest in (["later"], ["back"]) or choice == "snooze" and days in SNOOZE_CHOICES):
            return False, None
        if fee["cancelled_on"]:
            return False, "That card is archived, so its fees are paused."
        allowed, note, buttons = FEE_TRANSITIONS[fee["status"]], None, None
        if choice != "back" and (choice not in allowed if choice in FEE_CHOICES else not allowed):
            note = "Already recorded. This is where it stands."
        elif choice == "later":
            buttons = [[_button(text, f"fee:{cycle_id}:snooze:{value}") for value, text in SNOOZE_CHOICES.items()], [_button("Go back", f"fee:{cycle_id}:back")]]
        elif choice in FINAL_CHOICES and not confirmed:
            buttons = [[_button(FINAL_CHOICES[choice], f"fee:{cycle_id}:{choice}:yes")], [_button("Go back", f"fee:{cycle_id}:back")]]
        elif choice == "snooze":
            self.tracker.snooze_fee(cycle_id, self._today() + timedelta(days=int(days)))
            note = "Saved."
        elif choice in FEE_CHOICES:
            try:
                self.tracker.transition_fee(cycle_id, choice, self._today(), idempotency_key=f"telegram:{update_id}")
            except (KeyError, ValueError):
                return False, "That couldn’t be saved. Open the website to check this fee."
            note = "Saved."
        self._show_fee(chat_id, message, self._fee(cycle_id), buttons)
        return True, note

    def _show_fee(self, chat_id: str, message: dict, fee, buttons: list | None = None) -> None:
        preferences, today = self.tracker.telegram_preferences(), self._today().isoformat()
        if fee["status"] == "waiver_requested":
            again, ready, state = fee["next_follow_up_on"], preferences["waiver_enabled"], "You’ve asked for a waiver."
        else:
            again, ready = fee["snoozed_until"], preferences["fee_lead_enabled"]
            state = {"upcoming": "Nothing recorded yet.", "charged": "It’s on your bill.", "waived": "They waived it.", "paid": "You paid it."}[fee["status"]]
        if FEE_TRANSITIONS[fee["status"]] and again and again > today:
            state += f" I’ll remind you on {display_date(again)}." if ready else " These reminders are off in your Telegram settings, so I won’t message you about it."
        self._show(chat_id, message, f"{fee['bank']} {fee['name']}\nFee date: {display_date(fee['occurrence_date'])}\n{state}",
                   fee_buttons(fee["id"], fee["status"]) if buttons is None else buttons)

    def _expiry(self, expiry_id: int):
        return self._row("SELECT x.*,a.name,a.archived_on FROM reward_expiries x JOIN points_accounts a ON a.id=x.account_id WHERE x.id=?", expiry_id)

    def _act_on_expiry(self, expiry_id: int, choice: str, message: dict, chat_id: str) -> tuple[bool, str | None]:
        expiry = self._expiry(expiry_id)
        if not expiry or choice not in {"redeemed", "expired", "reopen"}:
            return False, None
        if expiry["archived_on"]:
            return False, "That account is archived. Restore it on the website first."
        if choice != "reopen" and expiry["resolution"]:
            note = "Already recorded. This is where it stands."
        else:
            self.tracker.resolve_reward_expiry(expiry["account_id"], expiry_id, choice)
            expiry, note = self._expiry(expiry_id), "Saved."
        state = f"{EXPIRY_OUTCOMES[expiry['resolution']]} Your saved balance hasn’t changed." if expiry["resolution"] else "Nothing recorded yet."
        self._show(chat_id, message, f"{expiry['name']}: {expiry['amount']:,} points\nExpiry date: {display_date(expiry['expires_on'])}\n{state}",
                   expiry_buttons(expiry_id, expiry["account_id"], expiry["resolution"], expiry["expires_on"] <= self._today().isoformat()))
        return True, note

    def _show(self, chat_id: str, message: dict, text: str, buttons: list) -> None:
        """Update the message that was tapped, or send a new one when there is none to update."""
        # Telegram sends date 0 for a message that is too old to change.
        if isinstance(message.get("message_id"), int) and message.get("date") != 0:
            self.client.edit(chat_id, message["message_id"], text, buttons)
        else:
            self.client.send(chat_id, text, {"inline_keyboard": buttons} if buttons else None)
