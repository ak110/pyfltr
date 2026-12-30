import concurrent.futures
import dataclasses
import pathlib
import typing

import pyfltr.command.process
import pyfltr.command.subprojects
import pyfltr.command.targets
import pyfltr.command.tool_parallelism
import pyfltr.config.config
import pyfltr.config.model
import pyfltr.run_options
import pyfltr.warnings_
from pyfltr.command.core_ import CommandResult, ExecutionContext


def should_run_subproject_loop(command: str, ctx: ExecutionContext) -> bool:
    if ctx.subproject_cwd is not None:
        return False
    subprojects = ctx.base.subprojects
    if len(subprojects) < 2:
        return False
    info = ctx.config.commands.get(command)
    if info is None:
        return False
    default_aware = info.subproject_aware
    return pyfltr.config.model.resolve_subproject_aware(ctx.config.values, command, default_aware)


def _run_one(
    command: str,
    args: pyfltr.run_options.RunOptions,
    ctx: ExecutionContext,
    relative: str,
    *,
    dispatch_fn: typing.Callable[[str, pyfltr.run_options.RunOptions, ExecutionContext], CommandResult],
) -> CommandResult:
    sub_result = dispatch_fn(command, args, ctx)
    if sub_result.output:
        sub_result.output = f"# subproject: {relative}\n{sub_result.output}"
    return sub_result


def resolve_subproject_workers(command: str, ctx: ExecutionContext, cwds: typing.Sequence[typing.Any]) -> int:
    values = ctx.config.values
    budget = values.get("jobs", 1)
    if not isinstance(budget, int) or budget < 1:
        budget = 1
    tool_workers = 1
    for cwd in cwds:
        tool_workers = max(
            tool_workers,
            pyfltr.command.tool_parallelism.estimate_tool_workers(command, values, cwd),
        )
    return max(1, budget // tool_workers)


def run_subproject_loop(
    command: str,
    args: pyfltr.run_options.RunOptions,
    ctx: ExecutionContext,
    *,
    dispatch_fn: typing.Callable[[str, pyfltr.run_options.RunOptions, ExecutionContext], CommandResult],
    disabled_skip_fn: typing.Callable[[str, ExecutionContext], CommandResult],
) -> CommandResult:
    with pyfltr.warnings_.suppress_duplicates():
        projects, external, empty = split_contexts(command, args, ctx)
        subproject_results: list[CommandResult] = []
        if projects:
            workers = min(
                len(projects), resolve_subproject_workers(command, ctx, [sub_ctx.subproject_cwd for _, sub_ctx in projects])
            )
            if workers <= 1:
                subproject_results.extend(
                    _run_one(command, args, sub_ctx, relative, dispatch_fn=dispatch_fn) for relative, sub_ctx in projects
                )
            else:
                with concurrent.futures.ThreadPoolExecutor(
                    max_workers=workers,
                    initializer=pyfltr.warnings_.adopt_suppression_state,
                    initargs=(pyfltr.warnings_.current_suppression_state(),),
                ) as executor:
                    futures = []
                    try:
                        with pyfltr.command.process.defer_interrupts():
                            for relative, sub_ctx in projects:
                                futures.append(
                                    executor.submit(_run_one, command, args, sub_ctx, relative, dispatch_fn=dispatch_fn)
                                )
                        subproject_results.extend(future.result() for future in futures)
                    except (KeyboardInterrupt, SystemExit):
                        for future in futures:
                            future.cancel()
                        pyfltr.command.process.terminate_active_processes()
                        raise

        if external is not None:
            ext_result = dispatch_fn(command, args, external)
            if ext_result.output:
                ext_result.output = f"# external paths\n{ext_result.output}"
            subproject_results.append(ext_result)

        if subproject_results:
            if len(subproject_results) == 1:
                return subproject_results[0]
            return CommandResult.merge(subproject_results)

        if empty is None:
            return disabled_skip_fn(command, ctx)
        return dispatch_fn(command, args, empty)


def split_contexts(
    command: str, args: pyfltr.run_options.RunOptions, ctx: ExecutionContext
) -> tuple[list[tuple[str, ExecutionContext]], ExecutionContext | None, ExecutionContext | None]:
    base = ctx.base
    start_enabled = base.config.values.get(command) is True
    skipped_by_config = False
    projects: list[tuple[str, ExecutionContext]] = []
    for sub in _subprojects_with_start_cwd(base.subprojects, base.start_cwd, base.subproject_files):
        if not base.subproject_files.get(sub.cwd):
            continue
        sub_config = base.subproject_configs.get(sub.cwd, base.config)
        if sub_config.values.get(command) is not True:
            skipped_by_config = True
            continue
        sub_base = dataclasses.replace(
            base, config=sub_config, pytest_impact_root_config=ctx.config if command == "pytest" else None
        )
        projects.append((sub.relative, dataclasses.replace(ctx, base=sub_base, subproject_cwd=sub.cwd)))
    projects.sort(key=lambda item: item[0])

    external: ExecutionContext | None = None
    if base.external_files and start_enabled:
        relevant = pyfltr.command.targets.collect_targets(
            command,
            args,
            ctx.config,
            base.external_files,
            start_cwd=base.start_cwd,
            only_failed_targets=ctx.only_failed_targets,
            pytest_fast_targets_active=base.pytest_fast_targets_active,
            pytest_always_targets_active=base.pytest_always_targets_active,
        )
        if relevant:
            ext_base = dataclasses.replace(base, all_files=relevant, subprojects=[], subproject_files={}, external_files=[])
            external = dataclasses.replace(ctx, base=ext_base, subproject_cwd=None)

    empty: ExecutionContext | None = None
    if not projects and external is None and not skipped_by_config and start_enabled:
        empty_base = dataclasses.replace(base, all_files=[], subprojects=[], subproject_files={}, external_files=[])
        empty = dataclasses.replace(ctx, base=empty_base)
    return projects, external, empty


def _subprojects_with_start_cwd(
    subprojects: list[pyfltr.command.subprojects.Subproject],
    start_cwd: pathlib.Path,
    subproject_files: dict[pathlib.Path, list[pathlib.Path]],
) -> list[pyfltr.command.subprojects.Subproject]:
    start_real = start_cwd.resolve()
    if not subproject_files.get(start_real) or any(sub.cwd == start_real for sub in subprojects):
        return list(subprojects)
    return [*subprojects, pyfltr.command.subprojects.Subproject(cwd=start_real, relative=".")]
