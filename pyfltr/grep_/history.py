# ulidは、置換履歴の識別子の採番で初めて使う時に読み込む。
# Python 3.15以上で遅延importとなり、それ未満のバージョンでは通常のimportとして扱われる（PEP 810）。
__lazy_modules__ = ["ulid"]

import dataclasses
import hashlib
import io
import json
import logging
import pathlib
import typing

import ulid

import pyfltr.config.config
import pyfltr.config.model
import pyfltr.file_lock
import pyfltr.grep_.scanner
import pyfltr.grep_.transaction
import pyfltr.paths
import pyfltr.state.json_file
import pyfltr.state.retention
import pyfltr.timestamps
import pyfltr.user_cache
import pyfltr.warnings_
from pyfltr.grep_.types import ReplaceCommandMeta, ReplaceRecord

logger = logging.getLogger(__name__)

_REPLACES_DIRNAME = "replaces"
_META_FILENAME = "meta.json"
_FILES_DIRNAME = "files"
_BEFORE_FILENAME = "before.txt"
_BEFORE_BYTES_FILENAME = "before.bin"
_CHANGES_FILENAME = "changes.json"
_LEGACY_WARNING = "旧形式の履歴には元の改行情報がないため、取り消し後のバイト列は置換前と完全に一致しない場合があります。"


class ReplaceFailure(OSError):
    def __init__(self, message: str, *, replace_id: str | None = None) -> None:
        super().__init__(message)
        self.replace_id = replace_id

    def describe(self, *, undo: str) -> str:
        if self.replace_id is None:
            return str(self)
        return f"{self} 変更前内容の履歴は保持しています。対象の編集内容を確認し、必要なら {undo} で復元してください。"


def format_replace_id_not_found(replace_id: str, *, list_history: str) -> str:
    return f"replace_id が見つかりません: {replace_id}。{list_history} で有効な replace_id を確認できます。"


@dataclasses.dataclass(frozen=True)
class UndoResult:
    restored: list[pathlib.Path]
    skipped: list[pathlib.Path]
    warnings: list[str]
    missing: list[str] = dataclasses.field(default_factory=list)
    changed: list[str] = dataclasses.field(default_factory=list)


def describe_undo_skipped(result: UndoResult, *, force: str) -> dict[str, str]:
    message = f"undo で全 {len(result.skipped)} 件の復元を見送りました。"
    if result.changed:
        message += (
            f"置換後に手動編集などで内容が変わったファイルは {len(result.changed)} 件です: "
            f"{json.dumps(result.changed, ensure_ascii=False)}。"
        )
    if result.missing:
        return {
            "message": message + f"見つからないファイル: {json.dumps(result.missing, ensure_ascii=False)}",
            "hint": (
                "ファイルを移動・改名した場合は元の場所と名前へ戻し、"
                "削除した場合は置換後の内容のファイルをバージョン管理やバックアップから元の場所へ戻し、"
                "置換した時と別のディレクトリにいる場合は置換したディレクトリへ移って、取り消しを再実行してください。"
            ),
        }
    return {
        "message": message,
        "hint": f"対象ファイルの変更を確認し、手動編集を破棄してよい場合は {force} を指定して再実行してください。",
    }


def format_history_unreadable(history_dir: pathlib.Path, exc: Exception) -> str:
    detail = str(exc)
    location = "" if str(history_dir) in detail else f" {history_dir}"
    return (
        f"履歴を読み込めません: {detail}。"
        f"履歴{location}の権限と内容を確認してください。"
        "読み込めない履歴は取り消しに使えないため、置換を取り消す場合は手動で戻してください。"
    )


def default_history_root() -> pathlib.Path:
    return pyfltr.user_cache.default_cache_root() / _REPLACES_DIRNAME


def generate_replace_id() -> str:
    return str(ulid.ULID())


@dataclasses.dataclass(frozen=True)
class ReplaceHistoryPolicy:
    max_entries: int
    """保存する最大世代数。"""
    max_size_bytes: int
    """履歴全体の合計バイト数の上限。"""
    max_age_days: int
    """保存期間の上限（日数）。"""


