import dataclasses
import datetime as dt
import hashlib
import importlib.metadata
import json
import logging
import os
import pathlib
import shutil
import typing

import pyfltr.command.core_
import pyfltr.config.config
import pyfltr.config.model
import pyfltr.diagnostics
import pyfltr.parsing.entry
import pyfltr.paths
import pyfltr.state.json_file
import pyfltr.user_cache

logger = logging.getLogger(__name__)

_CACHE_DIRNAME = "cache"

_OPTIONAL_STR = (str, type(None))
_RESULT_FIELD_TYPES: dict[str, tuple[type, ...]] = {
    "source_run_id": (str,),
    "command": (str,),
    "command_type": (str,),
    "commandline": (list,),
    "returncode": (int, type(None)),
    "files": (int,),
    "output": (str,),
    "elapsed": (int, float),
    "errors": (list,),
    "target_files": (list,),
}
_ERROR_FIELD_TYPES: dict[str, tuple[type, ...]] = {
    "command": (str,),
    "file": (str,),
    "line": (int,),
    "col": (int, type(None)),
    "rule": _OPTIONAL_STR,
    "rule_url": _OPTIONAL_STR,
    "severity": _OPTIONAL_STR,
    "fix": _OPTIONAL_STR,
    "hint": _OPTIONAL_STR,
    "message": (str,),
}


@dataclasses.dataclass(frozen=True)
class CachePolicy:
    max_age_hours: int
    """保存期間の上限（時間）。0以下で期間軸の自動削除を無効化する。"""


