---
name: ssot
description: >
  pyfltrのSSOT・参照パスの方針。
  内部リンクのアンカー方針・MkDocsのdocs_dir外参照禁止・規約適用ルール・モジュールパス参照追従・
  SSOT俯瞰（連動更新先の一覧）・機能追加時の文書露出判断を集約する。
  pyfltr/config/config.py・pyfltr/cli/output_format.py・pyfltr/command/runner.py・pyfltr/command/invocation.py・pyfltr/command/tool_version.py・
  pyfltr/command/mise.py・pyfltr/user_cache.py・pyfltr/state/archive.py・pyfltr/state/cache.py・
  docs/guide/*.md・docs/development/*.md・mkdocs.yml・README.md・AGENTS.md・
  .claude/skills/*/SKILL.md・.claude/rules/*.md を編集する際に使用する。
---

# pyfltrのSSOT・参照パス

## 内部リンクと参照範囲の方針

- 内部リンクのアンカーにはMkDocsが生成したIDを使う。
  見出しを変えても使い続けるリンクや、
  日本語の見出しに対して自動生成IDが安定しない場合には、既存リンクと重複を確認して英数字のIDを明示する
  （例:「### jsonl形式の使い方 {#jsonl}」）。
  markdownlint MD051とMkDocsでアンカーの解決が異なる場合は、ビルドしたページでリンク先を確認する。
  MkDocsは未解決のアンカーをINFOで通知し、`--strict`でも失敗にしないためである
- MkDocsの`docs_dir`（`docs/`）外のファイル（`.claude/skills/`配下や`.claude/rules/`配下など）への内部リンクは禁止する。
  `docs_dir`外のファイルはサイトに含まれず`--strict`でビルドが失敗するため。
  内部規約・運用ファイルへの参照は本文中での言及にとどめる

## 規約適用時の運用ルール

- `.claude/skills/`配下・`.claude/rules/`配下から実装挙動の詳細を移す場合、
  スキル・ルール側は方針（設計判断・採用しない選択肢の理由など）のみ残し、挙動手順の再掲は避ける。
  圧縮時には「実装詳細（手順記述）」と「設計判断・将来検討メモ（対症療法である旨・撤去判断の前提など）」を区別し、
  後者は削除せず`docs/development/architecture.md`の該当節へ移す。
  コード側のコメント・docstringへ移すのは、`comment-check`が個別の許可を認める外部制約・変更連動の案内・実行時に参照される文書に当たる場合に限る
- 本リポジトリは`comment-check`を有効にしており、ベースラインに無いコメント・docstringは不合格になる。
  新しく書くコメント・docstringは本文へ`pyfltr: allow-comment`を加えて許可する（ベースラインは導入前からあるコメント向け）。
  ベースライン登録済みのコメントを書き換えた場合は、先に`uv run pyfltr run <対象ファイル> --commands=comment-check`で違反を表示し、書き換えたコメント以外の違反（`pyfltr: allow-comment`の無い新しいコメントなど）が無いことを確かめる。
  そのうえで`uv run pyfltr run <対象ファイル> --commands=comment-check --comment-check-args=--init-baseline`で対象ファイルの許可を登録し直す。
  `--init-baseline`は対象ファイルに残る全てのコメントを許可へ登録するため、確認を省くと新しいコメントまで許可される。
  許可の手段と対象の詳細は`docs/guide/configuration-tools.md`の「個別に許可するコメント」節を参照する
- `.claude/skills/`配下のスキルが`description`の対象範囲を列挙する場合、および
  `.claude/rules/`配下のルールファイルが`paths` frontmatterで連動更新先を列挙する場合、
  スキル・ルール改訂・連動先リネーム・新規追加の各タイミングでスキル/ルール側の記述とリポジトリ実体の整合を
  計画段階で検証する。
  実在しないパスを残すと自動トリガーやロード条件として機能しない
- モジュールパス参照を含むドキュメントはモジュール移動の際に追従更新が必要。
  主な対象は`docs/development/architecture.md`・`.claude/skills/`配下・`.claude/rules/`配下

## SSOT俯瞰

起点ファイル側に連動更新先を記載する場合は、対象の定義のdocstringまたはコメントへ置き、前節の`comment-check`の許可に従う。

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
  `cli/pipeline_targets.py`の実行対象フィルタ・`command/executor.py`の`split_commands_for_execution`・
  `config/selection.py`の`filter_fix_commands`・`output/ui.py`のタブ生成とサマリー行追加で共用する。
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
  `README.md`冒頭・`docs/index.md`冒頭・`mkdocs.yml`の`site_description`とllmstxt内
  `markdown_description`・`pyproject.toml`の`description`・`AGENTS.md`冒頭・
  `pyfltr/cli/parser.py`の`description`を人手同期する。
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

## 機能追加時の文書露出判断

既存機能の拡張・新機能追加では、利用者が機能を発見して使用できる掲載先を整備し、
対象の機能が陳腐化させる既存記述を更新する。
実装が要素を決める集合を利用者向け文書へ閉じた一覧として写す場合は、
`tests/integration/documentation_test.py`へ実装の公開定義と一覧が一致する整合テストを加える。
個別の対応ツール名単位の掲載先判断は本節の対象外とし、
`.claude/skills/add-pyfltr-tool/SKILL.md`の「触るべきファイル」節の規定に従う。

- 主要機能はREADMEの特徴章へ掲載する。
  既存機能の内部改善など、利用者が新たに選択・操作する要素が無い場合は掲載しない
- 利用者が設定または実行する機能は、`docs/index.md`のコンセプト節と関連する利用者向けページへ掲載する。
  既存ページの手順や仕様に影響しない内部変更は掲載しない
- LLMが機能を選択または操作するために必要な情報は、`mkdocs.yml`内llmstxtの`markdown_description`へ掲載する。
  機能単位の記載の抜けは`tests/integration/llmstxt_test.py`で検出されないため人手で確認する
- navでは機能の用途に対応する区分へページを配置する。
  既存ページ内の説明追加だけで機能を発見できる場合は独立ページを追加しない
- 既存文書が回避策・代替手順・適用範囲の限定を案内しており、新機能の挙動と照らし合わせた結果、
  対象の案内が不要または不正確になる場合は対象記述を更新する。
  検索は新機能が解消する制約を説明している節を起点とし、
  節全体を通読して回避策・代替手順・限定表現を対象とする
