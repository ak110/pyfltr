import pathlib
import typing

import pytest

import pyfltr.cli.run_storage
import pyfltr.config.config
import pyfltr.run_options
import pyfltr.state.archive
import pyfltr.state.cache
import pyfltr.warnings_


class _FailingStore:
    def finalize_run(self, *_args: typing.Any, **_kwargs: typing.Any) -> None:
        raise OSError("disk full")

    def record_slot_wait(self, *_args: typing.Any, **_kwargs: typing.Any) -> None:
        raise OSError("disk full")


@pytest.mark.parametrize(
    ("archive_required", "expected", "unexpected"),
    [(False, "`list-runs`", "`list_runs`ツール"), (True, "`list_runs`ツール", "`list-runs`")],
)
def test_finalize_archive_warning_names_operations_of_caller(archive_required: bool, expected: str, unexpected: str) -> None:
    pyfltr.warnings_.clear()
    store = typing.cast(pyfltr.state.archive.ArchiveStore, _FailingStore())
    pyfltr.cli.run_storage.finalize_archive(store, "run", 0, [], 0, archive_required=archive_required)
    warnings = pyfltr.warnings_.collected_warnings()
    assert len(warnings) == 1
    warning = warnings[0]
    assert expected in warning["message"]
    assert unexpected not in warning["message"]


@pytest.mark.parametrize(
    ("archive_required", "expected", "unexpected"),
    [(False, "`show-run`", "`show_run`ツール"), (True, "`show_run`ツール", "`show-run`")],
)
def test_slot_wait_warning_names_operations_of_caller(archive_required: bool, expected: str, unexpected: str) -> None:
    pyfltr.warnings_.clear()
    store = typing.cast(pyfltr.state.archive.ArchiveStore, _FailingStore())
    hook = pyfltr.cli.run_storage.make_slot_wait_hook(store, "run", archive_required=archive_required)
    hook(typing.cast(typing.Any, type("_Wait", (), {"to_dict": lambda self: {}})()))
    warnings = pyfltr.warnings_.collected_warnings()
    assert len(warnings) == 1
    warning = warnings[0]
    assert expected in warning["message"]
    assert unexpected not in warning["message"]


def test_cache_initialization_warning_names_mcp_argument(monkeypatch: pytest.MonkeyPatch) -> None:
    pyfltr.warnings_.clear()

    def _fail() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(pyfltr.state.cache, "CacheStore", _fail)
    config = pyfltr.config.config.load_config(config_dir=pathlib.Path(__file__).parent)
    args = typing.cast(pyfltr.run_options.RunOptions, type("_Args", (), {"no_cache": False})())
    assert pyfltr.cli.run_storage.initialize_cache(args, config) is None
    warnings = pyfltr.warnings_.collected_warnings()
    assert len(warnings) == 1
    assert "`--no-cache`" in warnings[0]["hint"]
    assert "MCPのrunでは`no_cache=True`" in warnings[0]["hint"]
