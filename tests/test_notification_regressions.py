import asyncio
import io
from dataclasses import replace
from datetime import date, datetime, timedelta
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.lease import BackgroundLease
from app.main import background_iteration, background_loop, create_app
from app.services import Tracker
from app.telegram import BotHandler, TelegramClient, TelegramError


def settings(tmp_path, **changes):
    cfg = Settings(tmp_path, tmp_path / 'images', None, None, 'fake-token', frozenset({'42'}), None,
                   'http://test', ZoneInfo('Asia/Singapore'), 'SGD', False, True)
    return replace(cfg, **changes)


def due_card(tracker):
    today = datetime.now(tracker.timezone).date()
    card = tracker.save_card({'bank':'Test', 'name':'Due', 'annual_fee':'100',
                              'fee_anchor_date':(today + timedelta(days=7)).isoformat()})
    return today, card


def test_long_poll_http_timeout_exceeds_server_wait(monkeypatch):
    def urlopen(req, timeout):
        from urllib.parse import parse_qs
        wait = int(parse_qs(req.data.decode()).get('timeout',['0'])[0])
        assert timeout > wait  # Previous implementation: 15 seconds < 25 seconds.
        return io.BytesIO(b'{"ok":true,"result":[]}')
    monkeypatch.setattr('app.telegram.request.urlopen', urlopen)
    assert TelegramClient('fake', frozenset({'42'})).get_updates(10,25) == []


@pytest.mark.parametrize('code',[400,401,403,409,429,500])
def test_api_errors_are_actionable_and_never_include_token(monkeypatch,code):
    def urlopen(req,timeout):
        raise HTTPError(req.full_url,code,'secret-description',{},io.BytesIO(b'{"parameters":{"retry_after":180}}'))
    monkeypatch.setattr('app.telegram.request.urlopen', urlopen)
    with pytest.raises(TelegramError) as caught:
        TelegramClient('TOP-SECRET',frozenset({'42'})).send('42','hello')
    assert 'TOP-SECRET' not in str(caught.value) and 'secret-description' not in str(caught.value)
    assert caught.value.retry_after == 180


def test_scheduler_delivers_even_when_polling_fails(tmp_path,tracker,db,monkeypatch):
    today,_ = due_card(tracker)
    calls=[]
    def transport(method,payload):
        calls.append(method)
        if method == 'getUpdates': raise TelegramError(409)
    client=TelegramClient('fake',frozenset({'42'}),transport)
    async def fast_sleep(_): pass
    monkeypatch.setattr('app.main.asyncio.sleep',fast_sleep)
    with BackgroundLease(db) as lease:
        asyncio.run(background_iteration(settings(tmp_path),tracker,client,BotHandler(tracker,client),lease))
    assert calls[0] == 'sendMessage' and 'getUpdates' in calls
    with db.connect() as conn:
        assert conn.execute('SELECT count(*) FROM reminders WHERE sent_at IS NOT NULL').fetchone()[0] == 1
        assert 'conflicts' in conn.execute("SELECT value FROM app_state WHERE key='telegram.worker.poll_error'").fetchone()[0]
        assert conn.execute("SELECT value FROM app_state WHERE key='telegram.worker.last_run'").fetchone()


def test_webhook_mode_sends_without_polling(tmp_path,tracker,db):
    due_card(tracker); calls=[]
    client=TelegramClient('fake',frozenset({'42'}),lambda method,payload:calls.append(method))
    with BackgroundLease(db) as lease:
        asyncio.run(background_iteration(settings(tmp_path,telegram_webhook_secret='fake'),tracker,client,BotHandler(tracker,client),lease))
    assert calls == ['sendMessage']


