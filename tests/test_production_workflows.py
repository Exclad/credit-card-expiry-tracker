import re
from datetime import date, datetime, timedelta
from dataclasses import replace

from fastapi.testclient import TestClient

from app.domain import next_annual_fee
from app.main import create_app
from test_notification_regressions import settings


def form_key(html):
    return re.search(r'name="submission_key" value="([^"]+)"',html).group(1)


def test_duplicate_card_submission_and_repeated_tags_are_safe(tmp_path):
    app=create_app(settings(tmp_path,start_background_jobs=False))
    with TestClient(app) as client:
        page=client.get('/cards/new'); token=client.cookies['csrf_token']
        data={'csrf_token':token,'submission_key':form_key(page.text),'bank':'B','name':'N','annual_fee':'0','tags':'Travel, travel, Travel'}
        first=client.post('/cards',data=data,follow_redirects=False)
        second=client.post('/cards',data=data,follow_redirects=False)
        assert first.status_code==second.status_code==303 and first.headers['location']==second.headers['location']
        assert len(app.state.tracker.list_cards())==1
        assert app.state.tracker.get_card(first.headers['location'].rsplit('/',1)[1])['tags']==['Travel']


def test_points_submission_replay_does_not_create_false_movement(tmp_path):
    app=create_app(settings(tmp_path,start_background_jobs=False))
    with TestClient(app) as client:
        html=client.get('/points').text; token=client.cookies['csrf_token']
        data={'csrf_token':token,'submission_key':form_key(html),'account_name':'Pool','balance':'100'}
        assert client.post('/points',data=data).status_code==200
        assert client.post('/points',data=data).status_code==200
        assert len(app.state.tracker.points_dashboard()[1])==1


def test_charged_fee_can_request_waiver_and_terminal_states_hide_actions(tmp_path):
    app=create_app(settings(tmp_path,start_background_jobs=False))
    with TestClient(app) as client:
        token=client.get('/').cookies['csrf_token']
        created=client.post('/cards',data={'csrf_token':token,'bank':'B','name':'N','annual_fee':'10','fee_anchor_date':'2026-10-16'},follow_redirects=False)
        url=created.headers['location']; cycle=app.state.tracker.get_card(url.rsplit('/',1)[1])['cycles'][0]
        endpoint=f"/fee-cycles/{cycle['id']}/status"
        client.post(endpoint,data={'csrf_token':token,'status':'charged'})
        html=client.get(url).text
        assert 'I’ve asked for a waiver' in html and 'It’s been charged' not in html
        assert client.post(endpoint,data={'csrf_token':token,'status':'waiver_requested'}).status_code==200
        client.post(endpoint,data={'csrf_token':token,'status':'waived'})
        html=client.get(url).text
        assert 'They waived it' not in html and 'I’ve asked for a waiver' not in html
        assert 'Asked for a waiver' in html and 'Waived' in html


def test_fee_date_changes_replace_only_untouched_cycles(tracker,db):
    card=tracker.save_card({'bank':'B','name':'N','annual_fee':'10','fee_anchor_date':'2026-10-16'})
    old=tracker.ensure_fee_cycle(card,date(2026,10,1)); tracker.schedule_reminders(date(2026,10,1))
    tracker.save_card({'bank':'B','name':'N','annual_fee':'10','fee_anchor_date':'2026-11-16','fee_month':'1'},card)
    new=tracker.ensure_fee_cycle(card,date(2026,10,1))
    assert new['occurrence_date']=='2026-11-16'
    assert new['id'] != old['id']
    tracker.schedule_reminders(date(2026,11,1))
    delivered=[]
    assert tracker.deliver_due(date(2026,11,1),delivered.append)==1
    assert len(delivered)==1
    detail=tracker.get_card(card); assert len(detail['cycles'])==1 and detail['card']['fee_month']==11
    tracker.transition_fee(new['id'],'charged',date(2026,10,1))
    tracker.save_card({'bank':'B','name':'N','annual_fee':'10','fee_anchor_date':'2026-12-16'},card)
    assert len(tracker.get_card(card)['events'])==1  # Recorded history is retained.


def test_future_anchor_does_not_create_fee_before_first_anniversary():
    assert next_annual_fee(date(2027,10,16),date(2026,10,1))==date(2027,10,16)


def test_import_review_records_one_shared_pool_without_summing_and_keeps_provenance(tmp_path):
    app=create_app(settings(tmp_path,start_background_jobs=False))
    with TestClient(app) as client:
        token=client.get('/points').cookies['csrf_token']
        card=app.state.tracker.save_card({'bank':'B','name':'Imported','annual_fee':'0'})
        with app.state.db.connect() as conn:
            for key,balance in [('a',100),('b',200)]:
                conn.execute("INSERT INTO unresolved_points_imports(source_key,card_id,account_hint,balance,provenance) VALUES(?,?,'UNI$',?,?)",(key,card,balance,'original-source'))
        assert 'Confirm imported balances' in client.get('/points').text
        invalid=client.post('/points',data={'csrf_token':token,'account_name':'UNI$','balance':'invalid'})
        assert invalid.status_code==422 and 'Confirm imported balances' in invalid.text
        for import_id in [1,1,2]:
            response=client.post(f'/points/imports/{import_id}/resolve',data={'csrf_token':token,'account_name':'UNI$'})
            assert response.status_code==200
        accounts,history=app.state.tracker.points_dashboard()
        assert len(accounts)==1 and accounts[0]['balance']==200 and accounts[0]['linked_card_count']==1
        assert len(history)==2 and all(row['source']=='legacy' for row in history)
        with app.state.db.connect() as conn:
            assert conn.execute("SELECT count(*) FROM unresolved_points_imports WHERE provenance='original-source' AND resolved_account_id IS NOT NULL").fetchone()[0]==2
        assert 'Confirm imported balances' not in client.get('/points').text


