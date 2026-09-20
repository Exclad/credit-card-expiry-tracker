from __future__ import annotations

import json
from datetime import datetime
from urllib import parse, request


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

    def _transport(self, method: str, payload: dict) -> dict:
        body = parse.urlencode(payload).encode()
        req = request.Request(f"https://api.telegram.org/bot{self.token}/{method}", data=body)
        with request.urlopen(req, timeout=15) as response:
            result = json.load(response)
        if not isinstance(result, dict) or result.get("ok") is not True:
            description = result.get("description", "Telegram API request failed") if isinstance(result, dict) else "Telegram API returned an invalid response"
            raise RuntimeError(str(description)[:500])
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
        text = message.get("text", "")
        if not isinstance(text, str):
            text = ""
        if text in {"/start","/help"}:
            keyboard={"inline_keyboard":[[{"text":"Fees","callback_data":"menu:fees"},{"text":"Points","callback_data":"menu:points"}]]}
            self.client.send(chat_id,"Card Ledger: review fees or record a reward balance.",keyboard); return True
        if text == "/points":
            with self.tracker.db.connect() as conn: accounts=conn.execute("SELECT id,name FROM points_accounts ORDER BY name").fetchall()
            buttons=[[{"text":r["name"],"callback_data":f"points:{r['id']}"}] for r in accounts]
            self.client.send(chat_id,"Choose an account, then use the shown command with the current balance.",{"inline_keyboard":buttons} if buttons else None); return True
        if text == "/fees":
            with self.tracker.db.connect() as conn:
                rows=conn.execute("SELECT f.id,c.bank,c.name,f.occurrence_date,f.status,f.charged_amount_cents,f.next_follow_up_on FROM fee_cycles f JOIN cards c ON c.id=f.card_id WHERE f.status NOT IN ('waived','paid') ORDER BY f.occurrence_date LIMIT 10").fetchall()
            if not rows: self.client.send(chat_id,"No open fee cycles."); return True
            for r in rows:
                body=f"{r['bank']} {r['name']}\nFee date: {r['occurrence_date']}\nStatus: {r['status'].replace('_',' ')}"
                buttons=[[{"text":"Charged","callback_data":f"fee:{r['id']}:charged"},{"text":"Waiver requested","callback_data":f"fee:{r['id']}:waiver_requested"}],[{"text":"Waived","callback_data":f"fee:{r['id']}:waived"},{"text":"Paid","callback_data":f"fee:{r['id']}:paid"}]]
                self.client.send(chat_id,body,{"inline_keyboard":buttons})
            return True
        points=parse_points_command(text)
        if points:
            if not valid_update_id:
                return False
            name,balance=points; result=self.tracker.record_points(name,balance,"telegram",idempotency_key=f"telegram:{update_id}")
            self.client.send(chat_id,f"{name}: {balance:,}; {result['classification']} ({result['delta'] if result['delta'] is not None else 'first entry'})."); return True
        data=callback.get("data","")
        if not isinstance(data, str):
            return False
        if data == "menu:fees":
            synthetic={"update_id":update_id,"message":{"chat":{"id":chat_id},"text":"/fees"}}; return self.handle(synthetic)
        if data == "menu:points":
            synthetic={"update_id":update_id,"message":{"chat":{"id":chat_id},"text":"/points"}}; return self.handle(synthetic)
        if data.startswith("points:"):
            parts = data.split(":")
            if len(parts) != 2:
                return False
            try:
                account_id = int(parts[1])
            except (TypeError, ValueError):
                return False
            with self.tracker.db.connect() as conn: account=conn.execute("SELECT name FROM points_accounts WHERE id=?",(account_id,)).fetchone()
            if account: self.client.send(chat_id,f"Reply with /points {account['name']} BALANCE (example: /points {account['name']} 12345).")
            return True
        if data.startswith("fee:"):
            parts = data.split(":")
            if len(parts) != 3 or parts[2] not in {"charged", "waiver_requested", "waived", "paid"} or not valid_update_id:
                return False
            try:
                cycle = int(parts[1])
            except (TypeError, ValueError):
                return False
            try:
                self.tracker.transition_fee(cycle,parts[2],datetime.now(self.tracker.timezone).date(),idempotency_key=f"telegram:{update_id}")
            except (KeyError, ValueError):
                return False
            self.client.send(chat_id,f"Fee status updated: {parts[2].replace('_',' ')}."); return True
        return False
