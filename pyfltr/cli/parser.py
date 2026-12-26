# MCPサーバーの実装と依存（mcp SDK）は`mcp`サブコマンドの実行時だけ読み込む。
# Python 3.15以上で遅延importとなり、それ未満のバージョンでは通常のimportとして扱われる（PEP 810）。
__lazy_modules__ = ["pyfltr.cli.mcp_server"]

import argparse
import collections.abc
import dataclasses
import pathlib
import shlex
import sys
import typing

import pyfltr.cli.command_info
import pyfltr.cli.config_subcmd
import pyfltr.cli.grep_subcmd
import pyfltr.cli.mcp_server
import pyfltr.cli.output_format
import pyfltr.cli.replace_subcmd
import pyfltr.cli.runs
import pyfltr.cli.shell_completion
import pyfltr.config.config
import pyfltr.output.auxiliary
import pyfltr.output.formatters
import pyfltr.state.runs
import pyfltr.tool_types
import pyfltr.tools

_STATIC_COMMAND_ALIASES: tuple[str, ...] = ("format", "lint", "test", "audit")
"""組み込みで必ず定義されるコマンドエイリアス。ユーザー設定のカスタムエイリアスは含まない。

ツール名プリフライト（個別ツール限定実行への誘導）の検出集合に含める。
カスタムコマンド・カスタムエイリアスはpyproject.toml読込後にしか確定しないため
当面プリフライト対象外とする。
"""


class _HelpOnErrorArgumentParser(argparse.ArgumentParser):
    keep_unknown_long_options = False

    def error(self, message: str) -> typing.NoReturn:
        self.print_help(sys.stderr)
        self.exit(2, f"\n{self.prog}: error: {message}\n")

    def _parse_optional(self, arg_string: str) -> list[tuple[argparse.Action | None, str, str | None, str | None]] | None:
        parsed = super()._parse_optional(arg_string)
        if parsed is None and self.keep_unknown_long_options and arg_string.startswith("--") and "=" in arg_string:
            # pyfltr: allow-comment 未登録の等号形式は値に空白があると位置引数になり、設定読込後の再解析に渡らない。
            return super()._parse_optional(arg_string.partition("=")[0])
        return parsed


def preflight_tool_name_as_subcommand(sys_args: typing.Sequence[str]) -> None:
    if not sys_args:
        return
    candidate = sys_args[0]
    if candidate in ALL_SUBCOMMANDS:
        return
    tool_names = frozenset(pyfltr.tools.BUILTIN_COMMAND_NAMES) | frozenset(_STATIC_COMMAND_ALIASES)
    if candidate not in tool_names:
        return
    rest_args = " ".join(shlex.quote(a) for a in sys_args[1:]) if len(sys_args) > 1 else "[targets]"
    message = (
        f"{candidate!r} はツール名またはエイリアスであり、pyfltr のサブコマンドとしては受け付けられません。\n"
        f"個別ツールを実行する場合は --commands オプションを使ってください。\n"
        f"\n"
        f"実行例:\n"
        f"  pyfltr run --commands={candidate} {rest_args}\n"
        f"\n"
        f"失敗ファイルのみを再実行する tool.retry_command も既に `--commands=<tool>` 書式で出力されます。\n"
    )
    print(message, file=sys.stderr, end="")
    sys.exit(2)


def _non_negative_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"0以上の整数を指定してください: {raw!r}") from e
    if value < 0:
        raise argparse.ArgumentTypeError(f"0以上の整数を指定してください: {raw!r}")
    return value


