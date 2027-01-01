# Telegram operation

The web process starts the integrated worker during FastAPI lifespan only when `START_BACKGROUND_JOBS=true`. Compose passes the private `.env` into that process; local Uvicorn requires `--env-file .env` or shell environment variables. Restart/redeploy after changing environment configuration. Bot tokens and comma-separated `TELEGRAM_CHAT_ID` allowlists remain environment-only; the dashboard never exposes them.

## Delivery path

A renewable SQLite lease selects one worker per database. Waiting workers retry lease acquisition, so another web worker can take over after shutdown or lease expiry. The worker schedules and sends reminders **before** reading inbound updates. Polling/command failures cannot prevent scheduled delivery. Blocking work runs off the event loop; cancellation waits for network work before releasing the lease.

`getUpdates` waits 25 seconds at Telegram; its HTTP timeout is 35 seconds. The previous 15-second timeout caused idle polls to fail before scheduling ran. The previous exception handler hid the failure and the dashboard called the worker Running solely from its configuration flag.

When `TELEGRAM_WEBHOOK_SECRET` is configured, inbound commands use the authenticated `/telegram/webhook` route and the integrated worker skips polling. Telegram must be separately configured with the webhook URL and matching secret. Do not enable webhook mode merely to suppress a polling conflict. Polling is incompatible with an active webhook or another process polling the same token; separate databases cannot coordinate through this lease.

## Triggers and dates

- Annual fee: exact anniversary date, nonzero fee, active card, selected lead thresholds (30/14/7 days by default). Month-only legacy dates never produce exact reminders. Resolved or charged cycles do not send advance-fee prompts. Only the latest overdue threshold is sent after downtime; older thresholds are skipped.
- Waiver: unresolved waiver-requested cycle, initial follow-up at the configured cadence (7 days by default). After a successful delayed send, the next follow-up is scheduled from the actual delivery date, preventing daily catch-up spam.
- Points: last recorded balance plus the configured stale interval (31 days by default). Dates are calculated in `APP_TIMEZONE`, including Singapore midnight timestamps. Updating the balance invalidates an older prompt. A stale reminder sends once for that recorded balance.
- Reward expiry: confirmed amount/date, 30-day, 7-day and date-of-expiry thresholds. Only the latest missed threshold sends after downtime. Edited facts invalidate old prompts; resolved expiries stop sending. Global expiry settings and account reminder controls apply. See [reward semantics](REWARDS.md).
- Account controls: balance-check intervals may override the global default. Reminder-disabled and archived accounts pause both balance checks and expiry alerts; restoration retains history and delivery dedupe.
- Wording: messages name the fee, expiry or check date in `DD MMM YYYY` form. A fee message never presents its own send date as a deadline.
- Snooze: persisted on the fee cycle. Web inputs require a future date. Archived cards pause fee delivery and can be restored with their history.

## Retries and observability

Failed sends retain their reminder with attempts and `next_attempt_at`. Backoff doubles from 1 minute to a 60-minute cap; Telegram's `retry_after` takes precedence when longer. Success clears errors/backoff. Recipient success is stored by a chat-ID fingerprint so a partial broadcast retries only failed recipients, including across restarts. A crash after Telegram accepts a message and before success is committed can still duplicate that recipient's message; exactly-once delivery is not claimed.

`sent_at` means actually delivered; `skipped_at` distinguishes superseded/inapplicable work. Existing falsely counted superseded rows are migrated. Preference changes preserve dedupe keys and recipient progress. API errors use fixed actionable messages; arbitrary exception URLs/descriptions are never stored or logged because they can contain the token. Server logs include the failure stage and exception type. `/telegram` uses a recent scheduler heartbeat and active lease for worker readiness, shows polling/scheduler errors, identifies queued cards/pools, and distinguishes sent/pending/retry/skipped totals.

Editing an exact fee date retires untouched cycles while preserving recorded events. New cycles never reuse IDs referenced by reminder history, preventing old dedupe keys from suppressing the replacement date's notifications.

`python -m app.jobs` runs one lease-protected scheduling/delivery pass and exits; it does not install a scheduler. Use the integrated worker for Compose/Komodo deployment, or deliberately invoke this command from an external scheduler.

## Verification and deployment

1. Back up `tracker.db` and card artwork. Redeploy the repository update with the existing data mount and project name.
2. On `/telegram`, confirm configuration and a recent scheduler heartbeat. A flag alone is not proof of a running worker.
3. Send one generic test message. Start/unblock the bot if Telegram reports chat permissions; check token/chat settings for rejected requests.
4. Confirm relevant exact fee dates or recorded points balances. Verify queue entries and their due dates; refresh after about 30 seconds.
5. Check delivery/retry status and server logs. Restart and verify successful reminders are not resent.

## Reading a quiet queue

The overview and Telegram screen share a read-only preview of eligible reminders already created by the scheduler. Their message bodies use the delivery formatter. Paused accounts, disabled lead times, replaced balances and resolved items are excluded. Snoozed thresholds that coincide collapse to the latest one. Recent reminders list up to eight successful scheduled sends using current account and card names. Connection tests are separate.

A due balance check can remain on the dashboard after its reminder was sent. Record another balance to start the next interval. Restoring an earlier interval reactivates a skipped, unsent prompt for the same due date while retaining recipient progress. A successful connection test confirms API acceptance only. Check the chat and device notification settings separately.
