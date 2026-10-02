# Project handoff

Updated: 2 Oct 2026

Card Ledger is a server-rendered FastAPI application backed by SQLite. Keep deployments private or behind an authenticated reverse proxy; there is no application login. `origin/main` is GitHub (`Exclad/credit-card-expiry-tracker`); the user's Forgejo mirrors that repository.

## Current behavior

Cards support artwork, tags, exact/approximate fee dates, fee lifecycle/history, archive/restore, and imports. Points use named reward pools, with one shared UOB UNI$ balance. Imported ambiguous points now have an explicit review/confirmation workflow retaining source records and card links. Spend/welcome-offer context is imported; manual spend entry and broader analytics remain outside the current scope.

Scheduled Telegram delivery is lease-protected, survives restarts, and runs independently of inbound polling. The long-poll HTTP timeout exceeds Telegram's wait. Worker health comes from actual heartbeat/lease state. Per-recipient success survives retry/restart; skipped reminders are distinct from messages sent. See [Telegram operation](TELEGRAM.md) for configuration, triggers, retries, known delivery limits, and deployment verification.

New card and points form submissions are replay-safe. Duplicate tags are accepted without HTTP 500. Charged fees can record waiver requests. Exact imported dates create fee cycles even with Telegram disabled. Snooze requires a future date. Summaries use correct counts/account movements and configured reminder intervals. Mobile overflow, wrapping, repeated status labels, and errors were corrected while preserving the existing layout/themes. See [UI decisions](UI.md).

Overview and points now share account-neutral reward cards. Latest movement uses the newest entry across all accounts, including mixed timestamp offsets. Native balance selectors use existing account IDs and support new accounts. The overview shows fee amounts, actual action order, overdue/snoozed states, and missing-date links. Agenda links select the precise fee cycle; saves and errors retain that cycle. Fee-free cards are excluded from upcoming fee work and missing-date prompts.

Reward accounts support renaming, card links, reminder overrides and archive/restore. Confirmed expiry amounts have editable dates, reversible resolution and 30/7/date Telegram alerts. Yearly fee outcomes distinguish actual amounts from estimated snapshots and preserve archived-card history. See [REWARDS.md](REWARDS.md) for calculation and migration semantics.

## Validation

The production pass used isolated temporary databases and synthetic cards/imports, a clean virtual environment, automated regression tests, and rendered-browser interactions. It exercised card creation/editing, validation, artwork, filters, archive/restore, fee transitions/snooze/history, points updates/history/import review, notification preferences, navigation/themes, and imported spend/welcome offers. Tests cover polling failures, webhook mode, startup/shutdown/restart, lease takeover, retry/backoff, partial-recipient delivery, skipped counts, migration, timezone boundaries, and replay safety. No secrets or production card records were modified. A generic Telegram connection test was sent successfully through the existing NAS configuration.

The NAS runs the old checkout until an operator redeploys the source update. This workspace has no Docker executable or deployment control access; container startup must be verified through the existing CI Compose smoke and/or on the NAS. GitHub publication does not prove Forgejo mirror synchronization or NAS deployment.

## Navigation

- `app/main.py`: HTTP routes, CSRF, templates, startup, backup/export, webhook, worker lifecycle.
- `app/services.py`: cards, fees, points, reminder eligibility/retries, import reconciliation and legacy import.
- `app/telegram.py`: sanitized Bot API transport, commands, recipient dedupe.
- `app/lease.py`, `app/jobs.py`: renewable worker lease and explicit one-shot job.
- `app/db.py`, `app/domain.py`: additive migrations, backup, validation, recurrence.
- `templates/`, `static/`: UI and browser behavior.
- `tests/`: regression coverage; run `python -m pytest -q`.
- `compose.yaml`, `.github/workflows/ci.yml`, [README](../README.md), [Komodo](../komodo.md): deployment and persistence. Preserve the data mount and Compose project name.
