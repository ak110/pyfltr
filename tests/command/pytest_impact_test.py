import hashlib
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import textwrap
import threading
import time
import typing

import psutil
import pytest

import pyfltr.command.dispatcher
import pyfltr.command.process
import pyfltr.config.config
import pyfltr.run_options
import pyfltr.warnings_
from pyfltr.command import pytest_impact
from tests import conftest as _testconf


def test_select_files_preserves_scope_and_mandatory_targets(tmp_path: pathlib.Path) -> None:
    cwd = tmp_path / "component"
    scope = [
        pathlib.Path("component") / file
        for file in ("affected_test.py", "always_test.py", "new_test.py", "skip_test.py", "nested/path_test.py")
    ]
    result = pytest_impact.Probe(
        tests=("affected_test.py::test_func", "excluded_test.py::test_func"),
        paths=("nested",),
        known=("affected_test.py::test_func", "always_test.py::test_func", "skip_test.py::test_func"),
    )
    selected = pytest_impact.select_files(scope, [scope[1]], result, start_cwd=tmp_path, cwd=cwd)
    assert selected == [scope[0], scope[1], scope[2], scope[4]]


@pytest.mark.parametrize("accept", [False, True])
def test_recording_preserves_previous_map_on_failure(tmp_path: pathlib.Path, *, accept: bool) -> None:
    directory = tmp_path / ".testscope"
    directory.mkdir()
    old_map = directory / "map.json"
    old_map.write_text("old", encoding="utf-8")
    lastfailed = directory / "lastfailed.json"
    with pytest_impact.recording(tmp_path, "current", [pathlib.Path("first_test.py")], tmp_path) as active:
        assert active is not None
        old_map.write_text(json.dumps({"tests": {"first_test.py::test_example": []}}), encoding="utf-8")
        lastfailed.write_text("[]", encoding="utf-8")
        if accept:
            active.accept()
        assert active.complete is accept
    assert (old_map.read_text(encoding="utf-8") != "old") is accept
    assert lastfailed.exists() is accept
    assert (directory / "pyfltr.json").exists() is accept


def _use_probe_script(monkeypatch: pytest.MonkeyPatch, script: str, prefix: list[str] | None = None) -> None:
    monkeypatch.setattr(pytest_impact, "_PROBE", script)
    monkeypatch.setattr(pytest_impact, "_python_prefix", lambda *_: [sys.executable] if prefix is None else prefix)


@pytest.mark.parametrize(
    "stdout",
    [b"not json", b'{"tests": [1]}', b'{"signature":"environment"}', b'{"reason":null}'],
)
def test_invalid_probe_response_falls_back(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, stdout: bytes) -> None:
    _use_probe_script(monkeypatch, f"import sys; sys.stdout.buffer.write({stdout!r})")
    result = pytest_impact.probe(["uv", "run", "--frozen", "pytest"], "uv", tmp_path, {**os.environ}, [], record=False)
    assert result.reason
    assert not result.known
    assert not result.timed_out


@pytest.mark.parametrize("timeout", [20.0, None])
def test_probe_returns_selection_within_timeout(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, timeout: float | None
) -> None:
    output = b'{"signature": "s", "tests": [], "known": ["a_test.py::t"]}'
    _use_probe_script(monkeypatch, f"import sys; sys.stdout.buffer.write({output!r})")
    result = pytest_impact.probe(["uv", "run", "pytest"], "uv", tmp_path, {**os.environ}, [], record=False, timeout=timeout)
    assert not result.reason
    assert result.known == ("a_test.py::t",)


@pytest.mark.parametrize(
    ("script", "prefix", "expected", "timed_out"),
    [
        ("import time; time.sleep(30)", None, "影響選択の選定が時間切れ（経過", True),
        ("import sys; sys.exit(1)", None, "影響選択の選定処理が失敗（終了コード1）", False),
        ("", ["missing-python-for-pyfltr-test"], "影響選択の選定処理を起動できない", False),
    ],
)
def test_probe_distinguishes_fallback_reasons(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    script: str,
    prefix: list[str] | None,
    expected: str,
    *,
    timed_out: bool,
) -> None:
    _use_probe_script(monkeypatch, script, prefix)
    timeout = 0.5 if timed_out else 20.0
    result = pytest_impact.probe(["uv", "run", "pytest"], "uv", tmp_path, {**os.environ}, [], record=False, timeout=timeout)
    assert result.reason.startswith(expected)
    assert result.timed_out is timed_out
    if timed_out:
        assert result.reason.endswith("秒、上限0.5秒）")


