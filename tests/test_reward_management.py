import asyncio
import re
import sqlite3
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.db import Database
from app.lease import BackgroundLease
from app.main import background_iteration, create_app
from app.services import Tracker
from app.telegram import BotHandler, TelegramClient
from test_ui_ux_regressions import make_settings


def setup_tracker(tmp_path):
    db = Database(tmp_path / 'tracker.db'); db.migrate()
    return Tracker(db)


def test_account_management_preserves_ids_history_links_and_canonical_pool(tmp_path):
    tracker = setup_tracker(tmp_path)
    tracker.record_points('Citi',1000,'web')
    account = tracker.points_dashboard()[0][0]
    card = tracker.save_card({'bank':'Citi','name':'Rewards','annual_fee':'0'})
    tracker.save_reward_account(account['id'],'Citi Rewards Points','shared','60',True,[card,card])
    detail = tracker.reward_account(account['id'])
    assert detail['account']['name']=='Citi Rewards Points' and detail['linked_cards']==[card]
    assert detail['account']['balance']==1000 and detail['account']['balance_check_days']==60
    assert tracker.points_dashboard()[1][0]['account_name']=='Citi Rewards Points'
    uob = tracker.ensure_points_account('UNI$')
    with pytest.raises(ValueError,match='already uses'):
        tracker.save_reward_account(account['id'],'UNI$','generic','',True,[])
    with pytest.raises(ValueError,match='Keep the UOB'):
        tracker.save_reward_account(uob,'Other pool','shared','',True,[])
    with pytest.raises(ValueError,match='existing cards'):
        tracker.save_reward_account(account['id'],'Wrong rename','generic','',True,['missing'])
    assert tracker.reward_account(account['id'])['account']['name']=='Citi Rewards Points'


@pytest.mark.parametrize('days',['0','-1','1.5','3651','huge'])
def test_account_intervals_are_validated(tmp_path,days):
    tracker = setup_tracker(tmp_path); account = tracker.ensure_points_account('Miles')
    with pytest.raises(ValueError): tracker.save_reward_account(account,'Miles','generic',days,True,[])
    assert tracker.reward_account(account)['account']['balance_check_days'] is None


def test_archiving_pauses_reminders_and_bot_updates_without_losing_history(tmp_path):
    tracker = setup_tracker(tmp_path); today = date(2026,10,2)
    tracker.record_points('Miles',100,'web',recorded_at=datetime(2026,8,1,tzinfo=tracker.timezone))
    account = tracker.points_dashboard()[0][0]['id']
    expiry = tracker.save_reward_expiry(account,50,today+timedelta(days=7))
    tracker.schedule_reminders(today)
    tracker.archive_reward_account(account,True)
    assert tracker.points_dashboard()[0]==[] and len(tracker.points_dashboard()[1])==1
    assert tracker.pending_reward_expiries()==[]
    assert tracker.deliver_due(today,lambda text: pytest.fail('Archived account sent a reminder'))==0
    with pytest.raises(ValueError,match='Restore'): tracker.record_points('Miles',200,'web')
    payloads = []
    bot = BotHandler(tracker,TelegramClient('mock',frozenset({'1'}),transport=lambda method,payload:payloads.append(payload)))
    bot.handle({'update_id':1,'message':{'chat':{'id':1},'text':'/points Miles 200'}})
    assert 'Restore' in payloads[-1]['text']
    tracker.archive_reward_account(account,False)
    assert tracker.reward_account(account)['expiries'][0]['id']==expiry
    messages=[]
    assert tracker.deliver_due(today,messages.append)==2
    assert tracker.deliver_due(today,messages.append)==0


def test_per_account_interval_and_pause_apply_to_real_scheduler(tmp_path):
    tracker = setup_tracker(tmp_path); today = date(2026,10,2)
    tracker.record_points('A',100,'web',recorded_at=datetime(2026,9,1,tzinfo=tracker.timezone))
    account = tracker.points_dashboard()[0][0]['id']
    tracker.schedule_reminders(today)
    tracker.save_reward_account(account,'A','generic',60,True,[])
    tracker.schedule_reminders(today)
    messages=[]
    assert tracker.deliver_due(today,messages.append)==0
    tracker.save_reward_account(account,'A','generic',7,False,[])
    tracker.schedule_reminders(today)
    assert tracker.deliver_due(today,messages.append)==0
    tracker.save_reward_account(account,'A','generic',7,True,[])
    tracker.schedule_reminders(today)
    assert tracker.deliver_due(today,messages.append)==1 and '08 Sept 2026' in messages[0]


