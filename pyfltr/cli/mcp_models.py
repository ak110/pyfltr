from __future__ import annotations

import typing

import pydantic

import pyfltr.command.verification_evidence
import pyfltr.state.archive


class RunSummaryModel(pydantic.BaseModel):
    """run一覧の1件分サマリ。`list_runs`ツールの戻り値要素。"""

    run_id: str = pydantic.Field(description="runの識別子（ULID）。")
    started_at: str | None = pydantic.Field(default=None, description="実行開始日時（時差付きローカル時刻、ISO 8601）。")
    finished_at: str | None = pydantic.Field(
        default=None, description="完了または中断を確認した日時（時差付きローカル時刻、ISO 8601）。"
    )
    exit_code: int | None = pydantic.Field(default=None, description="終了コード。0 = 成功、1 = 失敗。")
    status: pyfltr.state.archive.RunStatus = pydantic.Field(
        description="実行中（running）、完了（completed）、中断（interrupted）、終了状態不明（unknown）。"
    )
    interruption_reason: pyfltr.state.archive.InterruptionReason | None = pydantic.Field(
        default=None, description="確認した中断理由。MCP処理の取消（mcp_cancelled）または割り込み（keyboard_interrupt）。"
    )
    commands: list[str] = pydantic.Field(default_factory=list, description="実行したコマンド名の一覧。")
    files: int | None = pydantic.Field(default=None, description="対象ファイル数。")
    cwd: str | None = pydantic.Field(
        default=None,
        description="実行起点の作業ディレクトリ。`run`の`only_failed`で別の作業ディレクトリのrunを`from_run`へ指定するときに使う。",
    )


_LAUNCH_BOUNDARY_DESCRIPTION = (
    "テスターのプロセスを起動する前に記録した開始境界（時差付きローカル時刻、ISO 8601）。"
    "同じrunの整形（fix段・formatter段）が終わった時刻を含む1秒の区間が過ぎてから記録するため、"
    "更新時刻が秒単位のファイルでも、更新時刻の上限（秒+0.999999999）がこの値より前なら起動前に最後の更新を終えている。"
    "起動を試みた事実だけを示し、成否は`status`で判定する（実行ファイルが見つからない起動失敗も`failed`で記録する）。"
    "テスター以外、スキップ・キャッシュ復元などプロセスを起動していない結果、本項目を記録しないバージョンの古いrunでは項目を省く。"
)


class SlowTestModel(pydantic.BaseModel):
    """遅いテスト1件分。`CommandSummaryModel.slow_tests`と`CommandMetaModel.slow_tests`の要素。"""

    nodeid: str = pydantic.Field(
        description="テスター共通の識別子。pytestはnodeid、vitestはファイルパスとテスト名を連結した形式。"
    )
    phase: str = pydantic.Field(description="計測区間。pytestはsetup / call / teardown、区間を区別しないvitestはtest。")
    seconds: float = pydantic.Field(description="対象のフェーズの所要秒数。")


class FixStageTimingModel(pydantic.BaseModel):
    elapsed: float = pydantic.Field(description="修正段の所要秒数。")
    started_at: str | None = pydantic.Field(description="修正段の開始時刻（時差付きローカル時刻、ISO 8601）。")
    finished_at: str | None = pydantic.Field(description="修正段の終了時刻（時差付きローカル時刻、ISO 8601）。")
    status: str = pydantic.Field(description="修正段の成否。")


