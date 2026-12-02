"""実行枠の調停を有界状態空間で検査する。"""

import contextlib
import functools
import itertools
import os
import pathlib
import typing
from unittest import mock

import pytilpack.modelcheck

from pyfltr import file_lock
from pyfltr.command import execution_slot

# 各主体の状態: 未登録、待機中、枠番号、終了。
NEW, WAITING, DONE = -3, -2, -1
ACTORS = 4
State = tuple[tuple[int, ...], tuple[int, ...]]
Kind = typing.Literal["legacy", "fifo", "normal", "priority"]
KINDS: tuple[Kind, ...] = ("legacy", "fifo", "normal", "priority")
ReservedKind = typing.Literal["reserved-normal", "reserved-short", "reserved-priority"]
RESERVED_KINDS: tuple[Kind | ReservedKind, ...] = (*KINDS, "reserved-normal", "reserved-short", "reserved-priority")


class Retry(Exception):
    """実装が今回の取得を見送り、再試行を待つ境界。"""


class SlotLock:
    """OSロックの境界を占有集合で表す。"""

    def __init__(self, path: pathlib.Path, occupied: set[pathlib.Path]) -> None:
        self.path = path
        self.occupied = occupied

    def try_acquire(self) -> bool:
        """空き枠だけを取得する。"""
        if self.path in self.occupied:
            return False
        self.occupied.add(self.path)
        return True

    def release(self) -> None:
        """保持中の枠を解放する。"""
        self.occupied.remove(self.path)


# 非公開の調停処理を呼び、候補の計算だけでなくロック操作と再試行への到達も照合する。
# pylint: disable=protected-access
@functools.cache
def poll(
    count: int,
    waiters: tuple[pathlib.Path, ...],
    request: pathlib.Path,
    occupied: tuple[int, ...],
    *,
    priority: bool,
    admission: typing.Literal["normal", "short"] | None,
) -> int | None:
    """_acquireを一度の調停区間だけ進め、取得した枠または待機を返す。"""
    directory = pathlib.Path("locks")
    slots = [execution_slot._slot_paths(directory, index) for index in range(count)]
    held = {slots[index][0] for index in occupied}
    before = held.copy()
    with (
        mock.patch.multiple(
            execution_slot,
            _request=lambda _, **__: contextlib.nullcontext(request),
            _queue_guard=lambda _: contextlib.nullcontext(),
            _waiters=lambda _: list(waiters),
            read_owners=lambda _: [],
            _write_owner=lambda *_: None,
        ),
        mock.patch.object(file_lock, "FileLock", lambda path: SlotLock(path, held)),
        mock.patch.object(execution_slot.time, "sleep", side_effect=Retry),
    ):
        try:
            result = execution_slot._acquire(
                directory, slots, label=None, should_abort=None, on_wait=None, priority=priority, admission=admission
            )
        except Retry:
            if held != before:
                raise AssertionError(("poll leaked locks", held, before)) from None
            return None
        if result is None:
            raise AssertionError("独立した主体が枠を継承した")
        lock, owner = result
        index = next(index for index, pair in enumerate(slots) if pair[1] == owner)
        if not isinstance(lock, SlotLock) or lock.path != slots[index][0] or held != before | {slots[index][0]}:
            raise AssertionError(("acquire changed wrong locks", held, before, index))
        return index


@functools.cache
def release(count: int, occupied: tuple[int, ...], slot: int) -> None:
    """_releaseを呼び、保持していた枠だけが解放されたことを確かめる。"""
    paths = [execution_slot._slot_paths(pathlib.Path("locks"), index)[0] for index in range(count)]
    held = {paths[index] for index in occupied}
    expected = held - {paths[slot]}
    owner = mock.Mock(spec=pathlib.Path)
    lock = SlotLock(paths[slot], held)
    execution_slot._release(typing.cast("file_lock.FileLock", lock), owner)
    if held != expected:
        raise AssertionError(("release changed wrong locks", held, expected))


# pylint: enable=protected-access


def _preceding_requests(queue: tuple[int, ...], kinds: tuple[Kind | ReservedKind, ...], actor: int) -> list[int]:
    index = queue.index(actor)
    ahead = list(queue[:index])
    match kinds[actor]:
        case "priority" | "reserved-priority":
            barrier = max((i for i, other in enumerate(ahead) if kinds[other] == "legacy"), default=-1)
            return [other for i, other in enumerate(ahead) if i <= barrier or kinds[other] in {"priority", "reserved-priority"}]
        case "normal" | "reserved-normal" | "reserved-short":
            for other in queue[index + 1 :]:
                if kinds[other] == "legacy":
                    break
                if kinds[other] in {"priority", "reserved-priority"}:
                    ahead.append(other)
    return ahead


