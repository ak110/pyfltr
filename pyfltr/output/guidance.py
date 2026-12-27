import pyfltr.launch_command


def build_summary_guidance(
    *,
    exit_code: int,
    failure_present: bool,
    applied_fixes_present: bool,
    resolution_failed_present: bool = False,
    run_id: str | None,
    launcher_prefix: list[str] | None,
    subcommand: str | None,
    for_mcp: bool = False,
) -> list[str]:
    if not failure_present and not applied_fixes_present:
        return []
    launcher = pyfltr.launch_command.format_command(launcher_prefix) if launcher_prefix else "pyfltr"
    subcommand_token = subcommand if subcommand else "run"
    items: list[str] = []
    if failure_present:
        if resolution_failed_present:
            items.append(
                "resolution_failed means the tool could not be started;"
                " follow the tool-resolve warning to install the tool or change its runner setting,"
                " then re-run."
            )
        items.append(
            "Inspect retry_commands to re-run only failing files."
            if for_mcp
            else "Inspect command.retry_command in failed command records to re-run only failing files."
        )
        if run_id is not None:
            items.append(
                f"Use the run tool with mode={subcommand_token!r}, only_failed=True to retry the failure set."
                if for_mcp
                else f"Use '{launcher} {subcommand_token} --only-failed' to retry the failure set in one step."
            )
        items.append(
            "diagnostic.fix == 'safe'/'unsafe'/'suggested' means auto-fixable; 'none' or omitted means manual fix needed."
        )
        if run_id is not None:
            items.append(
                f"Use show_run(run_id={run_id!r}) to inspect the run archive, then show_run_output for full per-command output."
                if for_mcp
                else f"Use '{launcher} show-run {run_id}' for full per-command output stored in the run archive."
            )
    if applied_fixes_present:
        items.append(rewrite_notice(exit_code, failure_present=failure_present, subcommand=subcommand))
    return items


def rewrite_notice(exit_code: int, *, failure_present: bool, subcommand: str | None) -> str:
    notice = "formatter/fix-stage rewrote files"
    if exit_code == 0:
        return notice + "; re-running is not required for these changes."
    if exit_code == 1 and not failure_present and subcommand == "ci":
        return notice + "; ci failed because files changed. Please review the changes and re-run ci."
    return notice + ". Please review the changes before retrying."
