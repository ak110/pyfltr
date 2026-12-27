import os
import pathlib
import re
import unicodedata


def natural_sort_key(path: str | pathlib.Path) -> tuple[str | int, ...]:
    key: list[str | int] = [""]
    for run in re.findall(r"\d+|\D", unicodedata.normalize("NFD", str(path))):
        if run.isdigit():
            if isinstance(key[-1], int):
                key.append("")
            key.append(int(run) if run.isdecimal() else unicodedata.digit(run))
        elif isinstance(key[-1], str):
            key[-1] += run
        else:
            key.append(run)
    return tuple(key)


def normalize_separators(path: str | pathlib.Path) -> str:
    return str(path).replace("\\", "/")


def sanitize_command_name(name: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in name)
    return safe or "_"


def to_cwd_relative(path: str | pathlib.Path) -> str:
    as_path = pathlib.Path(path)
    if as_path.is_absolute():
        try:
            return normalize_separators(as_path.relative_to(pathlib.Path.cwd()))
        except ValueError:
            return normalize_separators(path)
    return normalize_separators(path)


def to_start_relative(
    path: str | pathlib.Path,
    *,
    path_base: pathlib.Path | None = None,
    start_cwd: pathlib.Path | None = None,
) -> str:
    text = str(path)
    if not text or text.startswith("<"):
        return normalize_separators(text)
    start = start_cwd if start_cwd is not None else pathlib.Path.cwd()
    as_path = pathlib.Path(text)
    if not as_path.is_absolute():
        as_path = (path_base if path_base is not None else start) / as_path
    normalized = pathlib.Path(os.path.normpath(as_path))
    try:
        return normalize_separators(normalized.relative_to(pathlib.Path(os.path.normpath(start))))
    except ValueError:
        return normalize_separators(normalized)


def file_argument(
    target: pathlib.Path,
    *,
    cwd: pathlib.Path | None,
    start_cwd: pathlib.Path,
    glob_operands: bool = False,
    textlint: bool = False,
) -> str:
    name = str(target) if cwd is None else _target_relative_to_cwd(target, cwd=cwd, start_cwd=start_cwd)
    if glob_operands:
        name = literal_glob(name, textlint=textlint)
    return f"./{name}" if name.startswith("-") else name


_GLOB_LITERALS = str.maketrans({char: f"[{char}]" for char in "[*?(|{"})
# textlintのbrace-expansionは「${」を展開せず、minimatchは文字クラス内の降順の範囲「z-$」を捨てる。 pyfltr: allow-comment
_TEXTLINT_LITERALS = {**_GLOB_LITERALS, ord("{"): "[z-${]"}


def literal_glob(path: str, *, textlint: bool = False) -> str:
    """引数をglobとして読むツールへ、パスをそのままのファイル名として渡す表現を返す。 pyfltr: allow-comment"""
    pattern = (normalize_separators(path) if os.name == "nt" else path).translate(
        _TEXTLINT_LITERALS if textlint else _GLOB_LITERALS
    )
    return f"./{pattern}" if pattern.startswith(("!", "#", ":")) else pattern


def _target_relative_to_cwd(target: pathlib.Path, *, cwd: pathlib.Path, start_cwd: pathlib.Path) -> str:
    abs_path = target if target.is_absolute() else (start_cwd / target)
    try:
        rel = abs_path.resolve().relative_to(cwd.resolve())
    except (OSError, ValueError):
        return normalize_separators(target)
    return normalize_separators(rel)


def is_external_path(target: pathlib.Path, *, start_cwd: pathlib.Path) -> bool:
    if not target.is_absolute():
        return False
    try:
        target.resolve().relative_to(start_cwd.resolve())
    except (OSError, ValueError):
        return True
    return False


def to_match_key(path: str | pathlib.Path, *, start_cwd: pathlib.Path) -> str:
    return to_start_relative(path, path_base=start_cwd, start_cwd=start_cwd)


def match_glob(file: pathlib.Path, glob: str) -> bool:
    if "**" not in glob:
        return file.match(glob)
    pattern = pathlib.PurePath(glob)
    if "**" not in pattern.parts:
        return file.match(glob)
    patterns = [] if pattern.is_absolute() else ["**"]
    for part in pattern.parts:
        if part == "**" and patterns and patterns[-1] == "**":
            continue
        patterns.append(part)
    return _match_glob_parts(file.parts, tuple(patterns))


def _match_glob_parts(parts: tuple[str, ...], patterns: tuple[str, ...]) -> bool:
    if not patterns:
        return not parts
    if patterns == ("**",):
        return bool(parts)
    if patterns[0] == "**":
        return any(_match_glob_parts(parts[start:], patterns[1:]) for start in range(len(parts) + 1))
    return bool(parts) and pathlib.PurePath(parts[0]).match(patterns[0]) and _match_glob_parts(parts[1:], patterns[1:])


def is_same_location(left: str | pathlib.Path, right: str | pathlib.Path) -> bool:
    return _comparable_location(left) == _comparable_location(right)


def _comparable_location(path: str | pathlib.Path) -> str:
    try:
        resolved = pathlib.Path(path).resolve()
    except (OSError, RuntimeError):
        resolved = pathlib.Path(os.path.abspath(path))
    return os.path.normcase(str(resolved))
