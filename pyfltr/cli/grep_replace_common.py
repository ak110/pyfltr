import argparse
import logging
import pathlib
import sys
import typing

import pyfltr.cli.output_format
import pyfltr.command.targets
import pyfltr.config.config
import pyfltr.config.model
import pyfltr.grep_.operations
import pyfltr.grep_.scanner
import pyfltr.output.auxiliary
import pyfltr.output.logging_
import pyfltr.warnings_

_RETRY_STEP = "出力先を直してから、同じコマンドを再実行してください。"


def target_request(args: argparse.Namespace) -> pyfltr.grep_.operations.TargetRequest:
    return pyfltr.grep_.operations.TargetRequest.from_paths(
        args.paths or [], args.type, args.glob, args.no_exclude, args.no_gitignore
    )


def pattern_arguments(args: argparse.Namespace) -> dict[str, typing.Any]:
    return {
        "targets": target_request(args),
        **pyfltr.grep_.operations.PatternOptions.arguments(
            (args.fixed_strings, args.ignore_case, args.smart_case, args.word_regexp, args.line_regexp, args.multiline),
            (args.before_context, args.after_context, args.context),
            args.encoding,
            args.max_filesize,
        ),
    }


def add_common_output_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--no-exclude",
        action="store_true",
        help="exclude / extend-exclude による除外を無効化する。",
    )
    parser.add_argument(
        "--no-gitignore",
        action="store_true",
        help=".gitignore による除外を無効化する。",
    )
    parser.add_argument(
        "--output-format",
        choices=pyfltr.output.auxiliary.OUTPUT_FORMATS,
        default=None,
        help=(
            "出力形式を指定する（text / json / jsonl、既定: text）。"
            f"未指定時は環境変数 {pyfltr.cli.output_format.OUTPUT_FORMAT_ENV} を採用し、"
            f"{' / '.join(pyfltr.cli.output_format.AGENT_INDICATOR_ENVS)} のいずれかが設定されていれば jsonl を採用する。"
        ),
    )
    parser.add_argument(
        "--output-file",
        type=pathlib.Path,
        default=None,
        help="JSONL / json出力先ファイル。未指定時は stdout に出力する。",
    )


def setup_output(parser: argparse.ArgumentParser, args: argparse.Namespace) -> pyfltr.cli.output_format.OutputFormatResolution:
    resolution = pyfltr.cli.output_format.resolve_output_format(
        parser,
        args.output_format,
        valid_values=pyfltr.output.auxiliary.VALID_OUTPUT_FORMATS,
        ai_agent_default="jsonl",
    )
    output_format = resolution.format

    if output_format == "text":
        pyfltr.output.logging_.configure_text_output(sys.stdout)
    else:
        pyfltr.output.logging_.configure_text_output(sys.stderr, level=logging.WARNING)

    if output_format == "jsonl" and args.subcommand == "replace" and (args.list_history or args.show_history is not None):
        open_jsonl(parser, args)
    else:
        pyfltr.output.logging_.configure_structured_output(None)

    return resolution


def open_jsonl(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    try:
        pyfltr.output.logging_.configure_structured_output(
            args.output_file or sys.stdout, stop_on_broken_pipe=args.subcommand == "grep"
        )
    except OSError as exc:
        if args.output_file is None:
            raise
        error = pyfltr.output.auxiliary.OutputFileError(args.output_file, exc)
        unchanged = "ファイルは変更していません。" if args.subcommand == "replace" else ""
        parser.exit(1, f"エラー: {error}\n{unchanged}{_RETRY_STEP}\n")


def finish_jsonl(*, next_step: str | None = None) -> bool:
    error = pyfltr.output.logging_.finish_output_file()
    if error is not None:
        sys.stderr.write(f"エラー: {error}\n{next_step or _RETRY_STEP}\n")
        return False
    return True


def print_result_json(
    payload: dict[str, typing.Any],
    output_file: pathlib.Path | None,
    *,
    next_step: str | None = None,
) -> bool:
    warnings = [
        {"source": entry["source"], "msg": entry["message"], "hint": entry["hint"]}
        for entry in pyfltr.warnings_.collected_warnings()
    ]
    if warnings:
        payload["warnings"] = warnings
        if "summary" in payload:
            payload["summary"]["warnings"] = len(warnings)
    return print_json(payload, output_file, next_step=next_step)


def print_json(
    payload: dict[str, typing.Any],
    output_file: pathlib.Path | None,
    *,
    next_step: str | None = None,
) -> bool:
    try:
        pyfltr.output.auxiliary.print_json(payload, output_file, indent=2)
    except pyfltr.output.auxiliary.OutputFileError as exc:
        sys.stderr.write(f"エラー: {exc}\n{next_step or _RETRY_STEP}\n")
        return False
    return True
