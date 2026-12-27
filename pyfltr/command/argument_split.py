import collections.abc
import dataclasses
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
    """`.cmd`のラッパーの引数の上限を超える要求を、対象ファイルを分けた複数の要求にする。 pyfltr: allow-comment"""
    params = request.params
    count = len(params.targets)
    if (
        count <= 1
        or not pyfltr.config.model.command_setting(request.ctx.config.values, request.command, "pass-filenames", True)
        or not _uses_command_wrapper(request)
    ):
        yield request
        return
    fixed = params.commandline[:-count]
    files = params.commandline[-count:]
    sizes = _chunk_sizes(files, _LIMIT - sum(map(_estimated_length, fixed)))
    if len(sizes) == 1:
        yield request
        return
    start = 0
    for size in sizes:
        chunk = slice(start, start + size)
        start += size
        yield _with_chunk(request, chunk, fixed=fixed, files=files)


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
