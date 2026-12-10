import json
import os
import pathlib
import subprocess
import sys

import pytest

_MARKED = "import pytest\n@pytest.mark.browser\ndef test_marked():\n    pass\n"
_UNMARKED = "\ndef test_plain():\n    pass\n"


@pytest.mark.parametrize(
    ("source", "explicit", "marker_mode", "status", "exit_code"),
    [
        (_MARKED, True, "default", "skipped", 0),
        (_MARKED, True, "compact", "skipped", 0),
        (_MARKED + _UNMARKED, True, "default", "succeeded", 0),
        (_MARKED, False, "default", "failed", 1),
        ("x = 1\n", True, "default", "failed", 1),
        ("raise ValueError('collection failure')\n", True, "default", "failed", 1),
        (_MARKED, True, "environment", "failed", 1),
        (_MARKED, True, "other-hook", "failed", 1),
    ],
)
def test_skip_only_when_default_marker_filters_all_collected_explicit_targets(
    tmp_path: pathlib.Path,
    source: str,
    explicit: bool,
    marker_mode: str,
    status: str,
    exit_code: int,
) -> None:
    addopts = {
        "compact": '-q -m="not browser"',
        "environment": "-q",
    }.get(marker_mode, '-q -m "not browser"')
    if marker_mode == "other-hook":
        (tmp_path / "conftest.py").write_text(
            "import pytest\n@pytest.hookimpl(tryfirst=True)\ndef pytest_collection_modifyitems(items):\n    items.clear()\n",
            encoding="utf-8",
        )
    (tmp_path / "pyproject.toml").write_text(
        f"""[tool.pyfltr]
pytest = true
pytest-runner = "direct"
pytest-path = {json.dumps(str(pathlib.Path(sys.executable).parent / ("pytest.exe" if sys.platform == "win32" else "pytest")))}

[tool.pytest.ini_options]
addopts = {json.dumps(addopts)}
markers = ["browser: browser tests"]
""",
        encoding="utf-8",
    )
    (tmp_path / "sample_test.py").write_text(source, encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key not in {"PYTEST_ADDOPTS", "PYTEST_PLUGINS"}}
    root = pathlib.Path(__file__).resolve().parents[2]
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(root), env.get("PYTHONPATH"))))
    if marker_mode == "environment":
        env["PYTEST_ADDOPTS"] = '-m "not browser"'
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyfltr",
            "run",
            *(["sample_test.py"] if explicit else []),
            "--commands=pytest",
            "--no-quiet",
            "--output-format=jsonl",
        ],
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == exit_code, result.stdout + result.stderr
    records = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    assert any(r.get("kind") == "command" and r.get("status") == status for r in records)
    assert any(r.get("source") == "pytest-marker-selection" for r in records) == (status == "skipped")
