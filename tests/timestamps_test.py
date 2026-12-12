import datetime as dt

import pyfltr.timestamps


def test_now_iso_uses_local_offset() -> None:
    value = pyfltr.timestamps.now_iso()
    instant = dt.datetime.fromisoformat(value)
    assert instant.tzinfo is not None
    assert value == instant.astimezone().isoformat()


def test_localize_only_known_aware_times() -> None:
    stamp = "2026-11-01T01:30:00.123456-04:00"
    record = {"start": stamp, "raw": stamp, "invalid": "bad", "naive": "2026-01-01T00:00:00", "end": None}
    before = record.copy()
    pyfltr.timestamps.localize_fields(record, "start", "missing", "invalid", "naive", "end")
    expected = dt.datetime(2026, 11, 1, 5, 30, 0, 123456, tzinfo=dt.UTC)
    assert record == {**before, "start": expected.astimezone().isoformat()}
