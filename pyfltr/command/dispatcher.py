import contextlib
import dataclasses
import os
import pathlib
import random
import shlex
import subprocess
import tempfile
import time
import typing

import natsort

import pyfltr.command.cache_policy
import pyfltr.command.core_
import pyfltr.command.env
import pyfltr.command.execution_details
import pyfltr.command.glab
import pyfltr.command.invocation
import pyfltr.command.linter_fix
import pyfltr.command.lychee
import pyfltr.command.markdownlint_env
import pyfltr.command.mypy_cache
import pyfltr.command.only_failed
import pyfltr.command.precommit
import pyfltr.command.process
import pyfltr.command.pytest_impact
import pyfltr.command.runner
import pyfltr.command.slow_tests
import pyfltr.command.structured_output
import pyfltr.command.subproject_loop
import pyfltr.command.subprojects
import pyfltr.command.targets
import pyfltr.command.textlint_fix
import pyfltr.command.tool_resolution
import pyfltr.command.tool_version
import pyfltr.command.two_step.base
import pyfltr.command.two_step.prettier
import pyfltr.command.two_step.ruff
import pyfltr.command.verification_evidence
import pyfltr.command.vitest
import pyfltr.config.config
import pyfltr.config.model
import pyfltr.config.selection
import pyfltr.parsing.pytest
import pyfltr.parsing.pytest_config
import pyfltr.paths
import pyfltr.run_options
import pyfltr.text.exclude_fence
import pyfltr.timestamps
import pyfltr.tool_types
import pyfltr.tools
import pyfltr.warnings_
from pyfltr.command.core_ import CacheContext, CommandResult, ExecutionContext, ExecutionParams
from pyfltr.command.execution_details import ExecutionUnit, Outcome

logger = __import__("logging").getLogger(__name__)


def _to_subproject_relative(
    target: pathlib.Path,
    *,
    subproject_cwd: pathlib.Path,
    start_cwd: pathlib.Path,
) -> str:
    abs_path = target if target.is_absolute() else (start_cwd / target)
    try:
        rel = abs_path.resolve().relative_to(subproject_cwd.resolve())
    except (OSError, ValueError):
        return pyfltr.paths.normalize_separators(target)
    return pyfltr.paths.normalize_separators(str(rel))


def _resolve_config_inject_path(start_cwd: pathlib.Path, candidates: list[str]) -> pathlib.Path | None:
    for name in candidates:
        candidate = start_cwd / name
        if candidate.is_file():
            return candidate.resolve()
    return None


def _is_mask_target(command: str, target: pathlib.Path, headings: list[str], *, fix_stage: bool) -> bool:
    return (
        not fix_stage
        and command in {"textlint", "markdownlint"}
        and bool(headings)
        and target.suffix.lower() in {".md", ".markdown"}
    )


def _source_path(target: pathlib.Path, *, start_cwd: pathlib.Path) -> pathlib.Path:
    if target.is_absolute():
        return target
    return start_cwd / target


def _original_file_argument(
    target: pathlib.Path,
    *,
    subproject_cwd: pathlib.Path | None,
    start_cwd: pathlib.Path,
) -> str:
    if subproject_cwd is not None:
        return _to_subproject_relative(target, subproject_cwd=subproject_cwd, start_cwd=start_cwd)
    return str(target)


def _temporary_markdown_path(
    target: pathlib.Path,
    *,
    start_cwd: pathlib.Path,
    temporary_dir: pathlib.Path,
) -> pathlib.Path:
    source = _source_path(target, start_cwd=start_cwd)
    try:
        relative = source.resolve().relative_to(start_cwd.resolve())
    except (OSError, ValueError):
        relative = pathlib.Path("__external__", *source.parts[1:])
    return temporary_dir / relative


def _masked_markdown_arguments(
    targets: list[pathlib.Path],
    *,
    command: str,
    headings: list[str],
    fix_stage: bool,
    start_cwd: pathlib.Path,
    subproject_cwd: pathlib.Path | None,
    temporary_dir_factory: typing.Callable[[], pathlib.Path] | None,
) -> tuple[list[str], dict[str, str] | None]:
    file_args: list[str] = []
    remap: dict[str, str] = {}
    for target in targets:
        original_arg = _original_file_argument(target, subproject_cwd=subproject_cwd, start_cwd=start_cwd)
        if not _is_mask_target(command, target, headings, fix_stage=fix_stage):
            file_args.append(original_arg)
            continue
        if temporary_dir_factory is None:
            file_args.append(original_arg)
            continue
        temporary_path = _temporary_markdown_path(target, start_cwd=start_cwd, temporary_dir=temporary_dir_factory())
        source_path = _source_path(target, start_cwd=start_cwd)
        masked = pyfltr.text.exclude_fence.mask_fenced_blocks_under_headings(
            source_path.read_text(encoding="utf-8"),
            headings,
        )
        temporary_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path.write_text(masked, encoding="utf-8")
        file_args.append(str(temporary_path))
        remap[str(temporary_path)] = str(target)
    return file_args, remap or None


def _user_overrides_config(config_flag: str, *arg_lists: list[str]) -> bool:
    equals_prefix = f"{config_flag}="
    for args in arg_lists:
        for arg in args:
            if arg == config_flag or arg.startswith(equals_prefix):
                return True
    return False