def make_common_parent(custom_commands: collections.abc.Iterable[str] = ()) -> "_HelpOnErrorArgumentParser":
    common = _HelpOnErrorArgumentParser(add_help=False)
    common.add_argument(
        "--plan",
        action="store_true",
        help="ツールを起動せず、静的検査が選ぶ対象と設定をJSONで表示します。",
    )
    common.add_argument("-v", "--verbose", default=False, action="store_true", help="詳細な出力を表示します。")
    common.add_argument(
        "--exit-zero-even-if-formatted",
        default=False,
        action="store_true",
        help="linters/testers にエラーがある場合のみ exit 1 とします。",
    )
    common.add_argument(
        "--commands",
        default=None,
        action="append",
        help="既定の対象を指定したコマンドに置き換えます。"
        "省略すると、fast では有効なコマンドのうち高速チェックのみ、"
        "それ以外では有効な全コマンド（カスタムを含む）が対象です。"
        "複数回の指定とカンマ区切りを併用できます。"
        "例: --commands=mypy --commands=pyright,ruff-check は"
        " --commands=mypy,pyright,ruff-check と同等です。",
    )
    common.add_argument(
        "--enable",
        default=None,
        action="append",
        help="指定コマンドを一時的に有効化します。複数回指定可能で、各値はカンマ区切りも併用可能です。"
        "永続変更は `pyfltr config set` を使用してください。",
    )
    common.add_argument(
        "--disable",
        default=None,
        action="append",
        help="指定コマンドを一時的に無効化します。複数回指定可能で、各値はカンマ区切りも併用可能です。"
        "`--enable` と同一コマンドに指定された場合は `--enable` を優先します。",
    )
    common.add_argument(
        "--exclude-fence-under",
        default=None,
        action="append",
        metavar="H2_HEADING",
        help="指定したH2見出し配下のフェンス内側行をtextlint・markdownlintの検査対象から除外します。"
        "複数回指定可能で、各値はカンマ区切りも併用できます。"
        "pyproject.tomlの[tool.pyfltr] exclude-fence-under = ['## 背景']でも指定できます。",
    )
    common.add_argument("--ui", default=None, action="store_true", help="Textual UI を強制的に有効化します。")
    common.add_argument("--no-ui", default=None, action="store_true", help="Textual UI を強制的に無効化します。")
    common.add_argument(
        "--no-fix",
        default=False,
        action="store_true",
        help="run / fast / run-for-agent サブコマンドで自動付与される fix ステージを抑止します"
        "(ci サブコマンドは元から fix ステージを持ちません)。"
        "抑止する対象は fix ステージだけで、通常ステージの formatter は対象ファイルを書き換えます。"
        "ruff-format-by-check が既定で有効なため、本オプションの指定時も ruff-format による整形は行われます。"
        "書き換えを避ける場合は --commands で対象を linter へ限定してください。",
    )
    common.add_argument(
        "--quiet",
        default=None,
        action=argparse.BooleanOptionalAction,
        help="JSONL出力の成功時commandレコード省略・headerレコード縮約・"
        "precommitガイダンス（stderr）抑止をまとめて有効化します"
        "(run-for-agent は常に既定で有効。他の実行系サブコマンドも"
        f" {' / '.join(pyfltr.cli.output_format.AGENT_INDICATOR_ENVS)} のいずれかが設定されていれば既定で有効)。",
    )
    common.add_argument(
        "--stream",
        default=False,
        action="store_true",
        help="各コマンドの完了時に即座に詳細ログを表示します (非 TUI モードでのみ有効)。"
        "既定ではすべてのコマンド完了後にまとめて表示します。",
    )
    common.add_argument("--shuffle", default=False, action="store_true", help="ファイル順をシャッフルします。")
    common.add_argument("--keep-ui", default=False, action="store_true", help="正常終了後も TUI を閉じずに維持します。")
    common.add_argument(
        "--ci", default=False, action="store_true", help="CI モードで動作します(ファイル順のシャッフルと UI を無効化します)。"
    )
    common.add_argument(
        "--output-format",
        choices=sorted(pyfltr.output.formatters.FORMATTERS.keys()),
        default=None,
        help=(
            "出力形式を指定します(text/jsonl/sarif/github-annotations/code-quality、既定: text)。"
            "jsonl は LLM 向け JSON Lines 出力、sarif は SARIF 2.1.0、github-annotations は GitHub Actions 向けの注釈形式、"
            "code-quality は GitLab CI の artifacts:reports:codequality 向けの Code Climate JSON issue 形式。"
            f"未指定時は環境変数 {pyfltr.cli.output_format.OUTPUT_FORMAT_ENV} の値を使用します。"
            f"さらに環境変数 {' / '.join(pyfltr.cli.output_format.AGENT_INDICATOR_ENVS)} の"
            f"いずれかが設定されていれば既定値が jsonl になります。"
            f"(優先順位: CLI > {pyfltr.cli.output_format.OUTPUT_FORMAT_ENV} > サブコマンド既定値"
            f" > {' / '.join(pyfltr.cli.output_format.AGENT_INDICATOR_ENVS)} > text)。"
        ),
    )
    common.add_argument(
        "--output-file",
        type=pathlib.Path,
        default=None,
        help="--output-format の出力先ファイル。未指定時は stdout に出力します。"
        "jsonl 併用時、ファイルには JSONL・stdout には従来の text 出力が並行して出ます。",
    )
    common.add_argument(
        "--human-readable",
        default=False,
        action="store_true",
        help="ツールの構造化出力(JSON等)を無効化し、人間向けの元のテキスト出力を使用します。",
    )
    common.add_argument("--no-clear", default=False, action="store_true", help="実行前にターミナルをクリアしません。")
    common.add_argument(
        "--no-exclude",
        default=False,
        action="store_true",
        help="exclude/extend-exclude パターンによるファイル除外を無効化します。",
    )
    common.add_argument(
        "--no-gitignore",
        default=False,
        action="store_true",
        help=".gitignore によるファイル除外を無効化します。",
    )
    common.add_argument(
        "--allow-external-paths",
        default=False,
        action="store_true",
        help="起点ディレクトリ外の絶対パスを検査対象へ含めます。"
        "既定で除外されるツール(markdownlint・textlint・prek 等)にも対象として渡します。"
        "--work-dir には検査設定を持つプロジェクトのルートを指定してください。"
        "--work-dir は設定探索・サブプロジェクト検出・起点外判定の基準となるため、"
        "検査設定を持たないディレクトリを起点にすると、適用される除外設定と検査対象の範囲が変わります。"
        "相対パスで渡した対象は --work-dir ではなく、コマンドを起動したディレクトリを基準に解決されます。",
    )
    common.add_argument(
        "--no-archive",
        default=False,
        action="store_true",
        help="実行アーカイブ (ユーザーキャッシュ配下への全実行の保存) を無効化します。",
    )
    common.add_argument(
        "--no-cache",
        default=False,
        action="store_true",
        help="ファイル hash キャッシュ (対象ファイル未変更時の再実行スキップ) を無効化します。",
    )
    common.add_argument(
        "--no-always-targets",
        default=False,
        action="store_true",
        help="設定の pytest-always-targets に一致するテストを pytest の対象へ常時追加する処理を、この実行に限り無効化します。"
        "渡したパスに対応する通常の対象と、fast の pytest-fast-targets による対象選定は変わりません。",
    )
    common.add_argument(
        "--short-static",
        metavar="COMMANDS",
        help="実効設定で少数ファイルを短時間に調べると確認した静的ツール名をカンマ区切りで指定します。"
        "対象ファイルとツールが条件に合う静的前段は共有実行枠を待ちません。"
        "ツール自身が追加で読むファイルは制限しません。",
    )
    common.add_argument(
        "--slot-priority",
        action="store_true",
        help="この検証が取得できる実行枠で、通常の待機より優先します。実行中の検証は中断しません。",
    )
    common.add_argument(
        "--slot-short",
        action="store_true",
        help="短時間と確認した検証を短い要求として扱います。PYFLTR_RESERVE_SHORT_SLOT=1で総枠が2のときだけ有効です。",
    )
    common.add_argument(
        "--fail-fast",
        default=False,
        action="store_true",
        help="1 ツールでもエラーが発生した時点で残りのジョブを打ち切ります。"
        "起動済みサブプロセスには terminate() を送り、未開始ジョブは skipped として扱われます。",
    )
    common.add_argument(
        "--only-failed",
        default=False,
        action="store_true",
        help="同じ作業ディレクトリで行われた直前 run のアーカイブから失敗ツールと失敗ファイルを抽出し、"
        "ツール別に失敗ファイルのみを対象として再実行します"
        "(診断にファイルを持たない失敗ツールは現在の対象全体で再実行します)。"
        "直前 run が存在しない/失敗ツールが無い場合はメッセージを出力して成功終了します。"
        "想定どおり動かない場合の対処は docs/guide/troubleshooting.md を参照してください。",
    )
    common.add_argument(
        "--from-run",
        default=None,
        metavar="RUN_ID",
        help="--only-failed の参照対象 run を明示指定します(前方一致 / latest 対応)。"
        "未指定時と latest は同じ作業ディレクトリで行われた直前 run を選びます。"
        "別の作業ディレクトリの run は run_id で指定します。",
    )
    common.add_argument(
        "--changed-since",
        default=None,
        metavar="REF",
        help="git の任意の ref(ブランチ・タグ・コミットハッシュ・HEAD など)を指定し、"
        "その ref からの変更ファイルのみを対象とします。"
        "コミット差分・未コミット作業ツリー差分・ステージ済み差分の和集合でフィルタリングします。"
        "git 不在または ref が存在しない場合は警告を出力して全体実行へフォールバックします。",
    )
    common.add_argument(
        "--work-dir",
        type=pathlib.Path,
        default=None,
        help="実行前に作業ディレクトリを変更します(既定: カレントディレクトリ)。"
        "変更後のディレクトリが設定探索・サブプロジェクト検出・起点外判定の基準となります。"
        "相対パスで渡した対象は、コマンドを起動したディレクトリを基準に解決されます。",
    )
    common.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=None,
        help=(
            "linters/testers の最大並列数を指定します(既定: 8、pyproject.toml でも設定可能です)。"
            "モノレポ検出時は同一ツールのサブプロジェクト実行を同時に開始する件数の算出にも使われます。"
        ),
    )

    common.add_argument(
        "--pytest-impact-timeout",
        type=_non_negative_int,
        default=None,
        metavar="SECONDS",
        help="pytest の変更影響選択で、テストを選ぶ処理の時間上限を秒で指定します(0 で上限なし)。"
        "pyproject.toml の pytest-impact-timeout より優先します(既定: 20)。"
        "上限に達した場合は範囲内の全件を実行します。",
    )

    registered: set[str] = set()
    for command in pyfltr.tools.BUILTIN_COMMANDS:
        registered.add(command)
        common.add_argument(
            f"--{command}-args",
            help=f"{command} への追加引数を指定します。",
        )
    for command in custom_commands:
        if command in registered:
            continue
        common.add_argument(
            f"--{command}-args",
            help=f"{command} への追加引数を指定します。",
        )

    common.add_argument(
        "targets",
        nargs="*",
        type=pathlib.Path,
        help="対象のファイルまたはディレクトリを指定します(既定: カレントディレクトリ)。",
    )
    return common