_SLOW_SELECTION = """
import os, pathlib, time
dest = pathlib.Path(os.environ["PYFLTR_TEST_PROBE_DEST"])
# 親は started を見つけると子を停止するため、PID を書き終えてから公開する。
pending = dest / "started.tmp"
pending.write_text(str(os.getpid()), encoding="utf-8")
pending.replace(dest / "started")
time.sleep(20)
(dest / "finished").write_text("late", encoding="utf-8")
"""

_UV_LIKE_WRAPPER = """
import subprocess, sys
sys.exit(subprocess.call([sys.executable, *sys.argv[1:]]))
"""


def _is_running(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _slow_selection(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, launcher: str
) -> tuple[pathlib.Path, dict[str, str]]:
    dest = tmp_path / "dest"
    dest.mkdir()
    if launcher == "direct":
        prefix = [sys.executable]
    elif launcher == "uv-like":
        wrapper = tmp_path / "uv_like.py"
        wrapper.write_text(_UV_LIKE_WRAPPER, encoding="utf-8")
        prefix = [sys.executable, str(wrapper)]
    else:
        uv = shutil.which("uv")
        if uv is None:
            pytest.skip("uvが見つからない")
        prefix = [uv, "run", "--no-project", "--no-sync", "--python", sys.executable, "python"]
    _use_probe_script(monkeypatch, _SLOW_SELECTION, prefix)
    return dest, {**os.environ, "PYFLTR_TEST_PROBE_DEST": str(dest)}


def _wait_started(dest: pathlib.Path) -> None:
    deadline = time.monotonic() + 10
    while not (dest / "started").exists():
        assert time.monotonic() < deadline, "選定用Pythonが起動しない"
        time.sleep(0.02)


def _assert_selection_stopped(dest: pathlib.Path) -> None:
    started = dest / "started"
    assert started.exists(), "選定用Pythonが停止前に起動していない"
    pid = int(started.read_text(encoding="utf-8"))
    deadline = time.monotonic() + 10
    while _is_running(pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not _is_running(pid)
    assert not (dest / "finished").exists()


@pytest.mark.parametrize("launcher", ["direct", "uv-like", "uv"])
def test_probe_timeout_stops_selection_process_tree(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, launcher: str
) -> None:
    dest, env = _slow_selection(tmp_path, monkeypatch, launcher)
    communicate = subprocess.Popen.communicate

    def communicate_after_start(self: subprocess.Popen[typing.Any], *args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        _wait_started(dest)
        return communicate(self, *args, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "communicate", communicate_after_start)

    result = pytest_impact.probe(["pytest"], "direct", tmp_path, env, [], record=False, timeout=0.5)

    assert result.timed_out
    _assert_selection_stopped(dest)


def _interrupt_during_communicate(monkeypatch: pytest.MonkeyPatch, dest: pathlib.Path, interrupt: str) -> None:
    if interrupt == "sigint":
        if os.name == "nt":
            pytest.skip("実シグナルの送出はPOSIXだけで試す（Windowsは疑似の中断で試す）")

        def send() -> None:
            _wait_started(dest)
            os.kill(os.getpid(), signal.SIGINT)

        threading.Thread(target=send, daemon=True).start()
        return

    def communicate(_self: subprocess.Popen[typing.Any], *_args: typing.Any, **_kwargs: typing.Any) -> typing.Any:
        _wait_started(dest)
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "communicate", communicate)


@pytest.mark.skipif(os.name == "nt", reason="起動と登録の間にPOSIXのSIGINTを送る")
def test_probe_sigint_before_registration(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dest, env = _slow_selection(tmp_path, monkeypatch, "direct")
    enter = subprocess.Popen.__enter__

    def interrupt(proc: subprocess.Popen[bytes]) -> subprocess.Popen[bytes]:
        _wait_started(dest)
        os.kill(os.getpid(), signal.SIGINT)
        return enter(proc)

    monkeypatch.setattr(subprocess.Popen, "__enter__", interrupt)
    with pytest.raises(KeyboardInterrupt):
        pytest_impact.probe(["pytest"], "direct", tmp_path, env, [], record=False)
    _assert_selection_stopped(dest)


@pytest.mark.parametrize("interrupt", ["simulated", "sigint"])
@pytest.mark.parametrize("timeout", [10.0, None])
@pytest.mark.parametrize("launcher", ["direct", "uv-like", "uv"])
def test_probe_keyboard_interrupt_stops_selection_process_tree(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, launcher: str, timeout: float | None, interrupt: str
) -> None:
    dest, env = _slow_selection(tmp_path, monkeypatch, launcher)
    _interrupt_during_communicate(monkeypatch, dest, interrupt)

    with pytest.raises(KeyboardInterrupt):
        pytest_impact.probe(["pytest"], "direct", tmp_path, env, [], record=False, timeout=timeout)

    _assert_selection_stopped(dest)


@pytest.mark.parametrize("timeout", [10.0, None])
@pytest.mark.parametrize("launcher", ["direct", "uv-like", "uv"])
def test_probe_in_worker_is_interrupted_by_process_termination(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, launcher: str, timeout: float | None
) -> None:
    dest, env = _slow_selection(tmp_path, monkeypatch, launcher)
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            pytest_impact.probe(["pytest"], "direct", tmp_path, env, [], record=False, timeout=timeout)
        except BaseException as e:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            errors.append(e)

    thread = threading.Thread(target=worker)
    thread.start()
    _wait_started(dest)
    pyfltr.command.process.terminate_active_processes(timeout=5.0)
    thread.join(timeout=10)

    assert not thread.is_alive()
    assert [type(e) for e in errors] == [pyfltr.command.process.InterruptedExecution]
    _assert_selection_stopped(dest)


def test_recording_rejects_partial_tests_in_unchanged_file(tmp_path: pathlib.Path) -> None:
    file = pathlib.Path("first_test.py")
    directory = tmp_path / ".testscope"
    directory.mkdir()
    path = directory / "map.json"
    nodes: dict[str, list[int]] = {"first_test.py::test_first": [], "first_test.py::test_second": []}
    snap = {"first_test.py": {"sha": "same"}}
    baseline = json.dumps({"tests": nodes, "snap": snap})
    path.write_text(baseline, encoding="utf-8")

    with pytest_impact.recording(tmp_path, "current", [file], tmp_path) as active:
        assert active is not None
        del nodes["first_test.py::test_second"]
        path.write_text(json.dumps({"tests": nodes, "snap": snap}), encoding="utf-8")
        active.accept()
        assert not active.complete

    assert path.read_text(encoding="utf-8") == baseline


@pytest.mark.parametrize("sep", ["\\", "/"])
def test_posix_deps_aligns_recorded_paths_with_git_paths(*, sep: str) -> None:
    namespace: dict[str, typing.Any] = {}
    exec(pytest_impact._POSIX_DEPS, namespace)  # noqa: S102  # pylint: disable=exec-used,protected-access
    deps = [f"f:src{sep}pkg{sep}mod.py::func", f"r:data{sep}a.txt", f"d:data{sep}dir", "p:requests"]
    assert namespace["posix_deps"](deps, sep) == [
        "f:src/pkg/mod.py::func",
        "r:data/a.txt",
        "d:data/dir",
        "p:requests",
    ]


def _fake_testscope(tmp_path: pathlib.Path, *, delay: float = 0.0) -> tuple[pathlib.Path, dict[str, str]]:
    site = tmp_path / "site"
    package = site / "testscope"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "selection.py").write_text(
        textwrap.dedent(
            f"""
            import time
            import types

            MAP_VERSION = 2

            def compute(root, m):
                time.sleep({delay})
                changed = ["src/pkg/mod.py"]
                deps = {{d: i for i, d in enumerate(m["deps"])}}
                hit = {{deps[f"f:{{f}}::func"] for f in changed if f"f:{{f}}::func" in deps}}
                tests = {{n: "changed" for n, ids in m["tests"].items() if hit & set(ids)}}
                return types.SimpleNamespace(full=None, unobserved=[], changed=changed, tests=tests, paths={{}})
            """
        ),
        encoding="utf-8",
    )
    dist_info = site / "testscope-0.4.2.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text("Metadata-Version: 2.1\nName: testscope\nVersion: 0.4.2\n", encoding="utf-8")
    project = tmp_path / "project"
    (project / ".testscope").mkdir(parents=True)
    return project, {**os.environ, "PYTHONPATH": str(site)}


def _write_history(project: pathlib.Path, env: dict[str, str]) -> None:
    command = [sys.executable, "-c", pytest_impact._PROBE]  # pylint: disable=protected-access
    record = subprocess.run([*command, "record"], cwd=project, env=env, capture_output=True, check=True)
    signature = json.loads(record.stdout)["signature"]
    mapping = {
        "version": 2,
        "python": sys.version.split()[0],
        "deps": [f"f:src{os.sep}pkg{os.sep}mod.py::func", f"f:src{os.sep}pkg{os.sep}other.py::func"],
        "tests": {"tests/mod_test.py::test_mod": [0], "tests/other_test.py::test_other": [1]},
    }
    data = json.dumps(mapping).encode()
    (project / ".testscope" / "map.json").write_bytes(data)
    (project / ".testscope" / "pyfltr.json").write_text(
        json.dumps([signature, hashlib.sha256(data).hexdigest()]), encoding="utf-8"
    )


@pytest.mark.skipif(sys.version_info < (3, 12), reason="選択処理はPython 3.12以上だけで動く")
def test_probe_selects_tests_from_map_recorded_with_os_separator(tmp_path: pathlib.Path) -> None:
    project, env = _fake_testscope(tmp_path)
    _write_history(project, env)
    command = [sys.executable, "-c", pytest_impact._PROBE]  # pylint: disable=protected-access
    selected = subprocess.run([*command, "select"], cwd=project, env=env, capture_output=True, check=True)
    assert json.loads(selected.stdout)["tests"] == ["tests/mod_test.py::test_mod"]


@pytest.mark.skipif(sys.version_info < (3, 12), reason="選択処理はPython 3.12以上だけで動く")
def test_probe_reports_missing_history(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, env = _fake_testscope(tmp_path)
    monkeypatch.setattr(pytest_impact, "_python_prefix", lambda *_: [sys.executable])
    result = pytest_impact.probe(["pytest"], "direct", project, env, [], record=False)
    assert result.reason == "全件実行の履歴なし"


@pytest.mark.skipif(sys.version_info < (3, 12), reason="選択処理はPython 3.12以上だけで動く")
@pytest.mark.parametrize("timeout", [0.5, None])
def test_probe_timeout_limits_slow_selection(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, timeout: float | None
) -> None:
    project, env = _fake_testscope(tmp_path, delay=1.5)
    _write_history(project, env)
    monkeypatch.setattr(pytest_impact, "_python_prefix", lambda *_: [sys.executable])
    result = pytest_impact.probe(["pytest"], "direct", project, env, [], record=False, timeout=timeout)
    if timeout is None:
        assert not result.reason
        assert result.tests == ("tests/mod_test.py::test_mod",)
    else:
        assert result.reason.startswith("影響選択の選定が時間切れ（経過")
        assert result.reason.endswith("秒、上限0.5秒）")
        assert not result.tests


@pytest.mark.parametrize(("enabled", "has_history"), [(False, False), (True, False), (True, True)])
def test_pytest_impact_preserves_explicit_scope(
    tmp_path: pathlib.Path, mocker: typing.Any, *, enabled: bool, has_history: bool
) -> None:
    config = pyfltr.config.config.create_default_config()
    config.values.update({"pytest": True, "pytest-impact-selection": enabled, "respect-gitignore": False})
    requested = pathlib.Path("requested_test.py")
    other = pathlib.Path("other_test.py")
    for target in (requested, other):
        (tmp_path / target).touch()
    probe = mocker.patch(
        "pyfltr.command.pytest_impact.probe",
        return_value=(
            pytest_impact.Probe(tests=("other_test.py::test_other",), known=("requested_test.py::test_requested",))
            if has_history
            else pytest_impact.Probe(reason="履歴欠損")
        ),
    )
    env = {"TESTSCOPE": "existing"}
    mocker.patch("pyfltr.command.env.build_subprocess_env", return_value=env.copy())
    mocker.patch("shutil.which", return_value=str(tmp_path / "pytest"))
    process = mocker.patch(
        "pyfltr.command.process.run_process",
        return_value=pyfltr.command.process.CompletedProcessWithTimeoutInfo(args=["pytest"], returncode=0, stdout=""),
    )
    args = pyfltr.run_options.RunOptions(targets=[requested])
    ctx = _testconf.make_execution_context(config, [requested], start_cwd=tmp_path)
    result = pyfltr.command.dispatcher.execute_command("pytest", args, ctx)
    assert not result.failed
    assert probe.called is enabled
    assert result.target_files == [requested]
    request = process.call_args.args[0]
    assert request.env["TESTSCOPE"] == ("off" if enabled else "existing")
    assert "--testscope-record" not in request.params.commandline


@pytest.mark.parametrize(
    ("probe_result", "launched"),
    [
        pytest.param(
            pytest_impact.Probe(known=("first_test.py::test_first", "second_test.py::test_second")),
            False,
            id="no-affected",
        ),
        pytest.param(pytest_impact.Probe(reason="全件実行の履歴なし"), True, id="no-history"),
        pytest.param(
            pytest_impact.Probe(reason="影響選択の選定が時間切れ（経過1.0秒、上限1秒）", timed_out=True),
            True,
            id="timed-out",
        ),
    ],
)
def test_pytest_impact_without_affected_tests_succeeds_without_pytest(
    tmp_path: pathlib.Path, mocker: typing.Any, probe_result: pytest_impact.Probe, *, launched: bool
) -> None:
    config = pyfltr.config.config.create_default_config()
    config.values.update(
        {"pytest": True, "pytest-impact-selection": True, "pytest-impact-timeout": 0, "respect-gitignore": False}
    )
    for name in ("first_test.py", "second_test.py", "README.md"):
        (tmp_path / name).touch()
    probe = mocker.patch("pyfltr.command.pytest_impact.probe", return_value=probe_result)
    mocker.patch("shutil.which", return_value=str(tmp_path / "pytest"))
    process = mocker.patch(
        "pyfltr.command.process.run_process",
        return_value=pyfltr.command.process.CompletedProcessWithTimeoutInfo(args=["pytest"], returncode=0, stdout=""),
    )
    args = pyfltr.run_options.RunOptions(changed_since="HEAD")
    ctx = _testconf.make_execution_context(config, [pathlib.Path("README.md")], start_cwd=tmp_path)

    result = pyfltr.command.dispatcher.execute_command("pytest", args, ctx)

    assert probe.call_args.kwargs["timeout"] is None
    assert process.called is launched
    assert result.status == "succeeded"
    warnings = [w for w in pyfltr.warnings_.collected_warnings() if w["source"] == "pytest-impact-selection"]
    messages = [w["message"] for w in warnings]
    hints = [w["hint"] for w in warnings]
    if probe_result.timed_out:
        assert sorted(str(t) for t in result.target_files) == ["first_test.py", "second_test.py"]
        assert messages == [
            "影響選択の選定が時間切れ（経過1.0秒、上限1秒）。選定を停止し、範囲内の全件（2ファイル）を実行します。"
        ]
        (hint,) = hints
        assert "全件を実行して続行した" in hint
        assert "`pytest-impact-timeout`" in hint
        assert "`--pytest-impact-timeout=SECONDS`" in hint
    elif launched:
        assert sorted(str(t) for t in result.target_files) == ["first_test.py", "second_test.py"]
        assert messages == ["全件実行の履歴なし。範囲内の全件（2ファイル）を実行します。"]
        assert hints == ["対応不要"]
    else:
        assert hints == ["対応不要"]
        assert result.files == 0
        assert result.evaluated_without_launch
        assert not result.not_applicable
        assert result.target_files == []
        assert messages == ["影響する試験がないため、範囲内の2ファイルを実行せずに成功とします（実行0件）。"]
        assert "実行0件" in result.output


def test_pytest_impact_interrupted_selection_does_not_start_pytest(tmp_path: pathlib.Path, mocker: typing.Any) -> None:
    config = pyfltr.config.config.create_default_config()
    config.values.update({"pytest": True, "pytest-impact-selection": True, "respect-gitignore": False})
    for name in ("first_test.py", "README.md"):
        (tmp_path / name).touch()
    mocker.patch("pyfltr.command.pytest_impact.probe", side_effect=pyfltr.command.process.InterruptedExecution)
    mocker.patch("shutil.which", return_value=str(tmp_path / "pytest"))
    process = mocker.patch("pyfltr.command.process.run_process")
    args = pyfltr.run_options.RunOptions(changed_since="HEAD")
    ctx = _testconf.make_execution_context(config, [pathlib.Path("README.md")], start_cwd=tmp_path)

    with pytest.raises(pyfltr.command.process.InterruptedExecution):
        pyfltr.command.dispatcher.execute_command("pytest", args, ctx)

    assert not process.called


@pytest.mark.skipif(sys.version_info < (3, 12), reason="選択処理はPython 3.12以上だけで動く")
def test_full_run_records_history_used_by_next_selection(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, env = _fake_testscope(tmp_path)
    monkeypatch.setenv("PYTHONPATH", env["PYTHONPATH"])
    for name in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS"):
        monkeypatch.delenv(name, raising=False)
    (project / "conftest.py").write_text(
        textwrap.dedent(
            """
            import json, os, pathlib, sys

            def pytest_addoption(parser):
                parser.addoption("--testscope-record", action="store_true")

            def pytest_runtest_logreport(report):
                if report.when == "call":
                    with open("ran.txt", "a") as stream:
                        stream.write(report.nodeid + "\\n")

            def pytest_sessionfinish(session):
                if os.environ["TESTSCOPE"] != "record":
                    return
                mapping = {
                    "version": 2,
                    "python": sys.version.split()[0],
                    "deps": ["f:src/pkg/mod.py::func", "f:other.py::func"],
                    "tests": {item.nodeid: [int("other" in item.nodeid)] for item in session.items},
                }
                pathlib.Path(".testscope/map.json").write_text(json.dumps(mapping))
            """
        ),
        encoding="utf-8",
    )
    files = [pathlib.Path("mod_test.py"), pathlib.Path("other_test.py")]
    for file in files:
        (project / file).write_text("def test_it():\n    pass\n", encoding="utf-8")
    config = pyfltr.config.config.create_default_config()
    pytest_path = pathlib.Path(sys.executable).parent / ("pytest.exe" if os.name == "nt" else "pytest")
    config.values.update(
        {
            "pytest": True,
            "pytest-path": str(pytest_path),
            "pytest-args": [],
            "pytest-impact-selection": True,
            "respect-gitignore": False,
        }
    )
    changed_run = pyfltr.run_options.RunOptions(changed_since="HEAD")

    for args, candidates in ((pyfltr.run_options.RunOptions(), files), (changed_run, [pathlib.Path("README.md")])):
        ctx = _testconf.make_execution_context(config, candidates, start_cwd=project)
        result = pyfltr.command.dispatcher.execute_command("pytest", args, ctx)
        assert result.status == "succeeded", result.output

    messages = [warning["message"] for warning in pyfltr.warnings_.collected_warnings()]
    assert (project / "ran.txt").read_text(encoding="utf-8").splitlines() == [
        "mod_test.py::test_it",
        "other_test.py::test_it",
        "mod_test.py::test_it",
    ], messages
