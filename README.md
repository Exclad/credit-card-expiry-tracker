# Card Ledger

Card Ledger is a small server-rendered FastAPI app for tracking cards, annual fees, waiver follow-ups, reminders, and reward balances. It stores its working database in SQLite.

## Run locally

From a fresh clone on Windows PowerShell:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8652
```

Open <http://127.0.0.1:8652>. The default `DATA_DIR` is `./data`. Copy `.env.example` to `.env` only when you need to override settings. The header includes a Light mode/Dark mode toggle; the preference is saved in the browser. Telegram polling/reminders are opt-in with `START_BACKGROUND_JOBS=true`; one renewable SQLite lease coordinates workers sharing a database. A process crash after Telegram accepts a message but before completion is recorded can cause that message to be retried. The app has no login, so keep it on loopback or put it behind an authenticated reverse proxy.

Run the tests with:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## Docker Compose

For deployment from a Forgejo repository with Komodo, see [`komodo.md`](komodo.md).

Docker is not required for local Python development. To run the container, first create the private environment file required by Compose:

```powershell
Copy-Item .env.example .env
docker compose up --build -d
```

The default mapping is `127.0.0.1:8652:8000`, so the service is reachable only from the Docker host. Keep that binding when a reverse proxy runs on the same host. Change it to `8652:8000` only when trusted LAN access is intended. Set `APP_BASE_URL` to the externally visible HTTPS URL and `COOKIE_SECURE=true` behind HTTPS. There is no built-in user authentication.

The named `tracker-data` volume stores `tracker.db` and `card_images`. Keep the same Compose project/Stack name and volume when redeploying. Back up both the database and image directory before upgrades or migration; a container replacement does not remove the named volume, but deleting or renaming the volume can lose data.

The `legacy-import` directory is mounted read-only at `/import`. It may contain `my_cards.csv`, `my_tags.json`, optional `card_images`, `spend_log.csv`, and `points_log.csv`. The Compose file points the legacy variables at `/import/my_cards.csv` and `/import/my_tags.json`; missing files are ignored. Import runs at startup and is hash-idempotent.

## Migrating the old CSV tracker

Before importing, make an independent copy of the old CSV files and image directory. Keep the originals unchanged until the imported cards, fees, and images have been checked. Import is additive to the SQLite database; it does not replace an existing database. Imported month-only annual-fee values remain approximate until an exact date is confirmed, and ambiguous shared reward balances remain unresolved for explicit reconciliation.

For Compose, create `legacy-import` beside `compose.yaml`, copy the old files into it, then start the service. For a first migration, use a fresh deployment volume or take a database backup so the result can be reviewed and restored safely. Re-running with unchanged files is safe, but changing a source file creates a new import hash and can add another import run.

## Backups and data

Download a complete transaction-consistent database at `/backup/tracker.db`, or run:

```powershell
python -c "from pathlib import Path; from app.config import load_settings; from app.db import Database; s=load_settings(); Database(s.database_path).backup(Path('backup.db'))"
```

Back up `CARD_IMAGE_DIR` separately. The database and images can contain personal card metadata. Do not commit `.env`, `data`, `legacy-import`, or backups.

## Scope

The rebuilt core covers card records and tags, annual-fee recurrence and lifecycle history, reminders, shared reward pools, manual points history, legacy import, and backup/export. Imported spend and welcome-bonus rows are retained for context; spend entry and broader analytics remain deferred. Telegram commands and the optional webhook are disabled unless configured.
