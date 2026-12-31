---
name: add-pyfltr-tool
user-invocable: false
description: pyfltrにformatter・linter・testerを追加するときに使う。
---

# pyfltrへのツール追加

利用者が新ツールを導入し、設定から実行結果の確認まで進められるよう、登録・配布・案内をそろえる。
依存と実行先は`tool-resolution`、実装と試験は`implementation-test-constraints`、掲載先の同期は`ssot`を使う。
リポジトリでの有効化は`.claude/rules/dogfooding.md`の対象と例外に従う。

## 触るべきファイル

登録先を確認するには、用途が近いツールと次の更新先を比べる。
既存の実行・解析方式で扱える通常の追加では、
実装の登録変更は`BUILTIN_COMMANDS`の1件で完結する。
テスト・導入設定・利用者文書は以下に従って追随する。

- `pyfltr/tool_defs/`: 種類に対応するモジュールの`COMMANDS`へ`CommandInfo`を1件登録する。
  型は`pyfltr/tool_types.py`、連結と導出定義は`pyfltr/tools.py`が持つ。
  既定値、言語カテゴリ、runnerと標準バージョン、専用実行種別、解析・構造化出力・ルールURLを同じ定義に置く。
  設定・カテゴリ・エイリアス・解析登録はここから導出し、二重管理による不一致を防ぐ
- 新しい実行方式が必要な場合は`docs/development/architecture.md`の「専用実行方式の追加」に従い、
  `pyfltr/command/dispatcher.py`と担当実行モジュールを更新する
- `pyfltr/parsing/tools.py`: 既存の解析方式で扱えない場合にツール固有パーサーを実装し、
  `pyfltr/parsing/entry.py`の`parse_errors`が渡す引数に合わせて`CommandInfo`の登録先を選ぶ。
  `parser`と`context_parser`の登録例は`pyfltr/tool_defs/testers.py`を参照する。
  正規表現だけで解析できる場合は`diagnostic_pattern`に指定する
- `tests/`: 実装と同じ相対位置の`config/`・`command/`・`parsing/`に対応するテストを追加
- `tests/integration/smoke_test.py`: 新ツールのスモークテストケースを追加
- `tests/smoke_data/<tool>_workspace/`: 最小の実行対象と設定を含むスモークテスト用workspace一式を追加
- `.github/workflows/ci.yaml`: CIで新ツールを利用できるようインストール手順を追加
- `docs/guide/index.md`:「対応ツール」一覧へ追記（一覧の二重管理を防ぐため、`README.md`は主要機能の紹介に使う）
- `mkdocs.yml`: `plugins.llmstxt.markdown_description` の対応ツール一覧へ新ツール名を追記する
  - ベタ書きで自動同期されないため、追記の抜けは
    `tests/integration/llmstxt_test.py::test_llmstxt_contains_all_builtin_commands` の失敗につながる
- `docker/Dockerfile`: 対応ツールは公式Dockerイメージ（`ghcr.io/ak110/pyfltr`）に事前同梱する。
  導入方法の区分は冒頭コメントの「同梱ツール一覧」を参照する。
  Rust / .NETツールチェイン依存は対象外

## 気付きにくい注意点

単体起動だけでなく、一括指定・外部パス・診断の範囲も利用者の指定どおりに扱う。

- `aliases` の `format` / `lint` / `test` への登録を忘れると、`--commands=lint` 等で対象から漏れる
- bin-runner対応ツール（miseバックエンド経由のネイティブバイナリ）は、通常の4キーに加えて
  `-version` キーを必須とし、`-path` の既定値は空文字列にする
- 終了位置を出力するツールでは、終了行が範囲の最終行を指すか範囲末尾の次の位置を指すかを公式仕様で確認する
  - `ErrorLocation.end_line`は最終行を含む値として扱う
  - `parsing/common.py`の`to_inclusive_end_position`へ開始行・終了行・終了列を渡し、返る組をそのまま格納する
- 依存追加は `uv add` を使う（`uv.lock` の直接編集はPreToolUseフックでブロックされる）
- 記号を含む名前（`(app)/page.md`・`[id].md`・`a{b,c}.md`・`!x.md`・`#x.md`）のファイルを1つずつ渡し、違反が見つかることを確かめる。
  引数をglobとして読むツールは、対象が0件でも成功することがある。
  見つからない名前があれば`glob_operands=True`を指定する
