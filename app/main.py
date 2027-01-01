from __future__ import annotations

import calendar
import csv
import hashlib
import io
import hmac
import secrets
import asyncio
import uuid
import logging
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .config import Settings, load_settings
from .db import Database
from .domain import display_date, next_annual_fee
from .lease import BackgroundLease
from .route import OPEN, OUTCOME, card_label, fee_stop, lay_line, long_day, money, page_date, reward_stop, short_day
from .services import Tracker, import_legacy
from .telegram import BotHandler, TelegramClient, safe_delivery_error

ROOT = Path(__file__).resolve().parents[1]
logger = logging.getLogger(__name__)


def parse_user_date(value: object) -> date:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("A valid date is required")
    normalized = raw.replace("Sept", "Sep")
    for pattern in ("%d %b %Y", "%d %B %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(normalized, pattern).date()
        except ValueError:
            pass
    raise ValueError("Use a date such as 21 Sept 2026")


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.database_path)
    tracker = Tracker(db, cfg.timezone)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        cfg.card_image_dir.mkdir(parents=True, exist_ok=True)
        db.migrate()
        if cfg.legacy_cards_file or cfg.legacy_tags_file:
            import_legacy(db, cfg.legacy_cards_file, cfg.legacy_tags_file, cfg.legacy_cards_file.parent / "card_images" if cfg.legacy_cards_file else None, cfg.card_image_dir)
        task = asyncio.create_task(background_loop(cfg,tracker)) if cfg.start_background_jobs else None
        if not cfg.start_background_jobs and cfg.telegram_bot_token:
            logger.warning("Telegram is configured but scheduled delivery is disabled: set START_BACKGROUND_JOBS=true")
        try: yield
        finally:
            if task:
                task.cancel()
                try: await task
                except asyncio.CancelledError: pass

    app = FastAPI(title="Card Ledger", lifespan=lifespan)
    app.state.settings, app.state.db, app.state.tracker = cfg, db, tracker
    # The configured folder wins; artwork shipped with the source fills any gaps.
    image_dirs = [cfg.card_image_dir, *([cfg.bundled_image_dir] if cfg.bundled_image_dir else [])]
    templates = Jinja2Templates(directory=ROOT / "templates")
    templates.env.filters["date_display"] = page_date
    templates.env.filters['cents_display'] = lambda value: f'{int(value or 0) // 100:,}.{int(value or 0) % 100:02d}'
    static = ROOT / "static"
    static.mkdir(exist_ok=True)
    asset_version = hashlib.sha256(
        b"".join((static / name).read_bytes() for name in ("app.css", "app.js"))
    ).hexdigest()[:12]
    app.mount("/static", StaticFiles(directory=static), name="static")

    @app.exception_handler(ValueError)
    async def invalid_input(_request: Request, exc: ValueError):
        return JSONResponse({"detail":str(exc)},status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if 'text/html' in request.headers.get('accept',''):
            messages = {403: 'This form expired or could not be verified. Reload the page and try again.',
                        404: 'This page or record could not be found.', 400: 'The request could not be read.'}
            response = page(request, 'error.html', status_code=exc.status_code,
                            message=messages.get(exc.status_code, str(exc.detail)))
            response.status_code = exc.status_code
            return response
        return JSONResponse({'detail': exc.detail}, status_code=exc.status_code, headers=exc.headers)

    @app.middleware("http")
    async def csrf_cookie(request: Request, call_next):
        token = request.cookies.get("csrf_token") or secrets.token_urlsafe(32)
        request.state.csrf_token = token
        response = await call_next(request)
        if "csrf_token" not in request.cookies:
            response.set_cookie("csrf_token", token, secure=cfg.cookie_secure, httponly=True, samesite="strict")
        return response

    async def protected_form(request: Request):
        form = await request.form()
        submitted, cookie = str(form.get("csrf_token") or ""), str(request.cookies.get("csrf_token") or "")
        if not submitted or not cookie or not hmac.compare_digest(submitted,cookie):
            raise HTTPException(403, "Invalid CSRF token")
        return form

    def local_today() -> date:
        return datetime.now(cfg.timezone).date()

    def snooze_default(cycle) -> date:
        """Suggest the fee date, or a week from now once that is no longer ahead."""
        today = local_today()
        planned = date.fromisoformat(cycle["snoozed_until"] or cycle["occurrence_date"])
        return planned if planned > today else today + timedelta(days=7)

    templates.env.globals["snooze_default"] = snooze_default
    templates.env.filters["card_label"] = card_label
    templates.env.filters["long_day"] = lambda value: long_day(value if isinstance(value, date) else date.fromisoformat(str(value)[:10]), local_today())
    templates.env.filters["short_day"] = lambda value: short_day(value if isinstance(value, date) else date.fromisoformat(str(value)[:10]))
    templates.env.globals["reminders_ready"] = bool(cfg.telegram_bot_token and cfg.telegram_chat_ids and cfg.start_background_jobs)
    templates.env.filters["next_anniversary"] = lambda anchor: next_annual_fee(date.fromisoformat(anchor), local_today())

    def points_context():
        accounts, history = tracker.points_dashboard()
        preferences = tracker.telegram_preferences()
        accounts = [dict(account) for account in accounts]
        expiries = tracker.pending_reward_expiries()
        for account in accounts:
            recorded = datetime.fromisoformat(account['recorded_at']) if account['recorded_at'] else None
            if recorded and recorded.tzinfo is None:
                recorded = recorded.replace(tzinfo=cfg.timezone)
            account['check_due_on'] = (recorded.astimezone(cfg.timezone).date() + timedelta(days=account['balance_check_days'] or preferences['points_stale_days'])) if recorded else None
            account['is_stale'] = not recorded or (preferences['points_enabled'] and account['reminders_enabled'] and account['check_due_on'] <= local_today())
            account['next_expiry'] = next((row for row in expiries if row['account_id'] == account['id']), None)
        return {'accounts': accounts, 'history': history, 'preferences': preferences,
                'expiries': expiries, 'latest_entry': next((row for row in history if not row['archived_on']), None),
                'stale_account_count': sum(account['is_stale'] for account in accounts)}

    def page(request: Request, template: str, **context):
        return templates.TemplateResponse(request=request, name=template, context={"settings": cfg, "today": local_today(), "csrf_token": request.state.csrf_token, "submission_key": uuid.uuid4().hex, "asset_version": asset_version, **context})

    def image_options():
        return sorted({p.name for folder in image_dirs for p in folder.iterdir() if p.is_file() and p.suffix.lower() in {".png",".jpg",".jpeg",".webp"}})

    def validate_image(values: dict):
        filename=values.get("image_filename") or ""
        if filename and (filename != Path(filename).name or filename not in image_options()): raise ValueError("Select an available card image")

    def local_return_to(value: object, default: str = "/") -> str:
        target = str(value or default)
        parsed = urlsplit(target)
        if not target.startswith("/") or target.startswith("//") or "\\" in target or parsed.scheme or parsed.netloc:
            return default
        return target

    def card_form_error(request: Request, values: dict, message: str, card_id: str | None = None):
        existing = tracker.get_card(card_id) if card_id else None
        card = dict(existing["card"]) if existing else {}
        card.update(values)
        if card_id: card["id"] = card_id
        response = page(request, "card_form.html", active_page="cards", card=card, is_editing=bool(card_id), form_values=values,
                        card_tags=values.get("tags", ", ".join(existing["tags"]) if existing else ""), errors={"form": message}, image_options=image_options())
        response.status_code = 422
        return response

    def fee_form_error(request: Request, cycle_id: int, message: str):
        with db.connect() as conn:
            row = conn.execute("SELECT card_id FROM fee_cycles WHERE id=?", (cycle_id,)).fetchone()
        if not row: raise HTTPException(404, "Fee cycle not found")
        detail = tracker.get_card(row[0])
        if not detail: raise HTTPException(404, "Card not found")
        detail['cycles'].sort(key=lambda row: row['id'] != cycle_id)
        response = page(request, "card_detail.html", active_page="cards", flash={"kind": "error", "message": message}, **detail, **card_page_context(detail, cycle_id))
        response.status_code = 422
        return response

    def route_stops(cards, open_ids, rewards, queue):
        """Open fees, fees settled ahead of their date, and confirmed point expiries."""
        today = local_today()
        by_card = tracker.cycles_by_card()
        stops = [fee_stop(card, cycle, by_card[card['id']], queue, today, cfg.currency) for card in cards for cycle in by_card.get(card['id'], [])
                 if cycle['id'] in open_ids or (cycle['status'] not in OPEN and cycle['occurrence_date'] >= today.isoformat())]
        accounts = {account['id']: account for account in rewards['accounts']}
        linked = tracker.cards_by_account()
        return stops + [reward_stop(row, accounts.get(row['account_id']), linked.get(row['account_id'], []), queue, today) for row in rewards['expiries']]

    def fee_calendar(cards):
        # Nominal annual fees count each active card once, even with old open cycles.
        months = [dict(name=name.replace('Sep', 'Sept'), full=calendar.month_name[index], cents=0, cards=[]) for index, name in enumerate(calendar.month_abbr) if index]
        for card in cards:
            if card['fee_anchor_date'] and card['annual_fee_cents']:
                month = months[date.fromisoformat(card['fee_anchor_date']).month - 1]
                month['cards'].append(card)
                month['cents'] += card['annual_fee_cents']
        undated = [card for card in cards if card['annual_fee_cents'] > 0 and not card['fee_anchor_date']]
        return {'months': months, 'peak': max(months, key=lambda month: month['cents']), 'undated': undated,
                'unplaced': sum(card['annual_fee_cents'] for card in undated), 'annual_fee_total': sum(card['annual_fee_cents'] for card in cards)}

    def card_page_context(detail, selected_id=None):
        """One card's own line: every fee date, what was recorded, and the next one."""
        card, today = detail['card'], local_today()
        cycles = tracker.cycles_by_card().get(card['id'], []) if not card['cancelled_on'] else []
        events = {}
        for event in detail['events']:
            events.setdefault(event['cycle_id'], []).insert(0, event)
        rows = []
        for cycle in cycles:
            settled = next((event for event in reversed(events.get(cycle['id'], [])) if event['status'] in {'waived', 'paid'}), None)
            on = date.fromisoformat(cycle['occurrence_date'])
            late = cycle['status'] == 'upcoming' and on < today
            cents = settled['amount_cents'] if settled else cycle['charged_amount_cents'] if cycle['charged_amount_cents'] is not None else card['annual_fee_cents']
            rows.append({'key': f"cycle-{cycle['id']}", 'kind': 'fee', 'on': on, 'state': 'late' if late else cycle['status'], 'cycle': cycle,
                         'title': {'upcoming': 'Not recorded yet' if late else 'Next fee', 'waiver_requested': 'Waiting to hear'}.get(cycle['status'], OUTCOME[cycle['status']]),
                         'sub': money(cents, cfg.currency) + (', usual fee' if settled and settled['amount_estimated'] else ''), 'href': f"/cards/{card['id']}?cycle={cycle['id']}", 'events': events.get(cycle['id'], [])})
        current = next((cycle for cycle in cycles if cycle['id'] == selected_id), None)
        queue = tracker.notification_queue(tracker.telegram_preferences()) if current else []
        return {'rows': lay_line(rows, today) if rows else [], 'accounts': tracker.accounts_by_card().get(card['id'], []),
                'stop': fee_stop(card, current, cycles, queue, today, cfg.currency) if current else None}

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request, tag: str | None = None, q: str | None = None, view: str | None = None):
        cards = tracker.list_cards(tag, q)
        total_cards = tracker.list_cards()
        for card in total_cards:
            tracker.ensure_fee_cycle(card['id'], local_today())
        with db.connect() as conn:
            tags = conn.execute("SELECT DISTINCT t.name FROM tags t JOIN card_tags ct ON ct.tag_id=t.id JOIN cards c ON c.id=ct.card_id WHERE c.cancelled_on IS NULL ORDER BY t.name").fetchall()
            upcoming = conn.execute("""SELECT f.*,c.bank,c.name,c.annual_fee_cents,c.image_filename FROM fee_cycles f JOIN cards c ON c.id=f.card_id
              WHERE c.cancelled_on IS NULL AND f.status IN ('upcoming','charged','waiver_requested')
              AND (c.annual_fee_cents>0 OR f.charged_amount_cents>0 OR f.status!='upcoming')""").fetchall()
            archived_count = conn.execute("SELECT count(*) FROM cards WHERE cancelled_on IS NOT NULL").fetchone()[0]
        missing_fee_dates = [card for card in total_cards if card['annual_fee_cents'] > 0 and not card['fee_anchor_date']]
        today = local_today()
        actions = []
        for row in upcoming:
            item = dict(row)
            action_date = date.fromisoformat(item['next_follow_up_on'] or item['occurrence_date'])
            if item['status'] == 'charged':
                action_date = min(action_date, today)
            item['is_snoozed'] = bool(item['snoozed_until'] and item['snoozed_until'] > today.isoformat())
            if item['is_snoozed']:
                action_date = max(action_date, date.fromisoformat(item['snoozed_until']))
            item['action_on'] = action_date
            item['days_until'] = (action_date - today).days
            item['action_label'] = {'waiver_requested': 'Follow up on waiver', 'charged': 'Resolve charged fee'}.get(item['status'], 'Review annual fee')
            actions.append(item)
        actions.sort(key=lambda item: (item['action_on'], item['id']))
        rewards = points_context()
        if view == "cards": return page(request,"cards.html",active_page="cards",cards=cards,total_cards=total_cards,archived_count=archived_count,tags=tags,selected_tag=tag,query=q or "",archived_view=False)
        report = tracker.fee_outcomes(today.year)
        queue = tracker.notification_queue(rewards['preferences'])
        rows = lay_line(route_stops(total_cards, {item['id'] for item in actions}, rewards, queue), today)
        stops = [row for row in rows if row['kind'] != 'here']
        wanted = next((stop for stop in stops if stop['key'] == request.query_params.get('stop')), None)
        selected = wanted or next((stop for stop in stops if stop['open']), stops[0] if stops else None)
        return page(request, "dashboard.html", active_page="overview", cards=total_cards, upcoming=actions, rows=rows, stops=stops, selected=selected,
                    fee_totals=report['totals'], next_alert=queue[0] if queue else None,
                    estimates={r['status'] for r in report['outcomes'] if r['amount_estimated']},
                    open_fee_count=len(actions), due_fee_count=sum(item['days_until'] <= 0 for item in actions),
                    annual_fee_total=sum(card['annual_fee_cents'] for card in total_cards), missing_fee_dates=missing_fee_dates,
                    fee_free_cards=[card for card in total_cards if not card['annual_fee_cents'] and not any(stop['kind'] == 'fee' and stop['card']['id'] == card['id'] for stop in stops)],
                    card_accounts=tracker.accounts_by_card(), points_accounts=rewards['accounts'], latest_entry=rewards['latest_entry'], preferences=rewards['preferences'],
                    stale_account_count=rewards['stale_account_count'])

    @app.get("/cards",response_class=HTMLResponse)
    def cards_page(request: Request,tag: str | None=None,q: str | None=None):
        cards=tracker.list_cards(tag,q)
        archived_view = request.query_params.get("archived") == "1"
        with db.connect() as conn:
            tag_scope = "IS NOT NULL" if archived_view else "IS NULL"
            tags=conn.execute(f"SELECT DISTINCT t.name FROM tags t JOIN card_tags ct ON ct.tag_id=t.id JOIN cards c ON c.id=ct.card_id WHERE c.cancelled_on {tag_scope} ORDER BY t.name").fetchall()
            archived_count=conn.execute("SELECT count(*) FROM cards WHERE cancelled_on IS NOT NULL").fetchone()[0]
        cards = tracker.list_cards(tag, q, archived=archived_view)
        return page(request,"cards.html",active_page="cards",cards=cards,total_cards=tracker.list_cards(archived=archived_view),archived_count=archived_count,archived_view=archived_view,tags=tags,selected_tag=tag,query=q or "")

    @app.get("/cards/new", response_class=HTMLResponse)
    def new_card(request: Request):
        return page(request, "card_form.html", active_page="cards", card=None, card_tags="", errors={}, image_options=image_options())

    @app.post("/cards")
    async def create_card(request: Request):
        values = dict(await protected_form(request))
        try:
            validate_image(values)
            if not values.get("bank") or not values.get("name"):
                raise ValueError("Bank and card name are required")
            if not str(values.get('annual_fee') or '').strip():
                raise ValueError('Annual fee is required; use 0 for a fee-free card')
            for key in ("fee_anchor_date", "cancelled_on"):
                if values.get(key): values[key] = parse_user_date(values[key]).isoformat()
            card_id = tracker.save_card(values, creation_key=values.get('submission_key') or None)
        except ValueError as exc:
            return card_form_error(request, values, str(exc))
        tracker.ensure_fee_cycle(card_id, local_today())
        return RedirectResponse(f"/cards/{card_id}", 303)

    @app.get("/cards/{card_id}", response_class=HTMLResponse)
    def card_detail(request: Request, card_id: str, cycle: int | None = None):
        detail = tracker.get_card(card_id)
        if not detail: raise HTTPException(404)
        if detail["card"]["cancelled_on"]:
            detail["cycles"] = []
        else:
            tracker.ensure_fee_cycle(card_id, local_today())
            detail = tracker.get_card(card_id)
            if cycle is not None:
                selected = next((row for row in detail['cycles'] if row['id'] == cycle), None)
                if selected is None:
                    raise HTTPException(404, 'Fee cycle not found for this card')
            else:
                # Open on the oldest fee that still needs something, as the overview does.
                selected = min((row for row in detail['cycles'] if row['status'] in OPEN), key=lambda row: row['occurrence_date'], default=next(iter(detail['cycles']), None))
            if selected is not None:
                detail['cycles'] = [selected] + [row for row in detail['cycles'] if row['id'] != selected['id']]
        return page(request, "card_detail.html", active_page="cards", **detail, **card_page_context(detail, detail['cycles'][0]['id'] if detail['cycles'] else None))

    @app.get("/cards/{card_id}/edit", response_class=HTMLResponse)
    def edit_card(request: Request, card_id: str):
        detail = tracker.get_card(card_id)
        if not detail: raise HTTPException(404)
        return page(request, "card_form.html", active_page="cards", card=detail["card"], card_tags=", ".join(detail["tags"]), errors={}, image_options=image_options())

    @app.post("/cards/{card_id}")
    async def update_card(request: Request, card_id: str):
        existing = tracker.get_card(card_id)
        if not existing: raise HTTPException(404)
        values=dict(await protected_form(request))
        if existing["card"]["cancelled_on"]:
            return card_form_error(request, values, "Archived cards must be restored before editing", card_id)
        try:
            validate_image(values)
            for key in ("fee_anchor_date", "cancelled_on"):
                if values.get(key): values[key] = parse_user_date(values[key]).isoformat()
            tracker.save_card(values, card_id)
        except ValueError as exc:
            return card_form_error(request, values, str(exc), card_id)
        tracker.ensure_fee_cycle(card_id, local_today())
        return RedirectResponse(f"/cards/{card_id}", 303)

    @app.post("/cards/{card_id}/delete")
    async def delete_card(request: Request, card_id: str):
        await protected_form(request)
        if not tracker.delete_card(card_id): raise HTTPException(404)
        return RedirectResponse("/", 303)

    @app.post("/cards/{card_id}/restore")
    async def restore_card(request: Request, card_id: str):
        await protected_form(request)
        if not tracker.restore_card(card_id): raise HTTPException(404)
        return RedirectResponse(f"/cards/{card_id}", 303)

    @app.post("/fee-cycles/{cycle_id}/status")
    async def fee_status(request: Request, cycle_id: int):
        form = await protected_form(request)
        status = str(form.get("status") or "")
        if not status:
            raise HTTPException(422, "Fee status is required")
        with db.connect() as conn:
            archived = conn.execute("SELECT c.cancelled_on FROM fee_cycles f JOIN cards c ON c.id=f.card_id WHERE f.id=?", (cycle_id,)).fetchone()
        if archived is None: raise HTTPException(404, "Fee cycle not found")
        if archived[0]: return fee_form_error(request, cycle_id, "Archived cards have no active fee actions")
        try:
            happened_on = parse_user_date(form.get("happened_on") or local_today())
            next_follow_up = parse_user_date(form["next_follow_up_on"]) if form.get("next_follow_up_on") else None
        except (KeyError, ValueError):
            return fee_form_error(request, cycle_id, "Use a valid date such as 21 Sept 2026")
        try:
            tracker.transition_fee(cycle_id, status, happened_on, str(form.get("note") or ""), str(form.get("idempotency_key") or "") or None, next_follow_up, form.get("amount"))
        except KeyError:
            raise HTTPException(404, "Fee cycle not found")
        except ValueError as exc:
            return fee_form_error(request, cycle_id, str(exc))
        return RedirectResponse(local_return_to(form.get("return_to")), 303)

    @app.post("/fee-cycles/{cycle_id}/snooze")
    async def fee_snooze(request: Request, cycle_id: int):
        form = await protected_form(request)
        try:
            until = parse_user_date(form.get("until"))
        except ValueError:
            return fee_form_error(request, cycle_id, "Use a valid snooze date such as 21 Sept 2026")
        if until <= local_today():
            return fee_form_error(request, cycle_id, 'Choose a future date to snooze this reminder')
        try:
            with db.connect() as conn:
                archived = conn.execute("SELECT c.cancelled_on FROM fee_cycles f JOIN cards c ON c.id=f.card_id WHERE f.id=?", (cycle_id,)).fetchone()
            if not archived: raise KeyError
            if archived[0]: return fee_form_error(request, cycle_id, "Archived cards have no active fee actions")
            tracker.snooze_fee(cycle_id, until)
        except KeyError: raise HTTPException(404, "Fee cycle not found")
        return RedirectResponse(local_return_to(form.get("return_to")), 303)

    @app.get("/points", response_class=HTMLResponse)
    def points(request: Request):
        rewards = points_context()
        with db.connect() as conn:
            unresolved_points_count = conn.execute("SELECT count(*) FROM unresolved_points_imports WHERE resolved_account_id IS NULL").fetchone()[0]
            unresolved = conn.execute("SELECT u.*,c.bank,c.name card_name FROM unresolved_points_imports u LEFT JOIN cards c ON c.id=u.card_id WHERE u.resolved_account_id IS NULL ORDER BY u.id").fetchall()
        flash = {"kind": "success", "message": "Points balance saved."} if request.query_params.get('result') == 'saved' else None
        selected = next((account for account in rewards['accounts'] if account['name'].casefold() == request.query_params.get('account', '').casefold()), None)
        archived_accounts = [row for row in tracker.points_dashboard(include_archived=True)[0] if row['archived_on']]
        today, linked = local_today(), tracker.cards_by_account()
        by_id = {account['id']: account for account in rewards['accounts']}
        queue = tracker.notification_queue(rewards['preferences'])
        rows = [reward_stop(row, by_id.get(row['account_id']), linked.get(row['account_id'], []), queue, today) for row in rewards['expiries']]
        for account in rewards['accounts']:
            if account['check_due_on'] and rewards['preferences']['points_enabled'] and account['reminders_enabled']:
                due = account['check_due_on'] <= today
                rows.append({'key': f"check-{account['id']}", 'kind': 'points', 'on': account['check_due_on'], 'state': 'late' if due else 'open', 'title': account['name'],
                             'sub': 'Check your balance, it’s due' if due else 'Check your balance', 'href': f"/points?account={quote(account['name'])}#record-points", 'account_name': account['name']})
        return page(request, "points.html", active_page="points", rows=lay_line(rows, today) if rows else [], **rewards, archived_accounts=archived_accounts, unresolved_points_count=unresolved_points_count,
                    unresolved=unresolved, flash=flash, form_values={'account_id': str(selected['id']) if selected else ('new' if not rewards['accounts'] else '')})

    def reward_account_page(request, account_id, *, flash=None, form_values=None, expiry_values=None, status_code=200):
        try:
            detail = tracker.reward_account(account_id)
        except KeyError:
            raise HTTPException(404, 'Reward account not found') from None
        expiry_total = sum(row['amount'] for row in detail['expiries'] if not row['resolution'])
        today = local_today()
        rows = lay_line([{'key': f"expiry-{row['id']}", 'kind': 'points', 'on': date.fromisoformat(row['expires_on']), 'expiry': row,
                          'state': 'waived' if row['resolution'] == 'redeemed' else 'paid' if row['resolution'] else 'late' if row['expires_on'] < today.isoformat() else 'open'}
                         for row in detail['expiries']], today) if detail['expiries'] else []
        return templates.TemplateResponse(request=request, name='reward_account.html', status_code=status_code,
            context={'settings':cfg,'today':local_today(),'csrf_token':request.state.csrf_token,'submission_key':uuid.uuid4().hex,
                     'asset_version':asset_version,'active_page':'points',**detail,'rows':rows,'cards':tracker.list_cards(scope='all'),
                     'preferences':tracker.telegram_preferences(),'expiry_total':expiry_total,'flash':flash,
                     'form_values':form_values,'expiry_values':expiry_values or {}})

    @app.get('/points/accounts/{account_id}', response_class=HTMLResponse)
    def reward_account(request: Request, account_id: int):
        message = {'saved':'Reward account saved.','archived':'Account archived; balances and history are preserved.',
                   'restored':'Reward account restored.','expiry-saved':'Confirmed expiry saved.','resolved':'Expiry updated. Your recorded balance is unchanged.'}.get(request.query_params.get('result'))
        return reward_account_page(request,account_id,flash={'kind':'success','message':message} if message else None)

    @app.post('/points/accounts/{account_id}')
    async def reward_account_save(request: Request, account_id: int):
        form = await protected_form(request)
        reward_account_page(request,account_id)
        try:
            tracker.save_reward_account(account_id,str(form.get('name') or ''),str(form.get('pool_type') or ''),
                                        form.get('balance_check_days'),form.get('reminders_enabled') == 'on',form.getlist('card_ids'))
        except ValueError as exc:
            values = dict(form); values['card_ids'] = form.getlist('card_ids')
            return reward_account_page(request,account_id,flash={'kind':'error','message':str(exc)},form_values=values,status_code=422)
        return RedirectResponse(f'/points/accounts/{account_id}?result=saved',303)

    @app.post('/points/accounts/{account_id}/{action}')
    async def reward_account_archive(request: Request, account_id: int, action: str):
        await protected_form(request)
        reward_account_page(request,account_id)
        if action not in {'archive','restore'}:
            raise HTTPException(404)
        tracker.archive_reward_account(account_id,action == 'archive')
        return RedirectResponse(f'/points/accounts/{account_id}?result={"archived" if action == "archive" else "restored"}',303)

    @app.post('/points/accounts/{account_id}/expiries/save')
    async def reward_expiry_save(request: Request, account_id: int):
        form = await protected_form(request)
        reward_account_page(request,account_id)
        try:
            expiry_id = int(form['expiry_id']) if form.get('expiry_id') else None
            if expiry_id is not None and not 1 <= expiry_id <= 2**63-1:
                raise ValueError('Invalid expiry record')
            tracker.save_reward_expiry(account_id,form.get('amount'),parse_user_date(form.get('expires_on')),str(form.get('note') or ''),
                                       expiry_id=expiry_id,creation_key=str(form.get('submission_key') or '') or None)
        except KeyError:
            raise HTTPException(404,'Reward expiry not found') from None
        except ValueError as exc:
            return reward_account_page(request,account_id,flash={'kind':'error','message':str(exc)},expiry_values=dict(form),status_code=422)
        return RedirectResponse(f'/points/accounts/{account_id}?result=expiry-saved#expiries',303)

    @app.post('/points/accounts/{account_id}/expiries/{expiry_id}/resolve')
    async def reward_expiry_resolve(request: Request, account_id: int, expiry_id: int):
        form = await protected_form(request)
        reward_account_page(request,account_id)
        if not 1 <= expiry_id <= 2**63-1: raise HTTPException(404)
        try:
            tracker.resolve_reward_expiry(account_id,expiry_id,str(form.get('resolution') or ''))
        except KeyError:
            raise HTTPException(404,'Reward expiry not found') from None
        except ValueError as exc:
            return reward_account_page(request,account_id,flash={'kind':'error','message':str(exc)},status_code=422)
        return RedirectResponse(f'/points/accounts/{account_id}?result=resolved#expiries',303)

    @app.get('/fees', response_class=HTMLResponse)
    def fee_outcomes(request: Request):
        year = local_today().year
        error = None
        try:
            year = int(request.query_params.get('year',year))
            if not 1 <= year <= 9999: raise ValueError
        except ValueError:
            year = local_today().year; error = 'Choose a year from 1 to 9999'
        # Include current cycles even if this is the first page visited after startup.
        cards = tracker.list_cards()
        for card in cards: tracker.ensure_fee_cycle(card['id'],local_today())
        report, today = tracker.fee_outcomes(year), local_today()
        rows = lay_line([{'key': f"fee-{row['id']}", 'kind': 'fee', 'on': date.fromisoformat(row['report_date']), 'title': card_label(row), 'outcome': row,
                          'state': 'late' if row['status'] == 'upcoming' and row['report_date'] < today.isoformat() else row['status'],
                          'sub': {'upcoming': 'Still open', 'charged': 'Charged, still open'}.get(row['status'], OUTCOME[row['status']]), 'href': f"/cards/{row['card_id']}?cycle={row['id']}"}
                         for row in report['outcomes']], today, here=year == today.year) if report['outcomes'] else []
        for row in rows: row['year'] = None  # The page is already about one year.
        response = page(request,'fee_outcomes.html',active_page='fees',year=year,rows=rows,cards=cards,**report,**fee_calendar(cards),
                        flash={'kind':'error','message':error} if error else None)
        if error: response.status_code = 422
        return response

    @app.post('/points/imports/{import_id}/resolve')
    async def resolve_import(request: Request, import_id: int):
        form = await protected_form(request)
        try:
            tracker.resolve_points_import(import_id, str(form.get('account_name') or ''))
        except KeyError:
            raise HTTPException(404, 'Imported balance not found') from None
        except ValueError as exc:
            response = points(request)
            response.context['flash'] = {'kind':'error','message':str(exc)}
            return templates.TemplateResponse(request=request, name='points.html', context=response.context, status_code=422)
        return RedirectResponse('/points?result=saved',303)

    @app.post("/points")
    async def points_add(request: Request):
        form = await protected_form(request)
        account_name = str(form.get("account_name") or "").strip()
        try:
            if 'account_id' in form and form['account_id'] != 'new':
                account_id = str(form['account_id'])
                if not account_id.isascii() or not account_id.isdecimal() or int(account_id) > 2**63 - 1:
                    raise ValueError('Choose a reward account or select Add a new account')
                with db.connect() as conn:
                    account = conn.execute('SELECT name FROM points_accounts WHERE id=?', (int(account_id),)).fetchone()
                if not account:
                    raise ValueError('This reward account no longer exists. Choose another account')
                account_name = account['name']
            if not account_name: raise ValueError("Points account name is required")
            try:
                balance = int(str(form.get("balance") or "").replace(",", ""))
            except ValueError:
                raise ValueError("Points balance must be a non-negative whole number") from None
            tracker.record_points(account_name, balance, "web", note=str(form.get("note") or ""), cause=str(form.get("cause") or "") or None,
                                  idempotency_key=f"web:points:{form['submission_key']}" if form.get('submission_key') else None)
        except ValueError as exc:
            response = points(request)
            response.context.update(flash={"kind": "error", "message": str(exc)}, form_values=dict(form))
            return templates.TemplateResponse(request=request, name='points.html', context=response.context, status_code=422)
        return RedirectResponse("/points?result=saved", 303)

    @app.get("/images/{filename}")
    def image(filename: str):
        for folder in image_dirs:
            root = folder.resolve(); target = (root / Path(filename).name).resolve()
            if root in target.parents and target.is_file(): return FileResponse(target)
        raise HTTPException(404)

    @app.get("/export/cards.csv")
    def export_cards():
        rows = tracker.list_cards(scope="all"); output = io.StringIO(); writer = csv.writer(output)
        writer.writerow(["id","bank","name","annual_fee","fee_anchor_date","fee_month","tags"])
        for row in rows: writer.writerow([row["id"],row["bank"],row["name"],f'{row["annual_fee_cents"]/100:.2f}',row["fee_anchor_date"] or "",row["fee_month"] or "",row["tags"] or ""])
        return Response(output.getvalue(), media_type="text/csv", headers={"Content-Disposition":"attachment; filename=cards.csv"})

    @app.get("/backup/tracker.db")
    def backup_database():
        target=cfg.data_dir/"backups"/f"tracker-{uuid.uuid4().hex}.db"
        db.backup(target)
        def cleanup() -> None:
            try:
                target.unlink()
            except FileNotFoundError:
                pass
        return FileResponse(target,media_type="application/vnd.sqlite3",filename=f"card-keeper-{display_date(local_today())}.db",background=BackgroundTask(cleanup))

    @app.get("/telegram", response_class=HTMLResponse)
    def telegram_dashboard(request: Request, result: str | None = None):
        preferences = tracker.telegram_preferences()
        upcoming = tracker.notification_queue(preferences)
        with db.connect() as conn:
            summary = dict(conn.execute("""SELECT count(sent_at) sent_count, count(skipped_at) skipped_count,
                max(sent_at) last_sent_at FROM reminders""").fetchone())
            summary.update(pending_count=len(upcoming), failed_count=sum(bool(r['last_error']) for r in upcoming))
            recent = conn.execute("""SELECT r.id,r.kind,r.sent_at,
                CASE WHEN r.entity_type='fee_cycle' THEN c.bank || ' ' || c.name ELSE a.name END entity_name
                FROM reminders r LEFT JOIN fee_cycles f ON r.entity_type='fee_cycle' AND f.id=CAST(r.entity_id AS INTEGER)
                LEFT JOIN cards c ON c.id=f.card_id LEFT JOIN reward_expiries x ON r.entity_type='reward_expiry' AND x.id=CAST(r.entity_id AS INTEGER)
                LEFT JOIN points_accounts a ON a.id=CASE WHEN r.entity_type='points_account' THEN CAST(r.entity_id AS INTEGER) ELSE x.account_id END
                WHERE r.sent_at IS NOT NULL ORDER BY r.sent_at DESC,r.id DESC LIMIT 8""").fetchall()
            connection = {row["key"]: row["value"] for row in conn.execute("SELECT key,value FROM app_state WHERE key LIKE 'telegram.connection.%'")}
            worker = {row['key'].removeprefix('telegram.worker.'): row['value'] for row in conn.execute("SELECT key,value FROM app_state WHERE key LIKE 'telegram.worker.%'")}
            lease_row = conn.execute("SELECT value FROM app_state WHERE key='background_lease'").fetchone()
        try:
            worker_running = bool(lease_row and float(lease_row[0].split('|',1)[1]) > time.time() and
                                  time.time() - datetime.fromisoformat(worker['last_run']).timestamp() < 120)
        except (KeyError, ValueError, IndexError):
            worker_running = False
        today = local_today()
        def message_row(row, on, **values):
            return {'key': f"message-{row['id']}", 'kind': 'fee' if row['kind'] in {'fee_lead', 'waiver_followup'} else 'points', 'on': on, 'reminder': row, **values}
        rows = [message_row(row, max(today, date.fromisoformat(row['scheduled_on'])), state='late' if row['last_error'] else 'open', ahead=True) for row in upcoming]
        rows += [message_row(row, min(today, datetime.fromisoformat(row['sent_at']).astimezone(cfg.timezone).date()), state='waived', ahead=False) for row in reversed(recent)]
        rows = lay_line(rows, today) if rows else []
        flash = None
        if result == "saved": flash = {"kind": "success", "message": "Telegram notification settings saved."}
        if result == "test-ok": flash = {"kind": "success", "message": "Telegram connection verified and test message sent."}
        if result == "test-failed": flash = {"kind": "error", "message": "Telegram connection test failed. Check the status below and container logs."}
        return page(request, "telegram.html", active_page="telegram", preferences=preferences, summary=summary, upcoming=upcoming, recent=recent, rows=rows,
                    configured=bool(cfg.telegram_bot_token and cfg.telegram_chat_ids), token_configured=bool(cfg.telegram_bot_token), chat_count=len(cfg.telegram_chat_ids),
                    worker_enabled=cfg.start_background_jobs, worker_running=worker_running, worker=worker,
                    webhook_enabled=bool(cfg.telegram_webhook_secret), connection=connection, flash=flash)

    @app.post("/telegram/settings")
    async def telegram_settings(request: Request):
        form = await protected_form(request)
        try:
            tracker.save_telegram_preferences({
                "fee_lead_enabled": form.get("fee_lead_enabled") == "on",
                "fee_lead_days": form.getlist("fee_lead_days"),
                "waiver_enabled": form.get("waiver_enabled") == "on",
                "waiver_repeat_days": form.get("waiver_repeat_days"),
                "points_enabled": form.get("points_enabled") == "on",
                "points_stale_days": form.get("points_stale_days"),
                "expiry_enabled": form.get('expiry_enabled') == 'on',
            })
        except ValueError as exc:
            response = telegram_dashboard(request)
            # Reuse the normal dashboard with an inline actionable error.
            response.context['flash'] = {"kind": "error", "message": str(exc)}
            response = templates.TemplateResponse(request=request, name='telegram.html', context=response.context, status_code=422)
            return response
        return RedirectResponse("/telegram?result=saved", 303)

    @app.post("/telegram/test")
    async def telegram_test(request: Request):
        await protected_form(request)
        if not cfg.telegram_bot_token or not cfg.telegram_chat_ids:
            response = telegram_dashboard(request, result='test-failed')
            response.status_code = 409
            return response
        client = TelegramClient(cfg.telegram_bot_token, cfg.telegram_chat_ids)
        stamp = datetime.now(cfg.timezone).isoformat(timespec="seconds")
        try:
            identity = await _run_blocking(client.get_identity)
            for chat_id in cfg.telegram_chat_ids:
                await _run_blocking(client.send, chat_id, "Card Ledger connection check succeeded.")
            values = {"telegram.connection.status": "ok", "telegram.connection.checked_at": stamp,
                      "telegram.connection.bot_name": str(identity.get("username") or identity.get("first_name") or "Connected bot")[:100],
                      "telegram.connection.error": ""}
            result = "test-ok"
        except Exception as exc:
            values = {"telegram.connection.status": "error", "telegram.connection.checked_at": stamp,
                      "telegram.connection.error": safe_delivery_error(exc)}
            result = "test-failed"
        with db.connect() as conn:
            for key, value in values.items():
                conn.execute("INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        return RedirectResponse(f"/telegram?result={result}", 303)

    @app.post("/telegram/webhook")
    async def telegram_webhook(request: Request):
        if not cfg.telegram_bot_token or not cfg.telegram_webhook_secret: raise HTTPException(404)
        if not hmac.compare_digest(request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""),cfg.telegram_webhook_secret): raise HTTPException(403)
        try:
            update = await request.json()
        except ValueError:
            raise HTTPException(400, "Invalid Telegram update") from None
        client = TelegramClient(cfg.telegram_bot_token, cfg.telegram_chat_ids)
        try: await _run_blocking(BotHandler(tracker,client).handle, update)
        except PermissionError: raise HTTPException(403)
        return {"ok": True}

    return app