def policy_from_config(config: pyfltr.config.model.Config) -> ReplaceHistoryPolicy:
    return ReplaceHistoryPolicy(
        max_entries=int(
            config.values.get("replace-history-max-entries", pyfltr.config.model.DEFAULT_CONFIG["replace-history-max-entries"])
        ),
        max_size_bytes=int(config.values.get("replace-history-max-size-bytes", 200 * 1024 * 1024)),
        max_age_days=int(config.values.get("replace-history-max-age-days", 30)),
    )


def _check_utf8(data: object, path: pathlib.Path) -> None:
    try:
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{path} にUTF-8で出力できない文字が含まれています") from exc


def _check_fields(record: object, path: pathlib.Path, **fields: type) -> None:
    if not isinstance(record, dict):
        raise ValueError(f"{path} の項目がJSONオブジェクトではありません")
    for key, expected in fields.items():
        if not isinstance(record.get(key), expected) or (expected is int and isinstance(record[key], bool)):
            raise ValueError(f"{path} の必須項目 `{key}` がないか型が不正です")


def _read_meta(path: pathlib.Path) -> dict[str, typing.Any]:
    meta = pyfltr.state.json_file.read_json_object(path)
    _check_utf8(meta, path)
    if "cwd" in meta:
        cwd = meta["cwd"]
        if not isinstance(cwd, str) or "\0" in cwd or not pathlib.Path(cwd).is_absolute():
            raise ValueError(f"{path} の `cwd` が絶対パスではありません")
    _check_fields(meta, path, replace_id=str, saved_at=str, command=dict, files=list)
    _check_fields(meta["command"], path, encoding=str, pattern=str, replacement=str, dry_run=bool, fixed_strings=bool)
    for entry in meta["files"]:
        _check_fields(entry, path, file=str, sanitized=str, after_hash=str, records_count=int)
    pyfltr.timestamps.localize_fields(meta, "saved_at")
    return meta


def _lock_path(history_dir: pathlib.Path) -> pathlib.Path:
    return history_dir.with_name(f"{history_dir.name}.lock")


