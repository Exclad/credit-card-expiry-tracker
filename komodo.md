# Deploying with Komodo

Komodo deploys this repository as a Docker Compose `Stack`. The same files work from GitHub, Forgejo, or another Git provider. This guide assumes the repository root contains `compose.yaml`, `Dockerfile`, `.env.example`, and the application directories.

## Prerequisites

- A Komodo Core instance and a connected Komodo Server/Periphery host with Docker installed.
- A Forgejo repository containing this project. For a private repository, add a Komodo Git provider account for the Forgejo hostname and grant it read access.
- A DNS name or private network route if the app will be accessed beyond the deployment host.

Komodo supports alternate Git providers, including Forgejo. Configure the provider domain as a hostname without `https://`, then select its account on the Stack. See the [Komodo Git provider documentation](https://komo.do/docs/configuration/providers).

## Create the Stack

Create a Stack in Komodo and set:

| Field | Value |
| --- | --- |
| Server | The Docker host where Card Ledger should run |
| Repository | `owner/repository` on the Forgejo server |
| Git provider | The Forgejo hostname |
| Branch | The branch to deploy, normally `main` |
| Compose file | `compose.yaml` |
| Run directory | The checked-out repository root |

Komodo can clone a repository and run its Compose files from the Stack. The equivalent Stack configuration is:

```toml
[[stack]]
name = "card-ledger"

[stack.config]
server = "your-server"
git_provider = "forgejo.example.com"
git_account = "your-forgejo-account"
repo = "owner/repository"
branch = "main"
run_directory = "/opt/stacks/card-ledger"
file_paths = ["compose.yaml"]
```

Use the Komodo UI for the equivalent fields if you do not manage resources from TOML. See the [Komodo Compose Stack documentation](https://komo.do/docs/deploy/compose).

## Environment and secrets

The Compose file expects a `.env` file. In a Komodo Stack, put the environment values in the Stack `environment` field; Komodo writes them to `.env` and passes that file to Compose. Start with the values in `.env.example`:

```text
APP_BASE_URL=https://cards.example.com
APP_TIMEZONE=Asia/Singapore
APP_CURRENCY=SGD
COOKIE_SECURE=true
START_BACKGROUND_JOBS=false
```

Add `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, and `TELEGRAM_WEBHOOK_SECRET` only when those features are required. Treat bot tokens, chat IDs, webhook secrets, and any imported data as private. Prefer Komodo variables/secrets interpolation for sensitive values and do not commit them to Forgejo.

The application has no user login. Keep the Compose port binding at `127.0.0.1:8652:8000` when a reverse proxy is on the same host, and enforce TLS plus authentication at that proxy. Change it to `8652:8000` only for a deliberately trusted LAN. Telegram long polling does not require a public URL.

## Persistent data and redeploys

`compose.yaml` defines the named volume `tracker-data`, mounted at `/data`. It contains the SQLite database and copied card images. Komodo may replace the container during a redeploy, but the volume must remain attached. Keep the Stack/project name and volume declaration stable; changing either can create a new empty Compose volume. Before upgrades or migration, download `/backup/tracker.db` and copy the image directory from the volume.

The optional `legacy-import` bind mount is read-only. To migrate the older CSV tracker, create that directory on the deployment host beside the checked-out `compose.yaml` and place `my_cards.csv`, `my_tags.json`, optional `card_images`, `spend_log.csv`, and `points_log.csv` there. The app imports on startup. Preserve an untouched copy of the old CSV files until the result is reviewed. Existing database data is not replaced; imports are hash-idempotent, while changed source files can create a new import run.

For a private Forgejo repository, the repository credential is used only to clone the Stack. It does not grant the running application access to Forgejo. Rotate that credential through Komodo if it is exposed.

## Deploy and verify

Deploy or redeploy the Stack from Komodo. Then inspect the service logs and open the configured URL. The Compose health check requests `/` on the container loopback and should become healthy after startup. If the app is unreachable, check the host port binding, reverse proxy route, and `APP_BASE_URL`/cookie settings. Do not enable public exposure until TLS and authentication are in place.

Komodo references:

- [Compose Stacks](https://komo.do/docs/deploy/compose)
- [Git providers](https://komo.do/docs/configuration/providers)
- [Resources and Stack concepts](https://komo.do/docs/resources)