class CommandSummaryModel(pydantic.BaseModel):
    """コマンドごとのサマリ。`run`と`show_run`ツールの戻り値内要素。"""

    command: str | None = pydantic.Field(default=None, description="コマンド名。")
    status: str | None = pydantic.Field(
        default=None,
        description="実行ステータス（succeeded / formatted / failed / skipped / warning / resolution_failed）。",
    )
    diagnostics: int | None = pydantic.Field(default=None, description="diagnosticの件数。")
    elapsed: float | None = pydantic.Field(
        default=None,
        description=("対象のコマンドの実行に要した秒数。runのキャッシュ復元結果では、保存元の実行に要した秒数を返す。"),
    )
    started_at: str | None = pydantic.Field(
        default=None,
        description=(
            "ツール本体の実行を始めた時刻（時差付きローカル時刻、ISO 8601）。"
            "実行していない結果（スキップ・キャッシュ復元）と古いrunではNone。"
        ),
    )
    finished_at: str | None = pydantic.Field(
        default=None,
        description="ツール本体の実行を終えた時刻（時差付きローカル時刻、ISO 8601）。設定条件は`started_at`と同じ。",
    )
    launch_boundary_at: str | None = pydantic.Field(default=None, description=_LAUNCH_BOUNDARY_DESCRIPTION)
    fix_stage: FixStageTimingModel | None = pydantic.Field(default=None, description="修正段を実行した場合の記録。")
    slow_tests: list[SlowTestModel] = pydantic.Field(
        default_factory=list,
        description="テスターが報告した遅いテストの上位一覧（秒数降順）。",
    )

    @pydantic.model_serializer(mode="wrap")
    def _omit_unrecorded_timing(
        self,
        handler: pydantic.SerializerFunctionWrapHandler,
    ) -> dict[str, typing.Any]:
        serialized = typing.cast(dict[str, typing.Any], handler(self))
        if self.launch_boundary_at is None:
            serialized.pop("launch_boundary_at", None)
        if self.fix_stage is None:
            serialized.pop("fix_stage", None)
        return serialized


class DiagnosticMessageModel(pydantic.BaseModel):
    """集約diagnostic内の1指摘分。`DiagnosticModel.messages`の要素。"""

    line: int | None = pydantic.Field(default=None, description="行番号。")
    col: int | None = pydantic.Field(default=None, description="列番号。")
    end_line: int | None = pydantic.Field(
        default=None,
        description="診断範囲の終了行。終了位置を出力するツールで設定される。",
    )
    end_col: int | None = pydantic.Field(
        default=None,
        description=(
            "診断範囲の終了列。終了位置を出力するツールで設定される。"
            "textlintはノード先頭からの累積位置を返す仕様で、行内オフセットではない。"
            "biomeは行内オフセットを返す。"
        ),
    )
    rule: str | None = pydantic.Field(default=None, description="ルール識別子。")
    severity: str | None = pydantic.Field(
        default=None,
        description="severity（error / warning / info）。未対応ツールはNone。",
    )
    fix: str | None = pydantic.Field(default=None, description="自動修正可能な場合の修正内容。")
    msg: str | None = pydantic.Field(default=None, description="エラーメッセージ。")


class DiagnosticModel(pydantic.BaseModel):
    """`(command, file)`単位で集約されたdiagnosticエントリ。

    `show_run_diagnostics`ツールの戻り値内要素。`messages`に個別指摘を保持する。
    """

    command: str | None = pydantic.Field(default=None, description="コマンド名。")
    file: str | None = pydantic.Field(default=None, description="対象ファイルパス。")
    messages: list[DiagnosticMessageModel] = pydantic.Field(
        default_factory=list,
        description="`(line, col, rule)`昇順で並ぶ個別指摘のリスト。",
    )


class SlotWaitModel(pydantic.BaseModel):
    """検証の実行枠を取得するまでの待機区間。`RunTimingModel.slot_waits`の要素。"""

    kind: str | None = pydantic.Field(
        default=None,
        description="待機の種別。現行バージョンはinitial（最初の取得）だけを記録する。途中で譲る機能を撤去する前の実行にはreacquire（譲った後の取り直し）も残る。",
    )
    sequence: int | None = pydantic.Field(
        default=None, description="initialは0。撤去前の実行のreacquireは譲るたびに1から増える番号。"
    )
    started_at: str | None = pydantic.Field(default=None, description="待機を始めた時刻（時差付きローカル時刻、ISO 8601）。")
    finished_at: str | None = pydantic.Field(
        default=None, description="待機を終えた時刻（時差付きローカル時刻、ISO 8601）。未完了の区間はNone。"
    )
    elapsed: float | None = pydantic.Field(default=None, description="待機の秒数。未完了の区間はNone（0秒と区別する）。")
    outcome: str | None = pydantic.Field(
        default=None,
        description=(
            "終了の理由。acquired（取得）・inherited（祖先プロセスの所有を継承）・aborted（中断）・"
            "interrupted（Ctrl+C）・failed（その他の例外）。未完了の区間はNone。"
        ),
    )


