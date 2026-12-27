from __future__ import annotations

import dataclasses
import pathlib
import typing

import pyfltr.config.model
import pyfltr.paths

if typing.TYPE_CHECKING:
    import pyfltr.command.core_


Stage = typing.Literal["lint", "check", "hooks"]
Outcome = typing.Literal["planned", "no_targets"]


@dataclasses.dataclass(frozen=True)
class PlannedUnit:
    stage: Stage
    cwd: str
    selected_files: list[str]
    outcome: Outcome = "planned"

    def to_dict(self) -> dict[str, typing.Any]:
        return {
            "stage": self.stage,
            "outcome": self.outcome,
            "cwd": self.cwd,
            "selected_files": self.selected_files,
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


def make_planned_unit(
    ctx: pyfltr.command.core_.ExecutionContext,
    stage: Stage,
    targets: list[pathlib.Path],
) -> PlannedUnit:
    selected = [pyfltr.paths.to_match_key(path, start_cwd=ctx.base.start_cwd) for path in targets]
    return PlannedUnit(
        stage=stage,
        cwd=ctx.effective_cwd.as_posix(),
        selected_files=selected,
        outcome="planned" if selected else "no_targets",
    )
