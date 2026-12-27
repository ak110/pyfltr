from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import os
import pathlib
import subprocess
import time
from collections.abc import Callable, Generator
from typing import Any

import pyfltr.command.core_
import pyfltr.command.process
import pyfltr.command.subprojects
import pyfltr.command.targets
import pyfltr.config.model
import pyfltr.executable
import pyfltr.file_lock
import pyfltr.paths
import pyfltr.run_options
import pyfltr.warnings_

_POSIX_DEPS = """
def posix_deps(deps, sep):
    if sep == "/":
        return deps
    return [d[:2] + d[2:].replace(sep, "/") if d[:2] in ("f:", "r:", "d:") else d for d in deps]
"""

_PROBE = (
    _POSIX_DEPS
    + """
import hashlib, json, os, pathlib, sys
from importlib.metadata import PackageNotFoundError, distributions, version

try:
    installed = version("testscope")
except PackageNotFoundError:
    installed = None
if installed is None:
    print(json.dumps({"reason": "testscope未導入"}))
elif sys.version_info < (3, 12) or installed != "0.4.2":
    print(json.dumps({"reason": "Pythonまたはtestscopeの版が対象外"}))
else:
    from testscope.selection import MAP_VERSION, compute

    signature = hashlib.sha256(repr((
        sys.version.split()[0], sys.platform, sys.implementation.name,
        sorted((d.metadata["Name"], d.version) for d in distributions()),
        sys.argv[2:], os.environ.get("PYTEST_ADDOPTS"), os.environ.get("PYTEST_PLUGINS"),
        os.environ.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD"),
    )).encode()).hexdigest()
    result = {"signature": signature}
    if sys.argv[1] == "select":
        try:
            data = pathlib.Path(".testscope/map.json").read_bytes()
            stamp = json.loads(pathlib.Path(".testscope/pyfltr.json").read_bytes())
        except FileNotFoundError:
            data = stamp = None
        m = json.loads(data) if data is not None else None
        if m is None:
            result["reason"] = "全件実行の履歴なし"
        elif stamp != [signature, hashlib.sha256(data).hexdigest()]:
            result["reason"] = "記録と実行環境が不一致"
        elif m["version"] != MAP_VERSION or m["python"] != sys.version.split()[0] or not m["tests"]:
            result["reason"] = "地図の形式またはPythonの版が不一致"
        else:
            m["deps"] = posix_deps(m["deps"], os.sep)
            sel = compute(os.getcwd(), m)
            if sel.full or sel.unobserved or any(
                pathlib.PurePosixPath(f).name in ("conftest.py", ".gitignore") for f in sel.changed
            ):
                result["reason"] = "設定または影響範囲を限定できないファイルの変更"
            else:
                result.update(tests=list(sel.tests), paths=list(sel.paths), known=list(m["tests"]))
    print(json.dumps(result, ensure_ascii=True))
"""
)


@dataclasses.dataclass(frozen=True)
class Probe:
    signature: str = ""
    reason: str = ""
    tests: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()
    known: tuple[str, ...] = ()
    timed_out: bool = False