def test_expiry_replay_partial_amounts_and_resolution_never_change_balance(tmp_path):
    tracker = setup_tracker(tmp_path); tracker.record_points('Points',1000,'web')
    account = tracker.points_dashboard()[0][0]['id']; key = 'a'*32
    first = tracker.save_reward_expiry(account,100,date(2026,11,1),'Statement',creation_key=key)
    assert tracker.save_reward_expiry(account,100,date(2026,11,1),'Statement',creation_key=key)==first
    tracker.save_reward_expiry(account,200,date(2027,1,1))
    for outcome in ['redeemed','expired','corrected','reopen']:
        tracker.resolve_reward_expiry(account,first,outcome)
        assert tracker.reward_account(account)['account']['balance']==1000
    assert len(tracker.pending_reward_expiries())==2
    with pytest.raises(KeyError): tracker.resolve_reward_expiry(tracker.ensure_points_account('Other'),first,'expired')
    with pytest.raises(ValueError): tracker.save_reward_expiry(account,-1,date(2026,11,1))
    with pytest.raises(ValueError): tracker.save_reward_expiry(account,2**63,date(2026,11,1))


def test_expiry_reminders_catch_up_once_retry_survive_restart_and_follow_edits(tmp_path):
    tracker = setup_tracker(tmp_path); today = date(2026,10,2)
    tracker.record_points('Citi',1000,'web'); account = tracker.points_dashboard()[0][0]['id']
    expiry = tracker.save_reward_expiry(account,100,today+timedelta(days=3))
    tracker.schedule_reminders(today); tracker.schedule_reminders(today)
    messages=[]
    assert tracker.deliver_due(today,messages.append)==1 # Suppress missed 30-day threshold.
    assert '100 rewards expire on 05 Oct 2026' in messages[0]
    tracker = Tracker(tracker.db)
    assert tracker.deliver_due(today,messages.append)==0
    # A corrected amount/date is a new confirmed fact, not suppressed by the old send.
    tracker.save_reward_expiry(account,200,today+timedelta(days=1),expiry_id=expiry)
    tracker.schedule_reminders(today)
    def failed(text): raise TimeoutError('controlled failure')
    assert tracker.deliver_due(today,failed)==0
    with tracker.db.connect() as conn:
        retry = conn.execute("SELECT * FROM reminders WHERE last_error IS NOT NULL AND attempts=1").fetchone()
        assert retry['next_attempt_at'] and retry['sent_at'] is None
        conn.execute('UPDATE reminders SET next_attempt_at=NULL WHERE id=?',(retry['id'],))
    assert Tracker(tracker.db).deliver_due(today,messages.append)==1
    assert '200 rewards expire on 03 Oct 2026' in messages[-1]
    tracker.resolve_reward_expiry(account,expiry,'redeemed')
    tracker.schedule_reminders(today+timedelta(days=1))
    assert tracker.deliver_due(today+timedelta(days=1),messages.append)==0
    assert tracker.reward_account(account)['account']['balance']==1000


def test_expiry_moving_earlier_is_not_suppressed_by_obsolete_later_threshold(tmp_path):
    tracker = setup_tracker(tmp_path); account = tracker.ensure_points_account('A'); today = date(2026,10,2)
    expiry = tracker.save_reward_expiry(account,10,today+timedelta(days=5))
    tracker.schedule_reminders(today)
    tracker.save_reward_expiry(account,20,today-timedelta(days=10),expiry_id=expiry)
    tracker.schedule_reminders(today)
    messages=[]
    assert tracker.deliver_due(today,messages.append)==1 and '20 rewards' in messages[0]


