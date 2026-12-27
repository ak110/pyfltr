import collections.abc
import dataclasses
import itertools
import os
import re
import time

import pyfltr.command.core_
import pyfltr.config.model
import pyfltr.executable
import pyfltr.tools

_LIMIT = 8191 - 1300
"""`.cmd`のラッパーへ渡す引数の見積もり長の上限。 pyfltr: allow-comment

cmd.exeの1行の上限（8,191文字）から、ラッパーがNode.jsとスクリプトの絶対パスを展開する分と、
段階ごとの固定引数の差の分を引く。
"""

_SHELL_META = re.compile(r"""[()\[\]%!^"`<>&|;, *?]""")
_ESCAPE_LENGTH = 3
_QUOTE_LENGTH = 9
_PERCENT_LENGTH = 8


def _estimated_length(argument: str) -> int:
    # pnpmなどは子の`.cmd`を起動する時、引数を引用符で囲み、記号ごとに`^`を最大3つ付ける。 pyfltr: allow-comment
    length = len(argument.encode("utf-16-le", "surrogatepass")) // 2
    escapes = _ESCAPE_LENGTH * len(_SHELL_META.findall(argument)) + _PERCENT_LENGTH * argument.count("%")
    return length + _QUOTE_LENGTH + escapes


def _uses_command_wrapper(request: pyfltr.command.core_.ExecutionRequest) -> bool:
    if os.name != "nt":
        return False
    runner = request.params.effective_runner
    if runner != "direct" and runner in pyfltr.tools.JS_RUNNERS:
        return True
    executable = request.params.commandline[0]
    return pyfltr.executable.is_batch_file(pyfltr.executable.find_executable(executable, request.env) or executable)


def _chunk_sizes(arguments: list[str], budget: int) -> list[int]:
    sizes: list[int] = []
    used = 0
    for argument in arguments:
        length = _estimated_length(argument)
        if not sizes or used + length > budget:
            sizes.append(0)
            used = 0
        sizes[-1] += 1
        used += length
    return sizes


def split_request(
    request: pyfltr.command.core_.ExecutionRequest,
) -> collections.abc.Iterator[pyfltr.command.core_.ExecutionRequest]:
    params = request.params
    count = len(params.targets)
    if not count or not pyfltr.config.model.command_setting(request.ctx.config.values, request.command, "pass-filenames", True):
        yield request
        return
    if request.command != "markdownlint" or not params.command_info.glob_operands:
        yield from _split_for_wrapper(request, suffix=[])
        return

    # markdownlint-cli2 0.25.0は相対globと混ぜた絶対globを見落とし、絶対パスの除外も相対扱いにする。 pyfltr: allow-comment
    files = params.commandline[-count:]
    start = 0
    for absolute, group in itertools.groupby(files, key=os.path.isabs):
        end = start + len(list(group))
        part = _with_chunk(request, slice(start, end), fixed=params.commandline[:-count], files=files)
        # globbyは否定パターンで探索を区切る。絶対パスに一致しない「!*/」で設定の相対globと分ける。 pyfltr: allow-comment
        yield from _split_for_wrapper(part, suffix=["!*/"] if absolute else [])
        start = end


def _split_for_wrapper(
    request: pyfltr.command.core_.ExecutionRequest, *, suffix: list[str]
) -> collections.abc.Iterator[pyfltr.command.core_.ExecutionRequest]:
    params = request.params
    count = len(params.targets)
    fixed = params.commandline[:-count]
    files = params.commandline[-count:]
    sizes = [count]
    if count > 1 and _uses_command_wrapper(request):
        sizes = _chunk_sizes(files, _LIMIT - sum(map(_estimated_length, [*fixed, *suffix])))
    start = 0
    for size in sizes:
        chunk = slice(start, start + size)
        start += size
        part = request if size == count else _with_chunk(request, chunk, fixed=fixed, files=files)
        part.params.commandline.extend(suffix)
        yield part


def _with_chunk(
    request: pyfltr.command.core_.ExecutionRequest, chunk: slice, *, fixed: list[str], files: list[str]
) -> pyfltr.command.core_.ExecutionRequest:
    params = request.params
    cache_files = params.cache_commandline[-len(files) :]
    unit = params.planned_unit
    if unit is not None:
        unit = dataclasses.replace(unit, selected_files=unit.selected_files[chunk], file_arguments=unit.file_arguments[chunk])
    return dataclasses.replace(
        request,
        params=dataclasses.replace(
            params,
            targets=params.targets[chunk],
            commandline=[*fixed, *files[chunk]],
            cache_commandline=[*params.cache_commandline[: -len(files)], *cache_files[chunk]],
            planned_unit=unit,
        ),
        start_time=time.perf_counter(),
        execution_units=[],
    )
