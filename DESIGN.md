---
name: Card Ledger
description: Annual fees and rewards as stops on a line, in the order they arrive.
colors:
  surface: "#ffffff"
  pale: "#e1ecf1"
  ink: "#14273a"
  mute: "#47596a"
  red: "#d2311f"
  blue: "#0b63b5"
  green: "#12724a"
  dark-surface: "#0e1c29"
  dark-pale: "#1a3042"
  dark-ink: "#eef5f9"
  dark-red: "#ff5f4a"
  dark-blue: "#4ba6ff"
typography:
  display:
    fontFamily: 'Overpass, system-ui, sans-serif'
    fontSize: "3.125rem"
    fontWeight: 800
    lineHeight: 1.04
    letterSpacing: "-.035em"
  body:
    fontFamily: 'Overpass, system-ui, sans-serif'
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.45
spacing:
  side: "33.75rem"
  track: ".625rem"
  row: "4.375rem"
components:
  button:
    rounded: "1.5625rem"
    padding: ".1875rem 1.25rem 0"
  box:
    rounded: "1.25rem"
    padding: "1.5rem 1.625rem 1.75rem"
---

# Card Ledger

The app is a transit line. Fees travel on the red line and rewards on the blue one. Time runs down the line: past stops sit above "You are here", future stops below it.

The lines only ever mean time. Do not use a red or blue track as decoration. The two places it appears outside the line are the year line on Fees, which is also time, and the plain card drawn for a card without a picture.

The pale panel on the left holds the line. The white panel on the right holds the chosen thing. My cards and the card form use the left panel for search and for a live preview.

A stop's shape carries its state, never colour alone: ring for open, filled centre for overdue, clock for waiting on the bank, tick for waived, bar for paid. A gap of more than 45 days stretches the line.

Overpass, a typeface drawn from road signs, sets everything. Digits are tabular. Monospace is for commands and setting names.

Write the way the cardholder would say it: "They waived it", "I paid it", "Still waiting". Use sentence case, full dates in headlines and short dates on the line.

On phones and small tablets there is one column. The chosen stop opens where it stands on the line, and navigation moves to the bottom of the screen.