def test_partial_recipient_failure_retries_only_failed_chat_after_restart(tracker,db):
    today,_=due_card(tracker); tracker.schedule_reminders(today)
    calls=[]
    def transport(method,payload):
        calls.append(payload['chat_id'])
        if payload['chat_id']=='99': raise TelegramError(403)
    client=TelegramClient('fake',frozenset({'42','99'}),transport)
    with BackgroundLease(db):
        assert tracker.deliver_due(today,lambda _:None,send_reminder=lambda rid,text:client.send_reminder(db,rid,text))==0
    with db.connect() as conn:
        assert conn.execute('SELECT count(*) FROM reminder_deliveries').fetchone()[0] == 1
        conn.execute('UPDATE reminders SET next_attempt_at=NULL')
    reopened=Database(db.path); reopened.migrate(); restarted=Tracker(reopened)
    client=TelegramClient('fake',frozenset({'42','99'}),lambda method,payload:calls.append(payload['chat_id']))
    with BackgroundLease(reopened):
        assert restarted.deliver_due(today,lambda _:None,send_reminder=lambda rid,text:client.send_reminder(reopened,rid,text))==1
        assert restarted.deliver_due(today,lambda _:None,send_reminder=lambda rid,text:client.send_reminder(reopened,rid,text))==0
    assert calls==['42','99','99']


def test_retries_respect_backoff_and_telegram_retry_after(tracker,db):
    today,_=due_card(tracker); tracker.schedule_reminders(today); calls=[]
    def fail(text): calls.append(text); raise TelegramError(429,retry_after=180)
    before=datetime.now(tracker.timezone)
    assert tracker.deliver_due(today,fail)==0
    assert tracker.deliver_due(today,fail)==0 and len(calls)==1
    with db.connect() as conn:
        retry=conn.execute('SELECT next_attempt_at FROM reminders WHERE attempts=1').fetchone()[0]
        assert datetime.fromisoformat(retry) >= before+timedelta(seconds=179)


def test_resolved_fees_and_updated_points_do_not_send_stale_reminders(tracker,db):
    today,card=due_card(tracker); tracker.schedule_reminders(today)
    cycle=tracker.get_card(card)['cycles'][0]
    tracker.transition_fee(cycle['id'],'waived',today)
    tracker.record_points('Pool',10,'web',recorded_at=datetime.now(tracker.timezone)-timedelta(days=40))
    tracker.schedule_reminders(today)
    tracker.record_points('Pool',20,'web')
    calls=[]; assert tracker.deliver_due(today,calls.append)==0 and calls==[]
    with db.connect() as conn:
        assert conn.execute('SELECT count(*) FROM reminders WHERE skipped_at IS NOT NULL').fetchone()[0]>=2
        assert conn.execute('SELECT count(*) FROM reminders WHERE sent_at IS NOT NULL').fetchone()[0]==0


def test_points_due_date_uses_app_timezone_not_sqlite_utc(tracker,db):
    tracker.record_points('Pool',10,'web',recorded_at=datetime(2026,10,2,0,15,tzinfo=tracker.timezone))
    tracker.schedule_reminders(date(2026,10,2))
    with db.connect() as conn:
        assert conn.execute("SELECT due_on FROM reminders WHERE kind='points_stale'").fetchone()[0]=='2026-11-02'


def test_waiver_cadence_starts_from_send_date_and_uses_preference(tracker,db):
    today,card=due_card(tracker)
    tracker.save_telegram_preferences({'fee_lead_enabled':False,'waiver_enabled':True,'waiver_repeat_days':3,'points_stale_days':31})
    cycle=tracker.ensure_fee_cycle(card,today)
    tracker.transition_fee(cycle['id'],'waiver_requested',today-timedelta(days=40))
    with db.connect() as conn:
        assert conn.execute('SELECT next_follow_up_on FROM fee_cycles').fetchone()[0]==(today-timedelta(days=37)).isoformat()
    tracker.schedule_reminders(today); sent=[]
    assert tracker.deliver_due(today,sent.append)==1
    assert tracker.deliver_due(today,sent.append)==0
    with db.connect() as conn:
        assert conn.execute('SELECT next_follow_up_on FROM fee_cycles').fetchone()[0]==(today+timedelta(days=3)).isoformat()


def test_lifespan_worker_survives_restart_without_duplicate_delivery(tmp_path,monkeypatch):
    calls=[]
    def transport(self,method,payload):
        if method=='sendMessage': calls.append(payload['text'])
        return {'ok':True,'result':[]}
    monkeypatch.setattr(TelegramClient,'_transport',transport)
    cfg=settings(tmp_path)
    db=Database(cfg.database_path); db.migrate(); due_card(Tracker(db))
    for _ in range(2):
        with db.connect() as conn:
            conn.execute("DELETE FROM app_state WHERE key='telegram.worker.last_run'")
        app=create_app(cfg)
        with TestClient(app) as client:
            import time
            for attempt in range(100):
                with db.connect() as conn:
                    ran=conn.execute("SELECT value FROM app_state WHERE key='telegram.worker.last_run'").fetchone()
                if ran: break
                time.sleep(.01)
            assert ran
            assert client.get('/telegram').status_code==200
        with db.connect() as conn:
            assert not conn.execute("SELECT value FROM app_state WHERE key='background_lease'").fetchone()
    assert len(calls)==1


