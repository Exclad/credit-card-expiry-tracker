from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo


# Artwork shipped with the source checkout. Container images do not include it.
BUNDLED_IMAGE_DIR = Path(__file__).resolve().parents[1] / "card_images"


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    card_image_dir: Path
    legacy_cards_file: Path | None
    legacy_tags_file: Path | None
    telegram_bot_token: str | None
    telegram_chat_ids: frozenset[str]
    telegram_webhook_secret: str | None
    app_base_url: str
    timezone: ZoneInfo
    currency: str
    cookie_secure: bool
    start_background_jobs: bool
    bundled_image_dir: Path | None = None

    @property
    def database_path(self) -> Path:
        return self.data_dir / "tracker.db"


def load_settings() -> Settings:
    data = Path(os.getenv("DATA_DIR", "data")).resolve()
    images = Path(os.getenv("CARD_IMAGE_DIR", str(data / "card_images"))).resolve()
    cards = os.getenv("LEGACY_CARDS_FILE")
    tags = os.getenv("LEGACY_TAGS_FILE")
    tz_name = os.getenv("APP_TIMEZONE", "Asia/Singapore")
    return Settings(
        data_dir=data,
        card_image_dir=images,
        legacy_cards_file=Path(cards).resolve() if cards else None,
        legacy_tags_file=Path(tags).resolve() if tags else None,
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or None,
        telegram_chat_ids=frozenset(x.strip() for x in os.getenv("TELEGRAM_CHAT_ID", "").split(",") if x.strip()),
        telegram_webhook_secret=os.getenv("TELEGRAM_WEBHOOK_SECRET") or None,
        app_base_url=os.getenv("APP_BASE_URL", "http://127.0.0.1:12012").rstrip("/"),
        timezone=ZoneInfo(tz_name),
        currency=os.getenv("APP_CURRENCY", "SGD"),
        cookie_secure=_bool("COOKIE_SECURE"),
        start_background_jobs=_bool("START_BACKGROUND_JOBS"),
        bundled_image_dir=BUNDLED_IMAGE_DIR if BUNDLED_IMAGE_DIR.is_dir() else None,
    )
