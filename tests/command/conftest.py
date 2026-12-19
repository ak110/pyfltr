import os
import pathlib
import shutil

import pytest

import tests.command.runner_helpers

setup_uv_runner = tests.command.runner_helpers.setup_uv_runner


@pytest.fixture
def npm_project(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    for key in tuple(os.environ):
        if key.upper().startswith("NPM_CONFIG_") or key.upper() in {"PREFIX", "DESTDIR"}:
            monkeypatch.delenv(key)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(shutil, "which", lambda *_args, **_kwargs: str(tmp_path / "bin/node"))
    project = tmp_path / "project"
    project.mkdir()
    return project
