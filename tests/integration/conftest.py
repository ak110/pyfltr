import collections.abc
import json
import os
import pathlib
import shlex
import subprocess
import sys

import pytest

import pyfltr.command.cache_policy


@pytest.fixture
def cacheable_textlint(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> collections.abc.Callable[[pathlib.Path], str]:
    def configure(script: pathlib.Path) -> str:
        bin_dir = tmp_path / "node_modules" / ".bin"
        bin_dir.mkdir(parents=True)
        if os.name == "nt":
            executable = bin_dir / "textlint.cmd"
            executable.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
        else:
            executable = bin_dir / "textlint"
            executable.write_text(f'#!/bin/sh\nexec {shlex.join([sys.executable, str(script)])} "$@"\n', encoding="utf-8")
            executable.chmod(0o755)
        (tmp_path / ".textlintrc.json").write_text('{"rules":{"example":true}}', encoding="utf-8")
        monkeypatch.delenv("NODE_OPTIONS", raising=False)
        monkeypatch.delenv("NODE_PATH", raising=False)
        monkeypatch.setattr(
            pyfltr.command.cache_policy,
            "_resolved_package_versions",
            lambda *_args, **_kwargs: (("textlint-rule-example", "1.0.0"),),
        )
        return f'textlint = true\ntextlint-runner = "direct"\ntextlint-path = {json.dumps(str(executable))}\n'

    return configure


@pytest.fixture
def commit_initial_snapshot(tmp_path: pathlib.Path) -> collections.abc.Callable[[], None]:
    def commit() -> None:
        # 一時リポジトリの準備に利用者のhook・署名設定や別リポジトリのindexを持ち込まない。 pyfltr: allow-comment
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        for args in (
            ["init", "-q", "--template="],
            ["add", "."],
            ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "init"],
        ):
            subprocess.run(["git", *args], cwd=tmp_path, env=env, check=True, timeout=30)

    return commit
