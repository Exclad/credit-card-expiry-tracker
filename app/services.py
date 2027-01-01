from __future__ import annotations

import csv
import hashlib
import json
import shutil
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from .db import Database
from .domain import FEE_STATUSES, FEE_TRANSITIONS, classify_points_delta, display_date, next_annual_fee, parse_money
from .domain import annual_occurrence
from .telegram import safe_delivery_error


def now_iso(tz: ZoneInfo) -> str:
    return datetime.now(tz).isoformat(timespec="seconds")


_SQLITE_MAX_INTEGER = 2**63 - 1


def _optional_int(value, label: str, minimum: int, maximum: int) -> int | None:
    if value in (None, ""):
        return None
    try:
        parsed = int(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a whole number") from exc
    if not minimum <= parsed <= maximum:
        raise ValueError(f"{label} is out of range")
    return parsed


class Tracker:
    def __init__(self, db: Database, timezone: ZoneInfo | None = None):
        self.db = db
        self.timezone = timezone or ZoneInfo("Asia/Singapore")

    def list_cards(self, tag: str | None = None, query: str | None = None, archived: bool = False, scope: str | None = None):
        sql = "SELECT DISTINCT c.*, group_concat(t.name, ', ') tags FROM cards c LEFT JOIN card_tags ct ON ct.card_id=c.id LEFT JOIN tags t ON t.id=ct.tag_id"
        args: list[object] = []
        selected_scope = scope or ("archived" if archived else "active")
        if selected_scope not in {"active", "archived", "all"}:
            raise ValueError("Invalid card scope")
        where = [] if selected_scope == "all" else ["c.cancelled_on IS NOT NULL" if selected_scope == "archived" else "c.cancelled_on IS NULL"]
        if tag:
            where.append("EXISTS(SELECT 1 FROM card_tags x JOIN tags xt ON xt.id=x.tag_id WHERE x.card_id=c.id AND xt.name=?)")
            args.append(tag)
        if query:
            where.append("(c.bank LIKE ? OR c.name LIKE ? OR c.notes LIKE ?)")
            args.extend([f"%{query}%"] * 3)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " GROUP BY c.id ORDER BY c.bank,c.name"
        with self.db.connect() as conn:
            return conn.execute(sql, args).fetchall()

    def get_card(self, card_id: str):
        with self.db.connect() as conn:
            card = conn.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()
            if not card:
                return None
            tags = [r[0] for r in conn.execute("SELECT t.name FROM tags t JOIN card_tags ct ON ct.tag_id=t.id WHERE ct.card_id=? ORDER BY t.name", (card_id,))]
            cycles = conn.execute("SELECT * FROM fee_cycles WHERE card_id=? ORDER BY occurrence_date DESC", (card_id,)).fetchall()
            events = conn.execute("SELECT e.* FROM fee_events e JOIN fee_cycles f ON f.id=e.cycle_id WHERE f.card_id=? ORDER BY e.happened_on DESC,e.id DESC", (card_id,)).fetchall()
            spend = conn.execute("SELECT * FROM spend_entries WHERE card_id=? ORDER BY spent_on DESC,id DESC", (card_id,)).fetchall()
            bonus = conn.execute("SELECT * FROM welcome_bonuses WHERE card_id=?", (card_id,)).fetchone()
            return {"card": card, "tags": tags, "cycles": cycles, "events": events, "spend": spend, "bonus": bonus}

    def save_card(self, values: dict, card_id: str | None = None, *, creation_key: str | None = None) -> str:
        if creation_key and not re.fullmatch(r'[a-f0-9]{32}', creation_key):
            raise ValueError("Invalid submission. Reload the form and try again")
        card_id = card_id or uuid.uuid4().hex
        stamp = now_iso(self.timezone)
        fee_amount = parse_money(values.get("annual_fee"))
        if fee_amount < 0 or fee_amount * 100 > _SQLITE_MAX_INTEGER:
            raise ValueError("Annual fee must be a non-negative amount")
        fee = int(fee_amount * 100)
        bank, name = values.get("bank", "").strip(), values.get("name", "").strip()
        if not bank or not name or len(bank) > 100 or len(name) > 150:
            raise ValueError("Bank and card name are required and must be reasonably sized")
        anchor = values.get("fee_anchor_date") or None
        if anchor: date.fromisoformat(anchor)
        last4 = values.get("last4") or None
        if last4 and not re.fullmatch(r"[0-9]{4}", last4): raise ValueError("Last four digits must contain exactly four digits")
        fee_month = _optional_int(values.get("fee_month"), "Fee month", 1, 12)
        if anchor:
            fee_month = date.fromisoformat(anchor).month
        expiry_month = _optional_int(values.get("expiry_month"), "Expiry month", 1, 12)
        expiry_year = _optional_int(values.get("expiry_year"), "Expiry year", 1, 9999)
        cancelled_on = values.get("cancelled_on") or None
        if cancelled_on:
            date.fromisoformat(cancelled_on)
        image_filename = values.get("image_filename") or None
        if image_filename and Path(image_filename).name != image_filename:
            raise ValueError("Card image must be a filename")
        tags = [x.strip() for x in values.get("tags", "").split(",") if x.strip()]
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if creation_key:
                existing = conn.execute("SELECT id FROM cards WHERE creation_key=?", (creation_key,)).fetchone()
                if existing:
                    return existing[0]
            previous = conn.execute("SELECT fee_anchor_date FROM cards WHERE id=?", (card_id,)).fetchone()
            conn.execute("""INSERT INTO cards(id,bank,name,annual_fee_cents,fee_anchor_date,fee_month,expiry_month,expiry_year,image_filename,notes,last4,cancelled_on,created_at,updated_at)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET bank=excluded.bank,name=excluded.name,annual_fee_cents=excluded.annual_fee_cents,fee_anchor_date=excluded.fee_anchor_date,fee_month=excluded.fee_month,expiry_month=excluded.expiry_month,expiry_year=excluded.expiry_year,image_filename=excluded.image_filename,notes=excluded.notes,last4=excluded.last4,cancelled_on=excluded.cancelled_on,updated_at=excluded.updated_at""",
              (card_id, bank, name, fee, anchor, fee_month, expiry_month, expiry_year, image_filename, values.get("notes", ""), last4, cancelled_on, stamp, stamp))
            if creation_key:
                conn.execute("UPDATE cards SET creation_key=? WHERE id=?", (creation_key,card_id))
            if previous and previous[0] != anchor:
                for cycle in conn.execute("SELECT id,occurrence_date FROM fee_cycles WHERE card_id=? AND status='upcoming' AND NOT EXISTS(SELECT 1 FROM fee_events WHERE cycle_id=fee_cycles.id)", (card_id,)).fetchall():
                    if anchor and annual_occurrence(date.fromisoformat(anchor), date.fromisoformat(cycle['occurrence_date']).year).isoformat() == cycle['occurrence_date']:
                        continue
                    conn.execute("UPDATE reminders SET skipped_at=?,last_error='fee date changed' WHERE entity_type='fee_cycle' AND entity_id=? AND sent_at IS NULL", (stamp,str(cycle['id'])))
                    conn.execute("DELETE FROM fee_cycles WHERE id=?", (cycle['id'],))
            conn.execute("DELETE FROM card_tags WHERE card_id=?", (card_id,))
            for tag in tags:
                conn.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (tag,))
                conn.execute("INSERT OR IGNORE INTO card_tags(card_id,tag_id) SELECT ?,id FROM tags WHERE name=?", (card_id, tag))
        return card_id

    def delete_card(self, card_id: str) -> bool:
        with self.db.connect() as conn:
            return conn.execute("UPDATE cards SET cancelled_on=?,updated_at=? WHERE id=?", (datetime.now(self.timezone).date().isoformat(),now_iso(self.timezone),card_id)).rowcount == 1

    def restore_card(self, card_id: str) -> bool:
        with self.db.connect() as conn:
            return conn.execute("UPDATE cards SET cancelled_on=NULL,updated_at=? WHERE id=?", (now_iso(self.timezone), card_id)).rowcount == 1

    def ensure_fee_cycle(self, card_id: str, today: date):
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            card = conn.execute("SELECT fee_anchor_date FROM cards WHERE id=?", (card_id,)).fetchone()
            if not card or not card[0]:
                return None
            occurrence = next_annual_fee(date.fromisoformat(card[0]), today).isoformat()
            self._insert_fee_cycle(conn, card_id, occurrence)
            return conn.execute("SELECT * FROM fee_cycles WHERE card_id=? AND occurrence_date=?", (card_id, occurrence)).fetchone()

    @staticmethod
    def _insert_fee_cycle(conn, card_id: str, occurrence: str):
        # Retired cycles remain referenced by delivery history. Never reuse those IDs.
        conn.execute("""INSERT OR IGNORE INTO fee_cycles(id,card_id,occurrence_date,status)
          SELECT COALESCE(MAX(id),0)+1,?,?,'upcoming' FROM (
            SELECT id FROM fee_cycles UNION ALL
            SELECT CAST(entity_id AS INTEGER) FROM reminders WHERE entity_type='fee_cycle'
          )""", (card_id, occurrence))

    def cycles_by_card(self) -> dict[str, list]:
        """Every fee date of each active card, oldest first, with when a waiver was last requested."""
        grouped: dict[str, list] = {}
        with self.db.connect() as conn:
            for row in conn.execute("""SELECT f.*,(SELECT max(e.happened_on) FROM fee_events e WHERE e.cycle_id=f.id AND e.status='waiver_requested') asked_on
              FROM fee_cycles f JOIN cards c ON c.id=f.card_id WHERE c.cancelled_on IS NULL ORDER BY f.occurrence_date,f.id"""):
                grouped.setdefault(row["card_id"], []).append(row)
        return grouped

    def transition_fee(self, cycle_id: int, status: str, happened_on: date, note: str = "", idempotency_key: str | None = None, next_follow_up_on: date | None = None, amount=None):
        if status not in FEE_STATUSES:
            raise ValueError("Invalid fee status")
        key = idempotency_key or f"web:{cycle_id}:{status}:{happened_on.isoformat()}"
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cycle = conn.execute("SELECT * FROM fee_cycles WHERE id=?", (cycle_id,)).fetchone()
            if not cycle:
                raise KeyError("Fee cycle not found")
            if conn.execute("SELECT cancelled_on FROM cards WHERE id=?", (cycle['card_id'],)).fetchone()[0]:
                raise ValueError("Archived cards have no active fee actions")
            if conn.execute("SELECT 1 FROM fee_events WHERE idempotency_key=?",(key,)).fetchone(): return False
            if status not in FEE_TRANSITIONS[cycle["status"]]: raise ValueError(f"Cannot change a {cycle['status'].replace('_',' ')} fee to {status.replace('_',' ')}")
            amount_cents = None
            if amount not in (None, ""):
                amount_value = parse_money(amount)
                if amount_value < 0 or amount_value * 100 > _SQLITE_MAX_INTEGER:
                    raise ValueError("Fee amount must be a non-negative amount")
                amount_cents = int(amount_value * 100)
            estimated = False
            if status in {'paid', 'waived'} and amount_cents is None:
                estimated = cycle['charged_amount_cents'] is None
                amount_cents = cycle['charged_amount_cents'] if not estimated else conn.execute('SELECT annual_fee_cents FROM cards WHERE id=?', (cycle['card_id'],)).fetchone()[0]
            inserted = conn.execute("INSERT OR IGNORE INTO fee_events(cycle_id,status,happened_on,amount_cents,amount_estimated,note,idempotency_key) VALUES(?,?,?,?,?,?,?)", (cycle_id,status,happened_on.isoformat(),amount_cents,int(estimated),note,key)).rowcount
            if inserted:
                follow = next_follow_up_on
                if status == "waiver_requested" and follow is None:
                    follow = happened_on + timedelta(days=self.telegram_preferences()["waiver_repeat_days"])
                conn.execute("UPDATE fee_cycles SET status=?,charged_amount_cents=COALESCE(?,charged_amount_cents),next_follow_up_on=?,snoozed_until=NULL WHERE id=?", (status,amount_cents,follow.isoformat() if follow else None,cycle_id))
            return bool(inserted)

    def snooze_fee(self, cycle_id: int, until: date):
        """Hold this fee's reminders, then send one on that date even if the usual ones have all gone out."""
        day = until.isoformat()
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # A waiver keeps its own chain of follow-ups, so move the next one instead of adding another.
            conn.execute("UPDATE fee_cycles SET snoozed_until=?,next_follow_up_on=CASE WHEN status='waiver_requested' THEN ? ELSE next_follow_up_on END WHERE id=?", (day, day, cycle_id))
            if conn.execute("SELECT 1 FROM fee_cycles WHERE id=? AND status IN ('upcoming','charged')", (cycle_id,)).fetchone():
                conn.execute("""INSERT INTO reminders(kind,entity_type,entity_id,due_on,dedupe_key) VALUES('fee_snooze','fee_cycle',?,?,?)
                    ON CONFLICT(dedupe_key) DO UPDATE SET skipped_at=NULL,last_error=NULL WHERE sent_at IS NULL""", (str(cycle_id), day, f"snooze:{cycle_id}:{day}"))

    def record_points(self, account_name: str, balance: int, source: str, recorded_at: datetime | None = None, note: str = "", idempotency_key: str | None = None, cause: str | None = None):
        recorded_at = recorded_at or datetime.now(self.timezone)
        if recorded_at.tzinfo is None:
            recorded_at = recorded_at.replace(tzinfo=self.timezone)
        account_name = account_name.strip()
        if not account_name or len(account_name) > 200:
            raise ValueError("Points account name is required and must be reasonably sized")
        if not isinstance(balance, int) or isinstance(balance, bool) or not 0 <= balance <= _SQLITE_MAX_INTEGER:
            raise ValueError("Points balance must be a non-negative whole number")
        if not source or len(source) > 100:
            raise ValueError("Points source is invalid")
        account_name = "UOB UNI$" if account_name.casefold() in {"uni$", "uob uni$"} else account_name
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if idempotency_key:
                previous_entry = conn.execute("SELECT delta,classification FROM points_entries WHERE idempotency_key=?", (idempotency_key,)).fetchone()
                if previous_entry:
                    return {"inserted": False, "delta": previous_entry['delta'], "classification": previous_entry['classification']}
            pool_type="shared" if account_name == "UOB UNI$" else "generic"
            conn.execute("INSERT OR IGNORE INTO points_accounts(name,pool_type) VALUES(?,?)", (account_name,pool_type))
            if account_name == "UOB UNI$": conn.execute("UPDATE points_accounts SET pool_type='shared' WHERE name=?",(account_name,))
            account = conn.execute("SELECT id FROM points_accounts WHERE name=?", (account_name,)).fetchone()
            if conn.execute('SELECT archived_on FROM points_accounts WHERE id=?', (account[0],)).fetchone()[0]:
                raise ValueError('Restore this archived reward account before recording a balance')
            previous = conn.execute("SELECT balance FROM points_entries WHERE account_id=? ORDER BY julianday(recorded_at) DESC,id DESC LIMIT 1", (account[0],)).fetchone()
            previous_balance = previous[0] if previous else None
            classification = classify_points_delta(previous_balance, balance)
            delta = None if previous_balance is None else balance - previous_balance
            key = idempotency_key or f"web:{uuid.uuid4().hex}"
            allowed_causes = {None,"redemption","expiry","adjustment","unexplained","earning"}
            if cause not in allowed_causes: raise ValueError("Invalid points cause")
            inserted = conn.execute("INSERT OR IGNORE INTO points_entries(account_id,balance,delta,classification,cause,recorded_at,source,note,idempotency_key) VALUES(?,?,?,?,?,?,?,?,?)", (account[0],balance,delta,classification,cause,recorded_at.isoformat(timespec="seconds"),source,note,key)).rowcount
            return {"inserted": bool(inserted), "delta": delta, "classification": classification}

    def ensure_points_account(self, name: str, pool_type: str = "generic", card_ids: tuple[str, ...] = ()) -> int:
        """Create one reward pool. UNI$ is always one shared UOB-wide pool."""
        canonical = name.strip()
        if not canonical or len(canonical) > 200:
            raise ValueError("Points account name is required and must be reasonably sized")
        canonical = "UOB UNI$" if canonical.casefold() in {"uni$", "uob uni$"} else canonical
        if pool_type not in {"generic", "shared"}:
            raise ValueError("Invalid points pool type")
        effective_type = "shared" if canonical == "UOB UNI$" else pool_type
        with self.db.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO points_accounts(name,pool_type) VALUES(?,?)", (canonical,effective_type))
            account_id = conn.execute("SELECT id FROM points_accounts WHERE name=?", (canonical,)).fetchone()[0]
            for card_id in card_ids:
                conn.execute("INSERT OR IGNORE INTO card_points_accounts(card_id,account_id) VALUES(?,?)", (card_id,account_id))
            return account_id

    def points_dashboard(self, include_archived: bool = False):
        with self.db.connect() as conn:
            accounts = conn.execute("""SELECT a.*,e.balance,e.delta,e.classification,e.cause,e.recorded_at,(SELECT count(*) FROM card_points_accounts l WHERE l.account_id=a.id) linked_card_count FROM points_accounts a LEFT JOIN points_entries e ON e.id=(SELECT id FROM points_entries WHERE account_id=a.id ORDER BY julianday(recorded_at) DESC,id DESC LIMIT 1) WHERE (? OR a.archived_on IS NULL) ORDER BY a.name""", (include_archived,)).fetchall()
            history = conn.execute("SELECT e.*,a.name account_name,a.archived_on FROM points_entries e JOIN points_accounts a ON a.id=e.account_id ORDER BY julianday(recorded_at) DESC,e.id DESC LIMIT 100").fetchall()
            return accounts, history

    def accounts_by_card(self) -> dict[str, list]:
        """Active reward accounts linked to each card. A shared pool appears under every card in it."""
        grouped: dict[str, list] = {}
        accounts = {row["id"]: row for row in self.points_dashboard()[0]}
        with self.db.connect() as conn:
            for card_id, account_id in conn.execute("SELECT card_id,account_id FROM card_points_accounts ORDER BY account_id").fetchall():
                if account_id in accounts:
                    grouped.setdefault(card_id, []).append(accounts[account_id])
        return grouped

    def cards_by_account(self) -> dict[int, list]:
        """Active cards linked to each reward account."""
        grouped: dict[int, list] = {}
        with self.db.connect() as conn:
            for row in conn.execute("SELECT l.account_id,c.* FROM card_points_accounts l JOIN cards c ON c.id=l.card_id WHERE c.cancelled_on IS NULL ORDER BY c.bank,c.name").fetchall():
                grouped.setdefault(row["account_id"], []).append(row)
        return grouped

    def reward_account(self, account_id: int):
        accounts, _ = self.points_dashboard(include_archived=True)
        account = next((dict(row) for row in accounts if row['id'] == account_id), None)
        if not account:
            raise KeyError('Reward account not found')
        with self.db.connect() as conn:
            links = [row[0] for row in conn.execute('SELECT card_id FROM card_points_accounts WHERE account_id=?', (account_id,))]
            expiries = conn.execute('SELECT * FROM reward_expiries WHERE account_id=? ORDER BY resolution IS NOT NULL,expires_on,id', (account_id,)).fetchall()
        return {'account': account, 'linked_cards': links, 'expiries': expiries}

    def save_reward_account(self, account_id: int, name: str, pool_type: str, balance_check_days, reminders_enabled: bool, card_ids):
        name = name.strip()
        if not name or len(name) > 200:
            raise ValueError('Account name must contain 1 to 200 characters')
        name = 'UOB UNI$' if name.casefold() in {'uni$', 'uob uni$'} else name
        days = _optional_int(balance_check_days, 'Balance check interval', 1, 3650)
        if pool_type not in {'generic', 'shared'}:
            raise ValueError('Choose a valid account type')
        with self.db.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            account = conn.execute('SELECT * FROM points_accounts WHERE id=?', (account_id,)).fetchone()
            if not account:
                raise KeyError('Reward account not found')
            if account['archived_on']:
                raise ValueError('Restore this account before editing it')
            if account['name'] == 'UOB UNI$' and name != 'UOB UNI$':
                raise ValueError('Keep the UOB shared pool named UOB UNI$ to preserve import and bot matching')
            if conn.execute('SELECT 1 FROM points_accounts WHERE name=? AND id!=?', (name,account_id)).fetchone():
                raise ValueError('Another reward account already uses this name')
            card_ids = set(card_ids)
            if any(not conn.execute('SELECT 1 FROM cards WHERE id=?', (card_id,)).fetchone() for card_id in card_ids):
                raise ValueError('Select existing cards only')
            conn.execute('UPDATE points_accounts SET name=?,pool_type=?,balance_check_days=?,reminders_enabled=? WHERE id=?',
                         (name,'shared' if name == 'UOB UNI$' else pool_type,days,int(reminders_enabled),account_id))
            conn.execute('DELETE FROM card_points_accounts WHERE account_id=?', (account_id,))
            conn.executemany('INSERT INTO card_points_accounts(card_id,account_id) VALUES(?,?)', [(card_id,account_id) for card_id in card_ids])

    def archive_reward_account(self, account_id: int, archived: bool):
        with self.db.connect() as conn:
            changed = conn.execute('UPDATE points_accounts SET archived_on=? WHERE id=?', (datetime.now(self.timezone).date().isoformat() if archived else None,account_id)).rowcount
            if not changed:
                raise KeyError('Reward account not found')

    def save_reward_expiry(self, account_id: int, amount, expires_on: date, note: str = '', *, expiry_id: int | None = None, creation_key: str | None = None):
        quantity = _optional_int(amount, 'Expiring amount', 1, _SQLITE_MAX_INTEGER)
        if quantity is None:
            raise ValueError('Expiring amount is required')
        if not isinstance(expires_on, date) or len(note) > 1000:
            raise ValueError('Use a confirmed expiry date and a note of at most 1000 characters')
        if creation_key and not re.fullmatch(r'[a-f0-9]{32}', creation_key):
            raise ValueError('Invalid submission. Reload the form and try again')
        with self.db.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            account = conn.execute('SELECT archived_on FROM points_accounts WHERE id=?', (account_id,)).fetchone()
            if not account:
                raise KeyError('Reward account not found')
            if account[0]:
                raise ValueError('Restore this account before editing expiries')
            if not expiry_id and creation_key:
                existing = conn.execute('SELECT id,account_id FROM reward_expiries WHERE creation_key=?', (creation_key,)).fetchone()
                if existing:
                    if existing['account_id'] != account_id:
                        raise ValueError('This submission belongs to another account. Reload the form')
                    return existing[0]
            if expiry_id:
                existing = conn.execute('SELECT * FROM reward_expiries WHERE id=? AND account_id=?', (expiry_id,account_id)).fetchone()
                if not existing:
                    raise KeyError('Reward expiry not found')
                if existing['resolution']:
                    raise ValueError('Reopen this expiry before editing it')
                conn.execute('UPDATE reward_expiries SET amount=?,expires_on=?,note=? WHERE id=?', (quantity,expires_on.isoformat(),note,expiry_id))
            else:
                expiry_id = conn.execute('INSERT INTO reward_expiries(account_id,amount,expires_on,note,creation_key) VALUES(?,?,?,?,?)', (account_id,quantity,expires_on.isoformat(),note,creation_key)).lastrowid
            # A previously resolved/revised reminder may become applicable again.
            conn.execute("UPDATE reminders SET skipped_at=NULL,last_error=NULL WHERE entity_type='reward_expiry' AND entity_id=? AND sent_at IS NULL", (str(expiry_id),))
            return expiry_id

    def resolve_reward_expiry(self, account_id: int, expiry_id: int, resolution: str):
        if resolution not in {'redeemed', 'expired', 'corrected', 'reopen'}:
            raise ValueError('Choose a valid expiry outcome')
        with self.db.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            account = conn.execute('SELECT archived_on FROM points_accounts WHERE id=?', (account_id,)).fetchone()
            if not account:
                raise KeyError('Reward account not found')
            if account[0]:
                raise ValueError('Restore this account before updating expiries')
            changed = conn.execute('UPDATE reward_expiries SET resolution=?,resolved_on=? WHERE id=? AND account_id=?',
                                  (None if resolution == 'reopen' else resolution,None if resolution == 'reopen' else datetime.now(self.timezone).date().isoformat(),expiry_id,account_id)).rowcount
            if not changed:
                raise KeyError('Reward expiry not found')
            if resolution == 'reopen':
                conn.execute("UPDATE reminders SET skipped_at=NULL,last_error=NULL WHERE entity_type='reward_expiry' AND entity_id=? AND sent_at IS NULL", (str(expiry_id),))

    def pending_reward_expiries(self):
        with self.db.connect() as conn:
            return conn.execute('SELECT x.*,a.name account_name FROM reward_expiries x JOIN points_accounts a ON a.id=x.account_id WHERE x.resolution IS NULL AND a.archived_on IS NULL ORDER BY x.expires_on,x.id').fetchall()

    def fee_outcomes(self, year: int):
        with self.db.connect() as conn:
            rows = conn.execute("""SELECT f.id,f.card_id,f.occurrence_date,f.status,c.bank,c.name,
              CASE WHEN f.status IN ('paid','waived') THEN e.happened_on ELSE f.occurrence_date END report_date,
              CASE WHEN f.status IN ('paid','waived') THEN e.amount_cents ELSE COALESCE(f.charged_amount_cents,c.annual_fee_cents) END amount_cents,
              CASE WHEN f.status IN ('paid','waived') THEN e.amount_estimated ELSE f.charged_amount_cents IS NULL END amount_estimated
              FROM fee_cycles f JOIN cards c ON c.id=f.card_id
              LEFT JOIN fee_events e ON e.id=(SELECT id FROM fee_events WHERE cycle_id=f.id AND status IN ('paid','waived') ORDER BY happened_on DESC,id DESC LIMIT 1)
              WHERE (f.status IN ('paid','waived') AND substr(e.happened_on,1,4)=?)
                 OR (f.status NOT IN ('paid','waived') AND substr(f.occurrence_date,1,4)=? AND c.cancelled_on IS NULL
                     AND (c.annual_fee_cents>0 OR f.charged_amount_cents>0 OR f.status!='upcoming'))
              ORDER BY report_date DESC,f.id DESC""", (f'{year:04d}',f'{year:04d}')).fetchall()
            years = {int(row[0]) for row in conn.execute("SELECT DISTINCT substr(happened_on,1,4) FROM fee_events WHERE status IN ('paid','waived') UNION SELECT DISTINCT substr(occurrence_date,1,4) FROM fee_cycles")}
        totals = {key: 0 for key in ('paid','waived','unresolved')}
        for row in rows:
            totals[row['status'] if row['status'] in {'paid','waived'} else 'unresolved'] += row['amount_cents'] or 0
        return {'outcomes': rows, 'totals': totals, 'years': sorted(years | {year}, reverse=True),
                'estimated_count': sum(bool(row['amount_estimated']) for row in rows)}

    def resolve_points_import(self, import_id: int, account_name: str) -> None:
        with self.db.connect() as conn:
            candidate = conn.execute("SELECT * FROM unresolved_points_imports WHERE id=?", (import_id,)).fetchone()
        if not candidate:
            raise KeyError("Imported balance not found")
        if candidate['resolved_account_id'] is not None:
            return
        key = f'import-confirmation:{import_id}'
        self.record_points(account_name, candidate['balance'], 'legacy', idempotency_key=key,
                           note='Imported balance confirmed as current; original source retained')
        with self.db.connect() as conn:
            account_id = conn.execute("SELECT account_id FROM points_entries WHERE idempotency_key=?", (key,)).fetchone()[0]
            conn.execute("UPDATE unresolved_points_imports SET resolved_account_id=? WHERE id=?", (account_id,import_id))
            if candidate['card_id']:
                conn.execute("INSERT OR IGNORE INTO card_points_accounts(card_id,account_id) VALUES(?,?)", (candidate['card_id'],account_id))

    def telegram_preferences(self) -> dict:
        defaults = {
            "fee_lead_enabled": True,
            "fee_lead_days": (30, 14, 7),
            "waiver_enabled": True,
            "waiver_repeat_days": 7,
            "points_enabled": True,
            "points_stale_days": 31,
        }
        with self.db.connect() as conn:
            values = {row["key"]: row["value"] for row in conn.execute("SELECT key,value FROM app_state WHERE key LIKE 'telegram.settings.%'")}
        prefix = "telegram.settings."
        try:
            lead_days = tuple(sorted({int(value) for value in values.get(prefix + "fee_lead_days", "30,14,7").split(",")}, reverse=True))
            waiver_repeat_days = int(values.get(prefix + "waiver_repeat_days", defaults["waiver_repeat_days"]))
            points_stale_days = int(values.get(prefix + "points_stale_days", defaults["points_stale_days"]))
        except ValueError:
            lead_days = defaults["fee_lead_days"]
            waiver_repeat_days = defaults["waiver_repeat_days"]
            points_stale_days = defaults["points_stale_days"]
        return {
            "fee_lead_enabled": values.get(prefix + "fee_lead_enabled", "1") == "1",
            "fee_lead_days": lead_days or defaults["fee_lead_days"],
            "waiver_enabled": values.get(prefix + "waiver_enabled", "1") == "1",
            "waiver_repeat_days": waiver_repeat_days,
            "points_enabled": values.get(prefix + "points_enabled", "1") == "1",
            "points_stale_days": points_stale_days,
            "expiry_enabled": values.get(prefix + 'expiry_enabled', '1') == '1',
        }

    def save_telegram_preferences(self, values: dict) -> dict:
        allowed_lead_days = {7, 14, 30, 60}
        try:
            lead_days = tuple(sorted({int(value) for value in values.get("fee_lead_days", ())}, reverse=True))
            waiver_repeat_days = int(values.get("waiver_repeat_days", 7))
            points_stale_days = int(values.get("points_stale_days", 31))
        except (TypeError, ValueError) as exc:
            raise ValueError("Telegram reminder intervals must be whole numbers") from exc
        fee_lead_enabled = bool(values.get("fee_lead_enabled"))
        if not lead_days and not fee_lead_enabled:
            lead_days = (30, 14, 7)
        if not lead_days or not set(lead_days) <= allowed_lead_days:
            raise ValueError("Select at least one valid annual-fee reminder")
        if waiver_repeat_days not in {3, 7, 14, 30}:
            raise ValueError("Invalid waiver follow-up interval")
        if points_stale_days not in {14, 31, 60, 90}:
            raise ValueError("Invalid points reminder interval")
        stored = {
            "fee_lead_enabled": "1" if fee_lead_enabled else "0",
            "fee_lead_days": ",".join(str(day) for day in lead_days),
            "waiver_enabled": "1" if values.get("waiver_enabled") else "0",
            "waiver_repeat_days": str(waiver_repeat_days),
            "points_enabled": "1" if values.get("points_enabled") else "0",
            "points_stale_days": str(points_stale_days),
            "expiry_enabled": '1' if values.get('expiry_enabled', self.telegram_preferences()['expiry_enabled']) else '0',
        }
        with self.db.connect() as conn:
            for key, value in stored.items():
                conn.execute("INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (f"telegram.settings.{key}", value))
            # Preserve dedupe and recipient progress when preferences change.
        return self.telegram_preferences()

    def schedule_reminders(self, today: date, lead_days=None) -> int:
        preferences = self.telegram_preferences()
        lead_days = tuple(lead_days) if lead_days is not None else preferences["fee_lead_days"]
        made = 0
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if preferences["fee_lead_enabled"]:
                cards = conn.execute("SELECT id,fee_anchor_date FROM cards WHERE fee_anchor_date IS NOT NULL AND annual_fee_cents>0 AND cancelled_on IS NULL").fetchall()
                for card in cards:
                    occurrence = next_annual_fee(date.fromisoformat(card[1]), today)
                    self._insert_fee_cycle(conn, card[0], occurrence.isoformat())
                    cycle = conn.execute("SELECT id FROM fee_cycles WHERE card_id=? AND occurrence_date=?", (card[0], occurrence.isoformat())).fetchone()
                    for lead in lead_days:
                        due = occurrence - timedelta(days=lead)
                        key = f"fee:{cycle[0]}:lead:{lead}"
                        made += conn.execute("INSERT OR IGNORE INTO reminders(kind,entity_type,entity_id,due_on,dedupe_key) VALUES('fee_lead','fee_cycle',?,?,?)", (str(cycle[0]),due.isoformat(),key)).rowcount
                # Covers a snooze saved before snoozing sent its own reminder.
                made += conn.execute("""INSERT OR IGNORE INTO reminders(kind,entity_type,entity_id,due_on,dedupe_key)
                    SELECT 'fee_snooze','fee_cycle',f.id,f.snoozed_until,'snooze:'||f.id||':'||f.snoozed_until FROM fee_cycles f JOIN cards c ON c.id=f.card_id
                    WHERE c.cancelled_on IS NULL AND f.status IN ('upcoming','charged') AND f.snoozed_until>=?""", (today.isoformat(),)).rowcount
            if preferences["waiver_enabled"]:
                for cycle in conn.execute("SELECT f.id,f.next_follow_up_on FROM fee_cycles f JOIN cards c ON c.id=f.card_id WHERE c.cancelled_on IS NULL AND f.status='waiver_requested' AND f.next_follow_up_on IS NOT NULL"):
                    key = f"waiver:{cycle[0]}:{cycle[1]}"
                    made += conn.execute("INSERT OR IGNORE INTO reminders(kind,entity_type,entity_id,due_on,dedupe_key) VALUES('waiver_followup','fee_cycle',?,?,?)", (str(cycle[0]),cycle[1],key)).rowcount
            if preferences["points_enabled"]:
                for account in conn.execute("SELECT id,balance_check_days FROM points_accounts WHERE archived_on IS NULL AND reminders_enabled=1"):
                    latest = conn.execute("SELECT recorded_at FROM points_entries WHERE account_id=? ORDER BY julianday(recorded_at) DESC,id DESC LIMIT 1", (account[0],)).fetchone()
                    if latest:
                        recorded = datetime.fromisoformat(latest[0])
                        if recorded.tzinfo is None: recorded = recorded.replace(tzinfo=self.timezone)
                        due = recorded.astimezone(self.timezone).date() + timedelta(days=account['balance_check_days'] or preferences["points_stale_days"])
                        key = f"points:{account[0]}:{due.isoformat()}"
                        # Restoring an interval may make a skipped due date applicable again.
                        made += conn.execute("""INSERT INTO reminders(kind,entity_type,entity_id,due_on,dedupe_key)
                            VALUES('points_stale','points_account',?,?,?)
                            ON CONFLICT(dedupe_key) DO UPDATE SET skipped_at=NULL,last_error=NULL
                            WHERE sent_at IS NULL AND skipped_at IS NOT NULL""",
                            (str(account[0]),due.isoformat(),key)).rowcount
            if preferences['expiry_enabled']:
                for expiry in conn.execute('SELECT x.* FROM reward_expiries x JOIN points_accounts a ON a.id=x.account_id WHERE x.resolution IS NULL AND a.archived_on IS NULL AND a.reminders_enabled=1'):
                    for lead in (30,7,0):
                        due = date.fromordinal(max(1,date.fromisoformat(expiry['expires_on']).toordinal()-lead))
                        key = f"expiry:{expiry['id']}:{expiry['expires_on']}:{expiry['amount']}:lead:{lead}"
                        made += conn.execute("INSERT OR IGNORE INTO reminders(kind,entity_type,entity_id,due_on,dedupe_key) VALUES('reward_expiry','reward_expiry',?,?,?)", (str(expiry['id']),due.isoformat(),key)).rowcount
        return made

    @staticmethod
    def _enabled_reminders(rows, preferences):
        enabled = {"fee_lead": preferences["fee_lead_enabled"], "fee_snooze": preferences["fee_lead_enabled"], "waiver_followup": preferences["waiver_enabled"], "points_stale": preferences["points_enabled"], 'reward_expiry': preferences['expiry_enabled']}
        return [row for row in rows if enabled.get(row["kind"]) and
                (row["kind"] != "fee_lead" or int(row["dedupe_key"].rsplit(":", 1)[-1]) in preferences["fee_lead_days"])]

    def _reminder_message(self, conn, row, preferences, today: date):
        """Return the current message and a skip reason. Paused rows get neither."""
        if row["entity_type"] == "fee_cycle":
            item = conn.execute("SELECT c.cancelled_on,c.bank,c.name,c.fee_anchor_date,c.annual_fee_cents,f.occurrence_date,f.status,f.next_follow_up_on,f.snoozed_until FROM fee_cycles f JOIN cards c ON c.id=f.card_id WHERE f.id=?",(row["entity_id"],)).fetchone()
            if item and item["cancelled_on"]:
                return None, None
            valid = item and item['status'] not in {'paid','waived'}
            if valid and row['kind'] == 'fee_lead':
                valid = (item['status'] == 'upcoming' and item['fee_anchor_date'] and item['annual_fee_cents'] > 0
                         and annual_occurrence(date.fromisoformat(item['fee_anchor_date']), date.fromisoformat(item['occurrence_date']).year).isoformat() == item['occurrence_date']
                         and int(row['dedupe_key'].rsplit(':',1)[-1]) in preferences['fee_lead_days'])
            if valid and row['kind'] == 'fee_snooze':
                valid = item['status'] in {'upcoming', 'charged'} and item['snoozed_until'] == row['due_on']
            if valid and row['kind'] == 'waiver_followup':
                valid = item['status'] == 'waiver_requested' and item['next_follow_up_on'] == row['due_on']
            if not valid:
                return None, 'no longer applicable'
            # due_on is when to send the prompt. Name the fee date as the deadline instead.
            fee_date = display_date(item['occurrence_date'])
            if row["kind"] == "waiver_followup":
                message = f"{item['bank']} {item['name']}: follow up on your waiver request (fee date {fee_date})"
            elif item['status'] == 'charged':
                message = f"{item['bank']} {item['name']}: the fee dated {fee_date} is on your bill. Ask for a waiver, or record it once you have paid."
            elif item['occurrence_date'] < today.isoformat():
                message = f"{item['bank']} {item['name']}: annual fee date was {fee_date}. Check your bill, then record what happened."
            else:
                message = f"{item['bank']} {item['name']}: annual fee date is {fee_date}. Review the fee or request a waiver."
        elif row['entity_type'] == 'reward_expiry':
            item = conn.execute('SELECT x.*,a.name,a.archived_on,a.reminders_enabled FROM reward_expiries x JOIN points_accounts a ON a.id=x.account_id WHERE x.id=?', (row['entity_id'],)).fetchone()
            if item and (item['archived_on'] or not item['reminders_enabled']):
                return None, None
            prefix = f"expiry:{item['id']}:{item['expires_on']}:{item['amount']}:lead:" if item else ''
            if not item or item['resolution'] or not row['dedupe_key'].startswith(prefix):
                return None, 'expiry no longer applicable'
            message = f"{item['name']}: {item['amount']:,} rewards expire on {display_date(item['expires_on'])}. Record whether you used them. Your saved balance stays the same until you update it."
        else:
            item = conn.execute("SELECT a.name,a.archived_on,a.reminders_enabled,a.balance_check_days,e.recorded_at FROM points_accounts a JOIN points_entries e ON e.id=(SELECT id FROM points_entries WHERE account_id=a.id ORDER BY julianday(recorded_at) DESC,id DESC LIMIT 1) WHERE a.id=?",(row["entity_id"],)).fetchone()
            if item and (item['archived_on'] or not item['reminders_enabled']):
                return None, None
            recorded = datetime.fromisoformat(item['recorded_at']) if item else None
            if recorded and recorded.tzinfo is None: recorded = recorded.replace(tzinfo=self.timezone)
            due = recorded.astimezone(self.timezone).date() + timedelta(days=item['balance_check_days'] or preferences['points_stale_days']) if recorded else None
            if not due or due.isoformat() != row['due_on']:
                return None, 'balance already updated'
            message = f"{item['name']}: balance check due {display_date(row['due_on'])}"
        return message, None

    def notification_queue(self, preferences):
        """Read-only preview. Keep paused and superseded facts out of the schedule."""
        queue = []
        today = datetime.now(self.timezone).date()
        seen = set()
        with self.db.connect() as conn:
            rows = conn.execute("""SELECT r.*, max(r.due_on, coalesce(f.snoozed_until, '')) scheduled_on
                FROM reminders r LEFT JOIN fee_cycles f ON r.entity_type='fee_cycle' AND f.id=CAST(r.entity_id AS INTEGER)
                WHERE r.sent_at IS NULL AND r.skipped_at IS NULL
                ORDER BY scheduled_on DESC, r.due_on DESC, r.id DESC""")
            for row in self._enabled_reminders(rows, preferences):
                message, _ = self._reminder_message(conn, row, preferences, today)
                if not message:
                    continue
                if row['kind'] in self.ONE_AT_A_TIME:
                    # Missed thresholds and leads deferred to the same snooze date collapse.
                    key = (row['entity_type'], row['entity_id'], max(today.isoformat(), row['scheduled_on']))
                    if key in seen or self._later_threshold_sent(conn, row):
                        continue
                    seen.add(key)
                queue.append(dict(row, message=message))
        return queue[::-1]

    # Only the latest of these goes out for one fee or expiry, however many are due.
    ONE_AT_A_TIME = {'fee_lead', 'fee_snooze', 'reward_expiry'}

    @staticmethod
    def _later_threshold_sent(conn, row):
        if row['kind'] == 'fee_lead' and conn.execute("""SELECT 1 FROM reminders WHERE kind='fee_snooze' AND entity_id=?
            AND due_on>=? AND sent_at IS NOT NULL""", (row['entity_id'], row['due_on'])).fetchone():
            return True
        prefix = row['dedupe_key'].rsplit(':', 1)[0] + ':%'
        return conn.execute("""SELECT 1 FROM reminders WHERE kind=? AND entity_id=? AND due_on>?
            AND sent_at IS NOT NULL AND dedupe_key LIKE ?""",
            (row['kind'], row['entity_id'], row['due_on'], prefix)).fetchone()

    def deliver_due(self, today: date, send: Callable[[str], None], *, send_reminder=None) -> int:
        preferences = self.telegram_preferences()
        sent = 0
        with self.db.connect() as conn:
            rows = conn.execute("""SELECT r.* FROM reminders r LEFT JOIN fee_cycles f ON r.entity_type='fee_cycle' AND f.id=CAST(r.entity_id AS INTEGER) LEFT JOIN cards c ON f.card_id=c.id
              WHERE r.sent_at IS NULL AND r.skipped_at IS NULL AND r.due_on<=? AND (r.next_attempt_at IS NULL OR r.next_attempt_at<=?) AND (r.entity_type!='fee_cycle' OR c.cancelled_on IS NULL) AND (f.snoozed_until IS NULL OR f.snoozed_until<=? OR r.entity_type!='fee_cycle') ORDER BY r.due_on,r.id""", (today.isoformat(),now_iso(self.timezone),today.isoformat())).fetchall()
        rows = self._enabled_reminders(rows, preferences)
        eligible = []
        with self.db.connect() as conn:
            for row in rows:
                if row['kind'] == 'reward_expiry':
                    item = conn.execute('SELECT x.*,a.archived_on,a.reminders_enabled FROM reward_expiries x JOIN points_accounts a ON a.id=x.account_id WHERE x.id=?', (row['entity_id'],)).fetchone()
                    if item and (item['archived_on'] or not item['reminders_enabled']):
                        continue
                    prefix = f"expiry:{item['id']}:{item['expires_on']}:{item['amount']}:lead:" if item else ''
                    if not item or item['resolution'] or not row['dedupe_key'].startswith(prefix):
                        conn.execute("UPDATE reminders SET skipped_at=?,last_error='expiry no longer applicable' WHERE id=?", (now_iso(self.timezone),row['id']))
                        continue
                if row['kind'] == 'fee_snooze':
                    # A snooze that no longer applies must not hide a reminder that does.
                    message, reason = self._reminder_message(conn, row, preferences, today)
                    if not message:
                        if reason: conn.execute("UPDATE reminders SET skipped_at=?,last_error=? WHERE id=?", (now_iso(self.timezone),reason,row['id']))
                        continue
                eligible.append(row)
        rows = eligible
        latest_lead = {}
        for row in rows:
            if row['kind'] in self.ONE_AT_A_TIME: latest_lead[(row['entity_type'],row['entity_id'])] = row['id']
        with self.db.connect() as conn:
            for row in rows:
                key = (row['entity_type'],row['entity_id'])
                later_sent = row['kind'] in self.ONE_AT_A_TIME and self._later_threshold_sent(conn, row)
                if row['kind'] in self.ONE_AT_A_TIME and (latest_lead[key] != row['id'] or later_sent):
                    conn.execute("UPDATE reminders SET skipped_at=?,last_error='superseded by later threshold' WHERE id=?",(now_iso(self.timezone),row["id"]))
                    if latest_lead[key] == row['id']: latest_lead[key] = None
        rows = [row for row in rows if row['kind'] not in self.ONE_AT_A_TIME or latest_lead[(row['entity_type'],row['entity_id'])] == row['id']]
        for row in rows:
            try:
                with self.db.connect() as conn:
                    message, reason = self._reminder_message(conn, row, preferences, today)
                    if reason:
                        conn.execute("UPDATE reminders SET skipped_at=?,last_error=? WHERE id=?", (now_iso(self.timezone), reason, row["id"]))
                    if not message:
                        continue
                if send_reminder:
                    send_reminder(row['id'], message)
                else:
                    send(message)
                with self.db.connect() as conn:
                    conn.execute("UPDATE reminders SET sent_at=?,attempts=attempts+1,last_error=NULL,next_attempt_at=NULL WHERE id=?", (now_iso(self.timezone),row["id"]))
                    if row["kind"] == "waiver_followup":
                        cycle = conn.execute("SELECT status FROM fee_cycles WHERE id=?", (row["entity_id"],)).fetchone()
                        if cycle and cycle[0] == "waiver_requested":
                            next_due = today + timedelta(days=preferences["waiver_repeat_days"])
                            conn.execute("UPDATE fee_cycles SET next_follow_up_on=? WHERE id=?", (next_due.isoformat(),row["entity_id"]))
                            conn.execute("INSERT OR IGNORE INTO reminders(kind,entity_type,entity_id,due_on,dedupe_key) VALUES('waiver_followup','fee_cycle',?,?,?)", (row["entity_id"],next_due.isoformat(),f"waiver:{row['entity_id']}:{next_due.isoformat()}"))
                sent += 1
            except Exception as exc:
                delay = max(60 * min(60, 2 ** min(row["attempts"], 6)), getattr(exc, 'retry_after', None) or 0)
                retry = datetime.now(self.timezone) + timedelta(seconds=delay)
                with self.db.connect() as conn:
                    conn.execute("UPDATE reminders SET attempts=attempts+1,last_error=?,next_attempt_at=? WHERE id=?", (safe_delivery_error(exc),retry.isoformat(timespec="seconds"),row["id"]))
        return sent


def import_legacy(db: Database, cards_file: Path | None, tags_file: Path | None, source_images: Path | None, target_images: Path) -> dict[str, int]:
    counts = {"cards": 0, "tags": 0, "images": 0, "spend": 0, "points": 0, "skipped": 0}
    tracker = Tracker(db)
    if source_images and source_images.is_dir():
        source_root,target_root=source_images.resolve(),target_images.resolve(); target_root.mkdir(parents=True,exist_ok=True)
        for source in source_root.iterdir():
            if source.is_file() and source.suffix.lower() in {".png",".jpg",".jpeg",".webp"} and source_root in source.resolve().parents:
                target=(target_root/source.name).resolve()
                if target_root in target.parents and not target.exists(): shutil.copy2(source,target); counts["images"] += 1
    if tags_file and tags_file.is_file():
        digest = hashlib.sha256(tags_file.read_bytes()).hexdigest()
        with db.connect() as conn:
            if conn.execute("SELECT 1 FROM import_runs WHERE source_type='tags' AND source_key=? AND source_hash=?", (tags_file.name,digest)).fetchone():
                counts["skipped"] += 1
            else:
                for tag in json.loads(tags_file.read_text(encoding="utf-8")):
                    counts["tags"] += conn.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (str(tag).strip(),)).rowcount
                conn.execute("INSERT INTO import_runs(source_type,source_key,source_hash) VALUES('tags',?,?)", (tags_file.name,digest))
    if not cards_file or not cards_file.is_file():
        return counts
    digest = hashlib.sha256(cards_file.read_bytes()).hexdigest()
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM import_runs WHERE source_type='cards' AND source_key=? AND source_hash=?", (cards_file.name,digest)).fetchone():
            counts["skipped"] += 1
            return counts
    with cards_file.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            expiry = (row.get("Card Expiry (MM/YY)") or "").split("/")
            exact_anchor = row.get("Annual Fee Date") or None
            month_name = row.get("Month of Annual Fee") or ""
            fee_month = date.fromisoformat(exact_anchor).month if exact_anchor else ({m: i for i,m in enumerate(("","January","February","March","April","May","June","July","August","September","October","November","December"))}.get(month_name) or None)
            values = {"bank": row.get("Bank") or "Unknown", "name": row.get("Card Name") or "Unnamed", "annual_fee": row.get("Annual Fee") or 0, "fee_anchor_date": exact_anchor, "fee_month": fee_month, "expiry_month": int(expiry[0]) if len(expiry)==2 and expiry[0].isdigit() else None, "expiry_year": 2000+int(expiry[1]) if len(expiry)==2 and expiry[1].isdigit() else None, "image_filename": row.get("Image Filename") or None, "notes": row.get("Notes") or "", "last4": row.get("Last 4 Digits") or None, "cancelled_on": row.get("Cancellation Date") or None, "tags": row.get("Tags") or ""}
            legacy_id = row.get("Card ID") or uuid.uuid4().hex
            card_id = legacy_id
            with db.connect() as conn:
                collision = conn.execute("SELECT legacy_source_key FROM cards WHERE id=?", (card_id,)).fetchone()
            expected_source = f"{cards_file.name}:{legacy_id}"
            if collision and collision[0] != expected_source:
                card_id = uuid.uuid5(uuid.NAMESPACE_URL, f"{cards_file.resolve()}:{legacy_id}").hex
            tracker.save_card(values, card_id)
            with db.connect() as conn:
                conn.execute("UPDATE cards SET legacy_source_key=? WHERE id=?", (expected_source,card_id))
                if row.get("Bonus Offer") or row.get("Min Spend"):
                    conn.execute("INSERT OR IGNORE INTO welcome_bonuses(card_id,offer,min_spend_cents,deadline,status,current_spend_cents) VALUES(?,?,?,?,?,?)", (card_id,row.get("Bonus Offer") or "",int(parse_money(row.get("Min Spend"))*100),row.get("Min Spend Deadline") or None,(row.get("Bonus Status") or "not_started").lower().replace(" ","_"),int(parse_money(row.get("Current Spend"))*100)))
                balance_text = row.get("Points Balance") or ""
                unit = (row.get("Points Unit") or "").strip()
                if balance_text.strip() and unit:
                    try:
                        balance = int(float(balance_text.replace(",", "")))
                    except ValueError:
                        balance = None
                    if balance is not None:
                        # Legacy values were stored per card. Shared pools such as UNI$
                        # can conflict, so preserve every candidate for explicit review.
                        source_key = f"{cards_file.name}:{card_id}:points"
                        provenance = json.dumps({"source_file": cards_file.name, "row_card_id": card_id}, separators=(",", ":"))
                        conn.execute("INSERT OR IGNORE INTO unresolved_points_imports(source_key,card_id,account_hint,balance,recorded_at,provenance) VALUES(?,?,?,?,?,?)", (source_key,card_id,unit,balance,row.get("Points Updated") or None,provenance))
            counts["cards"] += 1
            image_name = values["image_filename"]
            if image_name and source_images:
                source_root, target_root = source_images.resolve(), target_images.resolve()
                source = (source_root / Path(image_name).name).resolve()
                if source.is_file() and source_root in source.parents:
                    target_root.mkdir(parents=True, exist_ok=True)
                    target = (target_root / source.name).resolve()
                    if target_root in target.parents and not target.exists():
                        shutil.copy2(source, target); counts["images"] += 1
    with db.connect() as conn:
        conn.execute("INSERT INTO import_runs(source_type,source_key,source_hash) VALUES('cards',?,?)", (cards_file.name,digest))
    for log_type, filename in (("spend_log","spend_log.csv"),("points_log","points_log.csv")):
        log_path = cards_file.parent / filename
        if not log_path.is_file(): continue
        log_hash = hashlib.sha256(log_path.read_bytes()).hexdigest()
        with db.connect() as conn:
            if conn.execute("SELECT 1 FROM import_runs WHERE source_type=? AND source_key=? AND source_hash=?", (log_type,filename,log_hash)).fetchone():
                counts["skipped"] += 1; continue
        with log_path.open(newline="",encoding="utf-8-sig") as handle:
            for index,row in enumerate(csv.DictReader(handle),start=2):
                legacy_card = row.get("Card ID") or ""
                with db.connect() as conn:
                    expected_card_source = f"{cards_file.name}:{legacy_card}"
                    card = conn.execute("SELECT id FROM cards WHERE legacy_source_key=?", (expected_card_source,)).fetchone()
                    if not card:
                        card = conn.execute("SELECT id FROM cards WHERE id=?", (legacy_card,)).fetchone()
                    if not card: continue
                    row_key = f"{filename}:{index}:{hashlib.sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()}"
                    if log_type == "spend_log":
                        try: cents=int(parse_money(row.get("Amount"))*100)
                        except ValueError: continue
                        spent_on=(row.get("Timestamp") or "")[:10]
                        if not spent_on: continue
                        counts["spend"] += conn.execute("INSERT OR IGNORE INTO spend_entries(card_id,amount_cents,spent_on,note,legacy_source_key) VALUES(?,?,?,?,?)",(card[0],cents,spent_on,f"Legacy {row.get('Source') or 'unknown'}",row_key)).rowcount
                    else:
                        try: balance=int(float((row.get("New Balance") or "").replace(",","")))
                        except ValueError: continue
                        provenance=json.dumps({"source_file":filename,"row":index,"row_card_id":legacy_card},separators=(",",":"))
                        counts["points"] += conn.execute("INSERT OR IGNORE INTO unresolved_points_imports(source_key,card_id,account_hint,balance,recorded_at,provenance) VALUES(?,?,?,?,?,?)",(row_key,card[0],row.get("Card") or "Legacy reward balance",balance,row.get("Timestamp") or None,provenance)).rowcount
        with db.connect() as conn:
            conn.execute("INSERT INTO import_runs(source_type,source_key,source_hash) VALUES(?,?,?)",(log_type,filename,log_hash))
    return counts
