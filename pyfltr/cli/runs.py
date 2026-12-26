from __future__ import annotations

import argparse
import contextlib
import json
import logging
import sys
import typing

import pyfltr.cli.output_format
import pyfltr.output.auxiliary
import pyfltr.state.archive
import pyfltr.state.runs

_DEFAULT_LIST_LIMIT: int = 20
"""既定の表示件数。画面1ページに収まる件数を目安に20件。"""


def register_subparsers(subparsers: typing.Any) -> None:
    lr = subparsers.add_parser(
        "list-runs",
        help="実行アーカイブ内の run 一覧を表示する。",
    )
    lr.add_argument(
        "--limit",
        type=_non_negative_int,
        default=_DEFAULT_LIST_LIMIT,
        help=f"表示する最大件数。0以上の整数 (既定: {_DEFAULT_LIST_LIMIT})。",
    )
    lr.add_argument(
        "--output-format",
        choices=pyfltr.output.auxiliary.OUTPUT_FORMATS,
        default=None,
        help=(
            "出力形式を指定する (既定: text)。"
            f"未指定時は環境変数 {pyfltr.cli.output_format.OUTPUT_FORMAT_ENV} を採用し、"
            f"{' / '.join(pyfltr.cli.output_format.AGENT_INDICATOR_ENVS)} のいずれかが設定されていれば jsonl を採用する。"
            f"(優先順位: CLI > {pyfltr.cli.output_format.OUTPUT_FORMAT_ENV}"
            f" > {' / '.join(pyfltr.cli.output_format.AGENT_INDICATOR_ENVS)} > text)。"
        ),
    )

    sr = subparsers.add_parser(
        "show-run",
        help="<run_id> 指定 run の詳細（メタデータ・ツール別サマリ・診断・生出力）を表示する。",
        description="通常の検査と修正段それぞれの所要時間をツール別に表示する。",
    )
    sr.add_argument(
        "run_id",
        help="表示対象の run_id。前方一致または 'latest'（作業ディレクトリによらず最新の run）指定可。",
    )
    sr.add_argument(
        "--commands",
        default=None,
        help="特定ツールに限定して diagnostics を全件表示する。カンマ区切りで複数指定可。",
    )
    sr.add_argument(
        "--execution-details",
        action="store_true",
        help="静的検査の対象・実効設定を保存記録から取得する（JSONまたはJSONL）。",
    )
    sr.add_argument(
        "--output",
        default=False,
        action="store_true",
        help="指定ツールの生出力 (output.log) 全文を表示する。--commands と併用する (単一指定のみ可)。",
    )
    sr.add_argument(
        "--output-format",
        choices=pyfltr.output.auxiliary.OUTPUT_FORMATS,
        default=None,
        help=(
            "出力形式を指定する (既定: text)。"
            f"未指定時は環境変数 {pyfltr.cli.output_format.OUTPUT_FORMAT_ENV} を採用し、"
            f"{' / '.join(pyfltr.cli.output_format.AGENT_INDICATOR_ENVS)} のいずれかが設定されていれば jsonl を採用する。"
            f"(優先順位: CLI > {pyfltr.cli.output_format.OUTPUT_FORMAT_ENV}"
            f" > {' / '.join(pyfltr.cli.output_format.AGENT_INDICATOR_ENVS)} > text)。"
        ),
    )


def _non_negative_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = -1
    if number < 0:
        raise argparse.ArgumentTypeError(f"0以上の整数を指定してください: {value!r}")
    return number