def build_parser(custom_commands: collections.abc.Iterable[str] = ()) -> "_HelpOnErrorArgumentParser":
    parser = _HelpOnErrorArgumentParser(
        description=(
            "組み込みツールとプロジェクト固有チェックを統合し、"
            "多言語プロジェクトの品質チェックを一元管理する。"
            "linter・tester は並列実行する。"
            "JSON Lines 出力と MCP サーバーをコーディングエージェントから利用できる。"
        ),
        epilog=(build_epilog()),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-V", "--version", action="store_true", help="バージョンを表示します。")

    subparsers = parser.add_subparsers(
        dest="subcommand",
        required=True,
        metavar="<subcommand>",
        parser_class=_HelpOnErrorArgumentParser,
    )

    common = make_common_parent(custom_commands)

    registered: set[str] = set()
    for spec in SUBCOMMANDS:
        if spec.run_help is not None:
            run_parser = subparsers.add_parser(spec.name, parents=[common], help=spec.run_help)
            run_parser.keep_unknown_long_options = True
        elif spec.registration_key not in registered:
            assert spec.register is not None
            spec.register(subparsers)
            registered.add(spec.registration_key)

    return parser


def register_config(subparsers: typing.Any) -> None:
    # config: 設定ファイル操作（pnpm/npm config互換のget/set/delete/list）
    config_parser = subparsers.add_parser("config", help="設定ファイルを操作する。")
    config_subparsers = config_parser.add_subparsers(
        dest="config_action",
        required=True,
        metavar="<action>",
        parser_class=_HelpOnErrorArgumentParser,
    )

    config_get = config_subparsers.add_parser("get", help="設定値を取得する。")
    config_get.add_argument("key", help="設定キー名 (例: archive-max-age-days)。")
    config_get.add_argument(
        "--global",
        dest="global_",
        action="store_true",
        help="グローバル設定ファイルを対象にする。",
    )

    config_set = config_subparsers.add_parser("set", help="設定値を書き込む。")
    config_set.add_argument("key", help="設定キー名 (例: archive-max-age-days)。")
    config_set.add_argument("value", help="設定値 (型に応じて変換される)。")
    config_set.add_argument(
        "--global",
        dest="global_",
        action="store_true",
        help="グローバル設定ファイルを対象にする (不在時は自動作成)。",
    )

    config_delete = config_subparsers.add_parser("delete", help="設定値を削除する。")
    config_delete.add_argument("key", help="設定キー名。")
    config_delete.add_argument(
        "--global",
        dest="global_",
        action="store_true",
        help="グローバル設定ファイルを対象にする。",
    )

    config_list = config_subparsers.add_parser("list", help="現在の設定値を一覧表示する。")
    config_list.add_argument(
        "--global",
        dest="global_",
        action="store_true",
        help="グローバル設定ファイルを対象にする。",
    )
    config_list.add_argument(
        "--all",
        dest="all",
        action="store_true",
        help="デフォルト値のままのキーも含めて全件表示する (キー昇順)。",
    )
    config_list.add_argument(
        "--output-format",
        choices=pyfltr.output.auxiliary.OUTPUT_FORMATS,
        default=None,
        help=(
            "出力形式 (text / json / jsonl、既定: text)。"
            f"未指定時は環境変数 {pyfltr.cli.output_format.OUTPUT_FORMAT_ENV} を採用し、"
            f"{' / '.join(pyfltr.cli.output_format.AGENT_INDICATOR_ENVS)} のいずれかが設定されていれば jsonl を採用する。"
            f"(優先順位: CLI > {pyfltr.cli.output_format.OUTPUT_FORMAT_ENV}"
            f" > {' / '.join(pyfltr.cli.output_format.AGENT_INDICATOR_ENVS)} > text)。"
        ),
    )


def register_shell_completion(subparsers: typing.Any) -> None:
    gsc_parser = subparsers.add_parser(
        "generate-shell-completion",
        help="シェル補完スクリプトを出力する。",
    )
    gsc_parser.add_argument(
        "shell",
        choices=pyfltr.cli.shell_completion.SUPPORTED_SHELLS,
        help="出力するシェル種別。",
    )


def execute_shell_completion(_parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    script = pyfltr.cli.shell_completion.generate(args.shell, make_common_parent(), frozenset(ALL_SUBCOMMANDS))
    print(script, end="")
    return 0


def _register_mcp_subparser(subparsers: typing.Any) -> None:
    subparsers.add_parser(
        "mcp",
        help="MCP サーバーを stdio で起動する。",
    )


def _register_verification_sync(subparsers: typing.Any) -> None:
    parser = subparsers.add_parser("verification-sync", help="形式検証の記録を更新する。")
    parser.add_argument("--update", type=pathlib.Path, required=True, metavar="SKILL")


@dataclasses.dataclass(frozen=True)
class Subcommand:
    name: str
    epilog: str
    run_help: str | None = None
    register: typing.Callable[[typing.Any], None] | None = None
    execute: typing.Callable[[argparse.ArgumentParser, argparse.Namespace], int] | None = None
    registration_key: str = ""


SUBCOMMANDS: tuple[Subcommand, ...] = (
    Subcommand(
        "ci", "  ci               CI モードで実行する。フォーマッターの変更も失敗扱い。\n", run_help="CI モードで実行する。"
    ),
    Subcommand(
        "run", "  run              通常実行。フォーマッターの変更は成功扱いで fix ステージ有効。\n", run_help="通常実行。"
    ),
    Subcommand(
        "fast",
        "  fast             既定では高速チェックのみ実行 (--commands=fast 相当)。\n",
        run_help="既定では高速チェックのみ実行。",
    ),
    Subcommand(
        "run-for-agent",
        "  run-for-agent    run の互換用別名 (JSONL 出力と静音モードを既定化)。通常は run を使う。\n",
        run_help="run の互換用別名 (通常は run を使う)。",
    ),
    Subcommand(
        "config",
        "  config <action>  設定ファイルを操作する (get / set / delete / list)。\n",
        register=register_config,
        execute=pyfltr.tool_types.FunctionRef[[argparse.ArgumentParser, argparse.Namespace], int](
            "pyfltr.cli.config_subcmd", "execute"
        ),
        registration_key="config",
    ),
    Subcommand(
        "generate-shell-completion",
        "  generate-shell-completion <shell>\n                   シェル補完スクリプトを出力する (bash / powershell)。\n",
        register=register_shell_completion,
        execute=execute_shell_completion,
        registration_key="shell",
    ),
    Subcommand(
        "list-runs",
        "  list-runs        実行アーカイブ内の run 一覧を表示する。\n",
        register=pyfltr.cli.runs.register_subparsers,
        execute=pyfltr.tool_types.FunctionRef[[argparse.ArgumentParser, argparse.Namespace], int](
            "pyfltr.cli.runs", "execute_list_runs"
        ),
        registration_key="runs",
    ),
    Subcommand(
        "show-run",
        "  show-run <run_id>\n                   指定 run の詳細 (meta・ツール別サマリ・diagnostic・生出力) を表示する。\n",
        register=pyfltr.cli.runs.register_subparsers,
        execute=pyfltr.tool_types.FunctionRef[[argparse.ArgumentParser, argparse.Namespace], int](
            "pyfltr.cli.runs", "execute_show_run"
        ),
        registration_key="runs",
    ),
    Subcommand(
        "command-info",
        "  command-info <command>\n"
        "                   ツール起動方式(runner / 実行ファイル / 最終コマンドライン等)の解決結果を表示する。\n",
        register=pyfltr.cli.command_info.register_subparsers,
        execute=pyfltr.tool_types.FunctionRef[[argparse.ArgumentParser, argparse.Namespace], int](
            "pyfltr.cli.command_info", "execute_command_info"
        ),
        registration_key="command-info",
    ),
    Subcommand(
        "mcp",
        "  mcp              MCP サーバーを stdio で起動する。\n",
        register=_register_mcp_subparser,
        execute=lambda _parser, args: pyfltr.cli.mcp_server.execute_mcp(args),
        registration_key="mcp",
    ),
    Subcommand(
        "grep",
        "  grep <pattern> [paths...]\n                   ファイル群から正規表現に一致する行を検索する (ignore 尊重)。\n",
        register=pyfltr.cli.grep_subcmd.register_subparsers,
        execute=pyfltr.tool_types.FunctionRef[[argparse.ArgumentParser, argparse.Namespace], int](
            "pyfltr.cli.grep_subcmd", "execute_grep"
        ),
        registration_key="grep",
    ),
    Subcommand(
        "verification-sync",
        "  verification-sync --update <skill>\n                   実行済みの形式検証の記録を更新する。\n",
        register=_register_verification_sync,
        execute=pyfltr.tool_types.FunctionRef[[argparse.ArgumentParser, argparse.Namespace], int](
            "pyfltr.cli.verification_sync_subcmd", "execute"
        ),
        registration_key="verification-sync",
    ),
    Subcommand(
        "replace",
        "  replace <pattern> <replacement> [paths...]\n"
        "                   grep と同じ引数体系で置換する (履歴保存・undo 対応)。\n",
        register=pyfltr.cli.replace_subcmd.register_subparsers,
        execute=pyfltr.tool_types.FunctionRef[[argparse.ArgumentParser, argparse.Namespace], int](
            "pyfltr.cli.replace_subcmd", "execute_replace"
        ),
        registration_key="replace",
    ),
)

ALL_SUBCOMMANDS: tuple[str, ...] = tuple(spec.name for spec in SUBCOMMANDS)
"""補完と入力判定でも使う、登録表から導出した全サブコマンド。"""


def build_epilog() -> str:
    return (
        "サブコマンド:\n"
        + "".join(spec.epilog for spec in SUBCOMMANDS)
        + "\nドキュメント: https://ak110.github.io/pyfltr/\nllms.txt: https://ak110.github.io/pyfltr/llms.txt"
    )