def test_worker_waits_for_lease_then_takes_over(tmp_path,tracker,db,monkeypatch):
    due_card(tracker); other=BackgroundLease(db); assert other.start()
    calls=[]
    monkeypatch.setattr(TelegramClient,'_transport',lambda self,m,p:calls.append(m) or {'ok':True,'result':[]})
    async def sleep(_):
        if other.held: other.release()
        elif calls: raise asyncio.CancelledError
    monkeypatch.setattr('app.main.asyncio.sleep',sleep)
    with pytest.raises(asyncio.CancelledError): asyncio.run(background_loop(settings(tmp_path),tracker))
    assert 'sendMessage' in calls


def test_claimed_worker_requires_recent_heartbeat(tmp_path):
    app=create_app(settings(tmp_path,start_background_jobs=False))
    with TestClient(app) as client:
        html=client.get('/telegram').text
        assert 'Worker active' not in html
        assert 'Worker off' in html


def test_notification_settings_error_stays_in_dashboard(tmp_path):
    with TestClient(create_app(settings(tmp_path,start_background_jobs=False))) as client:
        token=client.get('/telegram').cookies['csrf_token']
        response=client.post('/telegram/settings',data={'csrf_token':token,'fee_lead_enabled':'on','waiver_repeat_days':'oops','points_stale_days':'31'})
        assert response.status_code==422 and 'whole numbers' in response.text
        assert '<h1>Telegram</h1>' in response.text


def test_removing_nearer_threshold_does_not_suppress_selected_lead(tracker,db):
    today,card=due_card(tracker); tracker.schedule_reminders(today)
    tracker.save_telegram_preferences({'fee_lead_enabled':True,'fee_lead_days':[30],'waiver_repeat_days':7,'points_stale_days':31})
    sent=[]
    assert tracker.deliver_due(today,sent.append)==1
    with db.connect() as conn:
        row=conn.execute('SELECT dedupe_key FROM reminders WHERE sent_at IS NOT NULL').fetchone()
        assert row[0].endswith(':lead:30')


def test_older_retry_cannot_send_after_newer_threshold_succeeded(tracker,db):
    today,card=due_card(tracker); tracker.schedule_reminders(today)
    cycle=tracker.get_card(card)['cycles'][0]
    with db.connect() as conn:
        conn.execute("UPDATE reminders SET next_attempt_at=? WHERE dedupe_key=?",((datetime.now(tracker.timezone)+timedelta(days=1)).isoformat(),f"fee:{cycle['id']}:lead:30"))
    sent=[]; assert tracker.deliver_due(today,sent.append)==1
    with db.connect() as conn: conn.execute('UPDATE reminders SET next_attempt_at=NULL')
    assert tracker.deliver_due(today,sent.append)==0 and len(sent)==1


def test_old_schema_migrates_dedupe_and_skipped_counts(tmp_path):
    import sqlite3
    from app.db import SCHEMA
    old=SCHEMA.replace(', creation_key TEXT','').replace(', skipped_at TEXT','')
    db=Database(tmp_path/'old.db')
    with sqlite3.connect(db.path) as conn:
        conn.executescript(old)
        conn.execute("INSERT INTO reminders(kind,entity_type,entity_id,due_on,dedupe_key,sent_at,last_error) VALUES('fee_lead','fee_cycle','1','2026-10-01','old','2026-10-01T00:00:00+08:00','superseded by later threshold')")
    db.migrate(); db.migrate()
    with db.connect() as conn:
        row=conn.execute('SELECT sent_at,skipped_at,dedupe_key FROM reminders').fetchone()
        assert row[0] is None and row[1] and row[2]=='old'