def test_expiry_global_toggle_reopen_and_smallest_date_are_safe(tmp_path):
    tracker=setup_tracker(tmp_path); account=tracker.ensure_points_account('A'); today=date(2026,10,2)
    expiry=tracker.save_reward_expiry(account,10,date.min,creation_key='f'*32)
    tracker.schedule_reminders(today)
    tracker.save_telegram_preferences({'fee_lead_enabled':False,'expiry_enabled':False})
    messages=[]
    assert tracker.deliver_due(today,messages.append)==0
    tracker.resolve_reward_expiry(account,expiry,'corrected')
    tracker.save_telegram_preferences({'fee_lead_enabled':False,'expiry_enabled':True})
    assert tracker.deliver_due(today,messages.append)==0
    tracker.resolve_reward_expiry(account,expiry,'reopen')
    assert tracker.deliver_due(today,messages.append)==1
    with pytest.raises(ValueError,match='another account'):
        tracker.save_reward_expiry(tracker.ensure_points_account('B'),10,today,creation_key='f'*32)


def test_expiry_worker_retries_only_failed_recipient_after_database_restart(tmp_path):
    tracker=setup_tracker(tmp_path); account=tracker.ensure_points_account('Citi')
    today=datetime.now(tracker.timezone).date()
    tracker.save_reward_expiry(account,12000,today+timedelta(days=7))
    cfg=replace(make_settings(tmp_path),telegram_bot_token='controlled',telegram_chat_ids=frozenset({'1','2'}),telegram_webhook_secret='controlled')
    calls=[]
    def transport(method,payload):
        assert method=='sendMessage' and '12,000 rewards' in payload['text']
        calls.append(payload['chat_id'])
        if payload['chat_id']=='2': raise TimeoutError('controlled failure')
    client=TelegramClient('controlled',cfg.telegram_chat_ids,transport)
    with BackgroundLease(tracker.db) as lease:
        asyncio.run(background_iteration(cfg,tracker,client,BotHandler(tracker,client),lease))
    assert calls==['1','2']
    reopened=Database(tracker.db.path); reopened.migrate(); tracker=Tracker(reopened)
    with reopened.connect() as conn:
        assert conn.execute('SELECT count(*) FROM reminder_deliveries').fetchone()[0]==1
        conn.execute('UPDATE reminders SET next_attempt_at=NULL')
    client=TelegramClient('controlled',cfg.telegram_chat_ids,lambda method,payload:calls.append(payload['chat_id']))
    for _ in range(2):
        with BackgroundLease(reopened) as lease:
            asyncio.run(background_iteration(cfg,tracker,client,BotHandler(tracker,client),lease))
    assert calls==['1','2','2']


def test_fee_report_formats_large_cent_values_exactly_and_renders_empty_state(tmp_path):
    app=create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        assert ' yet.</p>' in client.get('/fees').text and 'No fees in ' in client.get('/fees').text
        tracker=app.state.tracker; today=datetime.now(tracker.timezone).date()
        card=tracker.save_card({'bank':'B','name':'Large fee','annual_fee':'0','fee_anchor_date':today.isoformat()})
        cycle=tracker.ensure_fee_cycle(card,today)
        tracker.transition_fee(cycle['id'],'paid',today,amount='92233720368547758.07')
        assert '92,233,720,368,547,758.07' in client.get('/fees').text


def test_fee_outcomes_use_resolution_year_snapshots_actual_amounts_and_archive_history(tmp_path):
    tracker = setup_tracker(tmp_path)
    card = tracker.save_card({'bank':'Bank','name':'Card','annual_fee':'200','fee_anchor_date':'2025-12-31'})
    cycle = tracker.ensure_fee_cycle(card,date(2025,12,31))
    tracker.transition_fee(cycle['id'],'charged',date(2025,12,31),amount='199.95')
    tracker.transition_fee(cycle['id'],'waiver_requested',date(2026,1,1))
    tracker.transition_fee(cycle['id'],'waived',date(2026,1,2))
    assert tracker.fee_outcomes(2025)['totals']['waived']==0
    assert tracker.fee_outcomes(2026)['totals']['waived']==19995
    assert tracker.fee_outcomes(2026)['estimated_count']==0
    tracker.save_card({'bank':'Bank','name':'Card','annual_fee':'500','fee_anchor_date':'2025-12-31'},card)
    next_cycle = tracker.ensure_fee_cycle(card,date(2026,1,2))
    tracker.transition_fee(next_cycle['id'],'paid',date(2026,12,31))
    tracker.delete_card(card)
    report = tracker.fee_outcomes(2026)
    assert report['totals']=={'paid':50000,'waived':19995,'unresolved':0}
    assert report['estimated_count']==1 and len(report['outcomes'])==2
    tracker.db.migrate(); assert tracker.fee_outcomes(2026)['totals']==report['totals']


