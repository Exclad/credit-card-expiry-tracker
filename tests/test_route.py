"""The line: order, where each colour runs, and the words used for each stop."""
from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient

from app.main import create_app
from app.route import card_label, fee_stop, lay_line, page_date, reward_stop
from test_ui_ux_regressions import make_settings

TODAY = date(2027, 1, 1)
CARD = {'id': 'c', 'bank': 'DBS', 'name': 'Altitude', 'annual_fee_cents': 19620}


def cycle(**values):
    return {'id': 2, 'occurrence_date': '2027-01-20', 'status': 'upcoming', 'charged_amount_cents': None,
            'next_follow_up_on': None, 'snoozed_until': None, 'asked_on': None, **values}


def stop(kind, days, **values):
    return {'key': f'{kind}{days}', 'kind': kind, 'on': TODAY + timedelta(days=days), **values}


def test_line_puts_overdue_stops_before_today_and_marks_where_colours_run():
    rows = lay_line([stop('fee', 200), stop('points', 24), stop('fee', -3), stop('fee', 0)], TODAY)
    assert [row['key'] for row in rows] == ['fee-3', 'here', 'fee0', 'points24', 'fee200']
    lines = [set(row['lines'].split()) for row in rows]
    assert lines[0] == {'r', 'r-start'} and lines[1] == {'r', 'b', 'b-start'}
    assert lines[2] == {'r', 'b'} and lines[3] == {'r', 'b', 'b-end'} and lines[4] == {'r', 'far'}


def test_line_handles_one_colour_and_years_without_today():
    assert [row['lines'] for row in lay_line([stop('points', 5)], TODAY)] == ['b b-start', 'b b-end']
    past = lay_line([stop('fee', -400), stop('fee', -380)], TODAY, here=False)
    assert [row['kind'] for row in past] == ['fee', 'fee'] and past[0]['year'] == 2025


def test_unsent_messages_stay_ahead_of_today_and_sent_ones_behind():
    rows = lay_line([stop('fee', 0, ahead=False), stop('points', 0, ahead=True)], TODAY)
    assert [row['key'] for row in rows] == ['fee0', 'here', 'points0']


def test_fee_wording_follows_the_recorded_state():
    earlier = cycle(id=1, occurrence_date='2026-01-20', status='waived')
    upcoming = fee_stop(CARD, cycle(), [earlier, cycle()], [], TODAY, 'SGD')
    assert upcoming['headline'] == 'SGD 196.20 on Wednesday 20 January' and upcoming['note'] == 'DBS waived it last time, so ask again.'
    assert upcoming['history'] == [{'id': 1, 'year': '2026', 'status': 'waived', 'label': 'Waived'}]
    asked = cycle(status='waiver_requested', next_follow_up_on='2026-12-29', asked_on='2026-12-22', charged_amount_cents=19620)
    chasing = fee_stop(CARD, asked, [asked], [], TODAY, 'SGD')
    assert chasing['sub'] == 'Chase your waiver, 3 days overdue' and chasing['state'] == 'late'
    assert 'You asked for a waiver on 22 December 2026. The SGD 196.20 fee is already on your bill.' in chasing['note']
    snoozed = fee_stop(CARD, {**asked, 'snoozed_until': '2027-02-01'}, [asked], [], TODAY, 'SGD')
    assert snoozed['on'] == date(2027, 2, 1) and 'Snoozed until 1 February' in snoozed['note'] and snoozed['state'] != 'late'
    settled = fee_stop(CARD, cycle(status='waived'), [cycle(status='waived')], [], TODAY, 'SGD')
    assert not settled['open'] and settled['plan'] == [] and settled['on'] == date(2027, 1, 20)


def test_repeated_reminders_fold_into_one_line():
    queue = [{'entity_type': 'fee_cycle', 'entity_id': '2', 'kind': 'fee_lead', 'scheduled_on': day} for day in ('2026-12-21', '2027-01-06', '2027-01-13')]
    plan = fee_stop(CARD, cycle(), [cycle()], queue, TODAY, 'SGD')['plan']
    assert [(row['day'], row['again']) for row in plan] == [('1 Jan', ['6 Jan', '13 Jan']), ('20 Jan', [])]


