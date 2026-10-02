from datetime import date
import threading

from app.lease import BackgroundLease


def make_card(tracker):
    return tracker.save_card({"bank":"UOB","name":"One","annual_fee":"196.20","fee_anchor_date":"2024-10-01","tags":"Cashback"})


def test_fee_event_callback_is_idempotent_and_history_remains(tracker, db):
    card_id = make_card(tracker); cycle = tracker.ensure_fee_cycle(card_id, date(2026, 9, 1))
    assert tracker.transition_fee(cycle["id"], "charged", date(2026, 9, 2), idempotency_key="callback:7")
    assert not tracker.transition_fee(cycle["id"], "charged", date(2026, 9, 2), idempotency_key="callback:7")
    tracker.transition_fee(cycle["id"], "waiver_requested", date(2026, 9, 3), idempotency_key="callback:8")
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM fee_events").fetchone()[0] == 2
        assert conn.execute("SELECT status FROM fee_cycles WHERE id=?",(cycle["id"],)).fetchone()[0] == "waiver_requested"


def test_reminder_dedupe_and_persistent_snooze(tracker, db):
    card_id = make_card(tracker); cycle = tracker.ensure_fee_cycle(card_id, date(2026, 9, 1))
    assert tracker.schedule_reminders(date(2026, 9, 1)) == 3
    assert tracker.schedule_reminders(date(2026, 9, 1)) == 0
    tracker.snooze_fee(cycle["id"], date(2026, 10, 2))
    sent = []
    assert tracker.deliver_due(date(2026, 10, 1), sent.append) == 0
    assert tracker.deliver_due(date(2026, 10, 2), sent.append) == 1
    assert tracker.deliver_due(date(2026, 10, 2), sent.append) == 0


def test_failed_delivery_is_retained_for_retry(tracker, db):
    make_card(tracker); tracker.schedule_reminders(date(2026, 10, 1))
    def fail(_): raise RuntimeError("offline")
    assert tracker.deliver_due(date(2026, 10, 1), fail) == 0
    with db.connect() as conn:
        row = conn.execute("SELECT attempts,sent_at,last_error,next_attempt_at FROM reminders WHERE last_error LIKE 'RuntimeError:%'").fetchone()
        assert row[0] == 1 and row[1] is None and row[2].startswith("RuntimeError:") and row[3]


def test_delivery_does_not_hold_writer_lock_during_send(tracker, db):
    make_card(tracker)
    tracker.save_card({"bank":"DBS","name":"Two","annual_fee":"100","fee_anchor_date":"2024-10-01"})
    tracker.schedule_reminders(date(2026, 10, 1))
    blocked = threading.Event()
    release = threading.Event()
    calls = 0

    def send(_message):
        nonlocal calls
        calls += 1
        if calls == 2:
            blocked.set()
            assert release.wait(2)

    result = []
    worker = threading.Thread(target=lambda: result.append(tracker.deliver_due(date(2026, 10, 1), send)))
    worker.start()
    assert blocked.wait(2)
    lease = BackgroundLease(db)
    assert lease.acquire()
    assert lease.renew()
    tracker.save_card({"bank":"OCBC","name":"Three","annual_fee":"0"})
    release.set()
    worker.join(2)
    lease.release()

    assert not worker.is_alive()
    assert result == [2]


def test_terminal_fee_cycle_cannot_be_reopened(tracker, db):
    import pytest
    card_id=make_card(tracker); cycle=tracker.ensure_fee_cycle(card_id,date(2026,9,1))
    tracker.transition_fee(cycle["id"],"waived",date(2026,9,2),idempotency_key="done")
    assert not tracker.transition_fee(cycle["id"],"waived",date(2026,9,2),idempotency_key="done")
    with pytest.raises(ValueError): tracker.transition_fee(cycle["id"],"charged",date(2026,9,3),idempotency_key="stale")
    with db.connect() as conn: assert conn.execute("SELECT status FROM fee_cycles WHERE id=?",(cycle["id"],)).fetchone()[0] == "waived"


def test_fee_amount_rejects_negative_values(tracker):
    import pytest
    card_id = make_card(tracker)
    cycle = tracker.ensure_fee_cycle(card_id, date(2026, 9, 1))
    with pytest.raises(ValueError):
        tracker.transition_fee(cycle["id"], "charged", date(2026, 9, 2), amount="-1")