def test_migration_adds_fields_without_losing_legacy_records_and_snapshots_unknown_fees(tmp_path):
    path=tmp_path/'old.db'
    with sqlite3.connect(path) as conn:
        conn.executescript("""CREATE TABLE points_accounts(id INTEGER PRIMARY KEY,name TEXT UNIQUE COLLATE NOCASE,pool_type TEXT DEFAULT 'generic',stale_after_days INTEGER DEFAULT 31);
        INSERT INTO points_accounts(name) VALUES('Old pool');""")
    db=Database(path); db.migrate(); tracker=Tracker(db)
    assert tracker.reward_account(1)['account']['balance_check_days'] is None
    card=tracker.save_card({'bank':'B','name':'Legacy','annual_fee':'10','fee_anchor_date':'2026-01-01'})
    cycle=tracker.ensure_fee_cycle(card,date(2026,1,1))
    with db.connect() as conn:
        conn.execute("UPDATE fee_cycles SET status='paid' WHERE id=?",(cycle['id'],))
        conn.execute("INSERT INTO fee_events(cycle_id,status,happened_on,idempotency_key) VALUES(?,'paid','2026-01-02','legacy')",(cycle['id'],))
    db.migrate(); report=tracker.fee_outcomes(2026)
    assert report['totals']['paid']==1000 and report['estimated_count']==1
    tracker.save_card({'bank':'B','name':'Legacy','annual_fee':'20'},card)
    db.migrate(); assert tracker.fee_outcomes(2026)['totals']['paid']==1000


def test_management_routes_validation_csrf_replays_archives_and_reports(tmp_path):
    app=create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        token=client.get('/points').cookies['csrf_token']; tracker=app.state.tracker
        tracker.record_points('Citi',1000,'web'); account=tracker.points_dashboard()[0][0]['id']
        url=f'/points/accounts/{account}'
        assert client.get(url).status_code==200
        assert client.post(url,data={'name':'Oops'}).status_code==403
        values={'csrf_token':token,'name':'Citi Rewards','pool_type':'generic','balance_check_days':'14','reminders_enabled':'on'}
        assert client.post(url,data=values).status_code==200
        values['balance_check_days']='-1'
        response=client.post(url,data=values)
        assert response.status_code==422 and 'value="-1"' in response.text and 'role="alert"' in response.text
        page=client.get(url); key=re.search('name="submission_key" value="([^"]+)"',page.text).group(1)
        expiry={'csrf_token':token,'amount':'100','expires_on':'31 Dec 2026','submission_key':key,'note':'Confirmed by bank'}
        for _ in range(2): assert client.post(url+'/expiries/save',data=expiry).status_code==200
        assert len(tracker.pending_reward_expiries())==1
        expiry['expires_on']='31 Feb 2026'
        response=client.post(url+'/expiries/save',data=expiry)
        assert response.status_code==422 and '31 Feb 2026' in response.text and 'Confirmed by bank' in response.text
        assert client.post(url+'/archive',data={'csrf_token':token}).status_code==200
        assert 'Archived accounts (1)' in client.get('/points').text
        assert client.post('/points',data={'csrf_token':token,'account_id':str(account),'balance':'50'}).status_code==422
        assert client.post(url+'/restore',data={'csrf_token':token}).status_code==200
        assert client.get('/fees?year=2026').status_code==200
        assert client.get('/fees?year=bad').status_code==422
        assert client.get('/points/accounts/999').status_code==404
        assert client.get('/points/accounts/9223372036854775808').status_code==404
