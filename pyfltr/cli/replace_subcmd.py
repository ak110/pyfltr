from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
import pathlib
import sys
import typing

import pyfltr.cli.grep_replace_common
import pyfltr.cli.output_format
import pyfltr.config.config
import pyfltr.grep_.history
import pyfltr.grep_.jsonl_records
import pyfltr.grep_.matcher
import pyfltr.grep_.operations
import pyfltr.grep_.replacer
import pyfltr.grep_.scanner
import pyfltr.grep_.text_render
import pyfltr.output.auxiliary
import pyfltr.output.logging_
import pyfltr.paths
import pyfltr.warnings_


def register_subparsers(subparsers: typing.Any) -> None:
    parser = subparsers.add_parser(
        "replace",
        help="<pattern> <replacement> [paths...] grepと同じ引数体系で正規表現置換を実行する（履歴保存・undo対応）。",
    )
    parser.add_argument(
        "pattern",
        nargs="?",
        default=None,
        help="検索パターン（正規表現）。`--undo` / `--list-history` / `--show-history`時は置換パターンを指定しない。",
    )
    parser.add_argument(
        "replacement",
        nargs="?",
        default=None,
        help="置換式（`re.sub`互換、`\\1`/`\\g<name>`参照可）。",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=pathlib.Path,
        help="対象のファイルまたはディレクトリ（既定: カレントディレクトリ）。",
    )

    parser.add_argument("-F", "--fixed-strings", action="store_true", help="パターンを固定文字列として扱う。")
    parser.add_argument("-i", "--ignore-case", action="store_true", help="大文字小文字を区別しない。")
    parser.add_argument(
        "-S",
        "--smart-case",
        action="store_true",
        help="パターンに大文字を含まない場合のみ大文字小文字を区別しない。",
    )
    parser.add_argument("-w", "--word-regexp", action="store_true", help="単語境界で囲まれたマッチのみ採用する。")
    parser.add_argument("-x", "--line-regexp", action="store_true", help="行全体に一致したマッチのみ採用する。")
    parser.add_argument("-U", "--multiline", action="store_true", help="マルチラインマッチを有効化する。")
    parser.add_argument(
        "--within",
        default=None,
        metavar="ANCHOR",
        help="アンカー正規表現にマッチした行とその前後（`-A`/`-B`/`-C`）で定まる領域内のみ置換する。",
    )
    parser.add_argument(
        "-A", "--after-context", type=int, default=None, metavar="N", help="`--within`領域のアンカー行の後ろN行を含める。"
    )
    parser.add_argument(
        "-B", "--before-context", type=int, default=None, metavar="N", help="`--within`領域のアンカー行の前N行を含める。"
    )
    parser.add_argument(
        "-C",
        "--context",
        type=int,
        default=None,
        metavar="N",
        help="`--within`領域のアンカー行の前後N行を含める（`-A`/`-B`を一括指定）。",
    )
    parser.add_argument(
        "--type",
        action="append",
        default=[],
        metavar="TYPE",
        help="特定言語タイプのファイルのみ対象化する。",
    )
    parser.add_argument("-g", "--glob", action="append", default=[], metavar="PAT", help="globパターンで対象を限定する。")
    parser.add_argument("--encoding", default=None, help="ファイル読み込み・書き込み時のエンコーディング。")
    parser.add_argument(
        "--max-filesize",
        type=int,
        default=None,
        metavar="BYTES",
        help="走査対象ファイルサイズの上限（バイト単位）。",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="ファイル書き込みをスキップして変更内容のみを出力する。",
    )
    parser.add_argument(
        "--show-changes",
        action="store_true",
        help="各置換箇所の変更前後の行を併せて表示する。",
    )
    parser.add_argument(
        "--exclude-file",
        action="append",
        default=[],
        metavar="PATH",
        help="置換対象から除外するファイルパス（複数指定可）。",
    )
    parser.add_argument(
        "--from-grep",
        type=pathlib.Path,
        default=None,
        metavar="PATH",
        help="grep出力JSONLを読み込み、`kind=match`のファイル集合に対象を限定する。",
    )
    parser.add_argument(
        "--undo",
        action="store_true",
        help="保存済み履歴IDを指定してreplaceを取り消す。`pattern`位置に履歴IDを渡す。",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="`--undo`時、対象ファイルが手動編集されていても強制復元する。",
    )
    parser.add_argument(
        "--list-history",
        action="store_true",
        help="保存済みreplace履歴の一覧を表示する。",
    )
    parser.add_argument(
        "--show-history",
        default=None,
        metavar="ID",
        help="指定replace_idの詳細（meta + ファイル一覧）を表示する。",
    )

    pyfltr.cli.grep_replace_common.add_common_output_args(parser)


