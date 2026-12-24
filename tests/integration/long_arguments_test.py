import json
import os
import pathlib
import shlex
import sys

import pytest

import pyfltr.cli.main


def test_wrapper_checks_every_file_of_large_project(tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = tmp_path / "check.py"
    script.write_text(
        "import pathlib, sys\n"
        "files = [arg for arg in sys.argv[1:] if arg.endswith('.md')]\n"
        "with open('received.txt', 'a', encoding='utf-8') as stream:\n"
        "    stream.writelines(file + '\\n' for file in files)\n"
        "bad = [file for file in files if 'bad' in pathlib.Path(file).read_text(encoding='utf-8')]\n"
        "print('\\n'.join(f'{file}:1: bad' for file in bad))\n"
        "sys.exit(bool(bad))\n",
        encoding="utf-8",
    )
    if os.name == "nt":
        wrapper = tmp_path / "wrapper.cmd"
        wrapper.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        wrapper = tmp_path / "wrapper"
        wrapper.write_text(f'#!/bin/sh\nexec {shlex.join([sys.executable, str(script)])} "$@"\n', encoding="utf-8")
        wrapper.chmod(0o755)
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\n[tool.pyfltr.custom-commands.wrapped]\n"
        f'type = "linter"\npath = {json.dumps(str(wrapper))}\ntargets = "*.md"\n'
        "error-pattern = '^(?P<file>[^:]+):(?P<line>\\d+): (?P<message>.+)$'\n",
        encoding="utf-8",
    )
    (tmp_path / "docs").mkdir()
    names = [f"docs/long document name {index:04}.md" for index in range(405)]
    for name in names:
        (tmp_path / name).write_text("bad\n" if name == names[0] else "ok\n", encoding="utf-8")

    returncode = pyfltr.cli.main.run(
        ["ci", "--work-dir", str(tmp_path), "--commands=wrapped", "--no-archive", "--no-cache", "--output-format=jsonl"]
    )

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert returncode == 1
    assert [record["file"] for record in records if record["kind"] == "diagnostic"] == [names[0]]
    received = (tmp_path / "received.txt").read_text(encoding="utf-8").splitlines()
    assert [pathlib.Path(name).as_posix() for name in received] == names