def probe(
    prefix: list[str],
    runner: str | None,
    cwd: pathlib.Path,
    env: dict[str, str],
    invocation: list[str],
    *,
    record: bool,
    timeout: float | None = 20.0,
) -> Probe:
    python = _python_prefix(prefix, runner)
    if not python:
        return Probe(reason="pytestと同じPython環境を特定できない")
    # Windowsは子孫を列挙して止めるため、Ctrl+Cが選定へ届くよう同じグループに残す。 pyfltr: allow-comment
    popen_extra: dict[str, Any] = {} if os.name == "nt" else {"start_new_session": True}
    start = time.perf_counter()
    try:
        with (
            subprocess.Popen(
                pyfltr.executable.launch_arguments([*python, "-c", _PROBE, "record" if record else "select", *invocation], env),
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                **popen_extra,
            ) as proc,
            pyfltr.command.process.tracked_process_tree(proc),
        ):
            try:
                stdout, _ = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                elapsed = time.perf_counter() - start
                pyfltr.command.process.kill_process_tree(proc, timeout=5.0)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.communicate(timeout=5.0)
                return Probe(reason=f"影響選択の選定が時間切れ（経過{elapsed:.1f}秒、上限{timeout:g}秒）", timed_out=True)
    except (OSError, subprocess.SubprocessError):
        return Probe(reason="影響選択の選定処理を起動できない")
    if proc.returncode != 0:
        return Probe(reason=f"影響選択の選定処理が失敗（終了コード{proc.returncode}）")
    try:
        data = json.loads(stdout)
        if not isinstance(data, dict):
            raise ValueError
        for key in ("signature", "reason"):
            if key in data and not isinstance(data[key], str):
                raise ValueError
        lists = {}
        for key in ("tests", "paths", "known"):
            values = data.get(key, [])
            if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
                raise ValueError
            lists[key] = tuple(values)
        if not data.get("signature") and not data.get("reason"):
            raise ValueError
        if not record and not lists["known"] and not data.get("reason"):
            raise ValueError
        return Probe(
            signature=data.get("signature", ""),
            reason=data.get("reason", ""),
            tests=lists["tests"],
            paths=lists["paths"],
            known=lists["known"],
        )
    except ValueError:
        return Probe(reason="影響選択の選定結果を解釈できない")


def _python_prefix(prefix: list[str], runner: str | None) -> list[str]:
    if runner == "uv" and len(prefix) >= 2 and prefix[-1] == "pytest":
        return [*prefix[:-1], "python"]
    if runner == "direct" and len(prefix) == 1:
        script = pathlib.Path(prefix[0])
        if script.stem == "pytest" and (script.parent.parent / "pyvenv.cfg").is_file():
            python = script.with_name("python.exe" if os.name == "nt" else "python")
            if python.is_file():
                return [str(python)]
    return []


def select_files(
    scope: list[pathlib.Path],
    mandatory: list[pathlib.Path],
    result: Probe,
    *,
    start_cwd: pathlib.Path,
    cwd: pathlib.Path,
) -> list[pathlib.Path]:
    required = {pyfltr.paths.to_match_key(f, start_cwd=start_cwd) for f in mandatory}
    known = _node_files(result.known, cwd, start_cwd)
    affected = _node_files(result.tests, cwd, start_cwd)
    prefixes = [pyfltr.paths.to_match_key(cwd / f, start_cwd=start_cwd) for f in result.paths]
    selected = []
    for target in scope:
        key = pyfltr.paths.to_match_key(target, start_cwd=start_cwd)
        if (
            key in required
            or key in affected
            or key not in known
            or any(key == prefix or key.startswith(prefix.rstrip("/") + "/") for prefix in prefixes)
        ):
            selected.append(target)
    return selected


def _node_files(nodes: tuple[str, ...], cwd: pathlib.Path, start_cwd: pathlib.Path) -> set[str]:
    return {pyfltr.paths.to_match_key(cwd / node.split("::", 1)[0], start_cwd=start_cwd) for node in nodes}


@dataclasses.dataclass
class Recording:
    directory: pathlib.Path
    signature: str
    expected: set[str]
    start_cwd: pathlib.Path
    old_map: bytes | None
    complete: bool = False

    def accept(self) -> None:
        try:
            data = (self.directory / "map.json").read_bytes()
            if data == self.old_map:
                return
            mapping = json.loads(data)
            cwd = self.directory.parent
            if not isinstance(mapping, dict) or not isinstance(mapping.get("tests"), dict):
                return
            if self.expected != _node_files(tuple(mapping["tests"]), cwd, self.start_cwd):
                return
            if _loses_unchanged_tests(self.old_map, mapping):
                return
            (self.directory / "pyfltr.json").write_text(
                json.dumps([self.signature, hashlib.sha256(data).hexdigest()]), encoding="utf-8"
            )
        except (OSError, ValueError):
            return
        self.complete = True


def _loses_unchanged_tests(previous: bytes | None, mapping: dict[str, Any]) -> bool:
    if previous is None:
        return False
    try:
        older = json.loads(previous)
        missing = older["tests"].keys() - mapping["tests"].keys()
        old_snap, new_snap = older["snap"], mapping["snap"]
    except (ValueError, TypeError, AttributeError, KeyError):
        return False
    if not isinstance(old_snap, dict) or not isinstance(new_snap, dict):
        return False
    for node in missing:
        file = node.split("::", 1)[0]
        if file in old_snap and old_snap[file] == new_snap.get(file):
            return True
    return False


