from __future__ import annotations

import argparse
import contextlib
import pathlib
import sys
import typing

import pyfltr.cli.grep_replace_common
import pyfltr.cli.output_format
import pyfltr.config.config
import pyfltr.grep_.adaptive
import pyfltr.grep_.jsonl_records
import pyfltr.grep_.matcher
import pyfltr.grep_.operations
import pyfltr.grep_.text_render
import pyfltr.output.logging_
import pyfltr.paths
import pyfltr.warnings_


class _PatternOrPath(argparse.Action):
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: typing.Any,
        option_string: str | None = None,
    ) -> None:
        if values is not None and (namespace.regexp or namespace.file is not None):
            namespace.paths = [pathlib.Path(values)]
        else:
            namespace.pattern = values


def register_subparsers(subparsers: typing.Any) -> None:
    parser = subparsers.add_parser(
        "grep",
        help="ignore 設定に従い、正規表現に一致する行を検索する。",
    )
    parser.add_argument(
        "pattern",
        nargs="?",
        action=_PatternOrPath,
        help="検索パターン（正規表現）。-e または -f を先に書くと位置引数はすべて検索先。条件を追加するには pattern を先に書く。",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        action="extend",
        type=pathlib.Path,
        help="検索対象のファイルまたはディレクトリ（既定: カレントディレクトリ）。",
    )

    parser.add_argument(
        "-e",
        "--regexp",
        action="append",
        default=[],
        metavar="PATTERN",
        help="検索パターン（複数指定可、OR検索）。",
    )
    parser.add_argument(
        "-f",
        "--file",
        type=pathlib.Path,
        default=None,
        metavar="PATH",
        help="検索パターンを1行1パターンで記述したファイルを読み込む。",
    )
    parser.add_argument("-F", "--fixed-strings", action="store_true", help="パターンを固定文字列として扱う。")
    parser.add_argument("-i", "--ignore-case", action="store_true", help="大文字小文字を区別しない。")
    parser.add_argument(
        "-S",
        "--smart-case",
        action="store_true",
        help="パターンに大文字を含まない場合のみ大文字小文字を区別しない（ripgrep流儀）。",
    )
    parser.add_argument("-w", "--word-regexp", action="store_true", help="単語境界で囲まれたマッチのみ採用する。")
    parser.add_argument("-x", "--line-regexp", action="store_true", help="行全体に一致したマッチのみ採用する。")
    parser.add_argument(
        "-U",
        "--multiline",
        action="store_true",
        help="マルチラインマッチを有効化する（`.`が改行に一致、`^`/`$`が行単位で評価）。",
    )

    parser.add_argument("-A", "--after-context", type=int, default=0, metavar="N", help="マッチ行の後ろN行を出力する。")
    parser.add_argument("-B", "--before-context", type=int, default=0, metavar="N", help="マッチ行の前N行を出力する。")
    parser.add_argument(
        "-C",
        "--context",
        type=int,
        default=None,
        metavar="N",
        help="マッチ行の前後N行を出力する（`-A`/`-B`を一括指定）。",
    )
    parser.add_argument("-m", "--max-count", type=int, default=None, metavar="N", help="ファイル単位の最大マッチ件数。")
    parser.add_argument(
        "--max-total",
        type=int,
        default=None,
        metavar="N",
        help="全体での最大マッチ件数（pyfltr独自）。`--files-without-match`とは併用できない。",
    )
    parser.add_argument(
        "--max-preview-chars",
        type=int,
        default=None,
        metavar="N",
        help="返却する本文1件あたりの文字数上限（0で無制限）。",
    )
    parser.add_argument(
        "--auto-summary",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="検索結果が大きい場合にファイル単位の混在表示などへ自動縮約する。",
    )

    parser.add_argument(
        "--type",
        action="append",
        default=[],
        metavar="TYPE",
        help="特定言語タイプのファイルのみ対象化する（python/rust/ts/js/md/json/toml/yaml/shell）。",
    )
    parser.add_argument("-g", "--glob", action="append", default=[], metavar="PAT", help="globパターンで対象を限定する。")
    parser.add_argument("--encoding", default="utf-8", help="ファイル読み込み時のエンコーディング（既定: utf-8）。")
    parser.add_argument(
        "--max-filesize",
        type=int,
        default=None,
        metavar="BYTES",
        help="走査対象ファイルサイズの上限（バイト単位）。",
    )
    parser.add_argument(
        "-l",
        "--files-with-matches",
        action="store_true",
        help="マッチ件数1以上のファイルパスのみ列挙する。",
    )
    parser.add_argument("-c", "--count", action="store_true", help="ファイルごとのマッチ件数のみ出力する。")
    parser.add_argument(
        "--count-matches",
        action="store_true",
        help="`--count`と同等（互換のため受理）。",
    )
    parser.add_argument(
        "--files-without-match",
        action="store_true",
        help="マッチが1件も無いファイルパスを列挙する。",
    )

    pyfltr.cli.grep_replace_common.add_common_output_args(parser)