class ReplaceHistoryStore:
    def __init__(self, history_root: pathlib.Path | None = None) -> None:
        self._history_root = history_root if history_root is not None else default_history_root()

    @property
    def history_root(self) -> pathlib.Path:
        return self._history_root

    def save_replace(
        self,
        replace_id: str,
        *,
        command_meta: ReplaceCommandMeta,
        file_changes: list[dict[str, typing.Any]],
    ) -> None:
        run_dir = self._history_root / replace_id
        run_dir.mkdir(parents=True, exist_ok=True)
        files_dir = run_dir / _FILES_DIRNAME
        files_dir.mkdir(parents=True, exist_ok=True)
        files_meta: list[dict[str, typing.Any]] = []
        for change in file_changes:
            file_path = pathlib.Path(change["file"])
            new_format = "before_bytes" in change
            if new_format:
                after_bytes: bytes = change["after_bytes"]
                after_hash = hashlib.sha256(after_bytes).hexdigest()
            else:
                after_hash = change["after_hash"]
            records: list[ReplaceRecord] = change.get("records", [])
            sanitized = _sanitize_file_key(file_path)
            file_dir = files_dir / sanitized
            file_dir.mkdir(parents=True, exist_ok=True)
            if new_format:
                (file_dir / _BEFORE_BYTES_FILENAME).write_bytes(change["before_bytes"])
            else:
                (file_dir / _BEFORE_FILENAME).write_text(change["before_content"], encoding="utf-8")
            (file_dir / _CHANGES_FILENAME).write_text(
                json.dumps([_record_to_dict(r) for r in records], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            files_meta.append(
                {
                    "file": pyfltr.paths.normalize_separators(str(file_path)),
                    "sanitized": sanitized,
                    "after_hash": after_hash,
                    "records_count": len(records),
                }
            )
        meta = {
            "replace_id": replace_id,
            "saved_at": pyfltr.timestamps.now_iso(),
            "cwd": pyfltr.paths.normalize_separators(pathlib.Path.cwd()),
            "command": _command_meta_to_dict(command_meta),
            "files": files_meta,
        }
        (run_dir / _META_FILENAME).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    def load_replace(self, replace_id: str) -> dict[str, typing.Any]:
        meta_path = self._history_root / replace_id / _META_FILENAME
        try:
            meta = _read_meta(meta_path)
        except FileNotFoundError as exc:
            raise FileNotFoundError(replace_id) from exc
        files_dir = self._history_root / replace_id / _FILES_DIRNAME
        for entry in meta.get("files", []):
            sanitized = entry["sanitized"]
            file_dir = files_dir / sanitized
            before_bytes_path = file_dir / _BEFORE_BYTES_FILENAME
            if before_bytes_path.exists():
                entry["before_content"] = pyfltr.grep_.scanner.decode_bytes(
                    before_bytes_path.read_bytes(), meta["command"]["encoding"]
                ).text
            else:
                entry["before_content"] = (file_dir / _BEFORE_FILENAME).read_text(encoding="utf-8")
            changes = file_dir / _CHANGES_FILENAME
            records = json.loads(changes.read_text(encoding="utf-8"))
            if not isinstance(records, list) or len(records) != entry["records_count"]:
                raise ValueError(f"{changes} の変更一覧が不正か、履歴の件数と一致しません")
            for record in records:
                _check_fields(
                    record,
                    changes,
                    file=str,
                    line=int,
                    col=int,
                    before_line=str,
                    after_line=str,
                    before_text=str,
                    after_text=str,
                )
            entry["records"] = records
            _check_utf8(entry, file_dir)
        return meta

    def apply_replace(
        self,
        replace_id: str,
        *,
        command_meta: ReplaceCommandMeta,
        file_changes: list[dict[str, typing.Any]],
        policy: ReplaceHistoryPolicy,
    ) -> None:
        lock = pyfltr.file_lock.FileLock(_lock_path(self._history_root / replace_id))
        try:
            try:
                if not lock.try_acquire():
                    raise FileExistsError(replace_id)
                self.save_replace(replace_id, command_meta=command_meta, file_changes=file_changes)
            except OSError as exc:
                raise ReplaceFailure(
                    f"置換履歴を保存できないため、対象ファイルは変更していません。原因: {exc}。"
                    f"保存先 {self.history_root} の権限と空き容量を確認して再実行してください。"
                ) from exc
            self._write_and_cleanup(replace_id, file_changes, policy)
        finally:
            lock.release(remove=True)

    def _write_and_cleanup(
        self, replace_id: str, file_changes: list[dict[str, typing.Any]], policy: ReplaceHistoryPolicy
    ) -> None:
        updates = [
            pyfltr.grep_.transaction.FileUpdate(pathlib.Path(change["file"]), change["before_bytes"], change["after_bytes"])
            for change in file_changes
        ]
        try:
            pyfltr.grep_.transaction.write_updates(updates)
        except pyfltr.grep_.transaction.WriteFailure as exc:
            raise ReplaceFailure(exc.describe(), replace_id=replace_id) from exc
        try:
            self.cleanup(policy)
        except OSError as exc:
            pyfltr.warnings_.emit_warning(
                source="replace-history",
                message=f"置換と履歴保存は完了しましたが、古い履歴を削除できませんでした: {exc}。",
                hint=f"保存先 {self.history_root} の権限を確認してください。置換の再実行は不要です。",
            )

    def undo_replace(
        self,
        replace_id: str,
        *,
        force: bool = False,
        on_start: typing.Callable[[list[pathlib.Path]], None] | None = None,
    ) -> UndoResult:
        meta = self.load_replace(replace_id)
        entries = list(meta.get("files", []))
        encoding = str(meta["command"]["encoding"])
        files_dir = self._history_root / replace_id / _FILES_DIRNAME
        legacy = any(not (files_dir / entry["sanitized"] / _BEFORE_BYTES_FILENAME).exists() for entry in entries)
        warnings = [_LEGACY_WARNING] if legacy else []

        # 照合に使ったバイト列をそのまま書込みの照合元にし、読み直さない。  pyfltr: allow-comment
        # 読み直すと、照合と読み直しの間に入った別の編集を照合元に取り込み、上書きしてしまう。  pyfltr: allow-comment
        paths = [_entry_path(meta, entry) for entry in entries]
        if on_start is not None:
            on_start(paths)
        currents: list[bytes | None] = []
        for file_path in paths:
            currents.append(file_path.read_bytes() if file_path.exists() else None)

        if not force:
            missing: list[str] = []
            changed: list[str] = []
            for entry, file_path, current in zip(entries, paths, currents, strict=True):
                if current is None:
                    missing.append(pyfltr.paths.normalize_separators(file_path))
                    continue
                before_bytes_path = files_dir / entry["sanitized"] / _BEFORE_BYTES_FILENAME
                if not before_bytes_path.exists():
                    current = _decode_like_read_text(current, encoding).encode("utf-8")
                if hashlib.sha256(current).hexdigest() != entry["after_hash"]:
                    changed.append(pyfltr.paths.normalize_separators(file_path))
            if missing or changed:
                if missing and not isinstance(meta.get("cwd"), str):
                    changed = []
                return UndoResult(restored=[], skipped=paths, warnings=warnings, missing=missing, changed=changed)

        updates: list[pyfltr.grep_.transaction.FileUpdate] = []
        for entry, file_path, current in zip(entries, paths, currents, strict=True):
            before_bytes_path = files_dir / entry["sanitized"] / _BEFORE_BYTES_FILENAME
            restored_bytes = (
                before_bytes_path.read_bytes() if before_bytes_path.exists() else entry["before_content"].encode(encoding)
            )
            updates.append(pyfltr.grep_.transaction.FileUpdate(file_path, current, restored_bytes))
        try:
            pyfltr.grep_.transaction.write_updates(updates)
        except pyfltr.grep_.transaction.WriteFailure as exc:
            raise ReplaceFailure(exc.describe(), replace_id=replace_id) from exc
        return UndoResult(restored=paths, skipped=[], warnings=warnings)

    def list_replaces(self, *, limit: int | None = None) -> list[dict[str, typing.Any]]:
        if limit is not None and limit < 0:
            raise ValueError(f"limitには0以上の整数を指定してください: {limit}")
        if not self._history_root.exists():
            return []
        entries = sorted(
            (entry for entry in self._history_root.iterdir() if entry.is_dir()),
            key=lambda p: p.name,
            reverse=True,
        )
        if limit is not None:
            entries = entries[:limit]
        result: list[dict[str, typing.Any]] = []
        for entry in entries:
            meta_path = entry / _META_FILENAME
            if not meta_path.exists():
                continue
            try:
                result.append(_read_meta(meta_path))
            except (OSError, ValueError):
                logger.debug("replace history: 破損した meta.json をスキップ: %s", meta_path)
                continue
        return result

    def cleanup(self, policy: ReplaceHistoryPolicy) -> list[str]:
        retention_policy = pyfltr.state.retention.RetentionPolicy(
            max_entries=policy.max_entries,
            max_size_bytes=policy.max_size_bytes,
            max_age_days=policy.max_age_days,
        )
        return pyfltr.state.retention.cleanup_generational_directory(
            self._history_root,
            retention_policy,
            meta_filename=_META_FILENAME,
            timestamp_key="saved_at",
            is_active=lambda path: pyfltr.file_lock.probe_lock(_lock_path(path)) is not False,
        )


def _entry_path(meta: dict[str, typing.Any], entry: dict[str, typing.Any]) -> pathlib.Path:
    file = pathlib.Path(entry["file"])
    base = meta.get("cwd")
    if not isinstance(base, str) or pathlib.Path(base) == pathlib.Path.cwd():
        return file
    return pathlib.Path(base) / file


def _decode_like_read_text(data: bytes, encoding: str) -> str:
    with io.TextIOWrapper(io.BytesIO(data), encoding=encoding) as stream:
        return stream.read()


def _command_meta_to_dict(meta: ReplaceCommandMeta) -> dict[str, typing.Any]:
    return {
        "replace_id": meta.replace_id,
        "dry_run": meta.dry_run,
        "fixed_strings": meta.fixed_strings,
        "pattern": meta.pattern,
        "replacement": meta.replacement,
        "encoding": meta.encoding,
    }


def _record_to_dict(record: ReplaceRecord) -> dict[str, typing.Any]:
    return {
        "file": pyfltr.paths.normalize_separators(str(record.file)),
        "line": record.line,
        "col": record.col,
        "before_line": record.before_line,
        "after_line": record.after_line,
        "before_text": record.before_text,
        "after_text": record.after_text,
    }


def _sanitize_file_key(file: pathlib.Path) -> str:
    base = pyfltr.paths.sanitize_command_name(file.name)
    full = pyfltr.paths.normalize_separators(str(file))
    digest = hashlib.sha256(full.encode("utf-8")).hexdigest()[:8]
    return f"{base}_{digest}"