@contextlib.contextmanager
def recording(
    cwd: pathlib.Path, signature: str, scope: list[pathlib.Path], start_cwd: pathlib.Path
) -> Generator[Recording | None, None, None]:
    directory = cwd / ".testscope"
    names = ("map.json", "lastfailed.json", "pyfltr.json")
    lock_path = directory / "pyfltr.lock"
    if directory.is_symlink() or lock_path.is_symlink() or any((directory / name).is_symlink() for name in names):
        yield None
        return
    lock = pyfltr.file_lock.FileLock(lock_path)
    previous: dict[pathlib.Path, bytes | None] = {}
    transaction = None
    try:
        try:
            if lock.try_acquire() and not any(directory.glob("shard-*.json")):
                for name in names:
                    path = directory / name
                    previous[path] = path.read_bytes() if path.exists() else None
                expected = {pyfltr.paths.to_match_key(path, start_cwd=start_cwd) for path in scope}
                transaction = Recording(directory, signature, expected, start_cwd, previous[directory / "map.json"])
        except OSError:
            pass
        try:
            yield transaction
        finally:
            if transaction is not None and not transaction.complete:
                for path, content in previous.items():
                    if content is None:
                        path.unlink(missing_ok=True)
                    else:
                        path.write_bytes(content)
    finally:
        lock.release()


def disable_plugin_selection(values: dict[str, Any], env: dict[str, str]) -> None:
    if values.get("pytest-impact-selection") is True:
        env["TESTSCOPE"] = "off"


def selection_scope(
    args: pyfltr.run_options.RunOptions,
    ctx: pyfltr.command.core_.ExecutionContext,
    collect_targets: Callable[..., list[pathlib.Path]],
) -> tuple[list[pathlib.Path] | None, list[pathlib.Path]]:
    scope = _scope(args, ctx, collect_targets)
    if scope is None:
        return None, []
    start = ctx.base.start_cwd
    mandatory = collect_targets(
        "pytest",
        args,
        ctx.config,
        ctx.all_files,
        start_cwd=start,
        pytest_fast_targets_active=False,
        pytest_always_targets_active=ctx.base.pytest_always_targets_active,
    )
    keys = {pyfltr.paths.to_match_key(t, start_cwd=start) for t in scope}
    if any(pyfltr.paths.to_match_key(t, start_cwd=start) not in keys for t in mandatory):
        return None, mandatory
    return scope, mandatory


def _scope(
    args: pyfltr.run_options.RunOptions,
    ctx: pyfltr.command.core_.ExecutionContext,
    collect_targets: Callable[..., list[pathlib.Path]],
) -> list[pathlib.Path] | None:
    if (
        ctx.config.values.get("pytest-impact-selection") is not True
        or args.only_failed
        or bool(args.tool_arguments("pytest"))
        or ctx.only_failed_targets is not None
        or args.allow_external_paths
        or ctx.base.pytest_fast_targets_active
        or args.subcommand == "fast"
        or not pyfltr.config.model.command_setting(ctx.config.values, "pytest", "pass-filenames", True)
    ):
        return None
    if args.targets:
        return ctx.all_files
    start = ctx.base.start_cwd
    root_config = ctx.base.pytest_impact_root_config or ctx.config
    full_files = pyfltr.command.targets.expand_all_files([], root_config, start_cwd=start)
    if ctx.subproject_cwd is not None:
        buckets, _ = pyfltr.command.subprojects.classify_files_by_subproject(full_files, ctx.base.subprojects, start)
        full_files = buckets.get(ctx.effective_cwd.resolve(), [])
    return collect_targets(
        "pytest",
        args,
        ctx.config,
        full_files,
        start_cwd=start,
        pytest_fast_targets_active=False,
        pytest_always_targets_active=not ctx.base.exclude_always_targets,
    )


