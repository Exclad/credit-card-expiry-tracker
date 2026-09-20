from __future__ import annotations

import threading
import time
import uuid

from .db import Database


class BackgroundLease:
    """Renewable cross-process lease stored in SQLite."""

    def __init__(self, db: Database, *, ttl_seconds: float = 60, renew_seconds: float = 20):
        self.db = db
        self.ttl_seconds = ttl_seconds
        self.renew_seconds = renew_seconds
        self.owner = uuid.uuid4().hex
        self.held = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def acquire(self) -> bool:
        now = time.time()
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT value FROM app_state WHERE key='background_lease'").fetchone()
            if row:
                try:
                    current, expires = row[0].split("|", 1)
                    active = float(expires) > now
                except (AttributeError, TypeError, ValueError):
                    current, active = "", False
                if current != self.owner and active:
                    return False
            conn.execute(
                "INSERT INTO app_state(key,value) VALUES('background_lease',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (f"{self.owner}|{now + self.ttl_seconds}",),
            )
        self.held = True
        return True

    def renew(self) -> bool:
        with self.db.connect() as conn:
            updated = conn.execute(
                "UPDATE app_state SET value=? WHERE key='background_lease' AND value LIKE ?",
                (f"{self.owner}|{time.time() + self.ttl_seconds}", f"{self.owner}|%"),
            ).rowcount
        self.held = updated == 1
        return self.held

    def start(self) -> bool:
        if not self.acquire():
            return False
        self._thread = threading.Thread(target=self._heartbeat, name="background-lease", daemon=True)
        self._thread.start()
        return True

    def _heartbeat(self) -> None:
        while not self._stop.wait(self.renew_seconds):
            try:
                if not self.renew():
                    return
            except Exception:
                self.held = False
                return

    def release(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=self.renew_seconds + 1)
        with self.db.connect() as conn:
            conn.execute(
                "DELETE FROM app_state WHERE key='background_lease' AND value LIKE ?",
                (f"{self.owner}|%",),
            )
        self.held = False

    def __enter__(self):
        return self if self.start() else None

    def __exit__(self, _exc_type, _exc, _traceback):
        self.release()
