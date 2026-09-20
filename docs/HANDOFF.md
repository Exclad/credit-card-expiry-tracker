# Handoff

Updated: 2026-09-20

## Current state

The working release is based on published commit `53083eb` with a pending storage/UI/documentation revision. The application is a server-rendered FastAPI service with SQLite persistence covering cards, tags, images, annual-fee recurrence and lifecycle events, waiver follow-ups, reminders, shared UOB UNI$ balances, points history, legacy CSV import, backup, CSV export, and opt-in Telegram integration.

The reviewed product work is complete for the documented scope:

- Empty card and points states have usable calls to action.
- Dark theme is the default. The integrated switch shows and persists the active theme; light and dark palettes were exercised at 2560x1440. CSS and JavaScript URLs use a content-derived version so an older cached bundle cannot keep the toggle or typography stale after restart/redeploy.
- Typography uses local Segoe UI/Cascadia faces instead of Google Fonts, so private/offline deployments keep the intended readable sizing without an external request.
- Adversarial review fixes cover input validation, import collision handling, malformed Telegram callbacks, backup snapshot races, and stale SQLite read/modify/write decisions.
- Background polling and `app/jobs.py:run_once()` share a renewable SQLite lease. Network Telegram calls run outside the event loop and cancellation waits for worker shutdown before lease release.
- Docker/Compose files, `.dockerignore`, the Komodo guide, and GitHub Actions workflow are present. `HOST_DATA_DIR` keeps `tracker-data` by default and opts into an absolute NAS bind such as `/volume2/docker/credit-card-tracker` without confusing it with in-container `DATA_DIR=/data`.
- Tracked card artwork is available in the release source. Clean installs also work without artwork and can add images later. The release archive preserves repository history.

See [UI.md](UI.md) for durable UI decisions and acceptance checks. See [ADVERSARIAL_REVIEW.md](ADVERSARIAL_REVIEW.md) for reviewed risks and fixes. See [`komodo.md`](../komodo.md) and [README.md](../README.md) for deployment operation.

## Verification

- [GitHub Actions run 35508712618](https://github.com/Exclad/credit-card-expiry-tracker/actions/runs/35508712618) passed both jobs: Python tests in 17 seconds and Compose smoke in 20 seconds.
- The Compose smoke built and started the image, checked empty `/cards` and `/points`, verified the theme toggle, created a card through the CSRF-protected route, and verified persistence after restart.
- The current local virtual environment reports 29 tests passing with two dependency deprecation warnings.
- An isolated app on port 8653 was checked in a browser at 2560x1440: body text computed to 18px, assets used matching version query strings, both themes changed colors and accessible switch state, the light choice survived reload, no horizontal overflow was reported, and the console had no warnings or errors.
- Docker is unavailable in this Windows workspace, so the revised Compose bind-mount path was not run locally. CI now exercises both the backwards-compatible named volume and an isolated host bind, including database and card-image persistence across restart.
- `pip-audit` reports no known vulnerabilities for the installed dependencies.

## Operational constraints

- The app has no user authentication. Keep it on loopback/private networks or place it behind TLS and an authenticated reverse proxy.
- Backups and `/export/cards.csv` are directly downloadable by any reachable client. Keep the deployment and data volume private.
- Telegram polling/reminders remain opt-in. A crash after Telegram accepts a message but before SQLite records completion can cause a retry; exact-once delivery is not claimed.
- The renewable lease prevents concurrent live workers, but a force-terminated process can hold the lease until its TTL expires.
- Month-only imported fee data remains approximate until the user confirms an exact date. Ambiguous legacy shared-pool balances remain unresolved until explicit reconciliation.
- Spend entry and broader analytics remain deferred; imported spend and welcome-bonus rows are retained for context.

## Deployment handoff

The remaining deployment work is operator-side: mirror the validated release to Forgejo, create or update the Komodo Stack from that Forgejo repository, configure private environment values through Komodo, preserve the `tracker-data` volume, and verify the service behind the intended private network or authenticated reverse proxy. No user Forgejo or Komodo server was accessed from this workspace, so no live deployment is claimed.

Compose expects a deliberately created `.env` copied from `.env.example`. The default host mapping is loopback `127.0.0.1:8652:8000`; `/data` uses the existing named `tracker-data` volume unless `HOST_DATA_DIR` explicitly selects an absolute host directory. Cards, tags, fees, reminders, points, and import history are in `tracker.db`; card artwork is in `card_images/`; legacy CSV/JSON inputs stay in the separate read-only `legacy-import` mount. Changing the host source is not a migration. Follow the guarded copy procedure in `komodo.md`, keep the Stack/project name stable, and verify data before removing the old volume or backups.

## Navigation

- `app/main.py`: routes, CSRF, startup, backup/export, webhook, and worker lifecycle.
- `app/services.py`: card, fee, points, reminder, and legacy import behavior.
- `app/db.py`: SQLite schema, migrations, and backup.
- `app/lease.py`: renewable SQLite worker lease.
- `app/domain.py`: recurrence, money validation, and points classification.
- `app/telegram.py`, `app/jobs.py`: Telegram delivery and lease-backed workers.
- `templates/`, `static/`: server-rendered UI and theme behavior.
- `tests/`: domain, import, reminder, lease, Telegram, web, and backup coverage.
- `.github/workflows/ci.yml`, `compose.yaml`, `Dockerfile`, `README.md`, `komodo.md`: release and deployment configuration.
