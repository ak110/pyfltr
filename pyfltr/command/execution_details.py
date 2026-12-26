from __future__ import annotations

import dataclasses
import os
import pathlib
import re
import typing

import pyfltr.command.invocation
import pyfltr.config.model
import pyfltr.paths
import pyfltr.tools

if typing.TYPE_CHECKING:
    import pyfltr.command.core_
    import pyfltr.run_options


Stage = typing.Literal["lint", "check", "hooks", "fix_fallback_lint"]
Outcome = typing.Literal[
    "planned", "executed", "failed", "timed_out", "interrupted", "cached", "not_started", "no_targets", "resolution_failed"
]


@dataclasses.dataclass(frozen=True)
class ExecutionUnit:
    stage: Stage
    selected_files: list[str]
    file_arguments: list[str]
    settings: dict[str, typing.Any]
    outcome: Outcome = "planned"
    retry_count: int = 0
    effective_runner: str | None = None

    def finished(self, outcome: Outcome, *, launched: bool = False, retry_count: int = 0) -> ExecutionUnit:
        return dataclasses.replace(
            self, outcome=outcome, file_arguments=self.file_arguments if launched else [], retry_count=retry_count
        )

    def to_dict(self) -> dict[str, typing.Any]:
        return {
            "stage": self.stage,
            "outcome": self.outcome,
            "selected_files": self.selected_files,
            "file_arguments": self.file_arguments,
            "file_scope_confirmed": self.outcome == "executed" and self.stage != "hooks" and bool(self.file_arguments),
            "settings": self.settings,
            "retry_count": self.retry_count,
            "effective_runner": self.effective_runner,
        }


def taplo_check_validates(config: pyfltr.config.model.Config) -> bool:
    return "check" in config["taplo-check-args"]


def static_stage(command: str, ctx: pyfltr.command.core_.ExecutionContext) -> Stage | None:
    if ctx.fix_stage:
        return None
    info = ctx.config.commands[command]
    if info.type == "linter":
        return "lint"
    if info.execution_kind == "precommit":
        return "hooks"
    if info.execution_kind == "ruff-format" and ctx.config["ruff-format-by-check"]:
        return "check"
    if command == "taplo" and info.execution_kind == "check-write" and taplo_check_validates(ctx.config):
        return "check"
    return None


_PUBLIC_TOGGLES = {
    "mypy": frozenset({"--strict", "--no-strict-optional", "--ignore-missing-imports", "--check-untyped-defs"}),
    "ruff-check": frozenset({"--force-exclude", "--no-force-exclude", "--preview", "--no-preview", "--no-cache"}),
    "ruff-format": frozenset({"--force-exclude", "--no-force-exclude", "--preview", "--no-preview", "--no-cache"}),
}
_RUFF_RULES = re.compile(r"(?:[A-Z]{1,5}[0-9]{0,4})(?:,[A-Z]{1,5}[0-9]{0,4})*")
_RUNNERS = frozenset({"uv", "uvx", "direct", "mise", "pnpx", "pnpm", "npm", "npx", "yarn"})
_VERSION = re.compile(r"(?:[0-9]+\.){1,3}[0-9]+|latest")


def _public_arguments(command: str, config: pyfltr.config.model.Config, stage: Stage, arguments: list[str]) -> list[str | None]:
    values = pyfltr.config.model.DEFAULT_CONFIG
    keys = ("args", "extend-args", "check-args") if stage == "check" else ("args", "lint-args", "extend-args")
    public = set(_PUBLIC_TOGGLES.get(command, ()))
    for key in keys:
        public.update(pyfltr.config.model.command_setting(values, command, key, []))
    info = pyfltr.tools.BUILTIN_COMMANDS.get(command)
    if stage in {"lint", "fix_fallback_lint"}:
        public.update(pyfltr.command.invocation.build_auto_args(command, config, []))
        if info is not None and info.structured_output is not None:
            public.update(info.structured_output[1].inject)

    # pyfltr: allow-comment — カスタム引数と個別ツールの任意値は秘密を含みうる。規則名の値だけ文法で許可する。
    result: list[str | None] = []
    for index, argument in enumerate(arguments):
        flag, sep, value = argument.partition("=")
        previous = arguments[index - 1] if index else ""
        lint_rule_flags = {"--select", "--ignore", "--extend-select", "--extend-ignore"}
        ruff_rules = command in {"ruff-check", "ruff-format"} and (
            (flag in lint_rule_flags and (not sep or _RUFF_RULES.fullmatch(value)))
            or (previous in lint_rule_flags and _RUFF_RULES.fullmatch(argument))
        )
        result.append(argument if argument in public or ruff_rules else None)
    return result


def make_unit(
    command: str,
    ctx: pyfltr.command.core_.ExecutionContext,
    args: pyfltr.run_options.RunOptions,
    stage: Stage,
    targets: list[pathlib.Path],
    arguments: list[str],
    *,
    injected_config: pathlib.Path | None,
) -> ExecutionUnit:
    config = ctx.config
    values = config.values
    defaults = pyfltr.config.model.DEFAULT_CONFIG
    start_cwd = ctx.base.start_cwd
    info = config.commands[command]
    command_setting = pyfltr.config.model.command_setting
    selected = [pyfltr.paths.to_match_key(path, start_cwd=start_cwd) for path in targets]
    pass_filenames = stage in {"check", "fix_fallback_lint"} or command_setting(values, command, "pass-filenames", True)
    public_args = _public_arguments(command, config, stage, arguments)

    redacted = []
    if None in public_args:
        redacted.append("arguments")
    path = str(command_setting(values, command, "path", ""))
    if not info.builtin or path != command_setting(defaults, command, "path", ""):
        redacted.append("executable")
    runner = "direct" if path else command_setting(values, command, "runner", "direct")
    if runner in {"python-runner", "js-runner", "bin-runner"}:
        runner = values.get(runner)
    if runner not in _RUNNERS:
        redacted.append("runner")
        runner = None
    version = command_setting(values, command, "version", None)
    if version is not None and not _VERSION.fullmatch(version):
        redacted.append("version")
        version = None
    if command in {"textlint", "markdownlint"} and values.get("exclude-fence-under"):
        redacted.append("exclude-fence-under")
    if stage == "hooks":
        if os.environ.get("SKIP") or command_setting(values, command, "skip", []):
            redacted.append("hook-skip")
        if command_setting(values, command, "auto-skip", False):
            redacted.append("auto-skip")

    return ExecutionUnit(
        stage=stage,
        selected_files=selected,
        file_arguments=list(selected) if pass_filenames else [],
        settings={
            "mode": args.subcommand,
            "ci": args.ci,
            "cwd": ctx.effective_cwd.as_posix(),
            "arguments": public_args,
            "pass_filenames": pass_filenames,
            "runner": runner,
            "version": version,
            "injected_config": injected_config.as_posix() if injected_config is not None else None,
            "hook_config": (ctx.effective_cwd / ".pre-commit-config.yaml").as_posix() if stage == "hooks" else None,
            "target_globs": info.target_globs(),
            "exclude": [] if args.no_exclude else list(values.get("exclude", [])),
            "tool_exclude": [] if args.no_exclude else list(command_setting(values, command, "exclude", [])),
            "respect_gitignore": values.get("respect-gitignore"),
            "allow_external_paths": info.allows_external_paths or args.allow_external_paths,
            "only_failed": args.only_failed,
            "changed_since": args.changed_since is not None,
            "timeout": pyfltr.config.model.resolve_command_timeout(values, command),
            "redacted": redacted,
        },
    )
