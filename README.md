# Card Ledger

Card Ledger is a small server-rendered FastAPI app for tracking cards, annual fees, waiver follow-ups, reminders, and reward balances. It stores its working database in SQLite.

## Run locally

From a fresh clone on Windows PowerShell:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 12012
```

Open <http://127.0.0.1:12012>. The default `DATA_DIR` is `./data`, so an existing database belongs at `data/tracker.db`. Artwork is read from `data/card_images` first, then from the repository's `card_images` folder. Pictures you upload in the card form are saved to `data/card_images`. For local configuration, copy `.env.example` to `.env`, then add `--env-file .env` to the Uvicorn command. Local Python does not automatically load `.env`; Compose loads it through `env_file`. The interface defaults to dark; the header switch persists light or dark in the browser. CSS and JavaScript URLs are content-versioned, but restart the local app after pulling UI changes so the new templates and asset version are loaded. Telegram polling/reminders are opt-in with `START_BACKGROUND_JOBS=true` (see [Telegram operation](docs/TELEGRAM.md)); one renewable SQLite lease coordinates workers sharing a database. The `/telegram` dashboard shows queued message previews, recent sends, connection and delivery status, sends a connection-test message, and controls annual-fee reminders, waiver follow-up cadence, and stale-points prompts. Bot tokens and allowlisted chat IDs remain environment-only secrets. A process crash after Telegram accepts a message but before completion is recorded can cause that message to be retried. The app has no login, so keep it on loopback or put it behind an authenticated reverse proxy.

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

Image builds use the Docker host network so dependency installation can reach PyPI. Compose expects an existing external Docker network named `allowed-internet` for the running container.

The default mapping is `12012:8000`, so the service is reachable at port `12012` on the Docker host's network interfaces. Only expose it to a trusted LAN, or put it behind an authenticated HTTPS reverse proxy. Set `APP_BASE_URL` to the externally visible URL and `COOKIE_SECURE=true` behind HTTPS. There is no built-in user authentication.

`HOST_DATA_DIR` selects the Docker storage source mounted at `/data`. Its default, `tracker-data`, preserves the existing named volume. Set it to an absolute host path such as `/volume2/docker/credit-card-tracker` for NAS bind storage. Inside the container, `DATA_DIR=/data` and `CARD_IMAGE_DIR=/data/card_images`; do not put the host path in either variable. Cards, tags, fees, reminders, points, and import history live in `/data/tracker.db`; artwork lives in `/data/card_images`. Legacy CSV/JSON source files remain in the separate read-only `/import` mount. Changing `HOST_DATA_DIR` switches storage and does not copy existing data. Keep the Compose project/Stack name stable, and follow the migration procedure in [`komodo.md`](komodo.md) before switching an existing deployment. Back up both `tracker.db` and `card_images` before upgrades or migration.

The `legacy-import` directory is mounted read-only at `/import`. It may contain `my_cards.csv`, `my_tags.json`, optional `card_images`, `spend_log.csv`, and `points_log.csv`. The Compose file points the legacy variables at `/import/my_cards.csv` and `/import/my_tags.json`; missing files are ignored. Import runs at startup and is hash-idempotent.

## Migrating the old CSV tracker

Before importing, make an independent copy of the old CSV files and image directory. Keep the originals unchanged until the imported cards, fees, and images have been checked. Import is additive to the SQLite database; it does not replace an existing database. Imported month-only annual-fee values remain approximate until an exact date is confirmed, and ambiguous shared reward balances remain unresolved until explicitly confirmed in the Points import review.

For Compose, create `legacy-import` beside `compose.yaml`, copy the old files into it, then start the service. For a first migration, use a fresh deployment volume or take a database backup so the result can be reviewed and restored safely. Re-running with unchanged files is safe, but changing a source file creates a new import hash and can add another import run.

## Backups and data

Download a complete transaction-consistent database at `/backup/tracker.db`, or run:

```powershell
python -c "from pathlib import Path; from app.config import load_settings; from app.db import Database; s=load_settings(); Database(s.database_path).backup(Path('backup.db'))"
```

Back up `CARD_IMAGE_DIR` separately; it also holds the pictures uploaded in the app, which the database download does not include. The database and images can contain personal card metadata. Do not commit `.env`, `data`, `legacy-import`, or backups.

## Scope

The rebuilt core covers card records and tags, annual-fee recurrence and lifecycle history, yearly fee outcomes, reminders, managed reward pools, manual points history, confirmed reward expiries, legacy import, and backup/export. See [reward and fee rules](docs/REWARDS.md). Imported spend and welcome-bonus rows are retained for context; spend entry and broader analytics remain deferred. Telegram commands and the optional webhook are disabled unless configured.