def _collect_targets(
    command: str,
    args: pyfltr.run_options.RunOptions,
    config: pyfltr.config.model.Config,
    source_files: list[pathlib.Path],
    *,
    start_cwd: pathlib.Path | None,
    pytest_fast_targets_active: bool,
    pytest_always_targets_active: bool,
) -> list[pathlib.Path]:
    command_info = config.commands[command]
    globs = command_info.target_globs()
    if pytest_fast_targets_active and command == "pytest":
        globs = pyfltr.config.selection.pytest_fast_target_globs(config.values) or globs
    targets: list[pathlib.Path] = pyfltr.command.targets.filter_by_globs(source_files, globs)
    if pytest_always_targets_active and command == "pytest":
        always_globs = pyfltr.config.selection.pytest_always_target_globs(config.values)
        selected = set(targets)
        targets.extend(f for f in pyfltr.command.targets.filter_by_globs(source_files, always_globs) if f not in selected)

    if not args.no_exclude:
        tool_excludes: list[str] = pyfltr.config.model.command_setting(config.values, command, "exclude", [])
        if tool_excludes:
            start_for_exclude = start_cwd if start_cwd is not None else pathlib.Path.cwd()
            targets = [
                t
                for t in targets
                if not pyfltr.command.targets.matches_exclude_patterns(
                    t,
                    tool_excludes,
                    base_dir=pyfltr.command.targets.exclude_base_dir(t, targets=args.targets, start_cwd=start_for_exclude),
                )
            ]

    if not command_info.allows_external_paths and not args.allow_external_paths:
        start_for_filter = start_cwd if start_cwd is not None else pathlib.Path.cwd()
        kept: list[pathlib.Path] = []
        for t in targets:
            if pyfltr.paths.is_external_path(t, start_cwd=start_for_filter):
                normalized_target = pyfltr.paths.normalize_separators(t)
                pyfltr.command.targets.emit_external_path_warning(command, normalized_target)
            else:
                kept.append(t)
        targets = kept

    return targets


def _non_file_invocation(
    command: str,
    config: pyfltr.config.model.Config,
    extra: list[str],
    *,
    start_cwd: pathlib.Path | None,
    fix_stage: bool,
    prefix: list[str] | None = None,
) -> tuple[list[str], list[str], pathlib.Path | None]:
    arguments = pyfltr.command.invocation.build_invocation_argv(command, config, prefix or [], extra, fix_stage=fix_stage)
    info = config.commands[command]
    if not info.config_arg_template or not info.config_inject_candidates:
        return arguments, [], None
    user_args: list[str] = pyfltr.config.model.command_setting(config.values, command, "args", [])
    extend_args: list[str] = pyfltr.config.model.command_setting(config.values, command, "extend-args", [])
    if _user_overrides_config(info.config_arg_template[0], user_args, extend_args, extra):
        return arguments, [], None
    selected = _resolve_config_inject_path(start_cwd or pathlib.Path.cwd(), info.config_inject_candidates)
    if selected is None:
        return arguments, [], None
    return arguments, [token.format(path=str(selected)) for token in info.config_arg_template], selected


def _describe_invocation(
    command: str,
    args: pyfltr.run_options.RunOptions,
    ctx: ExecutionContext | None,
    targets: list[pathlib.Path],
    arguments: list[str],
    injected_config: pathlib.Path | None,
    additional_args: list[str],
) -> ExecutionUnit | None:
    if ctx is None:
        return None
    stage = pyfltr.command.execution_details.static_stage(command, ctx)
    if stage is None:
        return None
    if stage == "check":
        if ctx.config.commands[command].execution_kind == "ruff-format":
            arguments = pyfltr.command.two_step.ruff.check_arguments(ctx.config)
        else:
            arguments = pyfltr.command.two_step.base.resolve_step_args(command, ctx.config, additional_args, step="check")
        injected_config = None
    return pyfltr.command.execution_details.make_unit(
        command, ctx, args, stage, targets, arguments, injected_config=injected_config
    )


def _select_tool_targets(
    command: str,
    args: pyfltr.run_options.RunOptions,
    config: pyfltr.config.model.Config,
    all_files: list[pathlib.Path],
    *,
    start_cwd: pathlib.Path | None,
    only_failed_targets: pyfltr.command.only_failed.ToolTargets | None,
    pytest_fast_targets_active: bool = False,
    pytest_always_targets_active: bool = False,
) -> list[pathlib.Path]:
    source_files = only_failed_targets.resolve_files(all_files) if only_failed_targets is not None else all_files
    return _collect_targets(
        command,
        args,
        config,
        source_files,
        start_cwd=start_cwd,
        pytest_fast_targets_active=pytest_fast_targets_active,
        pytest_always_targets_active=pytest_always_targets_active,
    )