class RunTimingModel(pydantic.BaseModel):
    """runの経過時間と実行枠の待機区間の要約。値が確定していない項目はNoneとする。"""

    measured: bool = pydantic.Field(description="実行枠の待機を計測したか。偽は未計測を示し、待機時間0秒とは異なる。")
    run_elapsed: float | None = pydantic.Field(
        default=None, description="run全体の経過秒数。完了記録の無いrun（実行中・強制終了）はNone。"
    )
    slot_waits: list[SlotWaitModel] | None = pydantic.Field(
        default=None, description="実行枠の待機区間の一覧。未計測のrunはNone。"
    )
    slot_wait_total: float | None = pydantic.Field(
        default=None, description="待機区間の秒数の合計。未計測、または未完了の区間がある場合はNone。"
    )
    unfinished_slot_waits: int | None = pydantic.Field(default=None, description="未完了の待機区間の数。未計測のrunはNone。")


class RunOverviewModel(pydantic.BaseModel):
    """runの概要（meta + 経過時間の要約 + コマンド別サマリ）。`show_run`ツールの戻り値。

    ツール本体の秒数は`commands[].elapsed`、本体区間は`commands[].started_at`・`finished_at`が持つ。
    並行して動いたツールの秒数の合計はrun全体の経過と一致しない。
    """

    run_id: str = pydantic.Field(description="runの識別子（ULID）。")
    meta: dict[str, typing.Any] = pydantic.Field(
        description=(
            "実行の状態（status）と、version・cwd・verification_input・commands・files・exit_code・"
            "started_at・finished_at・interruption_reasonの保存済みの項目。"
        )
    )
    timing: RunTimingModel = pydantic.Field(description="run全体の経過と実行枠の待機区間の要約。")
    commands: list[CommandSummaryModel] = pydantic.Field(description="コマンド別サマリ一覧。")