def test_browser_errors_have_recovery_navigation_and_api_errors_keep_status(tmp_path):
    with TestClient(create_app(settings(tmp_path,start_background_jobs=False))) as client:
        assert client.get('/cards/no-such-card').status_code==404
        html=client.get('/cards/no-such-card',headers={'accept':'text/html'})
        assert html.status_code==404 and 'Back to overview' in html.text
        client.get('/cards/new')
        denied=client.post('/cards',data={'bank':'B'},headers={'accept':'text/html'})
        assert denied.status_code==403 and 'Reload the page' in denied.text
        bad_points=client.post('/points',data={'csrf_token':client.cookies['csrf_token'],'account_name':'Pool','balance':'garbage'})
        assert bad_points.status_code==422 and 'non-negative whole number' in bad_points.text


def test_dashboard_counts_all_fees_and_uses_latest_points_timestamp(tmp_path):
    app=create_app(settings(tmp_path,start_background_jobs=False))
    with TestClient(app) as client:
        today = datetime.now(app.state.settings.timezone).date()
        cards=[]
        for i in range(10):
            card=app.state.tracker.save_card({'bank':'B','name':str(i),'annual_fee':'10','fee_anchor_date':(today + timedelta(days=15)).isoformat()})
            app.state.tracker.ensure_fee_cycle(card,today); cards.append(card)
        tz=app.state.settings.timezone
        app.state.tracker.record_points('A',100,'web',recorded_at=datetime(2026,10,2,tzinfo=tz))
        app.state.tracker.record_points('Z',100,'web',recorded_at=datetime(2026,9,1,tzinfo=tz))
        response=client.get('/')
        # Every open fee is a stop on the line; nothing is cut off.
        assert [stop['kind'] for stop in response.context['stops'] if stop['open']]==['fee']*10
        assert all(f'href="/cards/{card}?cycle=' in response.text for card in cards)
        assert client.get('/points').context['latest_entry']['account_name']=='A'
        assert '>2 Oct 2026<' in response.text


def test_points_latest_movement_across_all_accounts_and_reminder_preference(tmp_path):
    app=create_app(settings(tmp_path,start_background_jobs=False))
    with TestClient(app) as client:
        tracker=app.state.tracker; tz=app.state.settings.timezone
        tracker.record_points('UNI$',100,'web',recorded_at=datetime(2026,9,1,tzinfo=tz))
        tracker.record_points('UNI$',150,'web',recorded_at=datetime(2026,9,2,tzinfo=tz))
        tracker.record_points('Other',10,'web',recorded_at=datetime(2026,10,1,tzinfo=tz))
        tracker.record_points('Other',0,'web',recorded_at=datetime(2026,10,2,tzinfo=tz))
        tracker.save_telegram_preferences({'fee_lead_enabled':False,'waiver_repeat_days':7,'points_enabled':True,'points_stale_days':60})
        html=client.get('/points').text
        lead=html.split('class="latest-movement"',1)[1].split('</section>',1)[0]
        assert '<h2>Other</h2>' in lead and '−10' in lead and '+50' not in lead
        assert '+50' in html  # Every account retains its own movement.
        assert 'Reminder after 60 days' in html


def test_legacy_naive_points_timestamp_is_interpreted_in_app_timezone(tracker):
    tracker.record_points('Pool',10,'web',recorded_at=datetime(2026,10,2,0,15))
    assert tracker.points_dashboard()[0][0]['recorded_at']=='2026-10-02T00:15:00+08:00'


def test_imported_exact_dates_create_cycles_without_telegram_worker(tmp_path):
    app=create_app(settings(tmp_path,start_background_jobs=False))
    with TestClient(app) as client:
        card=app.state.tracker.save_card({'bank':'B','name':'Imported','annual_fee':'10','fee_anchor_date':'2026-11-16'})
        assert not app.state.tracker.get_card(card)['cycles']
        html=client.get(f'/cards/{card}').text
        today = datetime.now(app.state.settings.timezone).date()
        expected = next_annual_fee(date(2026, 11, 16), today)
        assert 'No exact fee date yet' not in html and '16 Nov' in html and f'{expected:%A} 16 November' in html
        assert 'Imported' in client.get('/').text


def test_snooze_requires_a_future_date(tmp_path):
    app=create_app(settings(tmp_path,start_background_jobs=False))
    with TestClient(app) as client:
        token=client.get('/').cookies['csrf_token']
        card=app.state.tracker.save_card({'bank':'B','name':'N','annual_fee':'10','fee_anchor_date':'2026-11-16'})
        cycle=app.state.tracker.ensure_fee_cycle(card,datetime.now(app.state.settings.timezone).date())
        response=client.post(f"/fee-cycles/{cycle['id']}/snooze",data={'csrf_token':token,'until':'2000-01-01'})
        assert response.status_code==422 and 'Choose a future date' in response.text
