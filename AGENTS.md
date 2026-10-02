# Project notes

- Run `pytest -q` after domain, import, reminder, Telegram, or route changes.
- Never derive `fee_anchor_date` from legacy month-only or `First Charge Date` values.
- UOB UNI$ is one shared `UOB UNI$` reward account; preserve ambiguous imports in `unresolved_points_imports`.
- All web mutations are POST and require the double-submit `csrf_token` form value.
- Keep test data isolated with a temporary `DATA_DIR`; background jobs remain opt-in.
- `START_BACKGROUND_JOBS=true` runs integrated Telegram polling and reminders under the renewable SQLite `background_lease`; keep its lease semantics intact.
- Local runtime uses loopback port `12012`; Docker maps LAN-accessible host port `12012` to container port `8000`.
- Read `docs/UI.md` for durable UI decisions and acceptance dimensions.
- Read `docs/ADVERSARIAL_REVIEW.md` before changing validation, import, backup, Telegram, or SQLite lease behavior.
- Read `README.md` and `komodo.md` for Compose, CI, persistent-volume, and Komodo deployment instructions.
- Read `docs/TELEGRAM.md` for polling timeouts, scheduler independence, retry/idempotency semantics, and deployment diagnostics.
- Read `docs/REWARDS.md` before changing account archives, confirmed expiries, reminder overrides, or yearly fee calculations.
