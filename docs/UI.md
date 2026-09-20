# UI decisions

- The interface defaults to the dark theme. The header switch shows the active theme, stores the choice in `localStorage` under `card-ledger-theme`, and the inline head script applies it before the stylesheet loads.
- Light and dark palettes use the same semantic CSS variables so cards, forms, tables, empty states, and muted text remain readable when the theme changes.
- The main content grows to a 1520px maximum with wider desktop gutters, preserving the existing mobile breakpoints while using more of wide 1440p desktop displays.
- Body text starts at 16px and increases to 18px on wide desktop screens. Navigation, form controls, supporting copy, and metadata use explicit readable minimums. Plus Jakarta Sans is the body face and Manrope is the display face, with system fallbacks when Google Fonts is unavailable. The theme label collapses on narrow screens while its icon, switch state, and accessible label remain visible.
- CSS and JavaScript links include a content-derived version. Restarting the app after an update changes that URL so browsers do not keep an older theme script or typography stylesheet.
- Visual acceptance was checked at 2560x1440 and 390x844 in both themes: body text computes to 18px desktop/16px mobile, controls and labels to 16px, metadata to 14px, and no horizontal overflow was observed.
- Empty card results render a dedicated call to action. The card list template keeps the tag loop separate from the outer card loop so Jinja can compile its `else` branch reliably.
- Card art choices come only from files discovered in the configured image directory. Clean installs show an explicit no-artwork state and letter fallback instead of requesting a nonexistent `default.png`; existing artwork can be cleared with the `No artwork` choice.
- The Telegram navigation item sits between Points and Export. Its dashboard exposes connection/worker state, delivery totals, pending reminders, message examples, a test-message action, and persisted controls for fee lead dates, waiver follow-up cadence, and points staleness. At laptop widths the decorative local-ledger badge hides before navigation can overflow.
