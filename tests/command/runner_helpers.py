import typing

import pytest

import pyfltr.command.runner


@pytest.fixture(name="setup_uv_runner")
def setup_uv_runner(monkeypatch: pytest.MonkeyPatch) -> typing.Callable[..., None]:

    def _apply(*, uv_lock: bool, uv_available: bool, python_bin_dir: str | None = None) -> None:
        monkeypatch.setattr(pyfltr.command.runner, "cwd_has_uv_lock", lambda *_args: uv_lock)
        monkeypatch.setattr(pyfltr.command.runner, "ensure_uv_available", lambda: uv_available)
        if python_bin_dir is not None:
            monkeypatch.setattr(
                "shutil.which",
                lambda name: f"{python_bin_dir}/{name}" if name in pyfltr.command.runner.PYTHON_TOOL_BIN.values() else None,
            )

    return _apply
