# Project handoff

Updated: 1 Jan 2027

Card Ledger is a server-rendered FastAPI application backed by SQLite. Keep deployments private or behind an authenticated reverse proxy; there is no application login. `origin/main` is GitHub (`Exclad/credit-card-expiry-tracker`); the user's Forgejo mirrors that repository.

## Current behavior

Cards support artwork (chosen from the image directory or uploaded in the card form), tags, exact/approximate fee dates, fee lifecycle/history, archive/restore, and imports. Points use named reward pools, with one shared UOB UNI$ balance. Imported ambiguous points now have an explicit review/confirmation workflow retaining source records and card links. Spend/welcome-offer context is imported; manual spend entry and broader analytics remain outside the current scope.

Scheduled Telegram delivery is lease-protected, survives restarts, and runs independently of inbound polling. The long-poll HTTP timeout exceeds Telegram's wait. Worker health comes from actual heartbeat/lease state. Per-recipient success survives retry/restart; skipped reminders are distinct from messages sent. See [Telegram operation](TELEGRAM.md) for configuration, triggers, retries, known delivery limits, and deployment verification.

New card and points form submissions are replay-safe. Charged fees can record waiver requests. Exact imported dates create fee cycles even with Telegram disabled. Snooze requires a future date and sends its own reminder then. Reminders carry buttons that record the answer from the chat.

The interface is "Route": every fee and points expiry is a stop on a line, overdue ones before "You are here" and future ones after. `app/route.py` decides the order, wording and state of each stop, and `templates/_parts.html` and `templates/_fee.html` hold the shared pieces. Dark is the default theme. See [UI decisions](UI.md) and [the design rules](../DESIGN.md).

Reward accounts support renaming, card links, reminder overrides and archive/restore. Confirmed expiry amounts have editable dates, reversible resolution and 30/7/date Telegram alerts. Yearly fee outcomes distinguish actual amounts from estimated snapshots and preserve archived-card history. See [REWARDS.md](REWARDS.md) for calculation and migration semantics.

## Validation

Tests use temporary databases and synthetic cards, and never contact Telegram. They cover polling failures, webhook mode, restarts, lease takeover, retries, partial delivery, migration, timezone boundaries and replay safety. CI also builds the container, saves records, restarts it and checks they persist, with both a named volume and a host directory. CI builds without the host network, so it does not prove the NAS image build.

GitHub publication does not prove Forgejo mirror synchronization or NAS deployment. The NAS runs its old checkout until an operator redeploys. After a redeploy, send a test message from `/telegram`. The owner last confirmed one on 1 Jan 2027.

## Navigation

- `app/main.py`: HTTP routes, CSRF, templates, startup, backup/export, webhook, worker lifecycle.
- `app/services.py`: cards, fees, points, reminder eligibility/retries, import reconciliation and legacy import.
- `app/telegram.py`: sanitized Bot API transport, commands, reminder buttons, recipient dedupe.
- `app/pictures.py`: checks, names and stores uploaded card pictures.
- `app/lease.py`, `app/jobs.py`: renewable worker lease and explicit one-shot job.
- `app/db.py`, `app/domain.py`: additive migrations, backup, validation, recurrence.
- `templates/`, `static/`: UI and browser behavior.
- `tests/`: regression coverage; run `python -m pytest -q`.
- `compose.yaml`, `.github/workflows/ci.yml`, [README](../README.md), [Komodo](../komodo.md): deployment and persistence. Preserve the data mount and Compose project name.
