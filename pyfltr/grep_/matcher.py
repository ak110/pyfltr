import pathlib
import re
import warnings

_REGEX_SYNTAX = re.compile(
    r"\\(?:N\{[^}]*\}|x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|.)|\(\?P(?:<[^>]*>|=[^)]*\))", re.DOTALL
)
_NEGATED_CLASS = re.compile(r"\\.|(\[\^\]?(?:\\.|[^\]\\])*\])", re.DOTALL)
_NEWLINE = re.compile(r"\n|\\(?:(n)|.)", re.DOTALL)


class PatternError(ValueError):
    def __init__(self, message: str, *, anchor: bool = False, index: int | None = None) -> None:
        super().__init__(message)
        self.anchor = anchor
        self.index = index

    def describe_grep(self, *, pattern: str | None, extra: list[str]) -> str:
        source = "検索パターン"
        if self.index is not None:
            offset = self.index - int(pattern is not None)
            if offset < 0:
                source = "引数 `pattern`"
            elif offset < len(extra):
                source = f"`-e` の{offset + 1}番目のパターン"
            else:
                source = f"`-f` の空行を除いた{offset - len(extra) + 1}番目のパターン"
        return self.describe(literal_option="`-F`", source=source)

    def describe(self, *, literal_option: str, source: str) -> str:
        return f"{source}の{self}。パターンを修正するか、固定文字列を探すには {literal_option} を指定してください。"


def compile_pattern(
    patterns: list[str],
    *,
    fixed_strings: bool,
    ignore_case: bool,
    smart_case: bool,
    word_regexp: bool,
    line_regexp: bool,
    multiline: bool,
) -> re.Pattern[str]:
    if not patterns:
        raise ValueError("パターンが指定されていません")
    prepared = [re.escape(p) for p in patterns] if fixed_strings else list(patterns)
    prefix, separator, suffix = "(?:", ")|(?:", ")"
    if word_regexp:
        prefix, suffix = rf"\b(?:{prefix}", rf"{suffix})\b"
    if line_regexp:
        prefix, suffix = f"(?:^(?:{prefix}", f"{suffix})$)"
    combined = prefix + separator.join(prepared) + suffix
    flags = re.MULTILINE
    effective_ignore_case = ignore_case
    if smart_case and not ignore_case:
        searched = patterns if fixed_strings else [_REGEX_SYNTAX.sub("", p) for p in patterns]
        effective_ignore_case = not any(ch.isupper() for p in searched for ch in p)
    if effective_ignore_case:
        flags |= re.IGNORECASE
    if multiline:
        flags |= re.DOTALL
    pattern_index: int | None = None
    try:
        with warnings.catch_warnings(record=True) as notices:
            if not fixed_strings:
                for index, pattern in enumerate(patterns):
                    pattern_index = index
                    re.compile(pattern, flags)
                pattern_index = None
                notices.clear()
            compiled = re.compile(combined, flags)
    except (OverflowError, RecursionError) as exc:
        raise PatternError(f"正規表現が処理できる上限を超えています: {exc}", index=pattern_index) from exc
    except ValueError as exc:
        raise PatternError(f"正規表現に誤りがあります: {exc}", index=pattern_index) from exc
    except re.error as exc:
        location = ""
        if exc.pos is not None and pattern_index is not None:
            location = f"（{exc.pos + 1}文字目）"
        elif exc.pos is not None and not fixed_strings:
            start = len(prefix)
            for index, pattern in enumerate(patterns):
                if start <= exc.pos < start + len(pattern):
                    pattern_index = index
                    location = f"（{exc.pos - start + 1}文字目）"
                    break
                start += len(pattern) + len(separator)
        raise PatternError(f"正規表現に誤りがあります{location}: {exc.msg}", index=pattern_index) from exc
    for notice in notices:
        warnings.warn_explicit(notice.message, notice.category, notice.filename, notice.lineno)
    return compiled


def names_newline(pattern: str, *, fixed_strings: bool) -> bool:
    if fixed_strings:
        return "\n" in pattern
    positive = _NEGATED_CLASS.sub(lambda m: "" if m[1] else m[0], pattern)
    return any(m[0] == "\n" or m[1] for m in _NEWLINE.finditer(positive))


def read_pattern_file(path: pathlib.Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line]
