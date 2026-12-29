from __future__ import annotations

import collections.abc
import dataclasses
import json
import pathlib
import re
import typing

import pyfltr.command.targets
import pyfltr.config.config
import pyfltr.config.model
import pyfltr.grep_.adaptive
import pyfltr.grep_.history
import pyfltr.grep_.jsonl_records
import pyfltr.grep_.matcher
import pyfltr.grep_.preview
import pyfltr.grep_.replacer
import pyfltr.grep_.scanner
import pyfltr.warnings_
from pyfltr.grep_.types import MatchRecord, ReplaceCommandMeta


class TargetConfigError(ValueError):
    pass


class ReplacementExpressionError(ValueError):
    pass


class EncodingError(ValueError):
    def __init__(self, message: str, *, alternative: str = "") -> None:
        super().__init__(message)
        self.alternative = alternative

    def describe(self, *, option: str) -> str:
        return f"{self}。{self.alternative}{option}に対象ファイルの文字コードを指定してください。"


@dataclasses.dataclass
class TargetRequest:
    paths: list[pathlib.Path]
    types: list[str] = dataclasses.field(default_factory=list)
    globs: list[str] = dataclasses.field(default_factory=list)
    no_exclude: bool = False
    no_gitignore: bool = False

    @classmethod
    def from_paths(
        cls,
        paths: typing.Sequence[str | pathlib.Path],
        types: list[str],
        globs: list[str],
        no_exclude: bool,
        no_gitignore: bool,
    ) -> typing.Self:
        return cls([pathlib.Path(path) for path in paths], types, globs, no_exclude, no_gitignore)


@dataclasses.dataclass(kw_only=True)
class PatternOptions:
    targets: TargetRequest
    fixed_strings: bool = False
    ignore_case: bool = False
    smart_case: bool = False
    word_regexp: bool = False
    line_regexp: bool = False
    multiline: bool = False
    before_context: int = 0
    after_context: int = 0
    context: int | None = None
    encoding: str = "utf-8"
    max_filesize: int | None = None

    @staticmethod
    def arguments(
        flags: tuple[bool, bool, bool, bool, bool, bool],
        context_widths: tuple[int, int, int | None],
        encoding: str,
        max_filesize: int | None,
    ) -> dict[str, typing.Any]:
        fixed_strings, ignore_case, smart_case, word_regexp, line_regexp, multiline = flags
        before_context, after_context, context = context_widths
        return {
            "fixed_strings": fixed_strings,
            "ignore_case": ignore_case,
            "smart_case": smart_case,
            "word_regexp": word_regexp,
            "line_regexp": line_regexp,
            "multiline": multiline,
            "before_context": before_context,
            "after_context": after_context,
            "context": context,
            "encoding": encoding,
            "max_filesize": max_filesize,
        }

    def compile(self, patterns: list[str], *, multiline: bool | None = None) -> re.Pattern[str]:
        return pyfltr.grep_.matcher.compile_pattern(
            patterns,
            fixed_strings=self.fixed_strings,
            ignore_case=self.ignore_case,
            smart_case=self.smart_case,
            word_regexp=self.word_regexp,
            line_regexp=self.line_regexp,
            multiline=self.multiline if multiline is None else multiline,
        )

    def context_widths(self) -> tuple[int, int]:
        before = self.before_context
        after = self.after_context
        if self.context is not None:
            before = self.context if before == 0 else before
            after = self.context if after == 0 else after
        return before, after


@dataclasses.dataclass(kw_only=True)
class GrepRequest(PatternOptions):
    patterns: list[str]
    summary_only: bool = False
    max_count: int | None = None
    max_total: int | None = None
    max_preview_chars: int | None = None
    auto_summary: bool = False
    output_format: pyfltr.grep_.adaptive.OutputFormat = "text"
    full_text_hint: str = "`--max-preview-chars=0`"


@dataclasses.dataclass
class GrepResult:
    expanded: list[pathlib.Path]
    per_file_counts: dict[pathlib.Path, int]
    total_matches: int
    selection: pyfltr.grep_.adaptive.Selection
    files_without_match: list[pathlib.Path]


def expand_targets(
    request: TargetRequest, *, on_config_loaded: collections.abc.Callable[[], None] | None = None
) -> tuple[pyfltr.config.model.Config, list[pathlib.Path]]:
    try:
        config = pyfltr.config.config.load_config()
    except (ValueError, OSError) as exc:
        raise TargetConfigError(f"設定エラー: {exc}") from exc
    if request.no_exclude:
        config.values["exclude"] = []
        config.values["extend-exclude"] = []
    if request.no_gitignore:
        config.values["respect-gitignore"] = False
    if on_config_loaded is not None:
        on_config_loaded()
    expanded = pyfltr.command.targets.expand_all_files(request.paths, config)
    expanded = pyfltr.grep_.scanner.filter_files_by_type(expanded, request.types)
    return config, pyfltr.grep_.scanner.filter_by_globs(expanded, request.globs)