def test_restoring_balance_interval_revives_only_unsent_prompt(tracker):
    now = datetime.now(tracker.timezone)
    tracker.record_points('Pool', 10, 'web', recorded_at=now - timedelta(days=40))
    tracker.schedule_reminders(now.date())
    tracker.save_telegram_preferences({'points_enabled': True, 'points_stale_days': 60})
    sent = []
    assert tracker.deliver_due(now.date(), sent.append) == 0
    tracker.save_telegram_preferences({'points_enabled': True, 'points_stale_days': 31})
    tracker.schedule_reminders(now.date())
    assert tracker.deliver_due(now.date(), sent.append) == 1
    tracker.schedule_reminders(now.date())
    assert tracker.deliver_due(now.date(), sent.append) == 0


def test_queue_matches_enabled_delivery_and_shows_history(tmp_path):
    app = create_app(settings(tmp_path, start_background_jobs=False))
    with TestClient(app) as client:
        tracker = app.state.tracker
        today, card = due_card(tracker)
        tracker.schedule_reminders(today)
        tracker.save_telegram_preferences({'fee_lead_enabled': True, 'fee_lead_days': [7]})
        page = client.get('/telegram')
        assert page.context['summary']['pending_count'] == 1
        preview = next(row['reminder']['message'] for row in page.context['rows'] if row['state'] == 'open')
        assert client.get('/').context['next_alert']['message'] == preview
        sent = []
        assert tracker.deliver_due(today, sent.append) == 1
        assert sent == [preview]
        page = client.get('/telegram')
        assert page.context['summary']['pending_count'] == 0
        sent_row = page.context['rows'][0]
        assert sent_row['state'] == 'waived' and sent_row['reminder']['entity_name'] == 'Test Due'


def test_quiet_period_after_points_prompts_until_next_fee(tracker):
    tracker.save_telegram_preferences({'fee_lead_enabled': True, 'fee_lead_days': [7],
                                       'points_enabled': True, 'points_stale_days': 31})
    for day in (2, 19):
        tracker.record_points(f'Pool {day}', 100, 'web', recorded_at=datetime(2026, 10, day, tzinfo=tracker.timezone))
    tracker.save_card({'bank': 'Bank', 'name': 'Travel', 'annual_fee': '100', 'fee_anchor_date': '2027-04-30'})
    tracker.save_card({'bank': 'Bank', 'name': 'Approximate', 'annual_fee': '100', 'fee_month': '1'})
    sent = []
    for day, count in [(date(2026, 11, 2), 1), (date(2026, 11, 19), 1), (date(2026, 12, 28), 0),
                       (date(2027, 4, 22), 0), (date(2027, 4, 23), 1), (date(2027, 4, 24), 0)]:
        tracker.schedule_reminders(day)
        assert tracker.deliver_due(day, sent.append) == count
    assert 'Travel' in sent[-1]


def test_queue_collapses_missed_leads_and_hides_resolved_cycles(tracker):
    today, card = due_card(tracker)
    tracker.schedule_reminders(today)
    prefs = tracker.telegram_preferences()
    assert [r['due_on'] for r in tracker.notification_queue(prefs)] == [today.isoformat()]
    cycle = tracker.get_card(card)['cycles'][0]
    tracker.snooze_fee(cycle['id'], today + timedelta(days=2))
    assert [r['scheduled_on'] for r in tracker.notification_queue(prefs)] == [(today + timedelta(days=2)).isoformat()]
    tracker.transition_fee(cycle['id'], 'waived', today)
    assert tracker.notification_queue(prefs) == []


def test_messages_name_the_fee_date_instead_of_the_reminder_date(tracker):
    tracker.save_card({'bank': 'UOB', 'name': 'PRVI', 'annual_fee': '100', 'fee_anchor_date': '2026-09-20'})
    today = date(2026, 9, 13)
    tracker.schedule_reminders(today)
    sent = []
    assert tracker.deliver_due(today, sent.append) == 1
    assert sent == ['UOB PRVI: annual fee date is 20 Sept 2026. Review the fee or request a waiver.']

    cycle = tracker.get_card(tracker.list_cards()[0]['id'])['cycles'][0]
    tracker.transition_fee(cycle['id'], 'waiver_requested', today)
    follow_up = today + timedelta(days=7)
    tracker.schedule_reminders(follow_up)
    assert tracker.deliver_due(follow_up, sent.append) == 1
    assert sent[-1] == 'UOB PRVI: follow up on your waiver request (fee date 20 Sept 2026)'