def plan_static_checks(command: str, args: pyfltr.run_options.RunOptions, ctx: ExecutionContext) -> list[ExecutionUnit]:
    if pyfltr.command.subproject_loop.should_run_subproject_loop(command, ctx):
        projects, external, empty = pyfltr.command.subproject_loop.split_contexts(command, args, ctx)
        contexts = [sub_ctx for _, sub_ctx in projects] + [sub_ctx for sub_ctx in (external, empty) if sub_ctx is not None]
    else:
        contexts = [ctx]

    units: list[ExecutionUnit] = []
    for sub_ctx in contexts:
        if pyfltr.command.execution_details.static_stage(command, sub_ctx) is None:
            continue
        targets = _select_tool_targets(
            command,
            args,
            sub_ctx.config,
            sub_ctx.all_files,
            start_cwd=sub_ctx.base.start_cwd,
            only_failed_targets=sub_ctx.only_failed_targets,
        )
        extra = shlex.split(args.tool_arguments(command)) if targets else []
        arguments, _, config_path = (
            _non_file_invocation(command, sub_ctx.config, extra, start_cwd=sub_ctx.base.start_cwd, fix_stage=False)
            if targets
            else ([], [], None)
        )
        unit = _describe_invocation(command, args, sub_ctx, natsort.natsorted(targets, key=str), arguments, config_path, extra)
        assert unit is not None
        units.append(unit if targets else unit.finished("no_targets"))
    return units


def _prepare_execution_params(
    command: str,
    args: pyfltr.run_options.RunOptions,
    config: pyfltr.config.model.Config,
    all_files: list[pathlib.Path],
    *,
    fix_stage: bool,
    only_failed_targets: "pyfltr.command.only_failed.ToolTargets | None",
    subproject_cwd: pathlib.Path | None = None,
    cwd: pathlib.Path | None = None,
    uv_workspace_root: pathlib.Path | None = None,
    start_cwd: pathlib.Path | None = None,
    temporary_dir_factory: typing.Callable[[], pathlib.Path] | None = None,
    pytest_fast_targets_active: bool = False,
    pytest_always_targets_active: bool = False,
    detail_ctx: ExecutionContext | None = None,
) -> "ExecutionParams | CommandResult":
    command_info = config.commands[command]
    targets = _select_tool_targets(
        command,
        args,
        config,
        all_files,
        start_cwd=start_cwd,
        only_failed_targets=only_failed_targets,
        pytest_fast_targets_active=pytest_fast_targets_active,
        pytest_always_targets_active=pytest_always_targets_active,
    )

    if args.shuffle and not fix_stage:
        random.shuffle(targets)
    else:
        targets = natsort.natsorted(targets, key=str)

    fix_mode = fix_stage
    fix_args: list[str] | None = None
    if fix_mode:
        fix_args = pyfltr.config.model.command_setting(config.values, command, "fix-args", None)

    # 対象ファイル0件ならこの後の実行自体が行われないため、ツールパス解決を省略する。
    # mise等のbin-runner解決はネットワークやプラットフォーム制約で失敗し得るため、
    # 解決不要な状況で副作用的な失敗を発生させないよう早期返却する。
    if not targets:
        return ExecutionParams(
            command_info=command_info,
            targets=targets,
            commandline_prefix=[],
            commandline=[],
            cache_commandline=[],
            additional_args=[],
            fix_mode=fix_mode,
            fix_args=fix_args,
            via_mise=False,
            effective_runner=None,
            runner_source=None,
            runner_fallback=None,
            planned_unit=_describe_invocation(command, args, detail_ctx, [], [], None, []),
        )

    try:
        resolved = pyfltr.command.runner.build_commandline(
            command,
            config,
            allow_side_effects=True,
            cwd=cwd,
            uv_workspace_root=uv_workspace_root,
        )
        resolved = pyfltr.command.runner.ensure_mise_available(resolved, config, command=command, cwd=cwd)
        if resolved.markdownlint_environment is not None:
            pyfltr.command.markdownlint_env.ensure_environment(
                resolved.markdownlint_environment,
                timeout=pyfltr.config.model.resolve_command_timeout(config.values, command),
            )
        pyfltr.command.tool_version.ensure_package_manager_version(resolved, config, command, cwd=cwd)
    except (ValueError, FileNotFoundError) as e:
        hint = e.hint if isinstance(e, pyfltr.command.runner.RunnerMismatchError) else None
        message = (
            pyfltr.command.tool_resolution.format_tool_resolution_failure(command, str(e), config)
            if isinstance(e, FileNotFoundError)
            else str(e)
        )
        result = pyfltr.command.tool_resolution.failed_resolution_result(
            command, command_info, message, files=len(targets), hint=hint
        )
        if detail_ctx is not None and pyfltr.command.execution_details.static_stage(command, detail_ctx) is not None:
            try:
                extra = shlex.split(args.tool_arguments(command))
            except ValueError:
                extra = [args.tool_arguments(command)]
            arguments, _, config_path = _non_file_invocation(command, config, extra, start_cwd=start_cwd, fix_stage=False)
            unit = _describe_invocation(command, args, detail_ctx, targets, arguments, config_path, extra)
            assert unit is not None
            result.execution_units = [unit.finished("resolution_failed")]
        return result
    commandline_prefix = resolved.commandline
    additional_args = shlex.split(args.tool_arguments(command))
    invocation, injection, injected_config_path = _non_file_invocation(
        command, config, additional_args, start_cwd=start_cwd, fix_stage=fix_args is not None, prefix=commandline_prefix
    )
    prefix_len = len(commandline_prefix)
    commandline = invocation[:prefix_len] + injection + invocation[prefix_len:]
    arguments = invocation[prefix_len:] if invocation[:prefix_len] == commandline_prefix else invocation
    planned_unit = _describe_invocation(command, args, detail_ctx, targets, arguments, injected_config_path, additional_args)
    if detail_ctx is not None and detail_ctx.fix_stage and detail_ctx.base.fail_fast and command == "textlint":
        fallback_args = pyfltr.command.invocation.build_invocation_argv(
            command, config, commandline_prefix, additional_args, fix_stage=False
        )[prefix_len:]
        planned_unit = pyfltr.command.execution_details.make_unit(
            command, detail_ctx, args, "fix_fallback_lint", targets, fallback_args, injected_config=None
        )
    if planned_unit is not None:
        if command == "ty":
            root = detail_ctx.base.start_cwd if detail_ctx is not None else start_cwd or pathlib.Path.cwd()
            settings = pyfltr.command.verification_evidence.builtin_ty_settings(
                commandline, builtin=command_info.builtin, cwd=cwd or root, root=root
            )
            planned_unit = dataclasses.replace(planned_unit, settings={**planned_unit.settings, "ty": settings})
        planned_unit = dataclasses.replace(planned_unit, effective_runner=resolved.effective_runner)

    file_path_remap: dict[str, str] | None = None
    cache_commandline = list(commandline)

    if pyfltr.config.model.command_setting(config.values, command, "pass-filenames", True):
        start_for_mask = start_cwd if start_cwd is not None else pathlib.Path.cwd()
        file_args, file_path_remap = _masked_markdown_arguments(
            targets,
            command=command,
            headings=list(config.values.get("exclude-fence-under", [])),
            fix_stage=fix_stage,
            start_cwd=start_for_mask,
            subproject_cwd=subproject_cwd,
            temporary_dir_factory=temporary_dir_factory,
        )
        if file_path_remap is None and subproject_cwd is not None and start_cwd is not None:
            commandline.extend(_to_subproject_relative(t, subproject_cwd=subproject_cwd, start_cwd=start_cwd) for t in targets)
        else:
            commandline.extend(file_args)
        cache_commandline.extend(
            _original_file_argument(t, subproject_cwd=subproject_cwd, start_cwd=start_for_mask) for t in targets
        )

        if (
            os.name == "nt"
            and command_info.builtin
            and command in {"ty", "arid"}
            and not args.targets
            and args.changed_since is None
            and not args.only_failed
            and only_failed_targets is None
            and len(subprocess.list2cmdline(commandline).encode("utf-16-le", "surrogatepass")) > 30_000 * 2
        ):
            commandline[-len(targets) :] = ["."]
            cache_commandline = list(commandline)
            if planned_unit is not None:
                planned_unit = dataclasses.replace(planned_unit, file_arguments=[])

    via_mise = resolved.effective_runner == "mise" or resolved.executable == "mise"

    return ExecutionParams(
        command_info=command_info,
        targets=targets,
        commandline_prefix=commandline_prefix,
        commandline=commandline,
        cache_commandline=cache_commandline,
        additional_args=additional_args,
        fix_mode=fix_mode,
        fix_args=fix_args,
        via_mise=via_mise,
        effective_runner=resolved.effective_runner,
        runner_source=resolved.runner_source,
        runner_fallback=resolved.runner_fallback,
        file_path_remap=file_path_remap,
        injected_config_path=injected_config_path,
        planned_unit=planned_unit,
    )


