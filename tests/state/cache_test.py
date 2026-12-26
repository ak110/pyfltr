import dataclasses
import json
import os
import pathlib
import time
import typing

import pytest

import pyfltr.command.cache_policy
import pyfltr.command.core_
import pyfltr.config.config
import pyfltr.diagnostics
import pyfltr.state.cache
from tests.conftest import make_command_result as _make_result
from tests.conftest import make_error_location as _make_error


def _make_store(tmp_path: pathlib.Path) -> pyfltr.state.cache.CacheStore:
    return pyfltr.state.cache.CacheStore(cache_root=tmp_path)


def _compute_dummy_key(
    store: pyfltr.state.cache.CacheStore,
    command: str,
    target_file: pathlib.Path,
) -> str:
    return store.compute_key(
        command=command,
        commandline=[command, str(target_file)],
        fix_stage=False,
        structured_output=False,
        target_files=[target_file],
        config_files=[],
    )


def test_put_and_get_restores_result(tmp_path: pathlib.Path) -> None:
    store = _make_store(tmp_path)
    target = tmp_path / "foo.md"
    target.write_text("# title\n")

    key = _compute_dummy_key(store, "textlint", target)
    errors = [_make_error("textlint", str(target), 1, "dummy")]
    result = _make_result("textlint", returncode=0, output="ok", errors=errors)
    store.put("textlint", key, result, run_id="01ABCDEFGH")

    restored = store.get("textlint", key)
    assert restored is not None
    assert restored.cached is True
    assert restored.cached_from == "01ABCDEFGH"
    assert restored.returncode == 0
    assert restored.output == "ok"
    assert len(restored.errors) == 1
    assert restored.errors[0].message == "dummy"


def test_restored_error_keeps_every_field(tmp_path: pathlib.Path) -> None:
    error = pyfltr.diagnostics.ErrorLocation(
        file="a.md",
        line=3,
        col=5,
        command="textlint",
        message="message",
        rule="rule",
        severity="warning",
        fix="safe",
        rule_url="https://example.com/rule",
        hint="hint",
        end_line=4,
        end_col=6,
    )
    assert all(getattr(error, field.name) != field.default for field in dataclasses.fields(error))
    store = _make_store(tmp_path)
    store.put("textlint", "key", _make_result("textlint", returncode=0, errors=[error]), run_id="01ABCDEFGH")

    restored = store.get("textlint", "key")
    assert restored is not None
    assert restored.errors == [error]


def test_get_miss_returns_none(tmp_path: pathlib.Path) -> None:
    store = _make_store(tmp_path)
    assert store.get("textlint", "no-such-key") is None


def test_put_without_run_id_is_skipped(tmp_path: pathlib.Path) -> None:
    store = _make_store(tmp_path)
    target = tmp_path / "foo.md"
    target.write_text("# title\n")
    key = _compute_dummy_key(store, "textlint", target)
    result = _make_result("textlint", returncode=0, output="ok")
    store.put("textlint", key, result, run_id=None)
    assert store.get("textlint", key) is None


def test_compute_key_changes_on_file_content(tmp_path: pathlib.Path) -> None:
    store = _make_store(tmp_path)
    target = tmp_path / "foo.md"
    target.write_text("# one\n")
    key1 = _compute_dummy_key(store, "textlint", target)
    target.write_text("# two\n")
    key2 = _compute_dummy_key(store, "textlint", target)
    assert key1 != key2


def test_compute_key_changes_on_commandline(tmp_path: pathlib.Path) -> None:
    store = _make_store(tmp_path)
    target = tmp_path / "foo.md"
    target.write_text("# title\n")
    key_plain = store.compute_key(
        command="textlint",
        commandline=["textlint", str(target)],
        fix_stage=False,
        structured_output=False,
        target_files=[target],
        config_files=[],
    )
    key_with_arg = store.compute_key(
        command="textlint",
        commandline=["textlint", "--extra", str(target)],
        fix_stage=False,
        structured_output=False,
        target_files=[target],
        config_files=[],
    )
    assert key_plain != key_with_arg


def test_compute_key_changes_on_config_file_content(tmp_path: pathlib.Path) -> None:
    store = _make_store(tmp_path)
    target = tmp_path / "foo.md"
    target.write_text("# title\n")
    config_file = tmp_path / ".textlintrc"

    config_file.write_text('{"rules": {}}\n')
    key1 = store.compute_key(
        command="textlint",
        commandline=["textlint", str(target)],
        fix_stage=False,
        structured_output=False,
        target_files=[target],
        config_files=[config_file],
    )
    config_file.write_text('{"rules": {"foo": true}}\n')
    key2 = store.compute_key(
        command="textlint",
        commandline=["textlint", str(target)],
        fix_stage=False,
        structured_output=False,
        target_files=[target],
        config_files=[config_file],
    )
    assert key1 != key2


