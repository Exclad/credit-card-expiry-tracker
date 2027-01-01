from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

SCHEMA_VERSION = 4

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS cards(
 id TEXT PRIMARY KEY, bank TEXT NOT NULL, name TEXT NOT NULL, annual_fee_cents INTEGER NOT NULL DEFAULT 0,
 fee_anchor_date TEXT, fee_month INTEGER CHECK(fee_month BETWEEN 1 AND 12), expiry_month INTEGER, expiry_year INTEGER,
 image_filename TEXT, notes TEXT NOT NULL DEFAULT '', last4 TEXT, cancelled_on TEXT, created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL, legacy_source_key TEXT UNIQUE, creation_key TEXT
);
CREATE TABLE IF NOT EXISTS tags(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS card_tags(card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE, tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE, PRIMARY KEY(card_id,tag_id));
CREATE TABLE IF NOT EXISTS fee_cycles(
 id INTEGER PRIMARY KEY, card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE, occurrence_date TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('upcoming','charged','waiver_requested','waived','paid')),
 charged_amount_cents INTEGER, next_follow_up_on TEXT, snoozed_until TEXT, UNIQUE(card_id, occurrence_date)
);
CREATE TABLE IF NOT EXISTS fee_events(
 id INTEGER PRIMARY KEY, cycle_id INTEGER NOT NULL REFERENCES fee_cycles(id) ON DELETE CASCADE,
 status TEXT NOT NULL, happened_on TEXT NOT NULL, amount_cents INTEGER, note TEXT NOT NULL DEFAULT '', idempotency_key TEXT UNIQUE, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS points_accounts(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, pool_type TEXT NOT NULL DEFAULT 'generic', stale_after_days INTEGER NOT NULL DEFAULT 31);
CREATE TABLE IF NOT EXISTS card_points_accounts(card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE, account_id INTEGER NOT NULL REFERENCES points_accounts(id) ON DELETE CASCADE, PRIMARY KEY(card_id,account_id));
CREATE TABLE IF NOT EXISTS unresolved_points_imports(
 id INTEGER PRIMARY KEY, source_key TEXT NOT NULL UNIQUE, card_id TEXT REFERENCES cards(id) ON DELETE SET NULL,
 account_hint TEXT NOT NULL, balance INTEGER NOT NULL, recorded_at TEXT, provenance TEXT NOT NULL, resolved_account_id INTEGER REFERENCES points_accounts(id)
);
CREATE TABLE IF NOT EXISTS points_entries(
 id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES points_accounts(id) ON DELETE CASCADE,
 balance INTEGER NOT NULL CHECK(balance >= 0), delta INTEGER, classification TEXT NOT NULL, cause TEXT,
 recorded_at TEXT NOT NULL, source TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', idempotency_key TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS welcome_bonuses(
 id INTEGER PRIMARY KEY, card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE, offer TEXT NOT NULL DEFAULT '',
 min_spend_cents INTEGER NOT NULL DEFAULT 0, deadline TEXT, status TEXT NOT NULL DEFAULT 'not_started', current_spend_cents INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS spend_entries(id INTEGER PRIMARY KEY, card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE, amount_cents INTEGER NOT NULL, spent_on TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', legacy_source_key TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS reminders(
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, due_on TEXT NOT NULL,
 dedupe_key TEXT NOT NULL UNIQUE, sent_at TEXT, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, next_attempt_at TEXT, skipped_at TEXT
);
CREATE TABLE IF NOT EXISTS reward_expiries(
 id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES points_accounts(id),
 amount INTEGER NOT NULL CHECK(amount > 0), expires_on TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
 resolution TEXT, resolved_on TEXT, creation_key TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS reminder_deliveries(
 reminder_id INTEGER NOT NULL REFERENCES reminders(id) ON DELETE CASCADE,
 recipient TEXT NOT NULL, PRIMARY KEY(reminder_id,recipient)
);
CREATE TABLE IF NOT EXISTS import_runs(source_type TEXT NOT NULL, source_key TEXT NOT NULL, source_hash TEXT NOT NULL, imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(source_type, source_key, source_hash));
CREATE TABLE IF NOT EXISTS app_state(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_fee_events_cycle ON fee_events(cycle_id,happened_on);
CREATE INDEX IF NOT EXISTS idx_points_entries_account ON points_entries(account_id,recorded_at);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(sent_at,due_on,next_attempt_at);
"""


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def migrate(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            additions={"cards":{"creation_key":"TEXT"},"fee_cycles":{"charged_amount_cents":"INTEGER"},"fee_events":{"amount_cents":"INTEGER", "amount_estimated":"INTEGER NOT NULL DEFAULT 0"},"points_entries":{"cause":"TEXT"},"spend_entries":{"legacy_source_key":"TEXT"},"reminders":{"skipped_at":"TEXT"},
                       "points_accounts":{"archived_on":"TEXT", "balance_check_days":"INTEGER", "reminders_enabled":"INTEGER NOT NULL DEFAULT 1"}}
            for table,columns in additions.items():
                existing={row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
                for name,kind in columns.items():
                    if name not in existing: conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_spend_legacy_source ON spend_entries(legacy_source_key) WHERE legacy_source_key IS NOT NULL")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_cards_creation_key ON cards(creation_key) WHERE creation_key IS NOT NULL")
            conn.execute("UPDATE points_accounts SET pool_type='shared' WHERE name='UOB UNI$' COLLATE NOCASE")
            conn.execute("UPDATE reminders SET skipped_at=sent_at,sent_at=NULL WHERE last_error='superseded by later threshold' AND skipped_at IS NULL")
            # Snapshot unknown historical outcomes once, clearly marked as estimates.
            conn.execute("""UPDATE fee_events SET amount_estimated=1,amount_cents=COALESCE(
              (SELECT COALESCE(f.charged_amount_cents,c.annual_fee_cents) FROM fee_cycles f JOIN cards c ON c.id=f.card_id WHERE f.id=fee_events.cycle_id),0)
              WHERE status IN ('paid','waived') AND amount_cents IS NULL""")
            conn.execute("INSERT OR IGNORE INTO schema_migrations(version) VALUES (?)", (SCHEMA_VERSION,))

    def backup(self, destination: Path) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        # sqlite3's own context manager leaves the file open, and Windows cannot delete an open file.
        with self.connect() as source, closing(sqlite3.connect(destination)) as target:
            source.backup(target)
        return destination