class CacheStore:
    def __init__(self, cache_root: pathlib.Path | None = None) -> None:
        self._cache_root = cache_root if cache_root is not None else pyfltr.user_cache.default_cache_root()
        self._cache_dir = self._cache_root / _CACHE_DIRNAME

    @property
    def cache_dir(self) -> pathlib.Path:
        return self._cache_dir

    def compute_key(
        self,
        *,
        command: str,
        commandline: list[str],
        fix_stage: bool,
        rule_versions: tuple[tuple[str, str], ...] = (),
        structured_output: bool,
        target_files: list[pathlib.Path],
        config_files: list[pathlib.Path],
        target_base_cwd: pathlib.Path | None = None,
        subproject_cwd: pathlib.Path | None = None,
    ) -> str:
        hasher = hashlib.sha256()
        hasher.update(f"pyfltr-major={_pyfltr_major_version()}\n".encode())
        # JSONL / archiveスキーマを変えた際の一括無効化用識別子。
        # pyfltrのバージョンは`hatch-vcs`管理でMAJORを手動更新できないため、
        # 互換性を破棄する際はこの定数を更新してキャッシュを一括無効化する。
        hasher.update(b"schema=v6\n")
        hasher.update(f"command={command}\n".encode())
        hasher.update(f"fix_stage={int(fix_stage)}\n".encode())
        hasher.update(f"structured={int(structured_output)}\n".encode())
        if subproject_cwd is not None:
            hasher.update(f"subproject={os.path.realpath(str(subproject_cwd))}\n".encode())
        if rule_versions:
            hasher.update(b"rule-versions:\n")
            hasher.update(json.dumps(rule_versions, ensure_ascii=True).encode("ascii"))
            hasher.update(b"\n")
        hasher.update(b"commandline:\n")
        for token in commandline:
            hasher.update(token.encode("utf-8"))
            hasher.update(b"\0")
        hasher.update(b"targets:\n")
        target_base = target_base_cwd if target_base_cwd is not None else pathlib.Path.cwd()
        for target in target_files:
            hasher.update(str(target).encode("utf-8"))
            hasher.update(b"\0")
            target_path = target if target.is_absolute() else target_base / target
            hasher.update(_file_sha256(target_path).encode("ascii"))
            hasher.update(b"\n")
        hasher.update(b"configs:\n")
        for config_path in config_files:
            hasher.update(str(config_path).encode("utf-8"))
            hasher.update(b"\0")
            hasher.update(_file_sha256(config_path).encode("ascii"))
            hasher.update(b"\n")
        return hasher.hexdigest()

    def get(self, command: str, key: str) -> pyfltr.command.core_.CommandResult | None:
        path = self._entry_path(command, key)
        if not path.exists():
            return None
        try:
            return _deserialize_result(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            logger.debug("cache: 破損したエントリをスキップ: %s", path)
            return None

    def put(self, command: str, key: str, result: pyfltr.command.core_.CommandResult, *, run_id: str | None) -> None:
        if run_id is None:
            return
        path = self._entry_path(command, key)
        payload = _serialize_result(result, source_run_id=run_id)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            pyfltr.state.json_file.write_json_replacing(path, payload)
        except OSError:
            logger.debug("cache: 書き込めないエントリをスキップ: %s", path, exc_info=True)

    def cleanup(self, policy: CachePolicy) -> list[pathlib.Path]:
        if not self._cache_dir.exists():
            return []
        if policy.max_age_hours <= 0:
            return []
        now = dt.datetime.now(dt.UTC).timestamp()
        age_limit = policy.max_age_hours * 3600
        removed: list[pathlib.Path] = []
        for entry in self._cache_dir.rglob("*.json*"):
            try:
                mtime = entry.stat().st_mtime
            except OSError:
                continue
            if now - mtime > age_limit:
                try:
                    entry.unlink()
                    removed.append(entry)
                except OSError:
                    continue
        return removed

    def clear(self) -> None:
        if self._cache_dir.exists():
            shutil.rmtree(self._cache_dir, ignore_errors=True)

    def _entry_path(self, command: str, key: str) -> pathlib.Path:
        return self._cache_dir / pyfltr.paths.sanitize_command_name(command) / f"{key}.json"


def cache_policy_from_config(config: pyfltr.config.model.Config) -> CachePolicy:
    return CachePolicy(max_age_hours=int(config.values.get("cache-max-age-hours", 12)))


def _pyfltr_major_version() -> str:
    try:
        version = importlib.metadata.version("pyfltr2")
    except importlib.metadata.PackageNotFoundError:
        return "dev"
    return version.split(".", 1)[0]


def _file_sha256(path: pathlib.Path) -> str:
    try:
        with path.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except OSError:
        return ""


def _serialize_result(result: pyfltr.command.core_.CommandResult, *, source_run_id: str) -> dict[str, typing.Any]:
    return {
        "source_run_id": source_run_id,
        "command": result.command,
        "command_type": result.command_type,
        "commandline": list(result.commandline),
        "returncode": result.returncode,
        "files": result.files,
        "output": result.output,
        "elapsed": result.elapsed,
        "errors": [_error_to_dict(e) for e in result.errors],
        "target_files": [str(p) for p in result.target_files],
    }


def _deserialize_result(data: typing.Any) -> pyfltr.command.core_.CommandResult:
    fields = _checked_fields(data, _RESULT_FIELD_TYPES)
    return pyfltr.command.core_.CommandResult(
        command=fields["command"],
        command_type=fields["command_type"],
        commandline=_checked_strings(fields["commandline"]),
        returncode=fields["returncode"],
        files=fields["files"],
        output=fields["output"],
        elapsed=fields["elapsed"],
        errors=[_dict_to_error(e) for e in fields["errors"]],
        target_files=[pathlib.Path(p) for p in _checked_strings(fields["target_files"])],
        cached=True,
        cached_from=fields["source_run_id"],
    )


def _checked_fields(data: typing.Any, types: dict[str, tuple[type, ...]]) -> dict[str, typing.Any]:
    if not isinstance(data, dict):
        raise ValueError("JSONオブジェクトではありません")
    for key, expected in types.items():
        if key not in data or not isinstance(data[key], expected) or isinstance(data[key], bool):
            raise ValueError(f"{key}が無いか、型が違います")
    return data


def _checked_strings(values: list[typing.Any]) -> list[str]:
    if not all(isinstance(value, str) for value in values):
        raise ValueError("文字列でない要素があります")
    return list(values)


def _error_to_dict(error: pyfltr.diagnostics.ErrorLocation) -> dict[str, typing.Any]:
    return {
        "command": error.command,
        "file": error.file,
        "line": error.line,
        "col": error.col,
        "rule": error.rule,
        "rule_url": error.rule_url,
        "severity": error.severity,
        "fix": error.fix,
        "hint": error.hint,
        "message": error.message,
    }


def _dict_to_error(data: typing.Any) -> pyfltr.diagnostics.ErrorLocation:
    fields = _checked_fields(data, _ERROR_FIELD_TYPES)
    return pyfltr.diagnostics.ErrorLocation(**{key: fields[key] for key in _ERROR_FIELD_TYPES})
