import pathlib
import re

_REGEX_SYNTAX = re.compile(
    r"\\(?:N\{[^}]*\}|x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|.)|\(\?P(?:<[^>]*>|=[^)]*\))", re.DOTALL
)
_NEGATED_CLASS = re.compile(r"\\.|(\[\^\]?(?:\\.|[^\]\\])*\])", re.DOTALL)
_NEWLINE = re.compile(r"\n|\\(?:(n)|.)", re.DOTALL)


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
    combined = "|".join(f"(?:{p})" for p in prepared)
    if word_regexp:
        combined = rf"\b(?:{combined})\b"
    if line_regexp:
        combined = rf"(?:^(?:{combined})$)"
    flags = re.MULTILINE
    effective_ignore_case = ignore_case
    if smart_case and not ignore_case:
        searched = patterns if fixed_strings else [_REGEX_SYNTAX.sub("", p) for p in patterns]
        effective_ignore_case = not any(ch.isupper() for p in searched for ch in p)
    if effective_ignore_case:
        flags |= re.IGNORECASE
    if multiline:
        flags |= re.DOTALL
    try:
        return re.compile(combined, flags)
    except re.error as exc:
        pos_text = f"（位置 {exc.pos}）" if exc.pos is not None else ""
        raise ValueError(f"正規表現のコンパイルに失敗しました{pos_text}: {exc}") from exc


def names_newline(pattern: str, *, fixed_strings: bool) -> bool:
    if fixed_strings:
        return "\n" in pattern
    positive = _NEGATED_CLASS.sub(lambda m: "" if m[1] else m[0], pattern)
    return any(m[0] == "\n" or m[1] for m in _NEWLINE.finditer(positive))


def read_pattern_file(path: pathlib.Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line]
