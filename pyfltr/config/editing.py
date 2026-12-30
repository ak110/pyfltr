import csv
import io
import pathlib
import typing

import tomlkit
import tomlkit.exceptions

from pyfltr.config.config import normalize_key, read_config_text, unwrap_tomlkit
from pyfltr.config.model import DEFAULT_CONFIG
from pyfltr.config.validation import allowed_values, format_unknown_key_message


def read_config_values(path: pathlib.Path) -> dict[str, typing.Any]:
    if not path.exists():
        return {}
    table = _pyfltr_table(_parse_document(path, read_config_text(path)), path)
    return {normalize_key(key): value for key, value in unwrap_tomlkit(table).items()} if table is not None else {}


def set_config_value(
    path: pathlib.Path,
    key: str,
    value: typing.Any,
    *,
    create_if_missing: bool = False,
) -> None:
    text = ""
    if path.exists():
        text = path.read_bytes().decode("utf-8")
    elif not create_if_missing:
        raise FileNotFoundError(f"設定ファイルが存在しません: {path}")
    doc = _parse_document(path, text)
    pyfltr_table = _pyfltr_table(doc, path)
    if pyfltr_table is None:
        tool_table = doc.get("tool")
        if tool_table is None:
            tool_table = tomlkit.table()
            doc["tool"] = tool_table
        pyfltr_table = tomlkit.table()
        tool_table["pyfltr"] = pyfltr_table

    written = _written_keys(pyfltr_table, key)
    pyfltr_table[written[-1] if written else key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_document(path, doc, original=text)


def delete_config_value(path: pathlib.Path, key: str) -> bool:
    if not path.exists():
        return False
    text = path.read_bytes().decode("utf-8")
    doc = _parse_document(path, text)
    pyfltr_table = _pyfltr_table(doc, path)
    written = _written_keys(pyfltr_table, key) if pyfltr_table is not None else []
    if pyfltr_table is None or not written:
        return False
    for name in written:
        del pyfltr_table[name]
    _write_document(path, doc, original=text)
    return True


def _parse_document(path: pathlib.Path, text: str) -> tomlkit.TOMLDocument:
    try:
        return tomlkit.parse(text)
    except tomlkit.exceptions.TOMLKitError as e:
        raise ValueError(f"設定ファイルのTOML構文が不正です: {path}: {e}") from e


def _pyfltr_table(doc: tomlkit.TOMLDocument, path: pathlib.Path) -> typing.Any:
    table: typing.Any = doc
    for depth, name in enumerate(("tool", "pyfltr"), start=1):
        table = table.get(name)
        if table is None:
            return None
        if not isinstance(table, dict):
            dotted = ".".join(("tool", "pyfltr")[:depth])
            raise ValueError(
                f"設定ファイルの `{dotted}` がテーブルではありません: {path}。"
                f"`{dotted}` への値の指定を消し、`[tool.pyfltr]` のテーブルに設定を書いてください"
            )
    return table


def _written_keys(table: typing.Any, key: str) -> list[str]:
    return [name for name in table if normalize_key(name) == key]


def _write_document(path: pathlib.Path, doc: tomlkit.TOMLDocument, *, original: str) -> None:
    text = tomlkit.dumps(doc)
    if "\r\n" in original and "\n" not in original.replace("\r\n", ""):
        # tomlkitは、足した行をLFで終える。 pyfltr: allow-comment
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    with path.open("w", encoding="utf-8", newline="") as file:
        file.write(text)


def format_targets(value: str | list[str]) -> str:
    buffer = io.StringIO()
    csv.writer(buffer).writerow([value] if isinstance(value, str) else value)
    return buffer.getvalue().removesuffix("\r\n")


def parse_config_value(key: str, raw: str) -> typing.Any:
    if key not in DEFAULT_CONFIG:
        raise ValueError(format_unknown_key_message(key, DEFAULT_CONFIG.keys()))
    default = DEFAULT_CONFIG[key]
    if isinstance(default, bool):
        lowered = raw.strip().lower()
        if lowered in ("true", "1"):
            return True
        if lowered in ("false", "0"):
            return False
        raise ValueError(f"`{key}` には true / false / 1 / 0 のいずれかを指定してください: 実値 {raw!r}")
    if isinstance(default, int):
        try:
            return int(raw)
        except ValueError as e:
            raise ValueError(f"`{key}` には整数を指定してください: 実値 {raw!r}") from e
    if key.endswith("-targets") and ("," in raw or raw.startswith('"')):
        try:
            patterns = next(csv.reader([raw], strict=True))
        except csv.Error as exc:
            raise ValueError(f"`{key}` のパターンはCSV形式で指定してください: {exc}") from exc
        return patterns[0] if len(patterns) == 1 and isinstance(default, str) else patterns
    if isinstance(default, list):
        return raw.split(",") if raw else []
    if isinstance(default, str):
        choices = allowed_values(key)
        if choices is not None and raw not in choices:
            raise ValueError(f"`{key}` の値が不正です: {raw!r}（許容値: {', '.join(repr(choice) for choice in choices)}）")
        return raw
    if isinstance(default, dict):
        raise ValueError(f"`{key}` は辞書型のためCLIから直接設定できません。pyproject.tomlを直接編集してください")
    raise ValueError(
        f"`{key}` の値型はCLI経由では設定できません: {type(default).__name__}。pyproject.tomlを直接編集してください"
    )