def _prepare_cache_context(
    command: str,
    command_info: pyfltr.tool_types.CommandInfo,
    config: pyfltr.config.model.Config,
    commandline: list[str],
    targets: list[pathlib.Path],
    additional_args: list[str],
    *,
    fix_args: list[str] | None,
    cache_store: "pyfltr.command.cache_policy.CacheStore | None",
    target_base_cwd: pathlib.Path,
    config_base_cwd: pathlib.Path,
    injected_config_path: pathlib.Path | None,
    subproject_cwd: pathlib.Path | None = None,
    rule_versions: tuple[tuple[str, str], ...] | None = None,
) -> CacheContext | None:
    if cache_store is None or not command_info.cacheable or fix_args is not None:
        return None
    if not pyfltr.command.cache_policy.is_cacheable(command, config, additional_args):
        return None
    if command == "textlint" and rule_versions is None:
        return None
    structured_spec = pyfltr.command.structured_output.get_structured_output_spec(command, config)
    key = cache_store.compute_key(
        command=command,
        commandline=commandline,
        fix_stage=False,
        rule_versions=rule_versions or (),
        structured_output=structured_spec is not None,
        target_files=targets,
        config_files=pyfltr.command.cache_policy.resolve_config_files(
            command,
            config,
            base=config_base_cwd,
            injected_config_path=injected_config_path,
        ),
        target_base_cwd=target_base_cwd,
        subproject_cwd=subproject_cwd,
    )
    return CacheContext(cache_store=cache_store, command=command, key=key)


