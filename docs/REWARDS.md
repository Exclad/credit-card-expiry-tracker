# Rewards and fee outcomes

## Accounts

`/points` shows active accounts and retains archived entries in balance history. Manage opens `/points/accounts/{id}` for renaming, pool type, card links, account reminder control and optional balance-check interval (1–3650 days). Blank intervals follow the global Telegram preference. Archives are reversible; they pause balance updates and reminders without deleting entries, links or expiries. Telegram selectors also omit archived accounts.

Account IDs stay stable when names change. Duplicate names are rejected rather than merged. Keep the canonical `UOB UNI$` name/type for import and bot matching. Card links describe a pool and never sum balances.

## Confirmed expiries

`reward_expiries` stores separate confirmed amounts/dates, notes and optional outcomes (`redeemed`, `expired`, `corrected`). Dates passing do not resolve records or deduct balances. Users resolve or reopen records and independently record the balance shown by their programme. Pending amounts exceeding the last recorded balance produce a review warning, not an automatic adjustment. New expiry forms have replay-safe creation keys; edits verify account ownership.

The integrated scheduler uses existing lease, retries and per-recipient delivery progress. Expiry alerts run 30 days before, 7 days before and on the date; only the latest eligible missed threshold sends after downtime. Dedupe keys include the expiry ID, confirmed date, amount and lead threshold. Corrections invalidate older queued facts; resolution suppresses pending alerts. Telegram expiry reminders can record or undo an outcome with the same rules. Reopening preserves sent-recipient history and re-enables unsent reminders. Global expiry alerts and per-account reminders must both be enabled. Archived accounts pause their retained queue until restored.

## Yearly fee outcomes

`/fees` reports paid/waived cycles by their resolution-event year, including archived cards. Unresolved active-card cycles use their anniversary year; upcoming rows are projections. Each cycle appears once, not once per lifecycle event. Explicit terminal amounts take precedence; otherwise recorded charged amounts are used. If neither exists, the annual fee is snapshotted and flagged as estimated. Editing a card's annual fee does not rewrite completed totals. Integer-cent formatting avoids floating-point rounding in these reports.

Schema version 4 is additive. Existing paid/waived events with missing amounts receive a one-time estimated snapshot during migration; actual historical amounts cannot be recovered from missing data. Existing account reminder behaviour continues through the global interval until overridden.
