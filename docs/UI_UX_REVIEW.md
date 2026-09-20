# UI/UX review

Updated 2026-09-21. The deployed `credit-card-tracker-publish` source is newer than `credit-card-tracker-final`. Publish includes the Telegram dashboard/preferences and uses LAN port 12012; final intentionally omits that UI and uses loopback port 8652. The repositories were not made identical.

## Coverage matrix

| Area | Coverage |
|---|---|
| Overview, cards, card detail/edit | Empty and populated states, create/edit, card art, long names/tags, search/tag results, fee lifecycle, cancellation, archive/restore |
| Points | First balance, increase/decrease/history, shared pool, update shortcut and validation |
| Telegram | Settings persistence, unconfigured disabled test action, queue/status/sample messages |
| Responsive/theme | Light/dark persistence, 1440, 390, and 320px layouts; mobile navigation |
| Data actions | CSV export and backup HTTP 200 responses |

## Date-format boundary

State-machine storage values and CSV export fields intentionally remain machine-readable ISO values. HTML `datetime` attributes also remain ISO for parsing and client-side localization. User-readable application dates and backup filenames use exact `DD MMM YYYY` formatting, including `Sept` for September.

## Findings and resolutions

| Finding | Evidence and impact | Recommendation / severity / area / classification | Resolution and verification |
|---|---|---|---|
| Dates varied by route | ISO dates and platform-native date inputs exposed inconsistent formats. | Use one exact readable format / High / Forms and display / Accessibility | Added `DD MMM YYYY` display (`Sept`), parser compatibility for ISO and text, text date fields, and focused date tests. |
| Invalid submissions lost user input | Impossible dates and service validation returned JSON 422. | Preserve fields and explain errors in context / High / Forms / Functional | Card and points errors re-render with `role=alert`, status 422, and submitted values; fee/snooze errors render on detail. Tested. |
| Fee lifecycle exposed disallowed actions | `waiver_requested` showed actions that service rejected with 422. | Render only valid transitions / High / Fee lifecycle / Functional | Templates follow transition states and monetary inputs have min/max/step constraints. Tested. |
| Archive looked successful but remained active | Archived cards and reminders remained visible/deliverable. | Preserve history while removing active work / High / Cards and reminders / Functional | Active/archive/all scopes, archived view, restore, server-side mutation suppression, and cancelled reminder exclusion added. Tested. |
| Filtered empty state looked like first use | Search with an existing card showed “portfolio starts here”. | Distinguish filtered and true empty states / Medium / Cards / Content | Added “No cards match” with clear filters and total All count; archived empty state is explicit. Tested. |
| Mobile nav and 320px overflow | Toggle name stayed “Open navigation”; body min-width exceeded scrollbar viewport. | Keep state and viewport usable / Medium / Responsive/accessibility / Accessibility | Toggle label resets on outside close; body no longer enforces 320px min-width. JS/CSS reviewed. |
| Points shortcut and overview readability | Shortcut focused account instead of balance; overview omitted thousands separators. | Make update fast and values scannable / Low / Points / Usability | Balance receives deterministic focus/scroll and overview uses grouped numbers. Tested. |
| Active navigation was not exposed | Routes omitted active page and links lacked `aria-current`. | Expose location / Medium / Navigation / Accessibility | Route contexts and active-link markup updated. Tested. |

## Tested workflows

Pytest covers date parsing/display including `21 Sept 2026`, ISO compatibility, leap day, invalid dates, preserved card/points errors, lifecycle visibility, filtered and archived states, restore, export inclusion, and cancelled reminder exclusion. Browser audit coverage included the states in the matrix, with jobs off and data isolated under the audit and retest directories, including `.audit-ui-data`.

## Limitations

The browser used isolated audit/retest data directories, including `.audit-ui-data`; jobs were off and no live/NAS data was used. Archive confirmation was exercised on isolated synthetic data. Loading, network-failure, and offline behavior were not testable, and live Telegram delivery was not testable. The review is not exhaustive.