def test_past_expiry_asks_what_happened_and_labels_read_naturally():
    expiry = {'id': 1, 'account_id': 3, 'account_name': 'UOB UNI$', 'amount': 4200, 'expires_on': '2026-12-30', 'note': ''}
    row = reward_stop(expiry, {'balance': 21450}, [], [], TODAY)
    assert row['title'] == '4,200 UOB UNI$' and 'confirm what happened' in row['sub'] and row['headline'] == 'Expired on Wednesday 30 December 2026'
    assert card_label({'bank': 'DBS', 'name': 'DBS Live Fresh'}) == 'DBS Live Fresh' and card_label(CARD) == 'DBS Altitude'
    assert page_date('2026-09-02') == '2 Sept 2026' and page_date('31 Feb 2026') == '31 Feb 2026' and page_date(None) == ''


def test_overview_opens_the_requested_stop_and_keeps_fees_settled_early(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        client.get('/'); tracker = app.state.tracker
        today = datetime.now(tracker.timezone).date()
        ids = []
        for name, days in (('First', 10), ('Second', 20), ('Settled', 30)):
            card = tracker.save_card({'bank': 'B', 'name': name, 'annual_fee': '100', 'fee_anchor_date': (today + timedelta(days=days)).isoformat()})
            ids.append(tracker.ensure_fee_cycle(card, today)['id'])
        tracker.transition_fee(ids[2], 'waived', today)
        assert client.get('/').context['selected']['key'] == f'fee-{ids[0]}'
        chosen = client.get(f'/?stop=fee-{ids[1]}')
        assert chosen.context['selected']['key'] == f'fee-{ids[1]}' and chosen.text.count('aria-current="true"') == 1
        assert client.get('/?stop=fee-999').context['selected']['key'] == f'fee-{ids[0]}'
        settled = next(row for row in chosen.context['stops'] if row['key'] == f'fee-{ids[2]}')
        assert settled['state'] == 'waived' and not settled['open']


def test_card_page_opens_on_the_oldest_open_fee(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        client.get('/'); tracker = app.state.tracker
        today = datetime.now(tracker.timezone).date(); last = today - timedelta(days=5)
        card = tracker.save_card({'bank': 'B', 'name': 'N', 'annual_fee': '100', 'fee_anchor_date': last.isoformat()})
        old = tracker.ensure_fee_cycle(card, last)
        page = client.get(f'/cards/{card}')
        assert page.context['cycles'][0]['id'] == old['id'] and len(page.context['cycles']) == 2
        tracker.transition_fee(old['id'], 'waived', today)
        assert client.get(f'/cards/{card}').context['cycles'][0]['id'] != old['id']


def test_every_page_renders_with_awkward_content(tmp_path):
    app = create_app(make_settings(tmp_path))
    with TestClient(app) as client:
        client.get('/'); tracker = app.state.tracker
        today = datetime.now(tracker.timezone).date()
        card = tracker.save_card({'bank': 'B' * 100, 'name': '<b>N</b>' * 15, 'annual_fee': '92233720368547758.07', 'fee_anchor_date': today.isoformat(), 'notes': '<script>x</script>'})
        tracker.ensure_fee_cycle(card, today)
        tracker.record_points('Pool <i>', 2**63 - 1, 'web')
        account = tracker.points_dashboard()[0][0]['id']
        tracker.save_reward_expiry(account, 5, today - timedelta(days=1), '<u>note</u>')
        for url in ('/', '/cards', f'/cards/{card}', f'/cards/{card}/edit', '/fees', '/points', f'/points/accounts/{account}', '/telegram', '/cards/new'):
            page = client.get(url)
            assert page.status_code == 200, url
            assert '<script>x' not in page.text and '<b>N</b>' not in page.text and '<u>note' not in page.text and 'Pool <i>' not in page.text
