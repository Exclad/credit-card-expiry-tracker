# UI decisions

- The interface defaults to the dark theme. The header switch shows the active theme, stores the choice in `localStorage` under `card-ledger-theme`, and the inline head script applies it before the stylesheet loads.
- Light and dark palettes use the same semantic CSS variables so cards, forms, tables, empty states, and muted text remain readable when the theme changes.
- The main content grows to a 1520px maximum with wider desktop gutters, preserving the existing mobile breakpoints while using more of wide 1440p desktop displays.
- Body text starts at 16px and increases to 18px on wide desktop screens. Navigation, form controls, supporting copy, and metadata use explicit readable minimums. Typography uses local Segoe UI/Cascadia faces with system fallbacks; no external font request is needed. The theme label collapses on narrow screens while its icon, switch state, and accessible label remain visible.
- CSS and JavaScript links include a content-derived version. Restarting the app after an update changes that URL so browsers do not keep an older theme script or typography stylesheet.
- Visual acceptance was checked at 2560x1440 and 390x844 in both themes: body text computes to 18px desktop/16px mobile, controls and labels to 16px, metadata to 14px, and no horizontal overflow was observed.
- Empty card results render a dedicated call to action. The card list template keeps the tag loop separate from the outer card loop so Jinja can compile its `else` branch reliably.
- Card art choices come only from files discovered in the configured image directory. Clean installs show an explicit no-artwork state and letter fallback instead of requesting a nonexistent `default.png`; existing artwork can be cleared with the `No artwork` choice.
- The Telegram navigation item sits between Points and Export. Its dashboard exposes connection/worker state, delivery totals, pending reminders, message examples, a test-message action, and persisted controls for fee lead dates, waiver follow-up cadence, and points staleness. At laptop widths the decorative local-ledger badge hides before navigation can overflow.

- Worker readiness comes from a renewable lease and a recent scheduler heartbeat, not the environment flag. Skipped reminders are distinct from sent messages. Queue rows name the card/pool and show retries.
- Fee actions follow the lifecycle: Charged can record a waiver request; terminal cycles have no mutation buttons. Snooze requires a future date. Approximate months are secondary to exact anniversaries.
- New card and points forms carry persisted idempotency keys. Submit buttons show progress and recover after browser Back navigation. Archive bypasses unrelated field validation and preserves history for Restore.
- Points summaries use the displayed pool's own movement and the configured reminder interval. Empty points screens omit placeholder metrics. Import review lets the user confirm a candidate as the current balance in a named pool; shared candidates are never summed and source records remain intact.
- Errors use inline messages or a recovery page. Mobile text wraps without page overflow, including long card names, notes, and configuration values; navigation labels do not split across lines.