def _check_mode(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    modes = [
        name
        for name, active in (
            ("--undo", args.undo),
            ("--list-history", args.list_history),
            ("--show-history", args.show_history is not None),
        )
        if active
    ]
    if len(modes) > 1:
        parser.exit(2, f"エラー: {' と '.join(modes)} は併用できません。操作を1つだけ指定してください。\n")
    if args.force and not args.undo:
        parser.exit(2, "エラー: `--force` は取り消し専用です。`--force` を外してください。\n")
    if not modes:
        args.before_context = args.before_context or 0
        args.after_context = args.after_context or 0
        if args.encoding is None:
            args.encoding = "utf-8"
        return
    mode = modes[0]

    def incompatible(argument: str) -> typing.NoReturn:
        if args.undo:
            hint = (
                "取り消しの試行や対象の限定には対応していません。"
                f"置換式と対象ファイルは `pyfltr replace --show-history {args.pattern or '<ID>'}` で確認してください。"
            )
        else:
            hint = f"{argument}を外してください。"
        parser.exit(2, f"エラー: `{mode}` と{argument}は併用できません。{hint}\n")

    if args.replacement is not None or args.paths or (not args.undo and args.pattern is not None):
        incompatible("通常置換の位置引数（置換パターン・置換式・対象パス）")
    for name in (
        "dry_run",
        "show_changes",
        "fixed_strings",
        "ignore_case",
        "smart_case",
        "word_regexp",
        "line_regexp",
        "multiline",
        "type",
        "glob",
        "exclude_file",
        "no_exclude",
        "no_gitignore",
        "within",
        "after_context",
        "before_context",
        "context",
        "encoding",
        "max_filesize",
        "from_grep",
    ):
        value = getattr(args, name)
        if value is not None and value is not False and value != []:
            option = "--" + name.replace("_", "-")
            incompatible(f"`{option}`")


def execute_replace(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    pyfltr.warnings_.clear()
    _check_mode(parser, args)
    resolution = pyfltr.cli.grep_replace_common.setup_output(parser, args)
    output_format = resolution.format
    warning_scope = pyfltr.warnings_.defer_stderr() if output_format == "jsonl" else contextlib.nullcontext()
    with warning_scope:
        status = _execute_replace(parser, args, resolution=resolution)
        return status if pyfltr.cli.grep_replace_common.finish_jsonl() else 1


def _prepare_output(
    parser: argparse.ArgumentParser, args: argparse.Namespace, output_format: str, paths: list[pathlib.Path]
) -> None:
    destination: pathlib.Path | None = args.output_file
    if destination is not None and output_format != "text":
        try:
            if ".." in destination.parts:
                destination.parent.mkdir(parents=True, exist_ok=True)
            output_path = pathlib.Path(os.path.abspath(destination)) if output_format == "jsonl" else destination
            overlaps = _output_overlaps(parser, output_path, paths, undo=args.undo)
        except OSError as exc:
            error = pyfltr.output.auxiliary.OutputFileError(destination, exc)
            parser.exit(1, f"エラー: {error}\nファイルは変更していません。出力先を直してから再実行してください。\n")
        if overlaps:
            parser.exit(1, f"エラー: {destination} は操作の対象です。`--output-file`には別のファイルを指定してください。\n")
    if output_format == "jsonl":
        pyfltr.cli.grep_replace_common.open_jsonl(parser, args)


def _output_overlaps(
    parser: argparse.ArgumentParser, destination: pathlib.Path, paths: list[pathlib.Path], *, undo: bool
) -> bool:
    try:
        stat = destination.stat()
    except (FileNotFoundError, NotADirectoryError):
        if not undo:
            return False
        resolved = pathlib.Path(os.path.realpath(destination))
        return any(pathlib.Path(os.path.realpath(path)) == resolved for path in paths)
    for path in paths:
        try:
            if os.path.samestat(stat, path.stat()):
                return True
        except FileNotFoundError:
            continue
        except OSError as exc:
            parser.exit(
                1,
                f"エラー: 操作対象 {path} を確認できません（{exc.strerror}）。ファイルは変更していません。"
                "対象のパスとアクセス権を確認してから再実行してください。\n",
            )
    return False


def _execute_replace(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    *,
    resolution: pyfltr.cli.output_format.OutputFormatResolution,
) -> int:
    output_format = resolution.format

    if args.list_history:
        return _execute_list_history(parser, args, output_format)
    if args.show_history is not None:
        return _execute_show_history(parser, args, output_format)
    if args.undo:
        return _execute_undo(parser, args, output_format)

    if args.pattern is None or args.replacement is None:
        parser.error("`pattern`と`replacement`の両方を指定してください。")

    if args.within is None and (args.after_context or args.before_context or args.context is not None):
        parser.error("`-A`/`-B`/`-C` は `--within` と併用してください。")
    if args.within is not None and args.multiline:
        parser.error("`--within` と `-U/--multiline` は併用できません。どちらか一方を外してください。")

    def emit_header(paths: list[pathlib.Path]) -> None:
        _prepare_output(parser, args, output_format, paths)
        if output_format == "jsonl":
            pyfltr.grep_.jsonl_records.emit_replace_header(
                pattern=args.pattern,
                replacement=args.replacement,
                files=len(paths),
                dry_run=args.dry_run,
                format_source=resolution.source,
            )
            pyfltr.output.logging_.check_output_file()

    request = pyfltr.grep_.operations.ReplaceRequest(
        pattern=args.pattern,
        replacement=args.replacement,
        dry_run=args.dry_run,
        within=args.within,
        exclude_files=[pathlib.Path(path) for path in args.exclude_file],
        from_grep=args.from_grep,
        **pyfltr.cli.grep_replace_common.pattern_arguments(args),
    )
    try:
        operation = pyfltr.grep_.operations.execute_replace(request, on_start=emit_header)
    except pyfltr.output.auxiliary.OutputFileError as exc:
        sys.stderr.write(f"エラー: {exc}\nファイルは変更していません。出力先を直してから再実行してください。\n")
        return 1
    except pyfltr.grep_.operations.TargetConfigError as exc:
        sys.stderr.write(f"{pyfltr.config.config.format_config_error(exc, retry='`pyfltr replace`')}\n")
        return 1
    except pyfltr.grep_.history.ReplaceFailure as exc:
        message = exc.describe(undo=f"`pyfltr replace --undo {exc.replace_id} --force`")
        sys.stderr.write(f"エラー: {message}\n")
        return 1
    except pyfltr.grep_.operations.EncodingError as exc:
        sys.stderr.write(f"エラー: {exc.describe(option='`--encoding`')}\n")
        return 1
    except pyfltr.grep_.operations.ReplacementExpressionError as exc:
        parser.error(str(exc))
    except pyfltr.grep_.matcher.PatternError as exc:
        message = exc.describe(literal_option="`-F`", source="`--within`" if exc.anchor else "検索パターン")
        parser.exit(2, f"{parser.prog}: error: {message}\n")
    except ValueError as exc:
        parser.exit(2, f"{parser.prog}: error: {exc}\n")
    dry_run = args.dry_run
    replace_id = operation.replace_id
    prepared = operation.prepared
    files_changed = 0
    total_replacements = 0
    json_records: list[dict[str, typing.Any]] = []

    for file, result in prepared:
        files_changed += 1
        total_replacements += result.count
        if output_format == "text":
            pyfltr.grep_.text_render.render_file_change(file=file, count=result.count, dry_run=dry_run)
            if args.show_changes:
                for record in result.records:
                    pyfltr.grep_.text_render.render_change_diff(record)
            continue
        entry: dict[str, typing.Any] = {
            "file": pyfltr.paths.normalize_separators(file),
            "count": result.count,
            "before_hash": pyfltr.grep_.replacer.compute_hash(result.before_content),
            "after_hash": pyfltr.grep_.replacer.compute_hash(result.after_content),
            "before_bytes_hash": hashlib.sha256(result.before_bytes).hexdigest(),
            "after_bytes_hash": hashlib.sha256(result.after_bytes).hexdigest(),
            "dry_run": dry_run,
        }
        if args.show_changes:
            entry["changes"] = [
                {
                    "line": r.line,
                    "col": r.col,
                    "before_line": r.before_line,
                    "after_line": r.after_line,
                }
                for r in result.records
            ]
        if output_format == "jsonl":
            pyfltr.grep_.jsonl_records.emit_file_change(entry)
        else:
            json_records.append(entry)

    guidance = _build_replace_guidance(replace_id=replace_id, files_changed=files_changed, dry_run=dry_run)
    exit_code = operation.exit_code

    fully_excluded = pyfltr.warnings_.filtered_direct_files(reason="excluded")
    missing_targets = pyfltr.warnings_.filtered_direct_files(reason="missing")
    next_step = _describe_unsaved_replace(replace_id, files_changed) if replace_id and files_changed else None

    if output_format == "jsonl":
        warning_entries = pyfltr.warnings_.collected_warnings()
        for warning_entry in warning_entries:
            pyfltr.grep_.jsonl_records.emit_warning(warning_entry)
        pyfltr.grep_.jsonl_records.emit_replace_summary(
            files_changed=files_changed,
            total_replacements=total_replacements,
            exit_code=exit_code,
            replace_id=replace_id,
            dry_run=dry_run,
            guidance=guidance if guidance else None,
            fully_excluded_files=fully_excluded,
            missing_targets=missing_targets,
            warning_count=len(warning_entries),
        )
        if not pyfltr.cli.grep_replace_common.finish_jsonl(next_step=next_step):
            return 1
        pyfltr.warnings_.mark_delivered(warning_entries)
    elif output_format == "json":
        replace_summary: dict[str, typing.Any] = {
            "files_changed": files_changed,
            "total_replacements": total_replacements,
            "dry_run": dry_run,
        }
        if replace_id is not None:
            replace_summary["replace_id"] = replace_id
        if guidance:
            replace_summary["guidance"] = guidance
        if fully_excluded:
            replace_summary["fully_excluded_files"] = fully_excluded
        if missing_targets:
            replace_summary["missing_targets"] = missing_targets
        payload: dict[str, typing.Any] = {
            "changes": json_records,
            "summary": replace_summary,
        }
        saved = pyfltr.cli.grep_replace_common.print_result_json(
            payload,
            args.output_file,
            next_step=next_step,
        )
        if not saved:
            return 1
    else:
        pyfltr.grep_.text_render.render_filtered_sections(
            warnings=pyfltr.warnings_.collected_warnings(),
            missing_targets=missing_targets,
            fully_excluded_files=fully_excluded,
        )
        pyfltr.grep_.text_render.render_replace_summary(
            files_changed=files_changed,
            total_replacements=total_replacements,
            dry_run=dry_run,
            replace_id=replace_id,
        )
        if guidance:
            pyfltr.grep_.text_render.render_replace_guidance(guidance)

    return exit_code


def _describe_unsaved_replace(replace_id: str, files_changed: int) -> str:
    return (
        f"置換は実行済みです（{files_changed}件のファイルを変更）。同じ置換を再実行しないでください。\n"
        f"変更したファイルは`pyfltr replace --show-history {replace_id}`で確認できます。\n"
        f"元に戻すには`pyfltr replace --undo {replace_id}`を実行してください。"
    )


def _build_replace_guidance(
    *,
    replace_id: str | None,
    files_changed: int,
    dry_run: bool,
) -> list[str]:
    if files_changed == 0:
        return []
    if dry_run:
        return ["Dry-run only; rerun without --dry-run to write changes."]
    if replace_id is None:
        return []
    return [
        f"Use 'pyfltr replace --undo {replace_id}' to revert this change.",
        "Use 'pyfltr replace --list-history' to inspect saved replace history.",
    ]


def _execute_list_history(parser: argparse.ArgumentParser, args: argparse.Namespace, output_format: str) -> int:
    store = pyfltr.grep_.history.ReplaceHistoryStore()
    entries = store.list_replaces()
    if output_format == "jsonl":
        pyfltr.cli.grep_replace_common.open_jsonl(parser, args)
        for entry in entries:
            pyfltr.grep_.jsonl_records.emit_replace_history(entry)
        return 0
    if output_format == "json":
        return 0 if pyfltr.cli.grep_replace_common.print_json({"history": entries}, args.output_file) else 1
    if not entries:
        with pyfltr.output.logging_.text_output_lock:
            pyfltr.output.logging_.text_logger.info("(no replace history)")
        return 0
    with pyfltr.output.logging_.text_output_lock:
        for entry in entries:
            pyfltr.output.logging_.text_logger.info(
                f"{entry.get('replace_id')}\t{entry.get('saved_at')}\tfiles={len(entry.get('files') or [])}"
            )
    return 0


def _history_error(store: pyfltr.grep_.history.ReplaceHistoryStore, replace_id: str, exc: Exception) -> int:
    if isinstance(exc, FileNotFoundError) and exc.args == (replace_id,):
        message = pyfltr.grep_.history.format_replace_id_not_found(replace_id, list_history="`pyfltr replace --list-history`")
    else:
        message = pyfltr.grep_.history.format_history_unreadable(store.history_root / replace_id, exc)
    sys.stderr.write(f"エラー: {message}\n")
    return 1


def _execute_show_history(parser: argparse.ArgumentParser, args: argparse.Namespace, output_format: str) -> int:
    replace_id = args.show_history
    store = pyfltr.grep_.history.ReplaceHistoryStore()
    try:
        meta = store.load_replace(replace_id)
    except (OSError, ValueError, LookupError) as exc:
        return _history_error(store, replace_id, exc)
    if output_format == "jsonl":
        pyfltr.cli.grep_replace_common.open_jsonl(parser, args)
        pyfltr.grep_.jsonl_records.emit_replace_history(meta)
        return 0
    if output_format == "json":
        return 0 if pyfltr.cli.grep_replace_common.print_json(meta, args.output_file) else 1
    with pyfltr.output.logging_.text_output_lock:
        pyfltr.output.logging_.text_logger.info(f"replace_id: {meta.get('replace_id')}")
        pyfltr.output.logging_.text_logger.info(f"saved_at: {meta.get('saved_at')}")
        cmd = meta.get("command") or {}
        pyfltr.output.logging_.text_logger.info(
            f"command: pattern={cmd.get('pattern')!r} replacement={cmd.get('replacement')!r}"
        )
        for file_entry in meta.get("files", []):
            pyfltr.output.logging_.text_logger.info(f"  {file_entry.get('file')} (records={file_entry.get('records_count')})")
    return 0


def _execute_undo(parser: argparse.ArgumentParser, args: argparse.Namespace, output_format: str) -> int:
    if args.pattern is None:
        parser.error("`--undo` 指定時は復元対象の replace_id を位置引数として渡してください。")
    replace_id = args.pattern
    store = pyfltr.grep_.history.ReplaceHistoryStore()
    try:
        result = store.undo_replace(
            replace_id, force=args.force, on_start=lambda paths: _prepare_output(parser, args, output_format, paths)
        )
    except pyfltr.grep_.history.ReplaceFailure as exc:
        sys.stderr.write(f"エラー: {exc.describe(undo=f'`pyfltr replace --undo {replace_id} --force`')}\n")
        return 1
    except (OSError, ValueError, LookupError) as exc:
        return _history_error(store, replace_id, exc)

    restored, skipped = result.restored, result.skipped
    exit_code = 1 if skipped else 0
    for warning in result.warnings:
        pyfltr.warnings_.emit_warning(
            source="replace-undo", message=warning, hint="`git diff`で復元後の内容と改行を確認してください。"
        )
    if skipped:
        notice = pyfltr.grep_.history.describe_undo_skipped(result, force="--force")
        pyfltr.warnings_.emit_warning(source="replace-undo", message=notice["message"], hint=notice["hint"])

    next_step = (
        "取り消しは中断し、ファイルは変更していません。警告に対処し、出力先も直してから再実行してください。"
        if skipped
        else f"取り消しは実行済みです（{len(restored)}件のファイルを復元）。"
        "同じ取り消しは再実行せず、復元したファイルの内容を確認してください。"
    )
    if output_format == "jsonl":
        warning_entries = pyfltr.warnings_.collected_warnings()
        for warning_entry in warning_entries:
            pyfltr.grep_.jsonl_records.emit_warning(warning_entry)
        pyfltr.grep_.jsonl_records.emit_replace_undo_summary(
            replace_id=replace_id,
            restored=restored,
            skipped=skipped,
            exit_code=exit_code,
        )
        if not pyfltr.cli.grep_replace_common.finish_jsonl(next_step=next_step):
            return 1
        pyfltr.warnings_.mark_delivered(warning_entries)
    elif output_format == "json":
        saved = pyfltr.cli.grep_replace_common.print_result_json(
            {
                "replace_id": replace_id,
                "restored": [pyfltr.paths.normalize_separators(p) for p in restored],
                "skipped": [pyfltr.paths.normalize_separators(p) for p in skipped],
                "exit": exit_code,
            },
            args.output_file,
            next_step=next_step,
        )
        if not saved:
            return 1
    else:
        pyfltr.grep_.text_render.render_undo_summary(
            replace_id=replace_id,
            restored=restored,
            skipped=skipped,
        )
    return exit_code
