---
name: output-format
user-invocable: false
description: >
  出力・ログ・MCPの応答を扱う次のファイルを編集するときに使う。

  pyfltr/output/配下・pyfltr/cli/output_format.py・pyfltr/cli/pipeline.py・pyfltr/cli/pipeline_targets.py・pyfltr/cli/run_storage.py・pyfltr/cli/parser.py・
  pyfltr/cli/mcp_models.py・pyfltr/cli/mcp_server.py・pyfltr/cli/mcp_run_tools.py・pyfltr/cli/mcp_runs_tools.py・pyfltr/cli/mcp_grep_tools.py・tests/cli/mcp_models_test.py・pyfltr/command/completion.py・
  pyfltr/command/core_.py・pyfltr/command/dispatcher.py・
  tests/command/completion_test.py・tests/output/jsonl_test.py・tests/integration/output_format_test.py・tests/cli/pipeline_test.py・tests/cli/main_test.py・
  tests/output/sarif_test.py・tests/output/code_quality_test.py・tests/integration/llmstxt_test.py・
  docs/guide/usage.md・docs/development/architecture.md・mkdocs.yml を編集する際に使用する。
  ファイルを問わず、pyfltrがCLIとMCPで返すエラー・警告・案内の文面を書く際にも使用する。
---

# pyfltrの出力形式とlogger・LLM出力スキーマ

人とエージェントが実行結果から次の操作を判断できるよう、表示と構造化出力の意味をそろえる。

## logger役割分担

警告を重複や欠落なく最終的な読み手に届ける。

pyfltrは3系統のlogger（root system / `pyfltr.textout` / `pyfltr.structured`）を使い分ける。
役割とformat別の出力先・levelの切替は`docs/development/architecture.md`の「logger 3系統と出力形式」節に集約する。
JSONLの`warning`レコードとして最終消費主体へ配送した実行時警告は、root loggerからstderrへ重複出力しない。
配送が完了しなかった警告と、MCP内部の一時JSONLにだけ書いた警告はstderrへ通知する。

## エラー・警告の文面

pyfltrの出力は人間とコーディングエージェントの双方が読み、読んだ主体は出力だけから次の操作を決める。
事実だけの文面は、読み手に原因の推測と対処の探索を強いて誤った操作を招く。

- エラーと警告には、原因に加えて次に行う操作を書く。
  続行してよいか、何を実行・設定するか、
  実行できない場合の代替手段を、読み手の状況に合わせて選ぶ
- 処理を続行した警告には、続行した結果（既定値で続行した、キーを無視した、スキップした）も書く
- 同じ事象の案内は、CLIとMCPで同じ共通関数から生成する。
  操作名（CLIのオプションとMCPの引数・ツール名）
  だけが異なる場合は、共通関数の引数で渡す
- JSONL・テキスト表示・stderr・TUI・MCPの応答のすべてへ`emit_warning`の`hint`を届ける。
  文字列で返す出力先では`pyfltr.warnings_.format_warning_text`で本文と対処を連結する
- 外部ツールの診断は意味が変わらないよう原文を保つ

## JSONL公開ヘルパー方針

JSONLの出力処理は`pyfltr/output/jsonl_emit.py`の公開ヘルパー（`emit_record` / `emit_records`）経由に統一する。
モジュール外から`_write_lock`・`_emit_structured`を直接参照しない（`pylint: disable=protected-access`の常態化を避けるため）。

## LLM出力スキーマ

エージェントが判断に使う情報を短く返し、CLIとMCPで完了判定を一致させる。

- JSONLスキーマの変更は破壊的変更扱いしない（LLMが読みやすいよう継続的に改善する）。
  詳細仕様は実装docstringに集約し、`docs/guide/usage.md`・`mkdocs.yml`内llmstxtに
  個別フィールドの詳細仕様を書かない（LLMはコード読みで補完する前提）
- JSONL出力の`command.hints`は「対応する指摘やステータスが実際に該当するときのみ付与する」方針。
  指摘0件の実行で固定的なhintが残るとLLM入力のトークンを浪費するため、
  `aggregate_diagnostics`由来のhintは指摘ある時のみ集約し、
  ツール固有のhint（`messages[].col`等）も付与条件に対象の指摘・状態の存在を含める。
  per-tool `{command}-hints`は指摘1件以上のときに限り`user.<n>`連番キーで追加する。
  複数の関連フィールドに同じ説明文が及ぶ場合は代表キー1つに統合し、キー数・文言数を抑える
- 個別ルールの`command.hints`とパイプライン全体の`summary.guidance`は粒度・性質が異なるため命名を分ける
- `command.hints`・`summary.guidance`はLLM入力前提のため英語で記述する。
  トークン効率と汎用性を優先し、「全文章は日本語」方針より優先する例外として扱う
