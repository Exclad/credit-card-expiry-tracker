# Handoff

Updated: 2026-09-20

## Current state

`credit-card-tracker-final` is the rebuilt Card Ledger application. The publish checkout, `credit-card-tracker-publish`, is the versioned release tree and carries the upstream repository history. Keep runtime data and private imports out of that checkout.

The application is a server-rendered FastAPI service with SQLite persistence. It covers cards, tags, images, annual-fee recurrence and lifecycle events, waiver follow-ups, reminders, shared UOB UNI$ balances, points history, legacy CSV import, backup, CSV export, and opt-in Telegram integration.

The current product work is complete for the documented scope:

- Empty card and points states have usable calls to action.
- The dark theme is the default. The header toggle persists the choice in browser storage and the light palette remains readable.
- The adversarial review fixed input validation, import collision handling, malformed Telegram callbacks, backup snapshot races, and stale SQLite read/modify/write decisions.
- Background polling and `app/jobs.py:run_once()` share a renewable SQLite lease. Network Telegram calls run outside the event loop and cancellation waits for worker shutdown before lease release.
- Docker/Compose files, `.dockerignore`, the Komodo guide, and a GitHub Actions workflow are present.

See [UI.md](UI.md) for durable UI decisions and acceptance checks. See [ADVERSARIAL_REVIEW.md](ADVERSARIAL_REVIEW.md) for reviewed risks and fixes. See [`komodo.md`](../komodo.md) and [README.md](../README.md) for deployment operation.

## Operational constraints

- The app has no user authentication. Keep it on loopback/private networks or place it behind TLS and an authenticated reverse proxy.
- Backups and `/export/cards.csv` are directly downloadable by any reachable client. Keep the deployment and data volume private.
- Telegram polling/reminders remain opt-in. A crash after Telegram accepts a message but before SQLite records completion can cause a retry; exact-once delivery is not claimed.
- The renewable lease prevents concurrent live workers, but a force-terminated process can hold the lease until its TTL expires.
- Month-only imported fee data remains approximate until the user confirms an exact date. Ambiguous legacy shared-pool balances remain unresolved until explicit reconciliation.
- Spend entry and broader analytics remain deferred; imported spend and welcome-bonus rows are retained for context.

## Deployment state

Compose expects a deliberately created `.env` copied from `.env.example`. The default host mapping is loopback `127.0.0.1:8652:8000`; `/data` is persisted by the named `tracker-data` volume, and `legacy-import` is read-only. Keep the Compose Stack/project name and volume stable across redeploys.

`.github/workflows/ci.yml` runs the Python test suite and an isolated Compose smoke test on push, pull request, and manual dispatch. The smoke test builds the image, checks `/`, `/cards`, `/points`, and the theme toggle, creates a card through the CSRF-protected route, verifies it after restart, and removes the test volume. Failure logs are emitted before cleanup.

The local environment has no Docker executable, so image build and Compose runtime checks have not been run here. GitHub Actions must run the workflow after the publish checkout receives the reviewed commit; do not report Docker validation as passed before that run succeeds.

## Release sequence

1. Copy the reviewed deployment/docs/workflow changes into `credit-card-tracker-publish` without copying `data`, `.env`, `.venv`, `legacy-import`, or backups.
2. Run the current Python tests and inspect the publish diff.
3. Push the reviewed commit to the authorized GitHub repository and mirror it to Forgejo as planned.
4. Require the CI workflow to pass, including the Compose smoke job.
5. Create or update the Komodo Stack from the Forgejo repository, configure private environment values through Komodo, and verify the service health and logs before any wider exposure.

## Navigation

- `app/main.py`: routes, CSRF, startup, backup/export, webhook, and worker lifecycle.
- `app/services.py`: card, fee, points, reminder, and legacy import behavior.
- `app/db.py`: SQLite schema, migrations, writer lease, and backup.
- `app/domain.py`: recurrence, money validation, and points classification.
- `app/telegram.py`, `app/jobs.py`: Telegram delivery and lease-backed workers.
- `templates/`, `static/`: server-rendered UI and theme behavior.
- `tests/`: domain, import, reminder, lease, Telegram, web, and backup coverage.
- `.github/workflows/ci.yml`, `compose.yaml`, `Dockerfile`, `README.md`, `komodo.md`: release and deployment configuration.