def test_cleanup_removes_old_entries(tmp_path: pathlib.Path) -> None:
    store = _make_store(tmp_path)
    target = tmp_path / "foo.md"
    target.write_text("# title\n")
    key = _compute_dummy_key(store, "textlint", target)
    store.put("textlint", key, _make_result("textlint", returncode=0), run_id="01ABCDEFGH")

    entry_path = store.cache_dir / "textlint" / f"{key}.json"
    assert entry_path.exists()
    old_mtime = time.time() - 2 * 3600
    os.utime(entry_path, (old_mtime, old_mtime))

    removed = store.cleanup(pyfltr.state.cache.CachePolicy(max_age_hours=1))
    assert len(removed) == 1
    assert not entry_path.exists()


def test_cleanup_keeps_recent_entries(tmp_path: pathlib.Path) -> None:
    store = _make_store(tmp_path)
    target = tmp_path / "foo.md"
    target.write_text("# title\n")
    key = _compute_dummy_key(store, "textlint", target)
    store.put("textlint", key, _make_result("textlint", returncode=0), run_id="01ABCDEFGH")

    removed = store.cleanup(pyfltr.state.cache.CachePolicy(max_age_hours=1))
    assert not removed


def test_cleanup_zero_policy_is_noop(tmp_path: pathlib.Path) -> None:
    store = _make_store(tmp_path)
    target = tmp_path / "foo.md"
    target.write_text("# title\n")
    key = _compute_dummy_key(store, "textlint", target)
    store.put("textlint", key, _make_result("textlint", returncode=0), run_id="01ABCDEFGH")
    entry_path = store.cache_dir / "textlint" / f"{key}.json"
    os.utime(entry_path, (0, 0))

    removed = store.cleanup(pyfltr.state.cache.CachePolicy(max_age_hours=0))
    assert not removed
    assert entry_path.exists()


def test_cache_policy_from_config_uses_default() -> None:
    config = pyfltr.config.config.create_default_config()
    policy = pyfltr.state.cache.cache_policy_from_config(config)
    assert policy.max_age_hours == 12


def test_cache_policy_respects_override() -> None:
    config = pyfltr.config.config.create_default_config()
    config.values["cache-max-age-hours"] = 24
    policy = pyfltr.state.cache.cache_policy_from_config(config)
    assert policy.max_age_hours == 24


def test_compute_key_reads_relative_target_from_explicit_base(tmp_path: pathlib.Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    target = pathlib.Path("sample.md")
    (first / target).write_text("first\n", encoding="utf-8")
    (second / target).write_text("second\n", encoding="utf-8")
    store = _make_store(tmp_path / "cache")

    first_key = store.compute_key(
        command="textlint",
        commandline=["textlint", str(target)],
        fix_stage=False,
        structured_output=False,
        target_files=[target],
        config_files=[],
        target_base_cwd=first,
    )
    second_key = store.compute_key(
        command="textlint",
        commandline=["textlint", str(target)],
        fix_stage=False,
        structured_output=False,
        target_files=[target],
        config_files=[],
        target_base_cwd=second,
    )

    assert first_key != second_key


@pytest.mark.parametrize(
    "change",
    [
        lambda data: [data],
        lambda data: {key: value for key, value in data.items() if key != "returncode"},
        lambda data: {**data, "output": None},
        lambda data: {**data, "commandline": [1]},
        lambda data: {**data, "errors": ["broken"]},
        lambda data: {**data, "errors": [{**data["errors"][0], "line": "1"}]},
        lambda data: {**data, "errors": [{k: v for k, v in data["errors"][0].items() if k not in {"end_line", "end_col"}}]},
    ],
)
def test_get_treats_malformed_entry_as_miss(tmp_path: pathlib.Path, change: typing.Callable[[dict], object]) -> None:
    store = _make_store(tmp_path)
    result = _make_result("mypy", returncode=1, errors=[_make_error("mypy", "a.py", 1, "e")])
    store.put("mypy", "key", result, run_id="01ABCDEFGH")
    assert store.get("mypy", "key") is not None
    path = store.cache_dir / "mypy" / "key.json"
    path.write_text(json.dumps(change(json.loads(path.read_text(encoding="utf-8")))), encoding="utf-8")
    assert store.get("mypy", "key") is None


def test_failed_put_keeps_previous_entry(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _make_store(tmp_path)
    store.put("mypy", "key", _make_result("mypy", returncode=0, output="before"), run_id="01ABCDEFGH")

    def fail(*_args: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "replace", fail)
    store.put("mypy", "key", _make_result("mypy", returncode=0, output="after"), run_id="01ABCDEFGH")

    restored = store.get("mypy", "key")
    assert restored is not None and restored.output == "before"
    assert [path.name for path in (store.cache_dir / "mypy").iterdir()] == ["key.json"]
