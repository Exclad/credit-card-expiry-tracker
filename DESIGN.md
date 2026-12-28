---
name: Card Ledger
description: A private banking ledger for cards, annual fees and rewards.
colors:
  paper: "#101113"
  card: "#191a1d"
  ink: "#f6f3e9"
  copper: "#e8c89a"
  copper-dark: "#f2d4a6"
  surface-strong: "#101113"
  light-paper: "#f7f7f5"
  light-card: "#ffffff"
  light-link: "#79511d"
typography:
  display:
    fontFamily: '"Tenor Sans", sans-serif'
    fontSize: "clamp(36px, 4vw, 54px)"
    fontWeight: 400
    lineHeight: 1.05
    letterSpacing: "-.035em"
  section:
    fontFamily: '"Public Sans", sans-serif'
    fontSize: "22px"
    fontWeight: 560
    lineHeight: 1.24
    letterSpacing: "-.025em"
  body:
    fontFamily: '"Public Sans", Aptos, Inter, ui-sans-serif, system-ui, sans-serif'
    fontSize: "16px"
    fontWeight: 400
    lineHeight: 1.55
rounded:
  radius-small: "8px"
  radius: "14px"
spacing:
  portfolio-gap: "clamp(36px, 5vw, 84px)"
components:
  button-primary:
    backgroundColor: "{colors.copper}"
    textColor: "{colors.surface-strong}"
    rounded: "100px"
    padding: "0 21px"
  button-quiet:
    rounded: "100px"
    padding: "0 21px"
  field:
    rounded: "9px"
    padding: "11px 12px"
  navigation:
    padding: "0 15px"
  status:
    rounded: "99px"
    padding: "0 9px"
  engraving:
    rounded: "16px"
---

# Card Ledger

The annual fee calendar and wallet share the first row. Use graphite or soft white surfaces, gold for the selected month and main action, and sage for waived amounts. Show monetary values with aligned digits and explicit currency.

Page titles use Tenor Sans. Public Sans carries controls, numeric values and section headings. Both families ship locally with their licenses.

The wallet shows one card at a time. Use supplied art first, falling back to an engraved design with the issuer, card name and recorded last four digits. Keep the caption outside the artwork. Preserve native scrolling, keyboard links, previous and next controls and reduced motion.

Stack the wallet below the calendar at 900px. At 540px and below, group months in two rows with a shared scale. Each selection reveals the amount and included cards. List fees missing an exact date separately. Annual cost and year-specific outcomes use different scopes.
