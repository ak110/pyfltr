import contextvars
import dataclasses
import logging
import pathlib
import shlex
import typing

import pyfltr.command.core_
import pyfltr.command.execution_slot
import pyfltr.command.verification_evidence
import pyfltr.config.model
import pyfltr.paths
import pyfltr.run_options
import pyfltr.state.archive
import pyfltr.state.cache
import pyfltr.timestamps
import pyfltr.warnings_

logger = logging.getLogger(__name__)
worker_run_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("worker_run_id", default=None)


def archive_failure_hint(*, can_disable: bool) -> str:
    action = "キャッシュディレクトリの書き込み権限と空き容量を確認してください。"
    if can_disable:
        return action + "実行アーカイブが不要なら `--no-archive` を指定すると警告を抑止できます。"
    return action + "MCPのrunでは実行アーカイブを無効化できません。"


def _archive_readers(*, archive_required: bool) -> tuple[str, str, str]:
    if archive_required:
        return "`show_run`ツール", "`only_failed=True`", "`list_runs`ツール"
    return "`show-run`", "`--only-failed`", "`list-runs`"


def make_archive_hook(
    archive_store: pyfltr.state.archive.ArchiveStore,
    run_id: str,
    *,
    archive_required: bool = False,
) -> typing.Callable[[pyfltr.command.core_.CommandResult], None]:

    def _hook(result: pyfltr.command.core_.CommandResult) -> None:
        try:
            archive_store.write_execution_details(run_id, result)
        except OSError as e:
            pyfltr.warnings_.emit_warning(
                source="archive",
                message=f"{result.command} の実行詳細を保存できませんでした: {e}。照合では確認不能として扱ってください",
                hint=archive_failure_hint(can_disable=not archive_required),
            )
        if result.cached and result.fix_stage_timing is None:
            return
        try:
            archive_store.write_tool_result(run_id, result)
        except OSError as e:
            show_run, only_failed, _ = _archive_readers(archive_required=archive_required)
            pyfltr.warnings_.emit_warning(
                source="archive",
                message=(
                    f"{result.command} の結果を実行アーカイブへ書き込めませんでした: {e}。"
                    f"このコマンドの結果は {show_run} と {only_failed} から参照できません"
                ),
                hint=archive_failure_hint(can_disable=not archive_required),
            )
            return
        result.archived = True

    return _hook


def make_slot_wait_hook(
    archive_store: pyfltr.state.archive.ArchiveStore,
    run_id: str,
    *,
    archive_required: bool = False,
) -> pyfltr.command.execution_slot.WaitIntervalCallback:
    warned = False

    def _hook(wait: pyfltr.command.execution_slot.SlotWait) -> None:
        nonlocal warned
        try:
            archive_store.record_slot_wait(run_id, wait.to_dict())
        except OSError as e:
            if warned:
                return
            warned = True
            show_run, _, _ = _archive_readers(archive_required=archive_required)
            pyfltr.warnings_.emit_warning(
                source="archive",
                message=(
                    f"実行枠の待機区間を実行アーカイブへ書き込めませんでした: {e}。"
                    f"このrunの待機時間は {show_run} から参照できません"
                ),
                hint=archive_failure_hint(can_disable=not archive_required),
            )

    return _hook


def _verification_input(
    args: pyfltr.run_options.RunOptions, config: pyfltr.config.model.Config, cwd: pathlib.Path
) -> dict[str, typing.Any]:
    def command_names(names: list[str] | None) -> list[str] | None:
        if names is None:
            return None
        return list(dict.fromkeys(name for value in names for name in value.split(",") if name))

    def known_command(name: str) -> bool:
        return name in config.commands or name in config["aliases"]

    command_input = {key: command_names(getattr(args, key)) for key in ("commands", "enable", "disable")}

    evidence = pyfltr.command.verification_evidence
    pytest_options = evidence.pytest_options_from_text(args.tool_arguments("pytest"), cwd=cwd)

    def known_tool_options(name: str, value: str) -> bool:
        if not value:
            return True
        if name == "pytest":
            return pytest_options.known
        if name == "ty":
            try:
                return evidence.ty_options_known(shlex.split(value), cwd, cwd)
            except ValueError:
                return False
        return False

    return {
        "mode": args.subcommand if args.subcommand in {"run", "run-for-agent", "ci", "fast"} else None,
        "targets": [pyfltr.paths.to_match_key(path, start_cwd=cwd) for path in args.targets],
        **{
            key: [name for name in names if known_command(name)] if names is not None else None
            for key, names in command_input.items()
        },
        "always_targets": not args.no_always_targets,
        "changed_since": args.changed_since is not None,
        "only_failed": args.only_failed,
        "from_run": args.from_run is not None,
        "non_pytest_tool_options_supplied": any(name != "pytest" for name in args.command_arguments),
        "additional_options_known": (
            not args.exclude_fence_under
            and args.short_static is None
            and not args.no_exclude
            and not args.no_gitignore
            and not args.allow_external_paths
            and all(known_tool_options(name, value) for name, value in args.command_arguments.items())
            and all(known_command(name) for names in command_input.values() for name in (names or []))
        ),
        "no_fix": args.no_fix,
        "pytest_options": dataclasses.asdict(pytest_options),
    }


