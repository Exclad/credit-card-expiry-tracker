# Deploying from Forgejo with Komodo

This repository is a Docker Compose `Stack`. Komodo clones the Forgejo repository onto the selected Server, writes the Stack environment to `.env`, and runs `compose.yaml` from the checkout.

The application has no login. The default `12012:8000` mapping permits direct access from the LAN; restrict it to a trusted network or put an authenticated HTTPS reverse proxy in front of it.

## 1. Add the Forgejo provider

For a private repository, open **Settings → Providers** in Komodo and add a Git provider account:

| Provider field | Value |
| --- | --- |
| `domain` | Forgejo hostname only, for example `forgejo.example.com`; omit `https://` |
| `https` | Enabled unless the Forgejo server intentionally uses plain HTTP |
| account `username` | Forgejo account with read access to the repository |
| account `token` | A Forgejo token with repository read access |

Public repositories do not need an account. Komodo documents Forgejo as a supported Git provider: [Providers](https://komo.do/docs/configuration/providers).

## 2. Prepare persistent storage on the Docker host

For a new NAS deployment, create an empty directory on the Komodo Server, outside the repository checkout:

```sh
mkdir -p /volume2/docker/credit-card-tracker
```

The image build uses the Docker host network so dependency installation can reach PyPI. The running container uses the existing external Docker network `allowed-internet`. Confirm that network exists on the selected Komodo Server before deploying:

```sh
docker network inspect allowed-internet
```

The Docker daemon must be able to write there. This directory will contain `tracker.db`, `card_images/`, and temporary database backups. Cards, tags, fees, reminders, points, and import history are all tables inside `tracker.db`; legacy CSV/JSON files remain in the separate read-only `/import` mount. Do not set `DATA_DIR` to this host path: inside the container, `DATA_DIR` and `CARD_IMAGE_DIR` remain `/data` and `/data/card_images`.

`HOST_DATA_DIR` selects the source mounted at container path `/data`:

- `tracker-data` keeps the existing Compose named volume.
- `/volume2/docker/credit-card-tracker` uses that NAS host directory.

Changing `HOST_DATA_DIR` switches storage; it does not copy data. Follow **Migrate an existing named volume** below before changing an existing deployment.

## 3. Create the repository-backed Stack

Create a Stack using Komodo's **Git repo** source option, then configure these fields. The source name and field names match Komodo's current [Docker Compose Stack configuration](https://komo.do/docs/deploy/compose).

| Stack field | Value |
| --- | --- |
| Name | `card-ledger` |
| `server` | The connected Server that runs Docker |
| `run_directory` | A stable absolute checkout directory, for example `/opt/stacks/card-ledger` |
| `project_name` | `card-ledger`; keep this stable across redeploys |
| `file_paths` | `compose.yaml` |
| `git_provider` | The Forgejo domain configured in step 1 |
| `git_account` | The provider account from step 1; leave unset for a public repository |
| `repo` | Forgejo repository in `owner/repository` form |
| `branch` | `main`, or the branch deliberately used for releases |

Do not paste Compose YAML into Komodo's inline editor for this setup. The repository is the source of `compose.yaml`, `Dockerfile`, application code, and deployment documentation.

Set the Stack `environment` field to `.env` format:

```dotenv
APP_BASE_URL=https://cards.example.com
APP_TIMEZONE=Asia/Singapore
APP_CURRENCY=SGD
COOKIE_SECURE=true
START_BACKGROUND_JOBS=false
HOST_DATA_DIR=/volume2/docker/credit-card-tracker
```

Komodo writes this field to `.env` and passes it to Compose with `--env-file`. Add `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, and `TELEGRAM_WEBHOOK_SECRET` only when Telegram is enabled. Store sensitive values through Komodo variable/secret interpolation instead of committing them to Forgejo.

For scheduled Telegram delivery, set `START_BACKGROUND_JOBS=true`, add the private bot token and chat allowlist, and redeploy. The example above deliberately leaves Telegram disabled. Verify the recent scheduler heartbeat on `/telegram`; a successful test message only verifies the connection. See [Telegram operation](docs/TELEGRAM.md) for polling/webhook and retry behavior.

Leave `DATA_DIR` and `CARD_IMAGE_DIR` out of the Stack environment. `compose.yaml` deliberately sets their in-container values to `/data` and `/data/card_images`.

## 4. Deploy and verify

Deploy the Stack, then check:

1. The `tracker` service becomes healthy.
2. `http://127.0.0.1:12012` responds on the Docker host and `http://<server-lan-ip>:12012` responds from the trusted LAN, or the authenticated HTTPS proxy reaches it.
3. Add a test card and confirm `/volume2/docker/credit-card-tracker/tracker.db` exists.
4. Redeploy the Stack and confirm the test card remains.
5. Add card artwork through the documented data directory and confirm it remains under `/volume2/docker/credit-card-tracker/card_images` after another redeploy.

Repository updates require a Stack redeploy. A browser reload then receives content-versioned CSS and JavaScript URLs, so old cached UI assets are not reused.

## Migrate an existing named volume

Back up the database from `/backup/tracker.db` and make an independent copy of card images first. Keep the Stack name and `project_name` unchanged.

While the Stack environment still has `HOST_DATA_DIR=tracker-data`, run the following on the Docker host from the stable checkout directory. The destination must be empty; the command refuses to overwrite a non-empty directory.

```sh
cd /opt/stacks/card-ledger
docker compose -p card-ledger --env-file .env stop tracker
mkdir -p /volume2/docker/credit-card-tracker
docker compose -p card-ledger --env-file .env run --rm --no-deps --entrypoint sh \
  -v /volume2/docker/credit-card-tracker:/target tracker \
  -c 'test -z "$(find /target -mindepth 1 -print -quit)" && cp -a /data/. /target/'
```

Confirm the destination contains `tracker.db` and `card_images/`. Then change the Stack environment to `HOST_DATA_DIR=/volume2/docker/credit-card-tracker` and deploy. Confirm the existing cards and images before removing any old volume or backup.

To roll back without deleting data, stop the Stack, set `HOST_DATA_DIR=tracker-data`, and deploy again. Records written after the bind-mount switch exist only in the bind directory, so reconcile or restore them before a rollback.

## Legacy CSV import

The optional `legacy-import` bind is read-only. Place `my_cards.csv`, `my_tags.json`, optional `card_images/`, `spend_log.csv`, and `points_log.csv` in `legacy-import` under the repository checkout. Import is additive and hash-idempotent. Preserve the original files until imported cards, annual-fee dates, points, and images are reviewed.

Further Komodo references: [Docker Compose Stacks](https://komo.do/docs/deploy/compose), [Git providers](https://komo.do/docs/configuration/providers), and [Stack resources](https://komo.do/docs/resources).
