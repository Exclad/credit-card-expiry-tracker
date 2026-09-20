def test_points_history_preserves_decrease_and_classification(tracker, db):
    tracker.ensure_points_account("UNI$", card_ids=())
    first = tracker.record_points("UOB UNI$", 10000, "web", idempotency_key="one")
    second = tracker.record_points("UNI$", 7600, "telegram", idempotency_key="two")
    assert first == {"inserted": True, "delta": None, "classification": "initial"}
    assert second["delta"] == -2400 and second["classification"] == "decrease"
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM points_accounts").fetchone()[0] == 1
        assert conn.execute("SELECT pool_type FROM points_accounts").fetchone()[0] == "shared"
        assert [r[0] for r in conn.execute("SELECT balance FROM points_entries ORDER BY id")] == [10000,7600]