def check(count: int, kinds: tuple[Kind | ReservedKind, ...], reached: set[str]) -> int:
    """空の状態から登録・調停・取消・解放の全順序を探索する。 pyfltr: allow-comment"""

    def invariant(state: State) -> bool:
        occupied = [value for value in state[0] if value >= 0]
        return (
            len(occupied) == len(set(occupied))
            and all(value < count for value in occupied)
            and all(value <= 0 for kind, value in zip(kinds, state[0], strict=True) if kind == "reserved-normal")
        )

    def next_states(state: State) -> list[tuple[str, State]]:
        states, queue = state
        occupied = tuple(sorted(value for value in states if value >= 0))
        if len(occupied) == count:
            reached.add("all-slots-held")
        suffix = {
            "legacy": "id",
            "fifo": "m-id",
            "normal": "m-priority",
            "priority": "m-priority-id",
            "reserved-normal": "m-normal-id",
            "reserved-short": "m-short-id",
            "reserved-priority": "m-priority-short-id",
        }
        waiters = tuple(
            pathlib.Path(f"execution.wait-{index:020d}-{suffix[kinds[actor]]}") for index, actor in enumerate(queue)
        )
        steps: list[tuple[str, State]] = []

        def add(action: str, actor: int, value: int, next_queue: tuple[int, ...]) -> None:
            reached.add(action)
            steps.append((f"{action} {actor} {value}", ((*states[:actor], value, *states[actor + 1 :]), next_queue)))

        for actor, value in enumerate(states):
            if value == NEW:
                add("register", actor, WAITING, (*queue, actor))
            elif value == WAITING:
                index = queue.index(actor)
                kind = kinds[actor]
                priority = kind in {"priority", "reserved-priority"}
                if priority:
                    add("cancel", actor, DONE, tuple(other for other in queue if other != actor))
                admission: typing.Literal["normal", "short"] | None = None
                arbitration_queue = queue
                order = range(1 if kind == "legacy" else count)
                if kind == "reserved-normal":
                    admission = "normal"
                    arbitration_queue = tuple(
                        other for other in queue if kinds[other] not in {"reserved-short", "reserved-priority"}
                    )
                    order = range(1)
                elif kind in {"reserved-short", "reserved-priority"}:
                    admission = "short"
                    arbitration_queue = tuple(other for other in queue if kinds[other] != "reserved-normal")
                    normal_pending = len(arbitration_queue) < len(queue)
                    order = range(1, 0 if normal_pending else -1, -1)
                ahead = _preceding_requests(arbitration_queue, kinds, actor)
                eligible = [
                    slot for slot in order if not ahead or (slot > 0 and all(kinds[other] == "legacy" for other in ahead))
                ]
                expected = next((slot for slot in eligible if slot not in occupied), None)
                free = (
                    expected
                    if kind in {"legacy", "fifo"}
                    else poll(count, waiters, waiters[index], occupied, priority=priority, admission=admission)
                )
                if free != expected:
                    raise AssertionError(("poll", actor, free, expected))
                if kind in {"normal", "priority"} and any(kinds[other] == "fifo" for other in queue):
                    reached.add("mixed-fifo")
                if free is not None:
                    if (
                        admission == "short"
                        and free == 1
                        and 0 in occupied
                        and any(kinds[other] == "reserved-normal" and states[other] == WAITING for other in queue[:index])
                    ):
                        reached.add("short-passes-blocked-normal")
                    if kind == "priority" and any(kinds[other] == "normal" for other in queue[:index]):
                        reached.add("priority-overtakes")
                    if free > 0 and any(kinds[other] == "legacy" for other in queue[:index]):
                        reached.add("slot-with-legacy-waiter")
                    add("acquire", actor, free, queue)
                elif kind in {"normal", "priority"} and (occupied or ahead):
                    reached.add("wait")
            elif actor in queue:
                add("dequeue", actor, value, tuple(other for other in queue if other != actor))
            elif value >= 0:
                if kinds[actor] not in {"legacy", "fifo"}:
                    release(count, occupied, value)
                add("release", actor, DONE, queue)
        return steps

    initial: State = ((NEW,) * len(kinds), ())
    result = pytilpack.modelcheck.explore_states(
        initial,
        next_states,
        invariant,
        is_terminal=lambda state: state[0] == (DONE,) * len(kinds),
    )
    if result.violation is not None:
        violation = result.violation
        detail = violation.exception if violation.kind == "error" else [value for value in violation.state[0] if value >= 0]
        raise AssertionError((count, kinds, violation.kind, detail, violation.trace))
    return result.states


def main() -> None:
    """設定ごとの探索状態数を表示する。"""
    for flag, limit in [(None, 2), ("1", 1)]:
        with mock.patch.dict(os.environ):
            os.environ.pop("PYFLTR_EXECUTION_SLOTS", None)
            if flag is not None:
                os.environ["PYFLTR_EXECUTION_SLOTS"] = flag
            count = execution_slot.slot_count()
        if count != limit:
            raise AssertionError((flag, count, limit))
        directory = pathlib.Path("locks")
        # 枠0のロック名は1枠だけを使う実装との互換性に必要。
        lock_paths = [execution_slot._slot_paths(directory, index)[0] for index in range(count)]  # pylint: disable=protected-access
        if lock_paths[0] != directory / "execution.lock" or len(set(lock_paths)) != count:
            raise AssertionError(lock_paths)
        reached: set[str] = set()
        sizes = [check(count, kinds, reached) for kinds in itertools.product(KINDS, repeat=ACTORS)]
        required = {
            "register",
            "wait",
            "acquire",
            "dequeue",
            "release",
            "cancel",
            "all-slots-held",
            "priority-overtakes",
            "mixed-fifo",
        }
        if count > 1:
            required.add("slot-with-legacy-waiter")
        if missing := required - reached:
            raise AssertionError(f"slots={count}: missing coverage: {sorted(missing)}")
        print(f"slots={count}: {len(sizes)} actor assignments, {sum(sizes)} states; reached={', '.join(sorted(reached))}")
    reserved: set[str] = set()
    sizes = [check(2, kinds, reserved) for kinds in itertools.product(RESERVED_KINDS, repeat=3)]
    if "short-passes-blocked-normal" not in reserved:
        raise AssertionError("短い要求が枠0を占有・待機する通常要求を通過しなかった")
    print(f"reserved: {len(sizes)} actor assignments, {sum(sizes)} states; reached={', '.join(sorted(reserved))}")


if __name__ == "__main__":
    main()
