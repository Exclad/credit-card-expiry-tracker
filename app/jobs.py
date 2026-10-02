from datetime import datetime

from .config import load_settings
from .db import Database
from .lease import BackgroundLease
from .services import Tracker
from .telegram import TelegramClient


def run_once() -> int:
    cfg = load_settings(); db = Database(cfg.database_path); db.migrate()
    tracker = Tracker(db, cfg.timezone); today = datetime.now(cfg.timezone).date()
    with BackgroundLease(db) as lease:
        if lease is None:
            return 0
        tracker.schedule_reminders(today)
        if not cfg.telegram_bot_token or not cfg.telegram_chat_ids:
            return 0
        client = TelegramClient(cfg.telegram_bot_token, cfg.telegram_chat_ids)
        return tracker.deliver_due(today, lambda text: None, send_reminder=lambda reminder_id, text: client.send_reminder(db, reminder_id, text))


if __name__ == "__main__":
    print(f"sent={run_once()}")