def _run_plain_command(request: pyfltr.command.core_.ExecutionRequest) -> pyfltr.command.core_.CommandResult:
    rule_versions = (
        pyfltr.command.cache_policy.textlint_rule_versions(request)
        if request.command == "textlint" and request.ctx.cache_store is not None
        else None
    )
    cache_context = _prepare_cache_context(
        request.command,
        request.params.command_info,
        request.ctx.config,
        request.params.cache_commandline,
        request.params.targets,
        request.params.additional_args,
        fix_args=request.params.fix_args,
        cache_store=request.ctx.cache_store,
        target_base_cwd=request.ctx.base.start_cwd,
        config_base_cwd=request.cwd if request.cwd is not None else request.ctx.base.start_cwd,
        injected_config_path=request.params.injected_config_path,
        subproject_cwd=request.ctx.subproject_cwd,
        rule_versions=rule_versions,
    )
    lint_confirmation_keys = (
        pyfltr.command.textlint_fix.lint_confirmation_keys(request, rule_versions) if rule_versions is not None else {}
    )
    if cache_context is not None:
        cached_result = cache_context.lookup()
        if cached_result is not None:
            cached_result.target_files = list(request.params.targets)
            cached_result.files = len(request.params.targets)
            if lint_confirmation_keys:
                pyfltr.command.textlint_fix.record_lint_confirmations(request, lint_confirmation_keys, cached_result.output)
            return cached_result

    pytest_execution = None
    marker_excluded = False
    if request.command == "pytest":
        proc, pytest_execution, marker_excluded = _run_observed_pytest(request)
    elif request.command == "lychee":
        proc = pyfltr.command.process.record_execution(request, _run_lychee)
    elif request.params.cache_lock_target is not None:
        proc = pyfltr.command.process.record_execution(request, _run_with_cache_lock)
    else:
        proc = pyfltr.command.process.run_recorded_process(request)
    returncode = proc.returncode

    output = proc.stdout.strip()
    if lint_confirmation_keys and not proc.timeout_exceeded and returncode in (0, 1):
        pyfltr.command.textlint_fix.record_lint_confirmations(request, lint_confirmation_keys, output)
    elapsed = time.perf_counter() - request.start_time
    errors = request.parse_errors(output, request.params.command_info.error_pattern)
    slow_tests: list[pyfltr.command.slow_tests.SlowTest] = []
    if request.command == "pytest":
        conflict_message = pyfltr.parsing.pytest_config.detect_pytest_config_conflict(output)
        if conflict_message is not None:
            pyfltr.warnings_.emit_warning(
                source="config-conflict",
                message=conflict_message,
                hint="採用された設定ファイルへ設定を集約するか、不要な設定ファイルを削除する",
            )
        slow_tests = pyfltr.command.slow_tests.parse_pytest_durations(output)

    result = CommandResult.from_process(
        process=proc,
        command=request.command,
        command_info=request.params.command_info,
        commandline=request.params.commandline,
        files=len(request.params.targets),
        output=output,
        elapsed=elapsed,
        errors=errors,
        slow_tests=slow_tests,
    )

    if pytest_execution is not None:
        result.pytest_executions.append(pytest_execution)
    if marker_excluded:
        message = "指定したテストはすべてpytestのaddoptsのマーカー指定で除外されたため、スキップしました。"
        result.returncode = None
        result.output = f"{message}\n{output}"
        pyfltr.warnings_.emit_warning(
            source="pytest-marker-selection",
            message=message,
            hint="実行する場合はpytest設定のaddoptsにある-mの指定を見直してください。",
        )

    if request.command == "lychee" and proc.returncode == 2 and not proc.timeout_exceeded:
        classification = pyfltr.command.lychee.classify_failures(output)
        if classification is not None and classification[0]:
            result.severity = "warning"

    if (
        cache_context is not None
        and returncode == 0
        and (rule_versions is None or rule_versions == pyfltr.command.cache_policy.textlint_rule_versions(request))
    ):
        cache_context.store(result, run_id=request.ctx.cache_run_id)

    return result


def _run_observed_pytest(
    request: pyfltr.command.core_.ExecutionRequest,
) -> tuple[
    pyfltr.command.process.CompletedProcessWithTimeoutInfo,
    pyfltr.command.verification_evidence.PytestExecution | None,
    bool,
]:
    root = request.ctx.base.start_cwd
    cwd = request.cwd or root
    params = request.params
    file_args = [
        _original_file_argument(path, subproject_cwd=request.ctx.subproject_cwd, start_cwd=root) for path in params.targets
    ]
    count = len(file_args)
    file_scope = (
        count > 0
        and pyfltr.config.model.command_setting(request.ctx.config.values, "pytest", "pass-filenames", True)
        and all(not path.startswith("-") for path in file_args)
        and params.commandline[-count:] == file_args
    )
    options = pyfltr.command.verification_evidence.PytestOptions(known=False)
    prefix = params.commandline_prefix
    marker = None
    if (
        file_scope
        and params.command_info.builtin
        and (
            prefix == ["uv", "run", "--frozen", "pytest"]
            or (len(prefix) == 1 and pathlib.Path(prefix[0]).stem == "pytest" and params.effective_runner == "direct")
        )
        and not request.env.get("PYTEST_PLUGINS")
    ):
        options = pyfltr.command.verification_evidence.pytest_options(params.commandline[len(prefix) : -count], cwd=cwd)
        env_options = pyfltr.command.verification_evidence.pytest_options_from_text(
            request.env.get("PYTEST_ADDOPTS", ""), cwd=cwd
        )
        files = [cwd / file for file in file_args]
        config_options = pyfltr.command.verification_evidence.pytest_config_options(cwd, files)
        if (
            params.observe_default_pytest_marker
            and options.known
            and env_options.known
            and not config_options.known
            and all(file.is_file() for file in files)
        ):
            marker = pyfltr.command.verification_evidence.default_marker_filter(cwd, files)
        if prefix == ["uv", "run", "--frozen", "pytest"]:
            options = pyfltr.command.verification_evidence.merge_pytest_options(config_options, env_options, options)
        else:
            options = pyfltr.command.verification_evidence.PytestOptions(known=False)

    started_at: str | None = None
    finished_at: str | None = None

    def on_start() -> None:
        nonlocal started_at, finished_at
        started_at = pyfltr.timestamps.now_iso()
        finished_at = None
        if request.ctx.on_subprocess_start is not None:
            request.ctx.on_subprocess_start()

    def on_end() -> None:
        nonlocal finished_at
        finished_at = pyfltr.timestamps.now_iso()
        if request.ctx.on_subprocess_end is not None:
            request.ctx.on_subprocess_end()

    ctx = dataclasses.replace(request.ctx, on_subprocess_start=on_start, on_subprocess_end=on_end)
    proc, marker_excluded = _observe_pytest_marker_filter(dataclasses.replace(request, ctx=ctx), marker)
    if started_at is None or finished_at is None:
        return proc, None, marker_excluded

    return (
        proc,
        pyfltr.command.verification_evidence.PytestExecution(
            cwd=str(cwd),
            files=[pyfltr.paths.to_start_relative(path, start_cwd=root) for path in params.targets] if file_scope else [],
            file_scope_confirmed=file_scope and options.known and proc.returncode == 0 and not proc.timeout_exceeded,
            options=options,
            started_at=started_at,
            finished_at=finished_at,
            returncode=proc.returncode,
            timed_out=proc.timeout_exceeded,
        ),
        marker_excluded,
    )


