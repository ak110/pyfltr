import collections.abc
import os
import pathlib
import subprocess

import pytest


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
