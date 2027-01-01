"""Turn stored fees, points and messages into the dated stops the pages draw.

Time runs along every line: what has passed comes before "You are here" and what
is still to come follows it. Fees travel on the red line and rewards on the blue.
"""
from __future__ import annotations

import re
from datetime import date

from .domain import display_date

OPEN = ("upcoming", "charged", "waiver_requested")
FAR_APART = 45  # days between two stops before the line leaves a visible gap
OUTCOME = {"waived": "Waived", "paid": "Paid", "charged": "Charged", "waiver_requested": "Asked for a waiver", "upcoming": "Fee date"}


def card_label(card) -> str:
    bank, name = card["bank"] or "", card["name"] or ""
    return name if name.casefold().startswith(bank.casefold()) else f"{bank} {name}"


def short_day(on: date) -> str:
    return f"{on.day} {on:%b}".replace("Sep", "Sept")


def page_date(value) -> str:
    """The stored date as people write it: 2 Nov 2026, without a leading zero."""
    return re.sub(r"^0(?=\d [A-Z])", "", display_date(value))


def long_day(on: date, today: date) -> str:
    return f"{on:%A} {on.day} {on:%B}" + (f" {on.year}" if on.year != today.year else "")


def plain_day(on: date, today: date) -> str:
    return f"{on.day} {on:%B}" + (f" {on.year}" if on.year != today.year else "")


def money(cents: int | None, currency: str) -> str:
    value = int(cents or 0)
    return f"{currency} {value // 100:,}.{value % 100:02d}"


def days_late(days: int) -> str:
    return f"{days} day{'s' if days != 1 else ''} overdue"


def lay_line(stops: list[dict], today: date, here: bool = True) -> list[dict]:
    """Order stops around today and record where each coloured line starts and ends.

    A stop may set ``ahead`` when its date alone cannot say which side of today it is on.
    """
    def is_ahead(stop):
        return stop["ahead"] if "ahead" in stop else stop["on"] >= today

    ordered = sorted(stops, key=lambda stop: stop["on"])
    rows = [stop for stop in ordered if not is_ahead(stop)]
    passed = len(rows)
    if here:
        rows.append({"key": "here", "kind": "here", "on": today, "state": "here"})
    rows.extend(stop for stop in ordered if is_ahead(stop))
    fees = [index for index, row in enumerate(rows) if row["kind"] == "fee"]
    points = [index for index, row in enumerate(rows) if row["kind"] == "points"]
    if here:
        fees, points = ([*found, passed] if found else [] for found in (fees, points))
    for index, row in enumerate(rows):
        lines = []
        if fees and index >= min(fees):
            # Another year of fees always follows, so the red line never terminates.
            lines += ["r"] + (["r-start"] if index == min(fees) else [])
        if points and min(points) <= index <= max(points):
            lines += ["b"] + (["b-start"] if index == min(points) else []) + (["b-end"] if index == max(points) else [])
        if index and (max(row["on"], today) - max(rows[index - 1]["on"], today)).days > FAR_APART:
            lines.append("far")
        row["lines"] = " ".join(lines)
        row["day"] = short_day(row["on"])
        row["year"] = row["on"].year if row["on"].year != today.year and row["kind"] != "here" else None
    return rows


def years_so_far(cycles, current_id: int) -> list[dict]:
    """Earlier fee dates for one card, oldest first, without the one being shown."""
    current = next((row for row in cycles if row["id"] == current_id), None)
    if current is None:
        return []
    earlier = [row for row in cycles if row["occurrence_date"] < current["occurrence_date"]]
    return [{"id": row["id"], "year": row["occurrence_date"][:4], "status": row["status"],
             "label": {"upcoming": "Not recorded", "charged": "Charged", "waiver_requested": "Waiting to hear"}.get(row["status"], OUTCOME[row["status"]])}
            for row in sorted(earlier, key=lambda row: row["occurrence_date"])][-4:]


def in_order(plan: list[dict], today: date) -> list[dict]:
    """Date order, with repeats of the same reminder folded into its first date."""
    rows: list[dict] = []
    for item in sorted(plan, key=lambda item: item["on"]):
        if rows and rows[-1]["text"] == item["text"]:
            rows[-1]["again"].append(short_day(item["on"]))
        else:
            rows.append({"day": short_day(item["on"]), "year": item["on"].year if item["on"].year != today.year else None, "text": item["text"], "again": []})
    return rows


def what_happens_next(cycle, amount: str, bank: str, queue, today: date) -> list[dict]:
    plan = []
    for reminder in queue:
        if reminder["entity_type"] == "fee_cycle" and reminder["entity_id"] == str(cycle["id"]):
            on = max(today, date.fromisoformat(reminder["scheduled_on"]))
            text = f"to chase {bank}" if reminder["kind"] == "waiver_followup" else "about this fee" if cycle["status"] == "charged" else "to ask for a waiver"
            plan.append({"on": on, "text": f"Telegram reminder {text}"})
    fee_date = date.fromisoformat(cycle["occurrence_date"])
    if fee_date >= today:
        plan.append({"on": fee_date, "text": f"Fee date, {amount}"})
    if cycle["status"] == "waiver_requested" and not plan and cycle["next_follow_up_on"]:
        plan.append({"on": max(today, date.fromisoformat(cycle["next_follow_up_on"])), "text": f"Chase {bank}"})
    return in_order(plan, today)


