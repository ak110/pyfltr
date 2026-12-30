#!/usr/bin/env python3

import argparse
import contextlib
import importlib.metadata
import logging
import os
import pathlib
import signal
import sys
import typing

import pyfltr.cli.command_info
import pyfltr.cli.config_subcmd
import pyfltr.cli.grep_subcmd
import pyfltr.cli.parser
import pyfltr.cli.pipeline
import pyfltr.cli.replace_subcmd
import pyfltr.cli.runs
import pyfltr.cli.shell_completion
import pyfltr.command.env
import pyfltr.command.process
import pyfltr.output.logging_
import pyfltr.state.runs

logger = logging.getLogger(__name__)

os.environ.pop("COLUMNS", None)
os.environ.pop("LINES", None)


def _reconfigure_stdio_to_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        with contextlib.suppress(OSError, ValueError):
            reconfigure(encoding="utf-8", errors="backslashreplace")


class _TerminationRequested(SystemExit):
    pass


def _request_termination(_number: int, _frame: object) -> typing.NoReturn:
    raise _TerminationRequested


def main() -> typing.NoReturn:
    """エントリポイント。

    PATH重複排除はCLI経路でのみ呼ぶことで、ライブラリ用途で意図せず別アプリの
    `os.environ` を書き換えないようにする。
    """
    _reconfigure_stdio_to_utf8()
    pyfltr.command.env.dedupe_environ_path(os.environ)
    handle_term = os.name == "posix" and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL
    if handle_term:
        signal.signal(signal.SIGTERM, _request_termination)
    try:
        exit_code = run()
    except _TerminationRequested:
        pyfltr.command.process.terminate_active_processes()
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.raise_signal(signal.SIGTERM)
        raise
    except pyfltr.output.logging_.OutputPipeClosed as exc:
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), exc.stream.fileno())
        sys.exit(1)
    finally:
        if handle_term:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
    logger.debug(f"{exit_code=}")
    sys.exit(exit_code)


def run(sys_args: typing.Sequence[str] | None = None) -> int:
    if sys_args is None:
        sys_args = sys.argv[1:]

    if len(sys_args) == 1 and sys_args[0] in ("-V", "--version"):
        print(f"pyfltr {importlib.metadata.version('pyfltr2')}")
        return 0

    pyfltr.cli.parser.preflight_tool_name_as_subcommand(sys_args)

    parser = pyfltr.cli.parser.build_parser()
    argv = list(sys_args)
    args, extras = parser.parse_known_args(argv)
    # grep / replaceは複数位置引数（pattern + paths）をオプション混在で受理する。
    # argparseは`nargs="?"` + `nargs="*"`の組み合わせでサブパーサー側の
    # 位置引数解析が早期終了する挙動があり（Python 3.12〜3.15でも再現する）、`--output-format=jsonl`等が
    # 位置引数列の途中に出現すると後続の`paths`値がunrecognizedとして除外される。
    # `parse_known_args`で残余を回収し、`paths`へ統合する経路で回避する。
    if sys_args and sys_args[0] in ("grep", "replace"):
        unknown_options = [token for token in extras if token.startswith("-")]
        if unknown_options:
            parser.error(f"unrecognized arguments: {' '.join(unknown_options)}")
        if extras and hasattr(args, "paths"):
            args.paths = list(args.paths) + [pathlib.Path(p) for p in extras]
        extras = []
    subcommand = args.subcommand
    logging.basicConfig(level=logging.DEBUG if getattr(args, "verbose", False) else logging.INFO, format="%(message)s")

    spec = next(spec for spec in pyfltr.cli.parser.SUBCOMMANDS if spec.name == subcommand)
    if spec.execute is not None:
        if extras:
            parser.error(f"unrecognized arguments: {' '.join(extras)}")
        return spec.execute(parser, args)

    # カスタムコマンド用の再パースコールバック。cli/parserへの参照をここで保持することで
    # cli/pipeline→cli/parserの直接依存（循環importの原因）を回避する。
    def _reparse_with_custom(custom_commands: list[str]) -> tuple[argparse.ArgumentParser, argparse.Namespace]:
        custom_options = {f"--{name}-args" for name in custom_commands}
        extras_before_separator = extras[: extras.index("--")] if "--" in extras else extras
        # 設定の読込時にコマンド名の`_`を`-`へ揃えるため、設定に書いた綴りも受け付ける。 pyfltr: allow-comment
        option_names = {token.partition("=")[0] for token in extras_before_separator}
        spellings = {name: name.replace("_", "-") for name in option_names if name.replace("_", "-") in custom_options}
        unknown_options = [
            token for token in extras_before_separator if token.startswith("--") and token.partition("=")[0] not in spellings
        ]
        if unknown_options:
            parser.error(f"unrecognized arguments: {' '.join(unknown_options)}")
        configured_parser = pyfltr.cli.parser.build_parser(custom_commands) if custom_commands else parser
        normalized_argv = [
            spellings.get(option, option) + separator + value
            for option, separator, value in (token.partition("=") for token in argv)
        ]
        return configured_parser, configured_parser.parse_args(normalized_argv)

    return pyfltr.cli.pipeline.run_impl(
        parser,
        args,
        original_cwd=os.getcwd(),
        reparse_fn=_reparse_with_custom if extras else None,
    )


if __name__ == "__main__":
    main()
