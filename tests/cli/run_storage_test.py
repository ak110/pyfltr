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


def test_finalize_archive_warning_names_list_runs() -> None:
    pyfltr.warnings_.clear()
    store = typing.cast(pyfltr.state.archive.ArchiveStore, _FailingStore())
    pyfltr.cli.run_storage.finalize_archive(store, "run", 0, [], 0)
    warnings = pyfltr.warnings_.collected_warnings()
    assert len(warnings) == 1
    assert "`list-runs`" in warnings[0]["message"]


def test_slot_wait_warning_names_show_run() -> None:
    pyfltr.warnings_.clear()
    store = typing.cast(pyfltr.state.archive.ArchiveStore, _FailingStore())
    hook = pyfltr.cli.run_storage.make_slot_wait_hook(store, "run")
    hook(typing.cast(typing.Any, type("_Wait", (), {"to_dict": lambda self: {}})()))
    warnings = pyfltr.warnings_.collected_warnings()
    assert len(warnings) == 1
    assert "`show-run`" in warnings[0]["message"]


def test_cache_initialization_warning_names_no_cache_option(monkeypatch: pytest.MonkeyPatch) -> None:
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