- 外部パス対応分類を決定する。
  対象は`allows_external_paths`・`config_arg_template`・`config_inject_candidates`とする。
  分類方針の詳細は `.claude/rules/targets.md` を参照する
  - 起点cwd外のファイルを渡すと想定外の動作になるツールへ`allows_external_paths=False`を指定する。
    `gitleaks`等の全体走査型、`pytest`等のtester、pre-commit・prekが該当する
  - 起点cwd直下の設定ファイルを外部パス指定時にも適用したいツールは
    `config_arg_template=["--config", "{path}"]` と `config_inject_candidates=[...]` を指定する
  - 上記以外は既定値（素通し）のままとする
  - `allows_external_paths=False` を新規指定した場合は、対象のツール名と境界確認用の対象パターンを1件、試験の対象一覧へ追加する。
    追加先は`tests/integration/external_paths_test.py::test_external_path_filtered_with_warning`とする
- エラー解析の正規表現には英単語を完全な形で書く
  - 単語の一部だけの文字列はtyposが既知の誤記と判定しpre-commitがブロックする
  - 前方一致が必要でも `(?:vulnerability|vulnerabilities)` のように単語を完結させる
- 新ツールの並び順は `.claude/rules/order.md` の「並び順を揃える箇所」「領域別の末尾追加方針」に従う
  - 新しい領域を設ける場合はorder.mdへ配置順も追記する

## 既存ツールと専用の実行処理を共有する新ツールの追加

`pre-commit`と`prek`のようにdispatcherの登録表と専用実行モジュールを共有するときも、設定と診断をツールごとに区別する。

- 専用実行モジュールの出力メッセージと設定キー参照をツール名でパラメーター化する
- `CommandInfo.execution_kind`へ既存の種別を指定する。
  新しい実行方式が必要な場合だけ
  実行要求型とdispatcherの種別登録を追加する
- `{ツール名}-`接頭辞の設定キー群一式（`-path`・`-args`・`-fast`等）を新ツール用に複製する。
  新ツールが既存ツールと同じ設定値を参照する仕様の場合は複製しない
- 専用テストをツール名でパラメーター化する。
  入力・期待値・実行処理が異なり、単一テストの分岐が必要になる場合はテストを複製する
- 同時有効化で同一処理を重複実行する場合は設定警告を発行する。
  実行対象または設定ファイルが異なり競合しない場合は警告を追加しない

## 検証

未登録の項目を検出するため、`verify`を使い、変更したファイルと、参照をたどって特定した利用側のテストを対象に指定して実行する。
新しいツールの登録は、ツール一覧を参照する試験の期待値を変えるため、それらも対象に含める。
対象は`tests/tools_test.py`、`tests/integration/parser_registration_test.py`、`tests/integration/parser_review_test.py`などである。
文書のツール一覧を定義と比べる`tests/integration/documentation_test.py`も含める。

```bash
uv run pyfltr run <変更したファイルと利用側のテスト>
```

解析処理・解析定義を変更したら、コミット前に`AGENTS.md`「解析変更のコミット条件」に従う。
対象の警告ゼロかつテスト全件成功で完了とし、全体のlintとテストはプッシュ後のCIの結果で判定する（`AGENTS.md`「検証」）。

## fast 判定の計測手順

`{command}-fast` の既定値は、担当が計測値から決め、計測値と理由を添えて結果を報告する。
コミットのたびに増える待ち時間を、登録済みツールの計測値と比べる。
CIを待たずにコミット時に違反を見つけられる利点が、その待ち時間に見合えば`True`、見合わなければ`False`にする。
利用者は自分の設定の`{command}-fast`で既定値を変えられる。

`fast` はpre-commitフックなどで実行しても作業に支障が出にくい高速ツールを示す。
固定コスト（起動オーバーヘッド）と可変コスト（ファイルあたりの処理時間）の両方に加え、
ツールの重要度や性質も判断材料にする。

### 計測方法

複数プロジェクトで少数ファイルと全ファイルの2パターンを計測し、
`T = a + b * N`（a: 固定コスト、b: ファイルあたりコスト）を推定する。

JSONL出力の `command` レコードの `elapsed` と `files` から `a`・`b` を算出する。
`pass-filenames=False` のツール（cargo系・dotnet系・tsc等）はファイル数に関係なく
プロジェクト全体を走査するため、固定コストのみとして扱う。

計測を始める前に、計測のコマンドと登録済みツールの比較値を知るため`.claude/skills/add-pyfltr-tool/references/fast.md`を読む。