- MCP応答へ項目を加えるときは、受信するエージェントがその値で行う判断・操作を確かめ、
  `tests/cli/mcp_models_test.py`の`_FIELD_PURPOSES`へ用途を書く。
  応答の肥大化や内部情報の流出を防ぐため、内部の保存値（保存形式の印・取り消し用の判定ハッシュなど）、人間向けの表示値、実行環境の内部値、他の項目との重複は加えない。
  保存済みの辞書を応答へ渡す場合は、`pyfltr/cli/mcp_runs_tools.py`の`SHOW_RUN_META_KEYS`のように返すキーを限定する。
  取得できることや内部で保持していることは、エージェントへ露出する理由にならない
- JSONL `command.status` 語彙のSSOTは`pyfltr/command/core_.py`の`CommandResult.status`プロパティのdocstring。
  新規status値追加時は対象のdocstringと判定分岐を併せて更新する
- `summary`レコードのフィールド順序は、`pyfltr/output/jsonl_records.py`の`build_summary_record`のdocstringと、
  キーを加える処理の順を一緒に直して変える。
  ここへは順序を書き写さない
- 対象到達と実行完了の判定（`completion`ほか）のSSOTは`pyfltr/command/completion.py`の`evaluate_completion`とする。
  MCP `run`とCLI JSONLの`summary`は`run_pipeline`が導出した同じ値を返し、出力側で判定条件を書かない。
  エージェントが主に使う呼び出し手段はMCP `run`とし、CLI JSONLはシェルしか使えない消費側向けの代替手段とする。
  数値終了コードは診断・書き換え・ツール失敗の契約として維持し、完了判定と役割を分ける
- summary以外のレコードで通知する実行時の異常（`kind:"warning"`など）はsummary単体で存在を判別できるよう
  条件付きキーで件数を露出する。
  件数は対象のレコードの生成元と同一の入力から導出し、
  summaryの値とレコード件数を構造的に一致させる
- JSONL commandレコードの`effective_runner`・`runner_source`・`runner_fallback`は
 「期待した解決先と実際の解決先が乖離した場合」に限り出力する（fallback検出用）。
  通常の解決では3フィールドとも省略してLLM入力のトークン消費を抑える方針。
  通常時の解決状況の確認は`pyfltr command-info`サブコマンドの責務とする
- `--quiet`は成功時commandレコード省略・headerレコード縮約・
  precommitガイダンス（stderr）抑止をまとめて制御する。
  commandレコードの抑止条件を変える時は、`pyfltr/output/jsonl.py`の`build_command_lines`のdocstringと判定を一緒に直し、
  ここへは条件を書き写さない。
  headerレコードは`pyfltr/output/jsonl_records.py`の`build_header_record`が縮約し、
  `kind`・`run_id`（渡された場合のみ）・`commands`・`files`だけを残す
  - 既定値は`pyfltr/cli/command_selection.py`の`apply_subcommand_defaults`が解決する。
    `run-for-agent`は常に既定有効、他の実行系はエージェント検出時に既定有効とし、
    CLIで`--quiet` / `--no-quiet`を明示した場合はそちらを優先する
- 段階出力イベント（`status:"running"`）の発火条件・発火時挙動・最終レコード後続保証の設計は
  `pyfltr/output/heartbeat.py`の`HeartbeatMonitor`のdocstringを参照する。
  heartbeat監視は出力形式が`jsonl`でTUIを使わず、JSONLの出力が利用者へ届く実行（`RunOutputContext.jsonl_warnings_reach_consumer`が真）に限って起動する。
  起動条件は`pyfltr/cli/pipeline.py`の`_execute_pipeline_commands`が定める。
  MCPの`run`は標準出力のJSONLを利用者へ渡さないため、この値を偽にして起動しない。
  SARIFとCode Qualityは終了時に単一のJSONドキュメントを一括出力するbuffering型formatterである。
  途中で`status:"running"`レコードを混入させると、最終的な出力（SARIF 2.1.0オブジェクト・Code Climate JSON配列）が仕様に沿わなくなる。
  textなどJSONLレコードを出力しない形式では、heartbeatが判定に使う最終JSONL出力時刻が記録されない
- 全サブコマンドの出力形式オプションは`--output-format`に統一する。
  実行系サブコマンド（`run`・`ci`・`fast`・`run-for-agent`）のchoicesは
  `{text, jsonl, sarif, github-annotations, code-quality}`から必要なものを採用する。
  参照・検索系サブコマンド（`list-runs`・`show-run`・`command-info`・`grep`・`replace`・`config list`）の
  choicesは`{text, json, jsonl}`から必要なものを採用する。
  操作ごとの表記の揺れを防ぐため、`--format`等の別名は導入しない