def _observe_pytest_marker_filter(
    request: pyfltr.command.core_.ExecutionRequest, marker: str | None
) -> tuple[pyfltr.command.process.CompletedProcessWithTimeoutInfo, bool]:
    if marker is None:
        return pyfltr.command.process.run_recorded_process(request), False
    try:
        directory = tempfile.TemporaryDirectory()
    except OSError:
        return pyfltr.command.process.run_recorded_process(request), False
    with directory:
        plugin_dir = str(pathlib.Path(__file__).resolve().parent.parent / "pytest_plugins")
        env = {
            **request.env,
            "_PYFLTR_PYTEST_MARK_REPORT": directory.name,
            "_PYFLTR_PYTEST_DEFAULT_MARK": marker,
            "PYTEST_PLUGINS": "pyfltr_marker_observer",
            "PYTHONPATH": os.pathsep.join(filter(None, (request.env.get("PYTHONPATH"), plugin_dir))),
        }
        proc = pyfltr.command.process.run_recorded_process(dataclasses.replace(request, env=env))
        if proc.returncode != 5 or proc.timeout_exceeded:
            return proc, False
        try:
            reports = {path.name.split("-", 1)[0] for path in pathlib.Path(directory.name).iterdir()}
        except OSError:
            return proc, False
        return proc, reports == {"marked"}


def _run_with_cache_lock(
    request: pyfltr.command.core_.ExecutionRequest,
) -> pyfltr.command.process.CompletedProcessWithTimeoutInfo:
    target = request.params.cache_lock_target
    assert target is not None
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(
                pyfltr.command.mypy_cache.hold(target, cwd=request.cwd, should_abort=request.ctx.is_interrupted)
            )
        except OSError as error:
            return pyfltr.command.process.CompletedProcessWithTimeoutInfo(
                args=request.params.commandline,
                returncode=2,
                stdout=(
                    f"mypyのキャッシュ保存先 `{target}` のロックを取得できません: {error}\n"
                    "`cache_dir`または`MYPY_CACHE_DIR`に書き込める保存先を指定してください。"
                ),
            )
        if request.params.cache_seed_worktree is not None:
            return pyfltr.command.mypy_cache.run_with_default_cache(request, target, request.params.cache_seed_worktree)
        return pyfltr.command.process.run_process(request)


def _run_lychee(request: pyfltr.command.core_.ExecutionRequest) -> pyfltr.command.process.CompletedProcessWithTimeoutInfo:
    return pyfltr.command.lychee.run_lychee(
        request.params.commandline,
        request.ctx.config,
        request.env,
        request.ctx.on_output,
        verbose=request.verbose,
        is_interrupted=request.ctx.is_interrupted,
        on_subprocess_start=request.ctx.on_subprocess_start,
        on_subprocess_end=request.ctx.on_subprocess_end,
        cwd=request.cwd,
    )


def execute_command(
    command: str,
    args: pyfltr.run_options.RunOptions,
    ctx: ExecutionContext,
) -> CommandResult:
    if command == "pytest" and ctx.base.pytest_base is not None:
        ctx = dataclasses.replace(ctx, base=ctx.base.pytest_base)
    if pyfltr.command.subproject_loop.should_run_subproject_loop(command, ctx):
        result = pyfltr.command.subproject_loop.run_subproject_loop(
            command,
            args,
            ctx,
            dispatch_fn=_dispatch_command,
            disabled_skip_fn=_make_disabled_skip_result,
        )
    else:
        result = _dispatch_command(command, args, ctx)
    pyfltr.command.tool_resolution.maybe_emit_uv_missing_tool_warning(result)
    return result


def _make_disabled_skip_result(command: str, ctx: ExecutionContext) -> CommandResult:
    info = ctx.config.commands.get(command)
    assert info is not None, "サブプロジェクトループは CommandInfo 非Noneの経路でのみ実行される"
    result = CommandResult.from_run(
        command=command,
        command_info=info,
        commandline=[],
        returncode=None,
        output=(
            "サブプロジェクト設定で無効化されているためスキップしました。"
            f"実行する場合は対象のpyproject.tomlで `{command} = true` に設定してください。"
        ),
        files=0,
        elapsed=0.0,
    )
    result.not_applicable = True
    if not ctx.fix_stage and (info.type == "linter" or info.execution_kind in {"precommit", "ruff-format"}):
        result.execution_units = []
    return result


