# Adversarial review

Updated: 2026-10-02

## Fixed findings

- Service-layer card validation now rejects negative or out-of-range annual fees, invalid fee/expiry months and years, invalid cancellation dates, and image path components. This applies to imports and non-HTTP callers as well as web forms.
- Points recording now rejects blank or oversized account names, negative/out-of-range balances, and invalid sources before SQLite writes.
- Legacy spend-log rows now resolve the imported card by its exact `legacy_source_key` before falling back to the raw legacy ID. A collision with an existing card ID therefore cannot attach spend to the wrong card.
- Authenticated Telegram updates with malformed callback data are ignored safely. Callback IDs and status values are parsed and allowlisted before database operations; mutation commands also require Telegram's integer `update_id` for replay-safe idempotency.
- Telegram dashboard mutations require CSRF. The connection check targets only configured allowlisted chats, never renders the bot token or chat IDs, and stores only fixed actionable API messages or a generic exception type on failure so request URLs cannot disclose a token.
- Legacy rows with no month value no longer produce an invalid `fee_month=0`.
- Backup downloads use unique private snapshots and remove each snapshot after the response completes, preventing concurrent downloads from overwriting a shared `tracker-latest.db` file.
- Fee transitions and points delta calculation reserve the SQLite writer before reading current state, preventing concurrent updates from applying decisions based on stale rows.
- A `pip-audit` check found published advisories in the original FastAPI/Starlette, `python-multipart`, and pytest pins. The requirements now use the minimum tested compatible fixes (`fastapi==0.133.1`, `starlette==1.3.1`, `python-multipart==0.0.31`, `pytest==9.0.3`); the updated set reports no known vulnerabilities.

## Remaining risks and limitations

- The integrated worker and `app/jobs.py:run_once()` now share a renewable SQLite lease. Lease renewal runs in a heartbeat thread, so a long poll or delivery batch does not allow a second worker to take over while the first is still active. Waiting integrated workers retry acquisition after the current owner releases or expires. A process that is forcibly terminated can still leave a lease until its TTL expires.
- Web mutation routes validate required fields and dates, constrain redirects to local paths, and return client errors for malformed input. CSRF remains required for web mutations, and the webhook secret is checked with constant-time comparison.
- The app has no user authentication. The intended deployment is private/local; exposing it beyond a trusted boundary exposes card metadata, exports, backups, and mutation routes.
- Backups and CSV export are directly downloadable by any client that can reach the app. Keep the data directory and deployment network private.
- Telegram allowlisting is chat-ID based. The bot token and allowlist must remain in private environment configuration; no token or private data was read into this review artifact.
- Telegram delivery cannot be exactly-once: a process crash after Telegram accepts a message but before SQLite records completion can cause a retry. The worker lease prevents live workers from sending the same scheduled reminder concurrently without holding a database write lock during network calls.

## Reviewed areas

Reviewed `app/config.py`, `app/db.py`, `app/domain.py`, `app/services.py`, `app/telegram.py`, `app/jobs.py`, `app/main.py`, templates, tests, and repository configuration. No secrets were emitted. Tests use temporary databases and do not contact Telegram or use production data.

## Production regression protection

See [Telegram operation](TELEGRAM.md) for the fixed polling timeout/scheduler dependency, secret-safe diagnostics, per-recipient retry tracking, and skipped-state migration. New card and points forms persist submission idempotency, and imported point confirmations are replay-safe. Exact fee dates override approximate months and future first anniversaries cannot recur before their anchor. Archived fee callbacks cannot mutate history. Browser 403/404 responses include recovery navigation; API responses preserve status codes.