def execute_grep(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    pyfltr.warnings_.clear()
    resolution = pyfltr.cli.grep_replace_common.setup_output(parser, args)
    output_format = resolution.format
    warning_scope = pyfltr.warnings_.defer_stderr() if output_format == "jsonl" else contextlib.nullcontext()
    with warning_scope:
        status = _execute_grep(parser, args, resolution=resolution)
        return status if pyfltr.cli.grep_replace_common.finish_jsonl() else 1


def _execute_grep(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    *,
    resolution: pyfltr.cli.output_format.OutputFormatResolution,
) -> int:
    output_format = resolution.format

    patterns = _collect_patterns(parser, args)
    if not patterns:
        parser.error("パターンが指定されていません。位置引数または `-e` / `-f` を使ってください。")

    conflict = pyfltr.grep_.operations.files_without_match_conflict(
        args.max_total, summary_option="`--files-without-match`", limit_option="`--max-total`"
    )
    if args.files_without_match and conflict is not None:
        parser.error(conflict)

    summary_only_mode = args.files_with_matches or args.count or args.count_matches or args.files_without_match
    request = pyfltr.grep_.operations.GrepRequest(
        patterns=patterns,
        summary_only=summary_only_mode,
        max_count=args.max_count,
        max_total=args.max_total,
        max_preview_chars=args.max_preview_chars,
        auto_summary=(
            pyfltr.cli.output_format.detect_agent_indicator() is not None if args.auto_summary is None else args.auto_summary
        ),
        output_format=typing.cast(pyfltr.grep_.adaptive.OutputFormat, output_format),
        **pyfltr.cli.grep_replace_common.pattern_arguments(args),
    )

    def open_output() -> None:
        if output_format == "jsonl":
            pyfltr.cli.grep_replace_common.open_jsonl(parser, args)

    try:
        result = pyfltr.grep_.operations.execute_grep(request, on_start=open_output)
    except pyfltr.grep_.operations.TargetConfigError as exc:
        sys.stderr.write(f"{pyfltr.config.config.format_config_error(exc, retry='`pyfltr grep`')}\n")
        return 1
    except pyfltr.grep_.operations.EncodingError as exc:
        sys.stderr.write(f"エラー: {exc.describe(option='`--encoding`')}\n")
        return 1
    except pyfltr.grep_.matcher.PatternError as exc:
        message = exc.describe_grep(pattern=args.pattern, extra=args.regexp)
        parser.exit(2, f"{parser.prog}: error: {message}\n")
    except ValueError as exc:
        parser.error(str(exc))
    expanded = result.expanded
    per_file_counts = result.per_file_counts
    total_matches = result.total_matches
    has_results = bool(result.files_without_match) if args.files_without_match else total_matches > 0
    exit_code = 0 if has_results else 1
    selection = result.selection
    output_mode = "summary_only" if summary_only_mode else selection.output_mode
    files_scanned = len(expanded)
    files_with_matches = len(per_file_counts)
    pattern_repr = "|".join(patterns) if len(patterns) > 1 else patterns[0]

    if output_format == "jsonl":
        pyfltr.grep_.jsonl_records.emit_grep_header(
            pattern=pattern_repr,
            files=files_scanned,
            format_source=resolution.source,
            output_mode=output_mode,
        )

    if summary_only_mode:
        _emit_summary_only(
            output_format,
            args=args,
            per_file_counts=per_file_counts,
            files_without_match=result.files_without_match,
        )
    elif output_format == "jsonl":
        pyfltr.grep_.jsonl_records.emit_records(pyfltr.grep_.adaptive.jsonl_result_records(selection))
    elif output_format == "text":
        with pyfltr.output.logging_.text_output_lock:
            for line in pyfltr.grep_.adaptive.text_result_lines(selection):
                pyfltr.output.logging_.text_logger.info(line)

    guidance = _build_grep_guidance(total_matches, output_mode=output_mode)

    fully_excluded = pyfltr.warnings_.filtered_direct_files(reason="excluded")
    missing_targets = pyfltr.warnings_.filtered_direct_files(reason="missing")

    if output_format == "jsonl":
        warning_entries = pyfltr.warnings_.collected_warnings()
        for warning_entry in warning_entries:
            pyfltr.grep_.jsonl_records.emit_warning(warning_entry)
            if args.output_file is None:
                pyfltr.warnings_.mark_delivered([warning_entry])
        adaptive_summary: dict[str, typing.Any] = (
            {}
            if summary_only_mode
            else {
                "files_with_matches": files_with_matches,
                "returned_matches": selection.returned_matches,
                "omitted_matches": selection.omitted_matches,
                "omitted_files": selection.omitted_files,
            }
        )
        pyfltr.grep_.jsonl_records.emit_grep_summary(
            total_matches=total_matches,
            files_scanned=files_scanned,
            exit_code=exit_code,
            guidance=guidance if total_matches > 0 else None,
            fully_excluded_files=fully_excluded,
            missing_targets=missing_targets,
            warning_count=len(warning_entries),
            output_mode=output_mode,
            **adaptive_summary,
        )
        if args.output_file is not None:
            if not pyfltr.cli.grep_replace_common.finish_jsonl():
                return 1
            pyfltr.warnings_.mark_delivered(warning_entries)
    elif output_format == "json":
        summary: dict[str, typing.Any] = {
            "total_matches": total_matches,
            "files_scanned": files_scanned,
            "files_with_matches": files_with_matches,
        }
        if not summary_only_mode:
            summary.update(
                returned_matches=selection.returned_matches,
                omitted_matches=selection.omitted_matches,
                omitted_files=selection.omitted_files,
                output_mode=selection.output_mode,
            )
        if total_matches > 0 and guidance:
            summary["guidance"] = guidance
        if fully_excluded:
            summary["fully_excluded_files"] = fully_excluded
        if missing_targets:
            summary["missing_targets"] = missing_targets
        if summary_only_mode:
            payload = _build_summary_only_json(
                args=args, per_file_counts=per_file_counts, files_without_match=result.files_without_match
            )
            payload["summary"] = summary
        else:
            payload = {
                "matches": selection.matches,
                "file_results": selection.file_results,
                "output_mode": selection.output_mode,
                "summary": summary,
            }
        if not pyfltr.cli.grep_replace_common.print_result_json(payload, args.output_file):
            return 1
    else:
        pyfltr.grep_.text_render.render_filtered_sections(
            warnings=pyfltr.warnings_.collected_warnings(),
            missing_targets=missing_targets,
            fully_excluded_files=fully_excluded,
        )
        if not summary_only_mode:
            pyfltr.grep_.text_render.render_grep_summary(
                total_matches=total_matches,
                files_with_matches=files_with_matches,
                files_scanned=files_scanned,
            )
        if total_matches > 0:
            pyfltr.grep_.text_render.render_grep_guidance(guidance)

    # ripgrep互換でマッチ0件はexit 1とする
    return exit_code


def _collect_patterns(parser: argparse.ArgumentParser, args: argparse.Namespace) -> list[str]:
    patterns: list[str] = []
    if args.pattern is not None:
        patterns.append(args.pattern)
    patterns.extend(args.regexp)
    if args.file is not None:
        try:
            patterns.extend(pyfltr.grep_.matcher.read_pattern_file(args.file))
        except UnicodeDecodeError as exc:
            parser.exit(
                2, f"エラー: パターンファイルを読み込めません: {args.file}: {exc}。UTF-8で保存して再実行してください。\n"
            )
        except OSError as exc:
            parser.exit(
                2,
                f"エラー: パターンファイルを読み込めません: {args.file}: {exc.strerror or exc}。パスと読み取り権限を確認してください。\n",
            )
    return patterns


def _build_grep_guidance(total_matches: int, *, output_mode: str) -> list[str]:
    if total_matches <= 0 or output_mode == "summary_only":
        return []
    if output_mode != "full":
        return [
            "Narrow the search by file path, --glob, or --type to inspect omitted matches.",
            "Use --no-auto-summary to return every match in the selected search range.",
        ]
    return [
        "Use 'pyfltr replace <pattern> <replacement> [paths...]' with the same arguments to apply replacements.",
        "Use --dry-run to preview, or --from-grep=<jsonl-file> to limit replacement to files emitted by this grep.",
    ]


def _build_summary_only_json(
    *,
    args: argparse.Namespace,
    per_file_counts: dict[pathlib.Path, int],
    files_without_match: list[pathlib.Path],
) -> dict[str, typing.Any]:
    if args.files_without_match:
        return {
            "summary_only_mode": "files-without-match",
            "files": [pyfltr.paths.normalize_separators(p) for p in files_without_match],
        }
    if args.files_with_matches:
        return {
            "summary_only_mode": "files-with-matches",
            "files": [pyfltr.paths.normalize_separators(p) for p in per_file_counts],
        }
    return {
        "summary_only_mode": "count",
        "counts": [{"file": pyfltr.paths.normalize_separators(p), "count": c} for p, c in per_file_counts.items()],
    }


def _emit_summary_only(
    output_format: str,
    *,
    args: argparse.Namespace,
    per_file_counts: dict[pathlib.Path, int],
    files_without_match: list[pathlib.Path],
) -> None:
    if args.files_without_match:
        if output_format == "text":
            with pyfltr.output.logging_.text_output_lock:
                for path in files_without_match:
                    pyfltr.output.logging_.text_logger.info(pyfltr.paths.normalize_separators(path))
        elif output_format == "jsonl":
            for path in files_without_match:
                pyfltr.grep_.jsonl_records.emit_file_without_match(path)
        return

    if args.files_with_matches:
        if output_format == "text":
            with pyfltr.output.logging_.text_output_lock:
                for path in per_file_counts:
                    pyfltr.output.logging_.text_logger.info(pyfltr.paths.normalize_separators(path))
        elif output_format == "jsonl":
            for path, count in per_file_counts.items():
                pyfltr.grep_.jsonl_records.emit_file_with_matches(path, count)
        return

    if args.count or args.count_matches:
        if output_format == "text":
            with pyfltr.output.logging_.text_output_lock:
                for path, count in per_file_counts.items():
                    pyfltr.output.logging_.text_logger.info(f"{pyfltr.paths.normalize_separators(path)}:{count}")
        elif output_format == "jsonl":
            for path, count in per_file_counts.items():
                pyfltr.grep_.jsonl_records.emit_file_count(path, count)