def _pytest_impact_scope(args: pyfltr.run_options.RunOptions, ctx: ExecutionContext) -> list[pathlib.Path] | None:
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
    return _collect_targets(
        "pytest",
        args,
        ctx.config,
        full_files,
        start_cwd=start,
        pytest_fast_targets_active=False,
        pytest_always_targets_active=not ctx.base.exclude_always_targets,
    )


def _run_pytest_impact(
    request: pyfltr.command.core_.ExecutionRequest,
    args: pyfltr.run_options.RunOptions,
    mandatory: list[pathlib.Path],
) -> CommandResult:
    params = request.params
    cwd = request.ctx.effective_cwd
    start = request.ctx.base.start_cwd
    argv = params.commandline[: -len(params.targets)]
    signature_args = argv[len(params.commandline_prefix) :]
    full = not args.targets and args.changed_since is None
    env = {**request.env, "TESTSCOPE": "off"}

    def run(targets: list[pathlib.Path], *, record: bool = False) -> CommandResult:
        options = ["--testscope-record", f"--rootdir={cwd}"] if record else []
        files = [_original_file_argument(t, subproject_cwd=request.ctx.subproject_cwd, start_cwd=start) for t in targets]
        run_params = dataclasses.replace(params, targets=targets, commandline=[*argv, *options, *files])
        run_env = {**env, "TESTSCOPE": "record"} if record else env
        result = _run_plain_command(dataclasses.replace(request, params=run_params, env=run_env))
        result.target_files = targets
        return result

    if any(arg.startswith("--testscope") for arg in signature_args):
        return run(params.targets)

    probe = pyfltr.command.pytest_impact.probe(
        params.commandline_prefix,
        params.effective_runner,
        cwd,
        env,
        signature_args,
        record=full,
        timeout=pyfltr.config.model.resolve_pytest_impact_timeout(request.ctx.config.values),
    )
    if probe.timed_out:
        _report_impact(
            f"{probe.reason}。選定を停止し、範囲内の全件（{len(params.targets)}ファイル）を実行します。",
            hint=(
                "範囲内の全件を実行して続行したため、今回の結果に対する対応は不要です。"
                "時間切れが繰り返す場合は、設定`pytest-impact-timeout`または`--pytest-impact-timeout=SECONDS`"
                "（MCPでは`pytest_impact_timeout`）で上限の秒数を延ばすか、`0`で上限をなくしてください。"
            ),
        )
    elif probe.reason:
        _report_impact(f"{probe.reason}。範囲内の全件（{len(params.targets)}ファイル）を実行します。")
    elif full:
        with pyfltr.command.pytest_impact.recording(cwd, probe.signature, params.targets, start) as recording:
            if recording is not None:
                result = run(params.targets, record=True)
                if result.returncode == 0 and not result.timeout_exceeded:
                    recording.accept()
                elif result.returncode == 4 and "unrecognized arguments: --testscope-record" in result.output:
                    _report_impact("記録用プラグインが有効でないため、記録せずに全件を実行します。")
                    return run(params.targets)
                if recording.complete:
                    _report_impact(f"全件（{len(params.targets)}ファイル）の履歴を記録しました。")
                else:
                    _report_impact("全件の履歴を更新できなかったため、以前の履歴を保持します。")
                return result
        _report_impact("履歴を書き込めないため、記録せずに全件を実行します。")
    else:
        selected = pyfltr.command.pytest_impact.select_files(params.targets, mandatory, probe, start_cwd=start, cwd=cwd)
        if selected:
            _report_impact(f"影響選択で範囲内の{len(params.targets)}ファイル中{len(selected)}ファイルを実行します。")
            return run(selected)
        message = f"影響する試験がないため、範囲内の{len(params.targets)}ファイルを実行せずに成功とします（実行0件）。"
        _report_impact(message)
        return _no_affected_tests_result(request, message)
    return run(params.targets)


