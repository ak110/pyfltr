---
name: ssot
user-invocable: false
description: >
  機能・依存・CI・設定・文書と規範を変更するとき、次の実装や文書を編集するときに使う。

  pyfltr/config/config.py・pyfltr/cli/output_format.py・pyfltr/command/runner.py・pyfltr/command/invocation.py・pyfltr/command/tool_version.py・
  pyfltr/command/mise.py・pyfltr/user_cache.py・pyfltr/state/archive.py・pyfltr/state/cache.py・
  docs/guide/*.md・docs/development/*.md・mkdocs.yml・README.md・AGENTS.md・
  .claude/skills/*/SKILL.md・.claude/rules/*.md を編集する際に使用する。
---

# pyfltrのSSOT・参照パス

定義元と連動更新先を比べ、利用者が実装と一致する案内を読めるようにする。

## 開発コマンド

依存の更新時は配布イメージとCIの設定例も現物に合わせる。

- `make update`: 依存更新 + prek autoupdate + pinactアクション更新 + Dockerベースイメージdigest更新
  - `make update-actions`: GitHub Actionsのハッシュピン更新のみ（mise経由でpinact実行）
    - pinactは`.github/workflows/`配下だけを更新する
    - ピンが変わった場合は、利用者向けドキュメントのCI設定例も確認する
      - 対象は`docs/guide/recommended.md`と`docs/guide/configuration-tools.md`
      - アクションのメジャーバージョン表記がピン留めしたバージョンと一致しなければ、同じ変更に含めて更新する
  - `make update-docker-base`: `docker/Dockerfile`のベースイメージdigest更新のみ（docker未導入時はスキップ）
    - `FROM python:<タグ>@sha256:<digest>`のdigestを、同じタグが現時点で指す値へ書き換える

## 利用者向け文書と推奨ガイドの記述

読者が同じ挙動を再現できる設定例と前提を示す。

- 推奨ガイド（`docs/guide/recommended.md`・`docs/guide/recommended-nonpython.md`）と本リポジトリの設定は、
  双方の変更時に対応する既存設定へ同じ変更を反映する
  - 推奨ガイドを変更した場合は、設定例が提示する対象のうち本リポジトリに存在するものへ反映する。
    設定例の新規追加でも、`before_script`等の準備手順を含めて本リポジトリの設定との差分を確認する
  - 本リポジトリを変更した場合は、対応する設定例が推奨ガイドに存在するとき、その例へ反映する
  - 本リポジトリ固有の事情で反映しない場合は、対象の設定ファイルへ理由をコメントで残す
  - 推奨ガイドへ設定例を追加・変更する際、本リポジトリに対応する設定が存在しない場合は、
    対象の例が成立するために必要な実行環境の前提条件を本文へ明示する
    - 前提条件には実行イメージへ用意すべきランタイム、チェックアウトの深度、必要な認証情報などを含める
    - 再現不能な例を防ぐため、前提が不明なら確定してから掲載する
- `docs/guide/`配下の利用者向け文書へ対応ツールの挙動を記述する場合は、記述する挙動を実行して確認した結果で裏付ける
  - 設定例を伴う記述は対象の設定例と同じ手順で再現して確認する。
    設定例を伴わない記述は、対象の挙動が生じる最小の構成を用意して再現する
  - 同一の指定でも、設定ファイルへ書く場合とコマンドラインで渡す場合とで挙動が変わることがある
  - 本リポジトリが同じ設定を採用している項目は、本リポジトリでの実行結果を裏付けの第一候補とする
  - 再現に別の設定ファイルを要する場合は、対象のツールを直接起動してよい。
    対象は挙動の確認に限り、確認後は通常どおりpyfltr経由の実行へ戻す
- `docs/guide/`配下の利用者向け文書へ測定値を記載する場合は、実行条件で変動しうる量を
  具体値ではなく変動する性質として記述する
  - 変動しない量を具体値で記載する場合は、同一文書内に同種の測定値が既にあるかを確認し、
    条件が重なるときはいずれかへ統一するか測定時点と測定条件を明示する

## 内部リンクと参照範囲の方針

公開サイトから目的のページと節へ移動できるリンクを作る。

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

設計判断を残しつつ実装との二重管理を防ぐ。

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

変更した機能・設定・説明の同期先を決めるときは`.claude/skills/ssot/references/sources.md`で定義元と利用側を比べる。
モノレポで起点以外の有効化も反映するため、実行対象・修正・表示の有効判定には`is_command_enabled_anywhere`を共用する。

## 機能追加時の文書露出判断

既存機能の拡張・新機能追加では、利用者が機能を発見して使用できる掲載先を整備し、
対象の機能が陳腐化させる既存記述を更新する。
実装が要素を決める集合を利用者向け文書へ閉じた一覧として写す場合は、
`tests/integration/documentation_test.py`へ実装の公開定義と一覧が一致する整合テストを加える。
個別の対応ツール名単位の掲載先判断は本節の対象外とし、
`.claude/skills/add-pyfltr-tool/SKILL.md`の「触るべきファイル」節の規定に従う。

- 主要機能はREADMEの特徴章へ掲載する。
  選択・操作が増えない内部改善は利用者の選択肢と混同しないよう開発文書で扱う
- 利用者が設定または実行する機能は、`docs/index.md`のコンセプト節と関連する利用者向けページへ掲載する。
  内部変更では手順や仕様が変わった箇所を更新する
- LLMが機能を選択または操作するために必要な情報は、`mkdocs.yml`内llmstxtの`markdown_description`へ掲載する。
  機能単位の記載の抜けは`tests/integration/llmstxt_test.py`で検出されないため人手で確認する
- navでは機能の用途に対応する区分へページを配置する。
  既存ページ内の説明追加だけで機能を発見できる場合は案内の重複を防ぐため既存ページにまとめる
- 既存文書が回避策・代替手順・適用範囲の限定を案内しており、新機能の挙動と照らし合わせた結果、
  対象の案内が不要または不正確になる場合は対象記述を更新する。
  検索は新機能が解消する制約を説明している節を起点とし、
  節全体を通読して回避策・代替手順・限定表現を対象とする
