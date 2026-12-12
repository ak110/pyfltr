import datetime as dt
import typing


def now_iso() -> str:
    return dt.datetime.now(dt.UTC).astimezone().isoformat()


def local_iso(value: str) -> str:
    try:
        instant = dt.datetime.fromisoformat(value)
        if instant.tzinfo is not None:
            return instant.astimezone().isoformat()
    except (ValueError, OverflowError, OSError):
        return value
    return value


def localize_fields(record: dict[str, typing.Any], *keys: str) -> None:
    for key in keys:
        value = record.get(key)
        if isinstance(value, str):
            record[key] = local_iso(value)
