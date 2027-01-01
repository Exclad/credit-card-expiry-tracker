import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from test_ui_ux_regressions import make_settings


def test_latest_movement_follows_real_time_across_accounts_and_offsets(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        client.get('/points')
        tracker = app.state.tracker
        tz = tracker.timezone
        tracker.record_points('UNI$',100,'web',recorded_at=datetime(2026,10,1,tzinfo=tz))
        tracker.record_points('Citi Rewards Points',1000,'web',recorded_at=datetime(2026,10,1,tzinfo=tz))
        tracker.record_points('UNI$',200,'web',recorded_at=datetime(2026,10,2,15,tzinfo=tz))
        tracker.record_points('Citi Rewards Points',1200,'web',recorded_at=datetime(2026,10,2,9,tzinfo=timezone.utc))
        for url in ['/points','/']:
            response = client.get(url)
            assert response.context['latest_entry']['account_name']=='Citi Rewards Points'
            assert response.context['latest_entry']['delta']==200
            assert 'Citi Rewards Points' in response.text and 'UOB UNI$' in response.text
            assert 'UNI$ stays together' not in response.text and 'One shared pool' not in response.text
        summary = client.get('/points').text.split('class="latest-movement"',1)[1].split('</section>',1)[0]
        assert 'Citi Rewards Points' in summary and '+200' in summary and '+100' not in summary


def test_account_selector_uses_existing_ids_and_replayed_submission_is_safe(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        client.get('/points'); tracker = app.state.tracker
        tracker.record_points('Citi Rewards Points',100,'web')
        tracker.record_points('UNI$',200,'web')
        accounts,_ = tracker.points_dashboard()
        citi = next(account for account in accounts if account['name']=='Citi Rewards Points')
        page = client.get('/points?account=Citi%20Rewards%20Points')
        assert f'value="{citi["id"]}" data-account-name="Citi Rewards Points" selected' in page.text
        assert 'data-account-name="UOB UNI$"' in page.text
        key = re.search(r'name="submission_key" value="([^"]+)"',page.text).group(1)
        values = {'csrf_token':client.cookies['csrf_token'],'submission_key':key,'account_id':str(citi['id']),
                  'account_name':'Ignored name','balance':'125','cause':'earning'}
        for _ in range(2):
            assert client.post('/points',data=values).status_code==200
        accounts,history = tracker.points_dashboard()
        assert len(accounts)==2 and len(history)==3
        assert history[0]['account_name']=='Citi Rewards Points' and history[0]['delta']==25


def test_empty_points_form_supports_first_account_and_zero_balance(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        page = client.get('/points')
        assert 'value="new" selected' in page.text
        assert client.post('/points',data={'csrf_token':client.cookies['csrf_token'],'account_id':'new',
                                          'account_name':'Miles & More','balance':'0'}).status_code==200
        response = client.get('/points')
        assert response.context['latest_entry']['account_name']=='Miles & More'
        assert response.context['latest_entry']['delta'] is None
        assert 'First balance' in response.text and 'data-account-name="Miles &amp; More"' in response.text


@pytest.mark.parametrize('choice',['','missing','999','9223372036854775808','\u0661'])
def test_invalid_account_choice_is_inline_and_cannot_create_account(tmp_path,choice):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        client.get('/points')
        response = client.post('/points',data={'csrf_token':client.cookies['csrf_token'],'account_id':choice,
                                               'account_name':'Unexpected','balance':'10','note':'Keep this note'})
        assert response.status_code==422 and 'role="alert"' in response.text and 'Keep this note' in response.text
        assert app.state.tracker.points_dashboard()[0]==[]


def test_reward_cards_show_actual_staleness_and_preference(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        client.get('/points'); tracker = app.state.tracker
        now = datetime.now(tracker.timezone)
        tracker.record_points('Old pool',100,'web',recorded_at=now-timedelta(days=31))
        tracker.record_points('Current pool',200,'web',recorded_at=now-timedelta(days=30))
        response = client.get('/points')
        assert response.context['stale_account_count']==1
        accounts = {row['name']:row for row in response.context['accounts']}
        assert accounts['Old pool']['is_stale'] and not accounts['Current pool']['is_stale']
        tracker.save_telegram_preferences({'fee_lead_enabled':True,'fee_lead_days':[30],
                                          'waiver_repeat_days':7,'points_enabled':False,'points_stale_days':31})
        response = client.get('/points')
        assert response.context['stale_account_count']==0 and 'Reminders off' in response.text


def test_overview_orders_followups_and_snoozes_and_shows_fee_amounts(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        client.get('/'); tracker = app.state.tracker
        today = datetime.now(tracker.timezone).date()
        old_date = today-timedelta(days=2)
        old_card = tracker.save_card({'bank':'B','name':'Snoozed','annual_fee':'100','fee_anchor_date':old_date.isoformat()})
        old = tracker.ensure_fee_cycle(old_card,old_date)
        tracker.snooze_fee(old['id'],today+timedelta(days=20))
        future_date = today+timedelta(days=100)
        other_card = tracker.save_card({'bank':'B','name':'Follow-up','annual_fee':'200','fee_anchor_date':future_date.isoformat()})
        other = tracker.ensure_fee_cycle(other_card,today)
        tracker.transition_fee(other['id'],'charged',today,amount='199.95')
        tracker.transition_fee(other['id'],'waiver_requested',today,next_follow_up_on=today-timedelta(days=3))
        response = client.get('/')
        assert response.context['upcoming'][0]['id']==other['id']
        assert response.context['due_fee_count']==1 and response.context['annual_fee_total']==30000
        assert 'SGD 199.95' in response.text and '3 days overdue' in response.text and 'Snoozed until' in response.text


def test_overdue_action_opens_its_cycle_and_errors_keep_selected_cycle(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        token = client.get('/').cookies['csrf_token']; tracker = app.state.tracker
        today = datetime.now(tracker.timezone).date(); old_date = today-timedelta(days=2)
        card = tracker.save_card({'bank':'B','name':'Old fee','annual_fee':'100','fee_anchor_date':old_date.isoformat()})
        old = tracker.ensure_fee_cycle(card,old_date)
        overview = client.get('/')
        assert f'/cards/{card}?cycle={old["id"]}' in overview.text
        detail = client.get(f'/cards/{card}?cycle={old["id"]}')
        assert detail.context['cycles'][0]['id']==old['id']
        assert f'/fee-cycles/{old["id"]}/status' in detail.text
        assert 'It’s 2 days overdue' in detail.text
        assert f'name="return_to" value="/cards/{card}?cycle={old["id"]}"' in detail.text
        invalid = client.post(f'/fee-cycles/{old["id"]}/snooze',data={'csrf_token':token,'until':'bad date'})
        assert invalid.status_code==422 and invalid.context['cycles'][0]['id']==old['id']
        assert client.get(f'/cards/{card}?cycle=999').status_code==404
        saved = client.post(f'/fee-cycles/{old["id"]}/status',data={'csrf_token':token,'status':'waived',
            'return_to':f'/cards/{card}?cycle={old["id"]}'})
        assert saved.status_code==200 and saved.context['cycles'][0]['id']==old['id']
        assert saved.context['cycles'][0]['status']=='waived'
        assert old['id'] not in [row['id'] for row in client.get('/').context['upcoming']]


def test_fee_free_cards_do_not_show_up_as_missing_dates_or_open_fees(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        client.get('/'); tracker = app.state.tracker
        today = datetime.now(tracker.timezone).date()
        tracker.save_card({'bank':'B','name':'Free','annual_fee':'0','fee_anchor_date':today.isoformat()})
        tracker.save_card({'bank':'B','name':'Free no date','annual_fee':'0'})
        paid = tracker.save_card({'bank':'B','name':'Needs date','annual_fee':'10','fee_month':'6'})
        response = client.get('/')
        assert response.context['open_fee_count']==0
        assert [row['id'] for row in response.context['missing_fee_dates']]==[paid]


def test_fee_calendar_reconciles_active_cards_and_undated_costs(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        tracker = app.state.tracker
        assert client.get('/fees').context['peak']['cents'] == 0
        for name, fee, anchor in [('A', '100', '2024-02-29'), ('B', '90.55', '2024-02-10'),
                                  ('C', '170', '2024-04-01'), ('D', '50', ''), ('E', '0', '')]:
            tracker.save_card(dict(bank='Test', name=name, annual_fee=fee, fee_anchor_date=anchor))
        context = client.get('/fees').context
        assert client.get('/').context['annual_fee_total'] == context['annual_fee_total']
        assert context['peak']['name'] == 'Feb'
        assert context['peak']['cents'] == 19055
        assert len(context['peak']['cards']) == 2
        assert context['unplaced'] == 5000
        assert sum(m['cents'] for m in context['months']) + context['unplaced'] == context['annual_fee_total'] == 41055
