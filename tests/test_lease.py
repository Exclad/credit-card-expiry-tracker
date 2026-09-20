import asyncio
import threading
import time

from app.lease import BackgroundLease
from app.main import _run_blocking


def test_lease_excludes_other_workers_and_releases(db):
    first = BackgroundLease(db, ttl_seconds=0.05, renew_seconds=0.01)
    second = BackgroundLease(db, ttl_seconds=0.05, renew_seconds=0.01)

    assert first.start()
    try:
        time.sleep(0.12)
        assert first.held
        assert not second.start()
    finally:
        first.release()

    assert second.start()
    second.release()


def test_lease_recovers_malformed_state(db):
    with db.connect() as conn:
        conn.execute("INSERT INTO app_state(key,value) VALUES('background_lease','invalid')")

    lease = BackgroundLease(db)
    assert lease.start()
    lease.release()


def test_cancelled_background_send_keeps_loop_responsive_and_lease_held(db):
    entered = threading.Event()
    release = threading.Event()

    def send():
        entered.set()
        assert release.wait(2)

    async def scenario():
        lease = BackgroundLease(db)
        assert lease.start()
        try:
            work = asyncio.create_task(_run_blocking(send))
            while not entered.is_set():
                await asyncio.sleep(0)
            progressed = False

            async def other_request():
                nonlocal progressed
                await asyncio.sleep(0)
                progressed = True

            await other_request()
            assert progressed
            work.cancel()
            await asyncio.sleep(0.02)
            assert not work.done()
            assert not BackgroundLease(db).acquire()
            release.set()
            try:
                await work
            except asyncio.CancelledError:
                pass
        finally:
            lease.release()

    asyncio.run(scenario())