def execute_list_runs(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    output_fmt = pyfltr.cli.output_format.resolve_output_format(
        parser,
        args.output_format,
        valid_values=pyfltr.output.auxiliary.VALID_OUTPUT_FORMATS,
        ai_agent_default="jsonl",
    ).format
    with _stdout_owned(output_fmt):
        store = pyfltr.state.archive.ArchiveStore()
        summaries = store.list_runs(limit=args.limit)
        if output_fmt == "text":
            _print_list_runs_text(summaries)
        elif output_fmt == "json":
            _print_json({"runs": [_summary_to_dict(s) for s in summaries]})
        else:
            for summary in summaries:
                _print_jsonl_line({"kind": "run", **_summary_to_dict(summary)})
    return 0


def execute_show_run(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    output_fmt = pyfltr.cli.output_format.resolve_output_format(
        parser,
        args.output_format,
        valid_values=pyfltr.output.auxiliary.VALID_OUTPUT_FORMATS,
        ai_agent_default="jsonl",
        final_default="json" if args.execution_details else "text",
    ).format
    raw_run_id: str = args.run_id
    commands_arg: str | None = args.commands
    output_mode: bool = args.output

    tools: list[str] = []
    if commands_arg:
        tools = [t.strip() for t in commands_arg.split(",") if t.strip()]

    if args.execution_details and (output_mode or output_fmt not in {"json", "jsonl"}):
        sys.stderr.write(
            "エラー: --execution-details は --output と併用できません。出力形式には json または jsonl を指定してください。\n"
        )
        return 1

    if output_mode and not tools:
        sys.stderr.write("エラー: --output は --commands と併用してください。\n")
        return 1
    if output_mode and len(tools) > 1:
        sys.stderr.write("エラー: --output は --commands に単一ツールのみ指定してください。\n")
        return 1

    with _stdout_owned(output_fmt):
        store = pyfltr.state.archive.ArchiveStore()
        try:
            run_id = pyfltr.state.runs.resolve_run_id(store, raw_run_id)
        except pyfltr.state.runs.RunIdError as e:
            sys.stderr.write(f"エラー: {e}\n")
            return 1

        try:
            meta = store.read_meta(run_id)
        except FileNotFoundError:
            sys.stderr.write(f"エラー: {pyfltr.state.runs.format_run_not_found(run_id, list_runs='`pyfltr list-runs`')}\n")
            return 1

        if args.execution_details:
            payload = {
                "kind": "static_check_execution",
                "run_id": run_id,
                "status": meta["status"],
                "cwd": meta.get("cwd"),
                "tools": {tool: store.read_execution_details(run_id, tool) for tool in (tools or meta.get("commands", []))},
            }
            if output_fmt == "jsonl":
                _print_jsonl_line(payload)
            else:
                _print_json(payload)
            return 0
        if output_mode and tools:
            return _show_tool_output(store, run_id, tools[0], output_fmt)
        if tools:
            return _show_tools_detail(store, run_id, tools, output_fmt)
        return _show_run_overview(store, run_id, meta, output_fmt)


def _summary_to_dict(summary: pyfltr.state.archive.RunSummary) -> dict[str, typing.Any]:
    return {
        "run_id": summary.run_id,
        "started_at": summary.started_at,
        "finished_at": summary.finished_at,
        "exit_code": summary.exit_code,
        "status": summary.status,
        "interruption_reason": summary.interruption_reason,
        "commands": list(summary.commands),
        "files": summary.files,
        "cwd": summary.cwd,
    }


def _print_list_runs_text(summaries: list[pyfltr.state.archive.RunSummary]) -> None:
    if not summaries:
        print("(no runs)")
        return
    header = ("RUN_ID", "STARTED_AT", "FINISHED_AT", "STATUS", "EXIT", "REASON", "FILES", "COMMANDS", "CWD")
    rows: list[tuple[str, ...]] = [header]
    for summary in summaries:
        rows.append(
            (
                summary.run_id,
                summary.started_at or "-",
                summary.finished_at or "-",
                summary.status,
                "-" if summary.exit_code is None else str(summary.exit_code),
                summary.interruption_reason or "-",
                "-" if summary.files is None else str(summary.files),
                ",".join(summary.commands),
                summary.cwd or "-",
            )
        )
    widths = [max(len(row[i]) for row in rows) for i in range(len(header))]
    last = len(widths) - 1
    for row in rows:
        cells = [value.ljust(widths[i]) if i < last else value for i, value in enumerate(row)]
        print("  ".join(cells))


def _show_run_overview(
    store: pyfltr.state.archive.ArchiveStore,
    run_id: str,
    meta: dict[str, typing.Any],
    output_format: str,
) -> int:
    tool_summaries = pyfltr.state.runs.collect_tool_summaries(store, run_id)
    timing = pyfltr.state.runs.summarize_timing(meta)
    if output_format == "text":
        _print_run_overview_text(run_id, meta, timing, tool_summaries)
    elif output_format == "json":
        _print_json({"run_id": run_id, "meta": meta, "timing": timing, "commands": tool_summaries})
    else:
        _print_jsonl_line({"kind": "meta", **meta})
        _print_jsonl_line({"kind": "timing", **timing})
        for tool_summary in tool_summaries:
            _print_jsonl_line({"kind": "command", **tool_summary})
    return 0


def _print_run_overview_text(
    run_id: str,
    meta: dict[str, typing.Any],
    timing: dict[str, typing.Any],
    tool_summaries: list[dict[str, typing.Any]],
) -> None:
    print(f"run_id: {run_id}")
    for key in ("started_at", "finished_at", "status", "interruption_reason", "exit_code", "files", "cwd", "version"):
        if key in meta and meta[key] is not None:
            print(f"{key}: {meta[key]}")
    if "verification_input" in meta:
        print(f"verification_input: {json.dumps(meta['verification_input'], ensure_ascii=False)}")
    commands = meta.get("commands") or []
    if commands:
        print(f"commands: {','.join(commands)}")
    print(f"elapsed: {_format_seconds(timing['run_elapsed'])}")
    if not timing["measured"]:
        print("slot_waits: not measured")
    else:
        print(f"slot_waits: {_format_seconds(timing['slot_wait_total'])}")
        for wait in timing["slot_waits"]:
            print(
                f"  {wait.get('kind')}#{wait.get('sequence')}: elapsed={_format_seconds(wait.get('elapsed'))}"
                f" outcome={wait.get('outcome') or 'unfinished'} started_at={wait.get('started_at')}"
            )
    print("")
    print("commands:")
    if not tool_summaries:
        print("  (no archived commands)")
        return
    for entry in tool_summaries:
        fix_stage = entry.get("fix_stage")
        fix_timing = f" fix_stage.elapsed={_format_seconds(fix_stage['elapsed'])}" if isinstance(fix_stage, dict) else ""
        elapsed = entry.get("elapsed")
        normal_timing = "not measured" if fix_timing and elapsed is None else _format_seconds(elapsed)
        print(
            f"  {entry['command']}: status={entry.get('status')} diagnostics={entry.get('diagnostics')}"
            f" elapsed={normal_timing}{fix_timing}"
        )


def _format_seconds(value: typing.Any) -> str:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return f"{value:.3f}s"
    return "unfinished"


def _show_tools_detail(
    store: pyfltr.state.archive.ArchiveStore,
    run_id: str,
    tools: list[str],
    output_format: str,
) -> int:
    entries: list[tuple[str, dict[str, typing.Any], list[dict[str, typing.Any]]]] = []
    for tool in tools:
        try:
            tool_meta = store.read_tool_meta(run_id, tool)
            diagnostics = store.read_tool_diagnostics(run_id, tool)
        except FileNotFoundError:
            message = pyfltr.state.runs.format_tool_result_missing(run_id, tool, show_run=f"`pyfltr show-run {run_id}`")
            sys.stderr.write(f"エラー: {message}\n")
            return 1
        except (OSError, ValueError) as e:
            message = pyfltr.state.runs.format_tool_result_unreadable(run_id, tool, e, run="`pyfltr run`")
            sys.stderr.write(f"エラー: {message}\n")
            return 1
        entries.append((tool, tool_meta, diagnostics))

    if output_format == "text":
        for index, (_tool, tool_meta, diagnostics) in enumerate(entries):
            if index > 0:
                print("")
            _print_tool_detail_text(tool_meta, diagnostics)
    elif output_format == "json":
        if len(entries) == 1:
            _, tool_meta, diagnostics = entries[0]
            _print_json({"command": tool_meta, "diagnostics": diagnostics})
        else:
            _print_json(
                {"commands": [{"command": tool_meta, "diagnostics": diagnostics} for _tool, tool_meta, diagnostics in entries]}
            )
    else:
        for _tool, tool_meta, diagnostics in entries:
            _print_jsonl_line({"kind": "command", **tool_meta})
            for diagnostic in diagnostics:
                record = {"kind": "diagnostic", **diagnostic}
                _print_jsonl_line(record)
    return 0


def _print_tool_detail_text(
    tool_meta: dict[str, typing.Any],
    diagnostics: list[dict[str, typing.Any]],
) -> None:
    for key in (
        "command",
        "type",
        "status",
        "returncode",
        "files",
        "elapsed",
        "started_at",
        "finished_at",
        "launch_boundary_at",
        "diagnostics",
    ):
        if key in tool_meta and tool_meta[key] is not None:
            print(f"{key}: {tool_meta[key]}")
    if "fix_stage" in tool_meta:
        if tool_meta.get("elapsed") is None:
            print("elapsed: not measured")
        print(f"fix_stage: {json.dumps(tool_meta['fix_stage'], ensure_ascii=False)}")
    if "pytest_executions" in tool_meta:
        print(f"pytest_executions: {json.dumps(tool_meta['pytest_executions'], ensure_ascii=False)}")
    hint_urls = tool_meta.get("hint_urls")
    if isinstance(hint_urls, dict) and hint_urls:
        print("hint_urls:")
        for rule, url in hint_urls.items():
            print(f"  {rule}: {url}")
    hints = tool_meta.get("hints")
    if isinstance(hints, dict) and hints:
        print("hints:")
        for key, value in hints.items():
            print(f"  {key}: {value}")
    print("")
    print("diagnostics:")
    if not diagnostics:
        print("  (none)")
        return
    for diagnostic in diagnostics:
        file_part = diagnostic.get("file") or "-"
        print(f"  {file_part}")
        messages = diagnostic.get("messages") or []
        for message in messages:
            print(f"    {_format_message_line(file_part, message)}")


def _format_message_line(file_part: str, message: dict[str, typing.Any]) -> str:
    line = message.get("line")
    col = message.get("col")
    location = file_part
    if line is not None:
        location = f"{location}:{line}"
        if col is not None:
            location = f"{location}:{col}"
    severity = message.get("severity")
    rule = message.get("rule")
    msg = message.get("msg") or ""
    parts = [location]
    if severity:
        parts.append(f"[{severity}]")
    if rule:
        parts.append(f"({rule})")
    parts.append(msg)
    return " ".join(parts)


def _show_tool_output(
    store: pyfltr.state.archive.ArchiveStore,
    run_id: str,
    tool: str,
    output_format: str,
) -> int:
    try:
        output = store.read_tool_output(run_id, tool)
    except FileNotFoundError:
        sys.stderr.write(
            f"エラー: {pyfltr.state.runs.format_tool_result_missing(run_id, tool, show_run=f'`pyfltr show-run {run_id}`')}\n"
        )
        return 1
    except (OSError, UnicodeDecodeError) as e:
        message = pyfltr.state.runs.format_tool_result_unreadable(run_id, tool, e, run="`pyfltr run`")
        sys.stderr.write(f"エラー: {message}\n")
        return 1
    if output_format == "text":
        sys.stdout.write(output)
        if output and not output.endswith("\n"):
            sys.stdout.write("\n")
        sys.stdout.flush()
    elif output_format == "json":
        _print_json({"command": tool, "output": output})
    else:
        _print_jsonl_line({"kind": "output", "command": tool, "content": output})
    return 0


def _print_json(obj: dict[str, typing.Any]) -> None:
    pyfltr.output.auxiliary.print_json(obj, indent=2)


def _print_jsonl_line(obj: dict[str, typing.Any]) -> None:
    pyfltr.output.auxiliary.print_json(obj, compact=True)


@contextlib.contextmanager
def _stdout_owned(output_format: str) -> typing.Generator[None, None, None]:
    if output_format not in ("json", "jsonl"):
        yield
        return
    root = logging.getLogger()
    saved_handlers = root.handlers[:]
    saved_level = root.level
    root.handlers.clear()
    root.setLevel(logging.CRITICAL + 1)
    try:
        yield
    finally:
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)