def execute(
    request: pyfltr.command.core_.ExecutionRequest,
    args: pyfltr.run_options.RunOptions,
    mandatory: list[pathlib.Path],
    *,
    run_command: Callable[[pyfltr.command.core_.ExecutionRequest], pyfltr.command.core_.CommandResult],
) -> pyfltr.command.core_.CommandResult:
    params = request.params
    cwd = request.ctx.effective_cwd
    start = request.ctx.base.start_cwd
    argv = params.commandline[: -len(params.targets)]
    signature_args = argv[len(params.commandline_prefix) :]
    full = not args.targets and args.changed_since is None
    env = {**request.env, "TESTSCOPE": "off"}

    def run(targets: list[pathlib.Path], *, record: bool = False) -> pyfltr.command.core_.CommandResult:
        options = ["--testscope-record", f"--rootdir={cwd}"] if record else []
        files = [pyfltr.paths.file_argument(t, cwd=request.ctx.subproject_cwd, start_cwd=start) for t in targets]
        run_params = dataclasses.replace(params, targets=targets, commandline=[*argv, *options, *files])
        run_env = {**env, "TESTSCOPE": "record"} if record else env
        result = run_command(dataclasses.replace(request, params=run_params, env=run_env))
        result.target_files = targets
        return result

    if any(arg.startswith("--testscope") for arg in signature_args):
        return run(params.targets)

    result_probe = probe(
        params.commandline_prefix,
        params.effective_runner,
        cwd,
        env,
        signature_args,
        record=full,
        timeout=pyfltr.config.model.resolve_pytest_impact_timeout(request.ctx.config.values),
    )
    if result_probe.timed_out:
        _report(
            f"{result_probe.reason}。選定を停止し、範囲内の全件（{len(params.targets)}ファイル）を実行します。",
            hint=(
                "範囲内の全件を実行して続行したため、今回の結果に対する対応は不要です。"
                "時間切れが繰り返す場合は、設定`pytest-impact-timeout`または`--pytest-impact-timeout=SECONDS`"
                "（MCPでは`pytest_impact_timeout`）で上限の秒数を延ばすか、`0`で上限をなくしてください。"
            ),
        )
    elif result_probe.reason:
        _report(f"{result_probe.reason}。範囲内の全件（{len(params.targets)}ファイル）を実行します。")
    elif full:
        with recording(cwd, result_probe.signature, params.targets, start) as active:
            if active is not None:
                result = run(params.targets, record=True)
                if result.returncode == 0 and not result.timeout_exceeded:
                    active.accept()
                elif result.returncode == 4 and "unrecognized arguments: --testscope-record" in result.output:
                    _report("記録用プラグインが有効でないため、記録せずに全件を実行します。")
                    return run(params.targets)
                if active.complete:
                    _report(f"全件（{len(params.targets)}ファイル）の履歴を記録しました。")
                else:
                    _report("全件の履歴を更新できなかったため、以前の履歴を保持します。")
                return result
        _report("履歴を書き込めないため、記録せずに全件を実行します。")
    else:
        selected = select_files(params.targets, mandatory, result_probe, start_cwd=start, cwd=cwd)
        if selected:
            _report(f"影響選択で範囲内の{len(params.targets)}ファイル中{len(selected)}ファイルを実行します。")
            return run(selected)
        message = f"影響する試験がないため、範囲内の{len(params.targets)}ファイルを実行せずに成功とします（実行0件）。"
        _report(message)
        return _no_affected_tests_result(request, message)
    return run(params.targets)


def _no_affected_tests_result(
    request: pyfltr.command.core_.ExecutionRequest, message: str
) -> pyfltr.command.core_.CommandResult:
    params = request.params
    result = pyfltr.command.core_.CommandResult.from_run(
        command=request.command,
        command_info=params.command_info,
        commandline=[],
        returncode=0,
        output=message,
        files=0,
        elapsed=time.perf_counter() - request.start_time,
    )
    result.evaluated_without_launch = True
    result.target_files = []
    if params.planned_unit is not None:
        result.execution_units = [params.planned_unit.finished("no_targets")]
    return result


def _report(message: str, *, hint: str = "対応不要") -> None:
    pyfltr.warnings_.emit_warning(source="pytest-impact-selection", message=message, hint=hint)