def _no_affected_tests_result(request: pyfltr.command.core_.ExecutionRequest, message: str) -> CommandResult:
    params = request.params
    result = CommandResult.from_run(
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


def _report_impact(message: str, *, hint: str = "対応不要") -> None:
    pyfltr.warnings_.emit_warning(source="pytest-impact-selection", message=message, hint=hint)


def _dispatch_command(
    command: str,
    args: pyfltr.run_options.RunOptions,
    ctx: ExecutionContext,
) -> CommandResult:
    config = ctx.config
    all_files = ctx.all_files

    impact_scope = _pytest_impact_scope(args, ctx) if command == "pytest" else None
    mandatory = (
        _collect_targets(
            command,
            args,
            config,
            all_files,
            start_cwd=ctx.base.start_cwd,
            pytest_fast_targets_active=False,
            pytest_always_targets_active=ctx.base.pytest_always_targets_active,
        )
        if impact_scope is not None
        else []
    )
    if impact_scope is not None:
        keys = {pyfltr.paths.to_match_key(t, start_cwd=ctx.base.start_cwd) for t in impact_scope}
        if any(pyfltr.paths.to_match_key(t, start_cwd=ctx.base.start_cwd) not in keys for t in mandatory):
            impact_scope = None

    params_or_error = _prepare_execution_params(
        command,
        args,
        config,
        impact_scope if impact_scope is not None else all_files,
        fix_stage=ctx.fix_stage,
        only_failed_targets=ctx.only_failed_targets,
        subproject_cwd=ctx.subproject_cwd,
        cwd=ctx.effective_cwd,
        uv_workspace_root=ctx.uv_workspace_root,
        start_cwd=ctx.base.start_cwd,
        detail_ctx=ctx,
        temporary_dir_factory=ctx.base.ensure_temporary_directory,
        pytest_fast_targets_active=ctx.base.pytest_fast_targets_active,
        pytest_always_targets_active=ctx.base.pytest_always_targets_active
        or (impact_scope is not None and not args.targets and not ctx.base.exclude_always_targets),
    )
    if isinstance(params_or_error, CommandResult):
        return params_or_error
    params = params_or_error
    command_info = params.command_info
    targets = params.targets
    commandline = params.commandline
    fix_args = params.fix_args

    severity = pyfltr.config.model.resolve_severity(config.values, command)

    def _with_targets(result: CommandResult, *, preserve_targets: bool = False) -> CommandResult:
        if not preserve_targets:
            result.target_files = list(targets)
        result.effective_runner = params.effective_runner
        result.runner_source = params.runner_source
        result.runner_fallback = params.runner_fallback
        if severity == "warning":
            result.severity = severity
        return result

    if len(targets) <= 0:
        no_target_result = CommandResult.from_run(
            command=command,
            command_info=command_info,
            commandline=commandline,
            returncode=None,
            output="対象ファイルが見つかりません。",
            files=0,
            elapsed=0,
        )
        no_target_result.not_applicable = True
        if params.planned_unit is not None:
            no_target_result.execution_units = [params.planned_unit.finished("no_targets")]
        return _with_targets(no_target_result)

    start_time = time.perf_counter()
    env = pyfltr.command.env.build_subprocess_env(
        config,
        command,
        commandline=commandline,
        cwd=ctx.effective_cwd,
        via_mise=params.via_mise,
        effective_runner=params.effective_runner,
    )

    if command == "pytest":
        root = ctx.base.start_cwd
        explicit = {pyfltr.paths.to_match_key(path, start_cwd=root) for path in args.targets}
        if args.subcommand in {"run", "run-for-agent"} and explicit.intersection(
            pyfltr.paths.to_match_key(path, start_cwd=root) for path in targets
        ):
            params = dataclasses.replace(params, observe_default_pytest_marker=True)
        if config.values.get("pytest-impact-selection") is True:
            env["TESTSCOPE"] = "off"
    if command == "mypy":
        params = pyfltr.command.mypy_cache.apply(params, env, cwd=ctx.effective_cwd)

    request = pyfltr.command.core_.ExecutionRequest(
        command=command,
        params=params,
        ctx=ctx,
        env=env,
        start_time=start_time,
        verbose=args.verbose,
        cwd=ctx.effective_cwd,
        nodeid_base_cwd=ctx.effective_cwd,
    )
    if impact_scope is not None:
        return _with_targets(_run_pytest_impact(request, args, mandatory), preserve_targets=True)
    kind = command_info.execution_kind
    if command_info.execution_enabled_key is not None and not config[command_info.execution_enabled_key]:
        kind = "plain"
    if fix_args is not None and command_info.type != "formatter":
        kind = command_info.fix_execution_kind
    result = _execute_with_details(kind, request)
    return _with_targets(result, preserve_targets=kind == "textlint-fix")


def _execute_with_details(
    kind: pyfltr.tool_types.ExecutionKind, request: pyfltr.command.core_.ExecutionRequest
) -> CommandResult:
    unit = request.params.planned_unit
    if unit is None:
        return _EXECUTORS[kind](request)
    try:
        result = _EXECUTORS[kind](request)
    except pyfltr.command.process.InterruptedExecution:
        result = CommandResult.from_run(
            command=request.command,
            command_info=request.params.command_info,
            commandline=request.params.commandline,
            returncode=None,
            output="Ctrl+C により中断しました。",
            files=len(request.params.targets),
            elapsed=time.perf_counter() - request.start_time,
        )
        result.execution_interrupted = True

    if request.execution_units:
        result.execution_units = request.execution_units
        return result
    if unit.stage == "fix_fallback_lint":
        return result

    outcome: Outcome = "not_started"
    if result.execution_interrupted:
        outcome = "interrupted"
    elif result.cached:
        outcome = "cached"
    result.execution_units = [unit.finished(outcome)]
    return result


_EXECUTORS: dict[pyfltr.tool_types.ExecutionKind, typing.Callable[[pyfltr.command.core_.ExecutionRequest], CommandResult]] = {
    "precommit": pyfltr.command.precommit.execute_pre_commit,
    "glab": pyfltr.command.glab.execute_glab_ci_lint,
    "vitest": pyfltr.command.vitest.execute_vitest,
    "textlint-fix": pyfltr.command.textlint_fix.execute_textlint_fix,
    "linter-fix": pyfltr.command.linter_fix.execute_linter_fix,
    "ruff-format": pyfltr.command.two_step.ruff.execute_ruff_format_two_step,
    "prettier": pyfltr.command.two_step.prettier.execute_prettier_two_step,
    "check-write": pyfltr.command.two_step.base.execute_check_write_two_step,
    "plain": _run_plain_command,
}