class CommandMetaModel(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(
        json_schema_extra={
            "description": (
                "コマンドのmeta情報。`CommandDiagnosticsModel.command_meta`の値。\n\n"
                "保存済みの既知の項目を保持する。過去のコマンド列・再試行コマンドは返さない。\n"
                "`hint_urls`・`hints`は`CommandDiagnosticsModel`の同名フィールドが返す。\n"
                "`slow_tests`・`pytest_executions`は保存されている場合だけ直列化する。"
            )
        }
    )

    command: str = pydantic.Field(description="コマンド名。")
    type: str = pydantic.Field(description="コマンドの種別（formatter / linter / tester）。")
    status: str = pydantic.Field(
        description=("実行ステータス（succeeded / formatted / skipped / failed / warning / resolution_failed）。"),
    )
    returncode: int | None = pydantic.Field(
        default=None,
        description="ツールの終了コード。対象ファイル0件等で起動しなかった場合はNone。",
    )
    files: int = pydantic.Field(description="対象ファイル数。")
    elapsed: float | None = pydantic.Field(description="保存した結果の処理秒数。通常段を計測していない記録ではNone。")
    started_at: str | None = pydantic.Field(
        default=None,
        description="保存した処理の開始時刻（時差付きローカル時刻、ISO 8601）。時刻が記録されていない場合は省略する。",
    )
    finished_at: str | None = pydantic.Field(
        default=None,
        description="保存した処理の終了時刻（時差付きローカル時刻、ISO 8601）。時刻が記録されていない場合は省略する。",
    )
    launch_boundary_at: str | None = pydantic.Field(default=None, description=_LAUNCH_BOUNDARY_DESCRIPTION)
    diagnostics: int = pydantic.Field(description="diagnosticの件数。")
    slow_tests: list[SlowTestModel] = pydantic.Field(
        default_factory=list,
        description="テスターが報告した遅いテストの上位一覧（秒数降順）。",
    )
    pytest_executions: list[pyfltr.command.verification_evidence.PytestExecution] = pydantic.Field(
        default_factory=list,
        description="実際に起動したpytestごとの対象、確認できた設定、時刻、終了状態。",
    )

    @pydantic.model_serializer(mode="wrap")
    def _omit_unsaved_optional_fields(
        self,
        handler: pydantic.SerializerFunctionWrapHandler,
    ) -> dict[str, typing.Any]:
        serialized = typing.cast(dict[str, typing.Any], handler(self))
        for field_name in ("slow_tests", "pytest_executions", "started_at", "finished_at", "launch_boundary_at"):
            if field_name not in self.model_fields_set:
                serialized.pop(field_name, None)
        return serialized


class CommandDiagnosticsModel(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(
        json_schema_extra={
            "description": (
                "コマンドの詳細情報（`tool.json`のmeta情報 + diagnostics.jsonl全件）。"
                "`show_run_diagnostics`ツールの戻り値。\n\n"
                "`command_meta`は保存済みの既知の項目を`CommandMetaModel`として返す。\n\n"
                "JSONL本体・`tool.json`の双方で`hint_urls`キー（アンダースコア区切り）を採用するため、\n"
                "Pydantic側でも属性名・出力キー名ともに`hint_urls`で揃える。\n"
                "同様に`hints`キーも`tool.json`と同名で揃える。"
            )
        }
    )

    command_meta: CommandMetaModel = pydantic.Field(description="コマンドのmeta情報。")
    diagnostics: list[DiagnosticModel] = pydantic.Field(description="diagnosticの全件一覧。")
    hint_urls: dict[str, str] | None = pydantic.Field(
        default=None,
        description="rule ID → ドキュメントURLの辞書。URLを生成できたruleのみ含める。",
    )
    hints: dict[str, str] | None = pydantic.Field(
        default=None,
        description="rule ID → 短い修正ヒント文字列の辞書。ヒントを持つruleのみ含める。",
    )
    total_diagnostics: int | None = pydantic.Field(
        default=None,
        description="範囲指定時だけ返す、対象コマンドの個別指摘の総数。",
    )
    next_offset: int | None = pydantic.Field(
        default=None,
        description="範囲指定時だけ返す、続きを取得する`offset`。続きが無ければnull。",
    )

    @pydantic.model_serializer(mode="wrap")
    def _omit_range_fields_without_range(
        self,
        handler: pydantic.SerializerFunctionWrapHandler,
    ) -> dict[str, typing.Any]:
        serialized = typing.cast(dict[str, typing.Any], handler(self))
        for field_name in ("total_diagnostics", "next_offset"):
            if field_name not in self.model_fields_set:
                serialized.pop(field_name, None)
        return serialized


class OutputRangeModel(pydantic.BaseModel):
    """`show_run_output`へ範囲を指定した場合の、コマンド1件分の出力ログ。"""

    text: str = pydantic.Field(description="範囲内の行を改行込みで連結した文字列。")
    offset: int = pydantic.Field(description="返した最初の行の位置（0始まり）。")
    returned_lines: int = pydantic.Field(description="返した行数。")
    total_lines: int = pydantic.Field(description="出力ログ全体の行数。")
    next_offset: int | None = pydantic.Field(description="続きを取得する`offset`。続きが無ければnull。")


class RunWarningModel(pydantic.BaseModel):
    """実行中に発行された警告1件。`RunResult.warnings`の要素。"""

    source: str = pydantic.Field(description="警告の発生源（config / tool-resolve / only-failed など）。")
    message: str = pydantic.Field(description="警告の本文。原因と、処理を続行した場合はその結果を含む。")
    hint: str = pydantic.Field(description="次に行う操作。対処が不要な場合は対応不要であることを示す。")


class RunResult(pydantic.BaseModel):
    """`run`ツールの戻り値。

    完了判定の6項目は`pyfltr.command.completion.RunCompletion`の値をそのまま転記する。
    CLI JSONLの`summary`も同じ値を返す。
    """

    run_id: str | None = pydantic.Field(
        default=None,
        description=(
            "実行アーカイブの参照キー（ULID）。early exit・初期化失敗時はNone。"
            "初期化失敗の理由はwarningsのsource=archiveで示す。実行の有無は表さない。"
        ),
    )
    exit_code: int = pydantic.Field(
        description=(
            "終了コード。0 = 成功、1 = 診断・formatterによる書き換え・ツール失敗のいずれかがある。"
            "対象へ到達してチェックを完了したかは`completion`で判定する。"
        )
    )
    completion: typing.Literal["completed", "incomplete", "not_reached"] = pydantic.Field(
        description=(
            "対象到達と実行完了の区分。最初に読む項目。"
            "`completed`は指定した全対象へ到達し、全コマンドが対象を評価し終えたことを示し、診断の有無は問わない。"
            "`incomplete`は一部のコマンドまたは対象が未完了であり、`incomplete_commands`・`missing_targets`・"
            "`fully_excluded_files`・`skipped_reason`・`warnings`で理由を確認する。"
            "`not_reached`はどのコマンドも対象を評価しなかったことを示す。"
        )
    )
    files_reached: int = pydantic.Field(description="対象解決後に実行へ渡したファイル数。early exit時は0。")
    completed_commands: list[str] = pydantic.Field(
        description=(
            "1件以上の対象を評価し、skip・ツール解決失敗・時間上限超過ではない結果を返したコマンド名。"
            "pytestの変更影響選択で影響するテストが無く、実行0件で成功した場合も含む。"
        ),
    )
    incomplete_commands: list[str] = pydantic.Field(
        description=(
            "対象のチェックを完了しなかったコマンド名。"
            "skip、ツール解決失敗、時間上限超過、および`commands`へ指定したが設定で無効化されたコマンドを含む。"
            "対象ファイルが無いためのskipは、`commands`でコマンド名を明示した場合だけ含む。"
        ),
    )
    missing_targets: list[str] = pydantic.Field(description="`paths`へ直接指定したが存在しなかった対象。")
    fully_excluded_files: list[str] = pydantic.Field(
        description="`paths`へ直接指定したが除外設定・`.gitignore`で全て対象外になった対象。",
    )
    failed: list[str] = pydantic.Field(description="失敗したコマンド名の一覧。")
    commands: list[CommandSummaryModel] = pydantic.Field(
        default_factory=list,
        description="コマンド別サマリ一覧（status・diagnostics件数）。",
    )
    skipped_reason: str | None = pydantic.Field(
        default=None,
        description=(
            "指定した検査の全部または一部が実行されなかった理由。"
            "`only_failed=True`の対象限定で検査が除外された場合（early exitと、一部の検査だけが除外された場合の双方）と、"
            "設定で無効化された検査を`commands`へ指定した場合に設定される。"
        ),
    )
    retry_commands: dict[str, str] = pydantic.Field(
        default_factory=dict,
        description="失敗コマンドの再実行シェルコマンド辞書（コマンド名 → shell文字列）。成功・cachedは省略。",
    )
    warnings: list[RunWarningModel] = pydantic.Field(
        default_factory=list,
        description="実行中に発行された警告。`hint`があれば対処に従う。",
    )
    guidance: list[str] = pydantic.Field(
        default_factory=list,
        description=(
            "次に行う操作の案内（英語、CLIのJSONL `summary.guidance`と同じ文面）。"
            "失敗またはformatterによる書き換えがあった場合だけ設定される。"
        ),
    )


class GrepMatchModel(pydantic.BaseModel):
    """`grep`ツールの1マッチ分。"""

    file: str = pydantic.Field(
        description="マッチを検出したファイルパス。区切りは`/`へ統一するため、Windowsでも`C:/...`形式となる。"
    )
    line: int = pydantic.Field(description="マッチ開始行番号（1-origin）。")
    col: int = pydantic.Field(description="マッチ開始列番号（1-origin、文字単位）。")
    end_col: int | None = pydantic.Field(default=None, description="マッチ終了列番号（1-origin）。")
    match_text: str = pydantic.Field(description="マッチした文字列。")
    line_text: str = pydantic.Field(description="マッチを含む行の本文（改行除く）。")
    before: list[str] = pydantic.Field(default_factory=list, description="`-B`コンテキストの前行群。")
    after: list[str] = pydantic.Field(default_factory=list, description="`-A`コンテキストの後行群。")
    line_text_offset: int = pydantic.Field(
        default=0, description="`line_text`を切り出した開始位置（0-origin文字数）。行頭から切り出した場合は0。"
    )
    truncated: list[str] = pydantic.Field(
        default_factory=list,
        description="切り詰めが発生したフィールド名の一覧（line_text / match_text / before / after）。",
    )


class GrepFileCountModel(pydantic.BaseModel):
    """`grep`の集計モード`count`の1ファイル分。"""

    file: str = pydantic.Field(description="対象ファイルパス。区切りは`/`へ統一するため、Windowsでも`C:/...`形式となる。")
    count: int = pydantic.Field(description="対象のファイルのマッチ件数。")


class GrepFileResultModel(pydantic.BaseModel):
    """適応出力における1ファイル分の件数と返却対象マッチ。"""

    file: str = pydantic.Field(description="対象ファイルパス。")
    count: int = pydantic.Field(description="省略前の対象のファイルの全マッチ件数。")
    matches: list[dict[str, typing.Any]] = pydantic.Field(
        default_factory=list,
        description="返却するマッチ。fileは外側のfileフィールドを参照する。空なら件数だけを返す。",
    )


class GrepResultModel(pydantic.BaseModel):
    """`grep`ツールの戻り値。"""

    matches: list[GrepMatchModel] = pydantic.Field(description="マッチ一覧。")
    file_results: list[GrepFileResultModel] = pydantic.Field(
        default_factory=list,
        description="mixed/grouped/countsモードのファイル別結果。",
    )
    output_mode: str = pydantic.Field(
        default="full",
        description="出力モード（full / mixed / grouped / counts / sampled）。",
    )
    total_matches: int = pydantic.Field(description="全マッチ件数。")
    files_scanned: int = pydantic.Field(description="走査したファイル数。")
    exit_code: int = pydantic.Field(description="終了コード。マッチあり=0、マッチなし=1。")
    returned_matches: int = pydantic.Field(default=0, description="本文を返したマッチ件数。")
    omitted_matches: int = pydantic.Field(default=0, description="本文を省略したマッチ件数。")
    omitted_files: int = pydantic.Field(default=0, description="ファイル名も返さなかった該当ファイル数。")
    guidance: list[str] = pydantic.Field(default_factory=list, description="再検索または置換へ進むための案内。")
    warnings: list[str] = pydantic.Field(
        default_factory=list,
        description="実行中に発行された警告メッセージ。対処がある警告は本文に続けて対処を含む。",
    )
    fully_excluded_files: list[str] = pydantic.Field(
        default_factory=list,
        description="直接指定がexclude / .gitignoreで対象外になったファイル一覧。",
    )
    missing_targets: list[str] = pydantic.Field(
        default_factory=list,
        description="直接指定したが存在しなかったファイル一覧。",
    )
    summary_mode: str | None = pydantic.Field(
        default=None,
        description="集計モード（files_with_matches / count / files_without_match）。未指定時はNone。",
    )
    files_with_matches: list[str] = pydantic.Field(
        default_factory=list,
        description=('`summary_mode="files_with_matches"`時のマッチを含むファイル一覧。区切りは`/`へ統一する。'),
    )
    file_counts: list[GrepFileCountModel] = pydantic.Field(
        default_factory=list,
        description='`summary_mode="count"`時のファイル別マッチ件数。',
    )
    files_without_match: list[str] = pydantic.Field(
        default_factory=list,
        description=('`summary_mode="files_without_match"`時のマッチを含まないファイル一覧。区切りは`/`へ統一する。'),
    )


class ReplaceFileChangeModel(pydantic.BaseModel):
    """`replace`ツールの1ファイル変更分。"""

    file: str = pydantic.Field(description="変更対象ファイルパス。区切りは`/`へ統一するため、Windowsでも`C:/...`形式となる。")
    count: int = pydantic.Field(description="置換箇所数。")


class ReplaceChangeRecordModel(pydantic.BaseModel):
    """`replace`ツールの1置換箇所。`show_changes=True`時に`ReplaceResultModel.changes`へ含まれる。"""

    file: str = pydantic.Field(description="対象ファイルパス。区切りは`/`へ統一するため、Windowsでも`C:/...`形式となる。")
    line: int = pydantic.Field(description="置換対象行番号（1-origin）。")
    col: int = pydantic.Field(description="置換開始列番号（1-origin）。")
    before_line: str = pydantic.Field(description="置換前の行本文。")
    after_line: str = pydantic.Field(description="置換後の行本文。")


class ReplaceResultModel(pydantic.BaseModel):
    """`replace`ツールの戻り値。"""

    replace_id: str | None = pydantic.Field(
        default=None,
        description="replace履歴の識別子（ULID）。dry_run=True時はNone。",
    )
    dry_run: bool = pydantic.Field(description="dry-runモードか否か。")
    files_changed: int = pydantic.Field(description="変更が発生したファイル数。")
    total_replacements: int = pydantic.Field(description="置換箇所の総数。")
    file_changes: list[ReplaceFileChangeModel] = pydantic.Field(description="ファイルごとの変更サマリ。")
    changes: list[ReplaceChangeRecordModel] = pydantic.Field(
        default_factory=list,
        description="`show_changes=True`時の各置換箇所の変更前後（空リストで省略）。",
    )
    exit_code: int = pydantic.Field(description="終了コード。0 = 成功、1 = 読み込めずにスキップしたファイルあり。")
    fully_excluded_files: list[str] = pydantic.Field(
        default_factory=list,
        description="直接指定がexclude / .gitignoreで対象外になったファイル一覧。",
    )
    missing_targets: list[str] = pydantic.Field(
        default_factory=list,
        description="直接指定したが存在しなかったファイル一覧。",
    )
    warnings: list[str] = pydantic.Field(
        default_factory=list,
        description="実行中に発行された警告メッセージ。対処がある警告は本文に続けて対処を含む。",
    )


class ReplaceUndoModel(pydantic.BaseModel):
    """`replace_undo`ツールの戻り値。"""

    replace_id: str = pydantic.Field(description="undo対象のreplace識別子（ULID）。")
    restored: list[str] = pydantic.Field(description="復元に成功したファイルパスの一覧。区切りは`/`へ統一する。")
    skipped: list[str] = pydantic.Field(
        description="ハッシュ不一致でスキップされたファイルパスの一覧（force=False時）。区切りは`/`へ統一する。",
    )
    exit_code: int = pydantic.Field(description="終了コード。skippedあり=1、全件復元=0。")
    warnings: list[str] = pydantic.Field(default_factory=list, description="取り消し時に発行された警告メッセージ。")


class ReplaceHistoryFileModel(pydantic.BaseModel):
    """replace履歴の対象ファイル1件分。"""

    file: str = pydantic.Field(
        description="対象ファイルパス。区切りは保存時に`/`へ統一するため、Windowsでも`C:/...`形式となる。"
    )
    records_count: int = pydantic.Field(description="対象のファイルの置換件数。")


class ReplaceHistoryEntryModel(pydantic.BaseModel):
    """replace履歴の1件分。`before_content`と`records`は応答に含めない。"""

    replace_id: str = pydantic.Field(description="replace識別子（ULID）。")
    saved_at: str | None = pydantic.Field(default=None, description="保存日時（時差付きローカル時刻、ISO 8601）。")
    command: dict[str, typing.Any] = pydantic.Field(
        default_factory=dict,
        description="実行時のパターン（pattern）・置換式（replacement）・固定文字列指定（fixed_strings）・エンコーディング（encoding）。",
    )
    files: list[ReplaceHistoryFileModel] = pydantic.Field(
        default_factory=list,
        description="対象ファイルと置換件数の一覧。",
    )


class ReplaceHistoryModel(pydantic.BaseModel):
    """`replace_history`ツールの戻り値。"""

    action: str = pydantic.Field(description="実行したaction（list / show）。")
    entries: list[ReplaceHistoryEntryModel] = pydantic.Field(
        default_factory=list,
        description='履歴一覧。`action="show"`時は1件のみ。',
    )


class CommandInfoModel(pydantic.BaseModel):
    """`command_info`ツールの戻り値。"""

    command: str = pydantic.Field(description="対象のツール名。")
    resolved: bool = pydantic.Field(description="起動方式の解決に成功したか否か。")
    info: dict[str, typing.Any] = pydantic.Field(
        description="解決結果の詳細（runner・実行ファイル・最終コマンドラインなど）。解決失敗時は`error`キーを含む。",
    )


class ConfigResultModel(pydantic.BaseModel):
    """`config`ツールの戻り値。actionごとに使うフィールドが異なる。"""

    action: str = pydantic.Field(description="実行したaction（get / set / delete / list）。")
    path: str = pydantic.Field(description="操作対象の設定ファイルパス。")
    key: str | None = pydantic.Field(default=None, description="対象の設定キー名。listでは未使用。")
    value: typing.Any = pydantic.Field(default=None, description="getまたはsetの設定値。")
    is_default: bool | None = pydantic.Field(default=None, description="getの値が既定値由来か否か。")
    existed: bool | None = pydantic.Field(default=None, description="deleteで対象キーが書かれていたか否か。")
    values: dict[str, typing.Any] = pydantic.Field(
        default_factory=dict,
        description="listの設定値一覧。include_defaults=True時は値と既定値由来か否かを含む。",
    )
    warnings: list[str] = pydantic.Field(
        default_factory=list,
        description="操作中に発行された警告メッセージ。対処がある警告は本文に続けて対処を含む。",
    )


NoExcludeArg = typing.Annotated[
    bool, pydantic.Field(description="Trueでpyfltr設定の`exclude`・`extend-exclude`による除外を無効にする。")
]


NoGitignoreArg = typing.Annotated[bool, pydantic.Field(description="Trueで`.gitignore`による除外を無効にする。")]