async def background_loop(cfg: Settings, tracker: Tracker) -> None:
    """Lease-backed delivery independent of inbound polling or webhook health."""
    if not cfg.telegram_bot_token or not cfg.telegram_chat_ids:
        logger.warning("Scheduled Telegram delivery needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")
        return
    client = TelegramClient(cfg.telegram_bot_token, cfg.telegram_chat_ids)
    handler = BotHandler(tracker, client)
    while True:
        with BackgroundLease(tracker.db) as lease:
            if lease is None:
                await asyncio.sleep(5)
                continue
            while lease.held:
                await background_iteration(cfg, tracker, client, handler, lease)
                await asyncio.sleep(1 if not cfg.telegram_webhook_secret else 30)


async def background_iteration(cfg, tracker, client, handler, lease):
    def status(**values):
        with tracker.db.connect() as conn:
            for key, value in values.items():
                conn.execute("INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (f'telegram.worker.{key}', str(value)))

    def deliver():
        if not lease.held:
            return
        today = datetime.now(cfg.timezone).date()
        tracker.schedule_reminders(today)
        def send_reminder(reminder_id, text):
            if not lease.held:
                raise RuntimeError('Worker lease was lost')
            client.send_reminder(tracker.db, reminder_id, text)
        tracker.deliver_due(today, lambda text: None, send_reminder=send_reminder)
        status(last_run=datetime.now(cfg.timezone).isoformat(timespec='seconds'), error='')
        if cfg.telegram_webhook_secret:
            status(poll_error='')

    try:
        await _run_blocking(deliver)
    except Exception as exc:
        await _run_blocking(lambda: status(error=safe_delivery_error(exc)))
        logger.error("Telegram scheduler failed (%s)", type(exc).__name__)
    if cfg.telegram_webhook_secret or not lease.held:
        return
    try:
        def read_offset():
            with tracker.db.connect() as conn:
                row = conn.execute("SELECT value FROM app_state WHERE key='telegram_offset'").fetchone()
                return int(row[0]) if row else 0
        offset = await _run_blocking(read_offset)
        updates = await _run_blocking(client.get_updates, offset)

        def process_batch():
            next_offset = offset
            for update in updates:
                update_id = update.get('update_id')
                if not isinstance(update_id, int) or isinstance(update_id, bool):
                    continue
                try:
                    handler.handle(update)
                except PermissionError:
                    pass
                except ValueError:
                    # Bad commands must not poison every later update.
                    logger.warning("Telegram command validation failed")
                next_offset = max(next_offset, update_id + 1)
                with tracker.db.connect() as conn:
                    conn.execute("INSERT INTO app_state(key,value) VALUES('telegram_offset',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(next_offset),))
            status(poll_error='')
        await _run_blocking(process_batch)
    except Exception as exc:
        await _run_blocking(lambda: status(poll_error=safe_delivery_error(exc)))
        logger.warning("Telegram polling failed (%s)", type(exc).__name__)
        await asyncio.sleep(5)


async def _run_blocking(function, *args):
    """Run sync work without blocking the loop or abandoning it on cancellation."""
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            await task
        except Exception:
            pass
        raise


app = create_app()