def fee_stop(card, cycle, cycles, queue, today: date, currency: str) -> dict:
    """Describe one fee date: where it sits on the line and what to do about it."""
    fee_date = date.fromisoformat(cycle["occurrence_date"])
    status, bank = cycle["status"], card["bank"]
    amount = money(cycle["charged_amount_cents"] if cycle["charged_amount_cents"] is not None else card["annual_fee_cents"], currency)
    on = date.fromisoformat(cycle["next_follow_up_on"] or cycle["occurrence_date"]) if status in OPEN else fee_date
    if status == "charged":
        on = min(on, today)
    snoozed = date.fromisoformat(cycle["snoozed_until"]) if status in OPEN and cycle["snoozed_until"] and cycle["snoozed_until"] > today.isoformat() else None
    if snoozed:
        on = max(on, snoozed)
    late = (today - on).days
    history = years_so_far(cycles, cycle["id"])
    last = next((row["status"] for row in reversed(history) if row["status"] in {"waived", "paid"}), None)

    if status == "waiver_requested":
        sub = "Chase your waiver"
        headline = f"Chase {bank}, {days_late(late)}" if late > 0 else f"Chase {bank} by {long_day(on, today)}"
        asked = date.fromisoformat(cycle["asked_on"]) if cycle["asked_on"] else None
        note = f"You asked for a waiver on {plain_day(asked, today)}." if asked else "You asked for a waiver."
        if cycle["charged_amount_cents"]:
            note += f" The {amount} fee is already on your bill."
    elif status == "charged":
        sub, headline = f"Charged, {amount}", f"{amount} is on your bill"
        note = "Ask for a waiver, or record it once you’ve paid."
    elif status == "upcoming" and late > 0:
        sub, headline = f"Fee, {amount}", f"The fee date was {long_day(fee_date, today)}"
        note = f"It’s {days_late(late)}. Check your bill, then record what happened."
    elif status == "upcoming":
        sub, headline = f"Fee, {amount}", f"{amount} on {long_day(fee_date, today)}"
        note = {"waived": f"{bank} waived it last time, so ask again.", "paid": "You paid it last time. It’s worth asking for a waiver."}.get(last, "Ask for a waiver before then, or record what happens.")
    else:
        sub = headline = f"{OUTCOME[status]} for {fee_date.year}"
        note = f"Nothing to do. The fee date is {long_day(fee_date, today)}."
    if snoozed:
        note += f" Snoozed until {plain_day(snoozed, today)}."
        sub += ", snoozed"
    elif late > 0 and status in {"upcoming", "waiver_requested"}:
        sub += f", {days_late(late)}"
    return {"key": f"fee-{cycle['id']}", "kind": "fee", "on": on, "state": "late" if late > 0 and status in OPEN else status,
            "title": card_label(card), "sub": sub, "headline": headline, "note": note, "amount": amount, "card": card, "cycle": cycle,
            "history": history, "next_day": short_day(fee_date), "next_year": fee_date.year,
            "plan": what_happens_next(cycle, amount, bank, queue, today) if status in OPEN else [],
            "href": f"/cards/{card['id']}?cycle={cycle['id']}", "open": status in OPEN}


def reward_stop(expiry, account, cards, queue, today: date) -> dict:
    """Describe a confirmed expiry. Its outcome never changes the balance."""
    on = date.fromisoformat(expiry["expires_on"])
    late = (today - on).days
    balance = account["balance"] if account else None
    note = f"From your balance of {balance:,}." if balance is not None else "No balance recorded yet."
    if expiry["note"]:
        note += f" {expiry['note'].rstrip('.')}."
    plan = [{"on": max(today, date.fromisoformat(row["scheduled_on"])), "text": "Telegram reminder to use them"}
            for row in queue if row["entity_type"] == "reward_expiry" and row["entity_id"] == str(expiry["id"])]
    if late <= 0:
        plan.append({"on": on, "text": f"{expiry['amount']:,} expire"})
    return {"key": f"points-{expiry['id']}", "kind": "points", "on": on, "state": "late" if late > 0 else "open",
            "title": f"{expiry['amount']:,} {expiry['account_name']}", "sub": "Expiry passed, confirm what happened" if late > 0 else "Points expire",
            "headline": f"Expired on {long_day(on, today)}" if late > 0 else f"Expire on {long_day(on, today)}",
            "note": ("Record whether you used them. " if late > 0 else "") + note, "plan": in_order(plan, today), "expiry": expiry, "account": account, "cards": cards,
            "card": next((card for card in cards if card["image_filename"]), None), "href": f"/points/accounts/{expiry['account_id']}#expiries", "open": True}