def files_without_match_conflict(max_total: int | None, *, summary_option: str, limit_option: str) -> str | None:
    if max_total is None or max_total <= 0:
        return None
    return f"{summary_option} では {limit_option} に正の値を指定できません。{limit_option}を省略するか0を指定してください。"


def _check_encoding(encoding: str) -> None:
    try:
        "".encode(encoding)
    except LookupError as exc:
        raise EncodingError(f"文字コード {encoding!r} は使えません: {exc}") from exc


def _check_replacement(pattern: re.Pattern[str], replacement: str) -> None:
    try:
        pattern.sub(replacement, "")
    except (re.error, IndexError) as exc:
        raise ReplacementExpressionError(
            f"置換式が不正です: {exc}。検索パターンにあるグループの番号か名前を参照し、"
            "バックスラッシュ自体を書く場合は2つ重ねてください。"
        ) from exc


def execute_grep(request: GrepRequest, *, on_start: collections.abc.Callable[[], None] | None = None) -> GrepResult:
    _check_encoding(request.encoding)
    compiled = request.compile(request.patterns)
    before_ctx, after_ctx = request.context_widths()
    _config, expanded = expand_targets(request.targets, on_config_loaded=on_start)
    matches: list[MatchRecord] = []
    per_file_counts: dict[pathlib.Path, int] = {}
    skipped: set[pathlib.Path] = set()
    for record in pyfltr.grep_.scanner.scan_files(
        expanded,
        compiled,
        before_context=before_ctx,
        after_context=after_ctx,
        max_per_file=request.max_count or 0,
        max_total=request.max_total or 0,
        encoding=request.encoding,
        max_filesize=request.max_filesize,
        multiline=request.multiline,
        on_skip=skipped.add,
    ):
        if not isinstance(record, MatchRecord):
            continue
        matches.append(record)
        per_file_counts[record.file] = per_file_counts.get(record.file, 0) + 1
    total_matches = len(matches)

    preview_limit = (
        pyfltr.grep_.preview.DEFAULT_MAX_PREVIEW_CHARS if request.max_preview_chars is None else request.max_preview_chars
    )
    previews = (
        []
        if request.summary_only
        else [pyfltr.grep_.preview.build_match_preview(record, max_chars=preview_limit) for record in matches]
    )
    match_payloads = (
        []
        if request.summary_only
        else [
            pyfltr.grep_.jsonl_records.match_payload(record, preview) for record, preview in zip(matches, previews, strict=True)
        ]
    )
    if request.output_format == "text":
        for payload, record in zip(match_payloads, matches, strict=False):
            payload["end_line"] = record.end_line
    explicit_output_control = request.summary_only or any(
        value is not None for value in (request.max_count, request.max_total, request.max_preview_chars)
    )
    if request.auto_summary and not explicit_output_control:
        selection = pyfltr.grep_.adaptive.select_output(match_payloads, output_format=request.output_format)
    else:
        selection = pyfltr.grep_.adaptive.full_output(match_payloads)

    returned_payloads = list(selection.matches)
    for file_result in selection.file_results:
        returned_payloads.extend(typing.cast(list[dict[str, typing.Any]], file_result.get("matches", [])))
    truncated_matches = sum(bool(payload.get("truncated")) for payload in returned_payloads)

    if truncated_matches > 0:
        pyfltr.warnings_.emit_warning(
            source="grep",
            message=pyfltr.grep_.preview.build_truncation_warning(
                truncated_matches=truncated_matches,
                max_chars=preview_limit,
                full_text_hint=request.full_text_hint,
            ),
            hint=f"全文を取得する場合は {request.full_text_hint} を指定して再実行してください。",
        )

    files_without_match = [file for file in expanded if file not in per_file_counts and file not in skipped]
    return GrepResult(expanded, per_file_counts, total_matches, selection, files_without_match)


@dataclasses.dataclass(kw_only=True)
class ReplaceRequest(PatternOptions):
    pattern: str
    replacement: str
    dry_run: bool = False
    within: str | None = None
    exclude_files: list[pathlib.Path] = dataclasses.field(default_factory=list)
    from_grep: pathlib.Path | None = None


@dataclasses.dataclass
class ReplaceResult:
    replace_id: str | None
    files_count: int
    prepared: list[tuple[pathlib.Path, pyfltr.grep_.replacer.ReplacementResult]]
    read_failures: int

    @property
    def exit_code(self) -> int:
        return 1 if self.read_failures > 0 else 0


