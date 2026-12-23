# 定義元と連動更新先

変更した項目の定義元から、同じ値や説明を使う箇所をたどる。

- `docs/guide/index.md`:
  ty記述・対応ツール一覧（`mkdocs.yml`内llmstxtとは人手同期）
- `docs/guide/usage.md`:
  サブコマンド一覧、出力形式解決の優先順位と許容値、`command-info`節
- `pyfltr/cli/output_format.py`の`resolve_output_format`:
  出力形式解決ロジック本体
- `pyfltr/config/model.py`の`ARCHIVE_CONFIG_KEYS`・`CACHE_CONFIG_KEYS`・`GLOBAL_PRIORITY_KEYS`:
  global優先キーの対象範囲（archive/cache系）
- `pyfltr/config/model.py`の`default_global_config_path`:
  グローバル設定パスの解決ロジック
- `pyfltr/user_cache.py`の`default_cache_root`:
  キャッシュルートの解決ロジック
- `pyfltr/config/model.py`の`DEFAULT_CONFIG`と`pyfltr/tool_defs/`のツール定義:
  設定キー体系・既定値・runner方針
- `pyfltr/config/selection.py`の`is_command_enabled_anywhere`:
  実行対象コマンドの有効（ON/OFF）判定。
  モノレポでは起点と各サブプロジェクトの和集合で判定する。
  `cli/pipeline_targets.py`の実行対象フィルタと`command/executor.py`の`split_commands_for_execution`で使う。
  `config/selection.py`の`filter_fix_commands`と`output/ui.py`のタブ生成・サマリー行追加でも共用する。
  これらの箇所で`config.values.get(cmd)`・`config[cmd]`を直接参照せず本関数を経由する
- `pyfltr/command/runner.py`の`_BIN_TOOL_SPEC` / `build_commandline`:
  mise backend既定値・tool spec組み立て・active tools省略判定
- `pyfltr/command/mise.py`の`MiseActiveToolsResult` / `MiseActiveToolsStatus`:
  mise active tools取得結果の構造とステータス語彙
- `.claude/skills/grep-replace/SKILL.md`:
  grep/replace機能の設計判断・undo方式・CLI/MCP既定値差分
- `docs/guide/custom-commands.md`:
  カスタムコマンドの仕様と事例。
  `README.md`特徴章・`docs/index.md`のカスタムチェック節・コンセプト節・`mkdocs.yml`内llmstxtとは人手同期
- ツールの1行概要:
  次の記載を人手同期する。
  文書は`README.md`冒頭・`docs/index.md`冒頭・`AGENTS.md`冒頭とする。
  設定とコードは`mkdocs.yml`の`site_description`とllmstxt内`markdown_description`・
  `pyproject.toml`の`description`・`pyfltr/cli/parser.py`の`description`とする。
  `site_description`は表示幅に収める短縮形を用いる
- `mkdocs.yml`内llmstxtの`markdown_description`:
  全サブコマンド名・全ビルトインコマンド名の案内。
  `pyfltr/cli/parser.py`のサブコマンド定義と
  `pyfltr/tools.py`のビルトインコマンド定義の変更時に追随する。
  内容は`tests/integration/llmstxt_test.py`が機械的に判定するため、これら3ファイルのいずれかを変更した場合は
  同テストのパスを部分実行の対象へ含める

`mkdocs.yml`内llmstxtの`markdown_description`にはLLMが利用する際に有用な情報のみ記載する
（全サブコマンド名・主要オプションなど）。
本文は`tests/integration/llmstxt_test.py`が「全サブコマンド名・全ビルトインコマンド名を含むこと」を機械検証するため、
整理時に名前を漏らさず記載する。
