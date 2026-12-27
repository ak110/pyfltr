import json
import os
import pathlib
import subprocess
import sys

import pytest

import pyfltr.cli.main
import pyfltr.command.process
import pyfltr.executable

_WINDOWS_ONLY = pytest.mark.skipif(os.name != "nt", reason="cmd.exeとWindowsの実行ファイル探索の動作を確かめる")

_ARGUMENTS = [
    "docs/R&D.md",
    "c^d.md",
    "a%OS%b.md",
    "100%.md",
    "x&mkdir,PWNED&.md",
    "x y&mkdir,PWNED&.md",
    "x y %OS%.md",
    "(app)/p;q=r.md",
    "日本語 名前.md",
    "!x!.md",
    '--rule={"a": "b&c"}',
    "C:\\dir\\",
    "C:\\a b\\",
    "",
]


def test_get_env_path_windows_uses_case_insensitive_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pyfltr.executable.os.name", "nt")
    assert pyfltr.executable.get_env_path({"Path": "/tmp/bin"}) == "/tmp/bin"
    assert pyfltr.executable.get_env_path({"path": "/tmp/bin"}) == "/tmp/bin"
    assert pyfltr.executable.get_env_path({"PATH": "/tmp/bin"}) == "/tmp/bin"


def test_get_env_path_posix_strict_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pyfltr.executable.os.name", "posix")
    assert pyfltr.executable.get_env_path({"Path": "/tmp/bin"}) is None
    assert pyfltr.executable.get_env_path({"PATH": "/usr/bin"}) == "/usr/bin"
    assert pyfltr.executable.get_env_path({"Path": "/tmp/bin", "PATH": "/usr/bin"}) == "/usr/bin"


@_WINDOWS_ONLY
def test_batch_file_receives_arguments_unchanged(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    script = tmp_path / "dump.py"
    script.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    wrapper = tmp_path / "tools & 100%" / "dump.cmd"
    wrapper.parent.mkdir()
    wrapper.write_text(f'@ECHO off\n"{sys.executable}" "{script}" %*\nEXIT /b 3\n', encoding="utf-8")
    before = sorted(tmp_path.iterdir())

    result = pyfltr.command.process.run_subprocess([str(wrapper), *_ARGUMENTS], os.environ.copy())

    assert result.returncode == 3
    assert json.loads(result.stdout) == _ARGUMENTS
    assert sorted(tmp_path.iterdir()) == before


@_WINDOWS_ONLY
def test_executables_in_start_directory_are_not_selected(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "both.cmd").write_text("@exit 0\n", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    for name in ("both.bat", "planted.bat"):
        (work / name).write_text("@echo planted>marker.txt\n", encoding="utf-8")
    # 起動されると失敗する、中身のない実行ファイルを置く。 pyfltr: allow-comment
    (work / "git.exe").write_bytes(b"")
    (work / "sample.txt").write_text("needle\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet"], cwd=work, check=True)
    monkeypatch.chdir(work)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}

    found = pyfltr.executable.find_executable("both", env)
    assert found is not None and pathlib.Path(found).parent == bin_dir
    assert pyfltr.executable.find_executable("planted", env) is None
    assert pyfltr.command.process.run_subprocess(["planted"], env).returncode == 127
    assert pyfltr.cli.main.run(["grep", "needle", ".", "--output-format=text"]) == 0
    assert "git" not in capfd.readouterr().err
    assert not (work / "marker.txt").exists()

    # 区切りを含む指定は、利用者が選んだパスとして従来どおり使う。 pyfltr: allow-comment
    assert pyfltr.command.process.run_subprocess([".\\planted.bat"], env).returncode == 0
    assert (work / "marker.txt").exists()