def execute_replace(
    request: ReplaceRequest,
    *,
    on_start: collections.abc.Callable[[list[pathlib.Path]], None] | None = None,
) -> ReplaceResult:
    _check_encoding(request.encoding)
    compiled = request.compile([request.pattern])
    _check_replacement(compiled, request.replacement)
    try:
        anchor = request.compile([request.within], multiline=False) if request.within is not None else None
    except pyfltr.grep_.matcher.PatternError as exc:
        raise pyfltr.grep_.matcher.PatternError(str(exc), anchor=True) from exc
    # 改行を明示したパターンは、`-U`がなくても行をまたぐ置換として使われる。 pyfltr: allow-comment
    whole_text = request.multiline or pyfltr.grep_.matcher.names_newline(request.pattern, fixed_strings=request.fixed_strings)
    before_ctx, after_ctx = request.context_widths()
    config, expanded = expand_targets(request.targets)
    excluded = {path.resolve() for path in request.exclude_files}
    if excluded:
        expanded = [path for path in expanded if path.resolve() not in excluded]
    if request.from_grep is not None:
        allowed = read_from_grep(request.from_grep)
        expanded = [path for path in expanded if path.resolve() in allowed]
    dry_run = request.dry_run
    if on_start is not None:
        on_start(expanded)
    file_changes: list[dict[str, typing.Any]] = []
    read_failures = 0
    prepared: list[tuple[pathlib.Path, pyfltr.grep_.replacer.ReplacementResult]] = []
    for file in expanded:
        if request.max_filesize is not None and request.max_filesize > 0:
            try:
                if file.stat().st_size > request.max_filesize:
                    continue
            except OSError:
                continue
        try:
            if anchor is not None:
                result = pyfltr.grep_.replacer.apply_block_replace_to_file(
                    file,
                    compiled,
                    request.replacement,
                    anchor,
                    before_context=before_ctx,
                    after_context=after_ctx,
                    encoding=request.encoding,
                    whole_text=whole_text,
                )
            else:
                result = pyfltr.grep_.replacer.apply_replace_to_file(
                    file,
                    compiled,
                    request.replacement,
                    encoding=request.encoding,
                    whole_text=whole_text,
                )
        except UnicodeDecodeError as exc:
            pyfltr.grep_.scanner.emit_read_failure_warning("replace", file, exc, encoding=request.encoding)
            continue
        except OSError as exc:
            pyfltr.grep_.scanner.emit_read_failure_warning("replace", file, exc, encoding=request.encoding)
            read_failures += 1
            continue
        except UnicodeEncodeError as exc:
            raise EncodingError(
                f"置換後の文字列 {exc.object[exc.start : exc.end]!r} を文字コード {exc.encoding} で表せないため、"
                f"どのファイルも変更せずに中止しました: {file}",
                alternative="置換式からその文字を除くか、",
            ) from exc
        if result.count == 0:
            continue
        prepared.append((file, result))
        if not dry_run:
            file_changes.append(
                {
                    "file": file,
                    "before_bytes": result.before_bytes,
                    "after_bytes": result.after_bytes,
                    "records": list(result.records),
                }
            )

    replace_id = None
    if file_changes:
        replace_id = pyfltr.grep_.history.generate_replace_id()
        meta = ReplaceCommandMeta(
            replace_id=replace_id,
            dry_run=False,
            fixed_strings=request.fixed_strings,
            pattern=request.pattern,
            replacement=request.replacement,
            encoding=request.encoding,
        )
        store = pyfltr.grep_.history.ReplaceHistoryStore()
        store.apply_replace(
            replace_id,
            command_meta=meta,
            file_changes=file_changes,
            policy=pyfltr.grep_.history.policy_from_config(config),
        )
    return ReplaceResult(replace_id, len(expanded), prepared, read_failures)


def read_from_grep(jsonl_path: pathlib.Path) -> set[pathlib.Path]:
    try:
        text = jsonl_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(
            f"--from-grep の読み込みに失敗しました: {jsonl_path}: {exc}。"
            "パスと読み取り権限を確認し、UTF-8のJSONLを指定してください。"
        ) from exc
    files: set[pathlib.Path] = set()
    # `splitlines()`は、JSONの文字列にそのまま入るU+2028などでも分ける。 pyfltr: allow-comment
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = record.get("kind")
        mode = record.get("output_mode", "full")
        summary_only = mode == "summary_only" or kind in ("file_with_matches", "file_without_match", "file_count")
        if summary_only or mode != "full":
            hint = "ファイル一覧や件数の指定を外し、" if summary_only else ""
            raise ValueError(
                f"--from-grep には全一致を含むfull出力が必要です。{hint}"
                "pyfltr grep --no-auto-summary --output-format=jsonl で検索結果を保存し直してください。"
            )
        if kind != "match":
            continue
        file = record.get("file")
        if isinstance(file, str):
            files.add(pathlib.Path(file).resolve())
    return files