def initialize_archive(
    args: pyfltr.run_options.RunOptions,
    config: pyfltr.config.model.Config,
    commands: list[str],
    all_files: list[pathlib.Path],
    start_cwd_path: pathlib.Path,
    *,
    archive_required: bool = False,
) -> tuple[pyfltr.state.archive.ArchiveStore | None, str | None]:
    archive_enabled = bool(config.values.get("archive", True)) and not getattr(args, "no_archive", False)
    archive_store: pyfltr.state.archive.ArchiveStore | None = None
    run_id: str | None = None
    if archive_enabled:
        try:
            archive_store = pyfltr.state.archive.ArchiveStore()
            run_id = archive_store.start_run(
                run_id=worker_run_id.get() if archive_required else None,
                commands=commands,
                files=len(all_files),
                cwd=str(start_cwd_path),
                verification_input=_verification_input(args, config, start_cwd_path),
            )
            removed = archive_store.cleanup(pyfltr.state.archive.policy_from_config(config))
            if removed:
                logger.debug("archive: 自動削除で %d 件の古い run を削除", len(removed))
        except KeyboardInterrupt:
            if archive_store is not None and run_id is not None:
                try:
                    interrupt_archive(archive_store, run_id, "keyboard_interrupt")
                finally:
                    archive_store.release_run(run_id)
            raise
        except OSError as e:
            if archive_store is not None and run_id is not None:
                archive_store.release_run(run_id)
            show_run, only_failed, _ = _archive_readers(archive_required=archive_required)
            pyfltr.warnings_.emit_warning(
                source="archive",
                message=(
                    f"実行アーカイブを初期化できないため、アーカイブ無しで続行しました: {e}。"
                    f"この実行にはrun_idが付かず、{show_run} と次回の {only_failed} から参照できません"
                ),
                hint=archive_failure_hint(can_disable=not archive_required),
            )
            archive_store = None
            run_id = None

    return archive_store, run_id


def initialize_cache(
    args: pyfltr.run_options.RunOptions,
    config: pyfltr.config.model.Config,
) -> pyfltr.state.cache.CacheStore | None:
    cache_enabled = bool(config.values.get("cache", True)) and not getattr(args, "no_cache", False)
    cache_store: pyfltr.state.cache.CacheStore | None = None
    if cache_enabled:
        try:
            cache_store = pyfltr.state.cache.CacheStore()
            cache_removed = cache_store.cleanup(pyfltr.state.cache.cache_policy_from_config(config))
            if cache_removed:
                logger.debug("cache: 期間超過で %d 件のエントリを削除", len(cache_removed))
        except OSError as e:
            pyfltr.warnings_.emit_warning(
                source="cache",
                message=(
                    f"ファイル hash キャッシュを初期化できないため、キャッシュ無しで続行しました: {e}。"
                    "検査結果は変わりませんが、変更の無いファイルも再検査します"
                ),
                hint=(
                    "キャッシュディレクトリの書き込み権限と空き容量を確認してください。"
                    "キャッシュが不要なら `--no-cache`（MCPのrunでは`no_cache=True`）を指定すると警告を抑止できます。"
                ),
            )
            cache_store = None

    return cache_store


def finalize_archive(
    archive_store: pyfltr.state.archive.ArchiveStore | None,
    run_id: str | None,
    returncode: int,
    commands: list[str],
    files: int,
    *,
    archive_required: bool = False,
) -> None:
    if archive_store is not None and run_id is not None:
        try:
            archive_store.finalize_run(run_id, exit_code=returncode, commands=commands, files=files)
        except OSError as e:
            _, _, list_runs = _archive_readers(archive_required=archive_required)
            pyfltr.warnings_.emit_warning(
                source="archive",
                message=(
                    f"実行アーカイブの meta.json を更新できませんでした: {e}。"
                    f"{list_runs} にこの実行の終了コードと完了時刻が表示されません"
                ),
                hint=archive_failure_hint(can_disable=not archive_required),
            )


def interrupt_archive(
    archive_store: pyfltr.state.archive.ArchiveStore | None,
    run_id: str | None,
    reason: pyfltr.state.archive.InterruptionReason,
) -> None:
    if archive_store is not None and run_id is not None:
        try:
            archive_store.record_interruption(run_id, reason, finished_at=pyfltr.timestamps.now_iso())
        except (OSError, ValueError) as error:
            logger.warning(
                "実行 %s の中断を履歴へ記録できませんでした: %s。キャッシュの書き込み権限と空き容量を確認してください。",
                run_id,
                error,
            )
