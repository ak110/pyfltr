# AGENTS.md: pyfltr

## プロジェクト概要

多言語プロジェクトの品質チェックを一元管理し、コーディングエージェントから扱える形で提供する基盤。
組み込みのformatter・linter・testerとプロジェクト固有のカスタムチェックを同じ手順で実行できる。
JSON Lines出力（`--output-format=jsonl`）とMCPサーバー（`pyfltr mcp`）を利用できる。

## 共通品質基準

設計・コード・テスト・文書の作成と修正では`agent-basics:writing-standards`を起動し、変更対象に該当するreferencesを読む。
レビューと指摘の採否判断では`agent-basics:review-standards`を起動する。
導入方法は[開発ガイド](docs/development/development.md)を参照する。
本書の固有規約も併用する。

## 開発手順

### 開発コマンド

- `make update`: 依存更新 + prek autoupdate + pinactアクション更新 + Dockerベースイメージdigest更新
  - `make update-actions`: GitHub Actionsのハッシュピン更新のみ（mise経由でpinact実行）
    - pinactは`.github/workflows/`配下だけを更新する
    - ピンが変わった場合は、利用者向けドキュメントのCI設定例も確認する
      - 対象は`docs/guide/recommended.md`と`docs/guide/configuration-tools.md`
      - アクションのメジャーバージョン表記がピン留めしたバージョンと一致しなければ、同じ変更に含めて更新する
  - `make update-docker-base`: `docker/Dockerfile`のベースイメージdigest更新のみ（docker未導入時はスキップ）
    - `FROM python:<タグ>@sha256:<digest>`のdigestを、同じタグが現時点で指す値へ書き換える

### 利用者向け文書と推奨ガイドの記述

- 推奨ガイド（`docs/guide/recommended.md`・`docs/guide/recommended-nonpython.md`）と本リポジトリの設定は、
  双方の変更時に対応する既存設定へ同じ変更を反映する
  - 推奨ガイドを変更した場合は、設定例が提示する対象のうち本リポジトリに存在するものへ反映する。
    設定例の新規追加でも、`before_script`等の準備手順を含めて本リポジトリの設定との差分を確認する
  - 本リポジトリを変更した場合は、対応する設定例が推奨ガイドに存在するとき、その例へ反映する
  - 本リポジトリ固有の事情で反映しない場合は、対象の設定ファイルへ理由をコメントで残す
  - 推奨ガイドへ設定例を追加・変更する際、本リポジトリに対応する設定が存在しない場合は、
    対象の例が成立するために必要な実行環境の前提条件を本文へ明示する
    - 前提条件には実行イメージへ用意すべきランタイム、チェックアウトの深度、必要な認証情報などを含める
    - 前提条件を確定できない場合は設定例を追加しない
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

### テストの配置

- `pyfltr/<サブパッケージ>/<モジュール>.py`に対して、
  `tests/<サブパッケージ>/<モジュール>_test.py`として配置する。
  トップレベルのモジュールは`tests/<モジュール>_test.py`へ配置する。
  モジュール名の末尾`_`は除く（`command/core_.py`に対して`tests/command/core_test.py`）。
  単体テストが複数の実装モジュールを混載している場合は、検証対象のモジュールごとに分ける。
- 複数モジュールを横断する結合・構成検証とスモークテストは`tests/integration/`へ置く。
  共通補助は`tests/conftest.py`、`tests/execution_request_helper.py`へ置く。
  同じ層だけが使う補助はその層の`conftest.py`または補助モジュールへ置く。
  サンプルの`tests/smoke_data/`はpytestの収集対象から除く。
  テストのサブディレクトリに`__init__.py`を置く。

### 検証

- CLI・MCPの変更を実プロセスで確かめるときは [verify](.claude/skills/verify/SKILL.md) を使う。
- 実行枠の数や待機列の調停を変更するときは [実行枠制御の形式検証](.claude/skills/execution-slot-interleavings/SKILL.md) を使う。

- 手元の検証は、変更したファイルと参照をたどって特定した利用側のテスト・lintを対象に指定した
  `uv run pyfltr run <path>`で行う。
  対象を渡さない全体の実行（`make test`、対象なしの`uv run pyfltr run`）は求めず、
  全体のlintとテストはpush後のCIの結果で判定する
  - 共通設定・`conftest.py`・依存のバージョン指定とlockファイルなど利用側を列挙しきれない変更でも、全体の実行へ広げない。
    列挙できた範囲だけを実行し、残りはCIの結果で判定する
  - commit時のフック（`pyfltr fast`）は従来どおり動く。
    手元で全体を確かめたい場合は`make test`を使ってよい
  - formatter・linter・tester・カスタムチェックなど対応ツール全般を個別に直接起動せず、
    `uv run pyfltr run <path>`（全体を確かめる場合は`make test`）を使う。
    設定で無効化しているツールも直接起動すれば動作するため、設定による無効化は直接起動への防御にならない
    - 例外は利用者向け文書の挙動記述を裏付ける場合に限る（本章の挙動裏付けに関する規定を参照）
  - 対象を絞って実行する場合は`uv run pyfltr run <path>`にパスを渡す。
    渡すパスは変更したファイルに限定せず、その場で必要十分な範囲を決める
    - 変更したファイルを入力として消費するテストと、変更が期待値を変えるテストは、
      対象のテストファイル自体を変更していなくても対象へ含める
    - 例えば`mkdocs.yml`・`pyfltr/cli/parser.py`・`pyfltr/tools.py`のいずれかを
      変更した場合は、`tests/integration/llmstxt_test.py`を対象へ含める
    - `docs/`配下と`README.md`を読む`tests/integration/cli_option_reference_test.py`（CLIオプションの参照）と
      `tests/integration/documentation_test.py`（`docs/guide/`の一覧・説明と実装定義の一致）は、
      `pyproject.toml`の`pytest-always-targets`により、pytestを含む実行では毎回対象へ加わる。
      文書だけを変更した場合もpytestを含めて実行し（`--commands`で限定する場合は`pytest`を含める）、
      linterだけに限定した成功を両テストの成功とみなさない
  - テストだけを部分実行する場合も`uv run pyfltr run tests/warnings_test.py --commands=pytest`を使い、
    `uv run pytest`を直接起動しない。
    直接起動では本リポジトリの設定（並列実行・タイムアウト等）が
    pyfltr経由の実行と揃わず、結果をCIの成否を見込む根拠にできない
  - 修正後の再実行時は`--commands=mypy,ruff-check`等で限定して実行する（最終検証はCIに委ねる前提）
  - 診断内容の調査や診断出力のサンプル収集を目的として対応ツールを実行する場合は、
    自動修正を抑止する`--no-fix`（MCPでは`no_fix`）を併せて渡す。
    修正を目的としない実行で対象ファイルが書き換わると、調査対象の診断が消え、
    利用者の未コミット変更との切り分けも要する
    - `--no-fix`が抑止するのはfixステージ（`{command}-fix-args`を持つlinter）だけであり、
      formatterは通常ステージで対象ファイルを書き込む。
      `ruff-format-by-check`が既定値として有効なため、`ruff-format`は`--no-fix`の指定時も
      `check --fix --unsafe-fixes`を先に実行し、未使用importの削除など整形以外の修正まで及ぶ
    - 書き換えを避けたい場合は`--no-fix`に加えて`--commands`で対象をlinterへ限定する
  - `make test`・`uv run pyfltr run`が実行するPythonは開発環境の単一バージョン（`.python-version`）であり、
    CIが実行するバージョンの範囲（`.github/workflows/ci.yaml`のマトリクス）とは一致しない。
    これらのコマンドの成功はCIの通過を意味しない
    - Linuxのマトリクスは、基準とする1つのバージョンだけが`pyfltr ci`による全チェックを担い、
      他のバージョンは`--commands=pytest`で実行時互換性だけを検証する
      （対象のバージョンは`.github/workflows/ci.yaml`を参照）。
      静的解析とカスタムチェックの指摘は、基準のバージョンのジョブとWindowsのジョブにだけ現れる
    - `tokenize`・`ast`などPythonのバージョンにより解析結果が変わる標準ライブラリを用いる処理を
      新設または変更する場合は、開発環境での実行成功を検証の完了条件としない
    - 対象の処理へ与える入力を関数へ直接渡すテストケースを用意し、
      実行環境のバージョンに依存せず判定できる形にする
  - CIの実行ログには成功した対応ツールの生出力が現れない。
    pyfltrは成功したツールについて要約1行だけを表示するため、
    pytestの所要時間一覧（`--durations`）のような測定値はログから取得できない
    - 実行アーカイブは成功時も生出力を保存するが、`.github/workflows/ci.yaml`は
      成果物のアップロードを`if: failure()`へ限定するため、成功した実行から事後取得する手段も無い
    - CI上の測定値を検証手段として計画へ書く場合は、対象の測定値が成功時のログに現れるかを先に確認する。
      失敗時にのみ取得できる測定値は、失敗を再現させる前提で検証手順を組む
  - CIとローカルではmiseが解決する対応ツールのバージョンが異なる場合がある
    - CIでのみ再現した指摘を検証する場合は、`pyproject.toml`の`[tool.pyfltr]`へ
        `{command}-version = "<バージョン>"`を一時的に指定して`uv run pyfltr run <path> --commands=<command>`を実行し、
        確認後に設定を元へ戻す
    - この手順でもツールの実行ファイル・コンテナーイメージの直接起動は避け、pyfltr経由での実行を保つ
    - バージョンを指定できるのはbin-runner対応ツールに限られる
        （[docs/guide/configuration-tools.md](docs/guide/configuration-tools.md)の「バージョン指定」を参照）
  - エージェント検出用の環境変数が設定された環境では`run`の出力形式が`jsonl`、
    静音モードが既定値として有効になるため、`run-for-agent`を明示指定する必要はない
  - MCPツールで同じ検証ができる場合は、構造化された結果を直接受け取れる。
    端末上の表示を確かめる場合や、出力先の制御、`--no-archive`、`--{tool}-args`群が必要な場合はCLIを使う。
    MCPサーバー（`pyfltr mcp`）を登録していない環境でもCLIで実行できる

## アーキテクチャの参照先

サブパッケージ・モジュールごとの構成詳細とサブパッケージ間の依存方向、
format別のlogger stream/level切替の詳細は[docs/development/architecture.md](docs/development/architecture.md)を参照する。

## 実装上の不変条件

- `subproject_aware=True`ツールはサブプロジェクトループの内側で動く前提で実装する。
  ツール起動時のcwdは`ExecutionContext.subproject_cwd`（指定時）または起点cwdを採用する。
  対象ファイル集合は`ExecutionContext.all_files`から取得する。
  同プロパティはサブプロジェクト分割実行時に対象のサブプロジェクト分だけを返すため、
  起点cwd全体を母数として構築した集合をそのまま対象へ渡さない。
  `ExecutionContext`へファイル集合を保持する状態を追加する場合は、
  対象の集合を`all_files`と交差させる処理を持たせる
- `subproject_aware=True`ツールは複数のサブプロジェクトで同時に起動されうる。
  ツールを追加・変更するときは、同時起動したプロセス間で共有されうる永続状態（キャッシュ、データベース、設定の書込み先）を
  同時に使えるかを確かめ、使えないツールは保存先をサブプロジェクトごとに分けるか、
  `pyfltr/command/mypy_cache.py`のように保存先ごとの排他で同時利用を防ぐ
- subprocess・git・mise・ファイル走査などcwd依存処理はプロセスのcwdに依存しない実装にする。
  `subprocess.Popen(cwd=...)`の引数、または`start_cwd`・`base_cwd`・`cwd`等の
  明示引数でcwdを渡す。
  `os.chdir()`でグローバル状態を変更しない
- `pyfltr/command/core_.py`の`ExecutionParams.targets`と`CommandResult.target_files`は
  実際に処理対象となったファイル集合を表すフィールドである。
  マスク済み一時パスなど値の意味を変える差し替えをしない。
  一時パスへの差し替えが必要な用途は`ExecutionParams.cache_commandline`と
  `ExecutionParams.file_path_remap`で表現する
  （両フィールドの下流の流れは[docs/development/architecture.md](docs/development/architecture.md)を参照する）
- 対象ファイル集合のパスを別の出所のパス（診断の`file`、保存済みの記録、外部コマンドの出力など）と比べる処理は、
  両側を`pyfltr/paths.py`の`to_match_key`で揃えてから比べる。
  対象集合は利用者が渡した起点外の相対パスを保持し、別の出所は異なる基準ディレクトリや正規化を経るため、
  片側だけを正規化済みと前提すると同じ実体を指すパスが一致せず、対象を取りこぼす
- サブプロジェクトごとに繰り返す処理が警告を発行する場合は、
  起点実行分を含めて同一の`source`と`message`の組が1件に収まることを確認する。
  モノレポ構成での確認手順は[docs/development/architecture.md](docs/development/architecture.md)の
  「モノレポ対応」節を参照する
- 外部ツールの成否は`pyfltr/command/core_.py`の`CommandResult.status`が終了コードから導出する。
  終了コード0は`errors`を参照せず`succeeded`となるため、
  `pyfltr/parsing/entry.py`が抽出した診断は正常終了したツールの成否を変えない。
  成否を判断する処理は`pyfltr/command/core_.py`が公開する成否述語だけを参照する。
  `CommandResult`を扱う処理は`CommandResult.failed`と`CommandResult.needs_rerun`を、
  実行アーカイブから読んだstatus文字列を扱う処理は`is_failed_status`を用いる。
  status値の比較を各処理へ書かず、成否と同じ事実を表す別のフィールドも新設しない。
  `CommandResult.formatter_failed`はformatter型の非ゼロ終了が書き換えではなく失敗であることだけを表し、
  linterとtesterの成否判断に用いない。
  ツールが期待する処理を実施しないまま正常終了する事象への対策は、出力解析ではなく
  `pyfltr/command/dispatcher.py`の`_prepare_execution_params`が呼ぶ実行前チェックで
  `resolution_failed`へ倒す実装を採用する。
  `resolution_failed`は`status`の最優先分岐で確定するため、
  `{command}-severity = "warning"`による格下げの対象外とする。
  ツールの成否を変えず警告の発行に留める対策は、
  「実行前チェックで`resolution_failed`へ倒す実装を採用する」規定の対象外とし、出力解析を採用してよい。
  ツール自身が競合や設定の無効化を出力へ明示する場合は、対象の出力を読む方が
  pyfltr側で判定条件を再実装するより誤検出が生じにくい
- 実行アーカイブの`tool.json`の取得は`pyfltr/state/archive.py`の`ArchiveStore.read_tool_meta`だけが行い、
  同メソッドは撤去済みのフィールドだけを除いた結果を返す。
  除去の対象は`TOOL_META_REMOVED_KEYS`が定め、対象の集合に無いキーは、
  別のバージョンが保存した未知のキーを含めて呼び出し元へそのまま渡す。
  表示・直列化・MCPの各処理は同メソッドの戻り値だけを扱い、
  対象のファイルを直接参照する処理と、除去を経ないメタデータを出力へ展開する処理を設けない
- `show-run`が未知のキーを外部へ出力する範囲は`--commands`のjson形式とjsonl形式に限る。
  既定表示と`--commands`のtext形式は、表示するキーを列挙する現行動作を保ち、未知のキーを新たに表示しない

## サブエージェント・スキル連携

- 対象ファイルに応じて`.claude/skills/`配下のpyfltr固有スキル
  （`implementation-test-constraints`・`output-format`・`tool-resolution`・`ssot`・
  `grep-replace`・`add-pyfltr-tool`）を呼び出す
- `pyfltr/parsing/`の解析処理、または`pyfltr/tool_defs/`の解析定義を変更した場合、
  `error-parser-reviewer`サブエージェントによる
  網羅レビューをコミット前に完了させる。
  事後レビューにすると不良を含むコミットが記録され、
  是正に追加のリリースを要する
  - 対象ファイルの変更を確定してから網羅レビューを委譲し、
    完了報告を受領するまで比較対象を維持する
  - 網羅レビューの結果は委譲した時点の実装に対する判定である。
    レビュー担当は直前のコミットの実装を変更前、作業ツリーの現物を変更後として比較する
  - 委譲から完了報告の受領までの間は、対象ファイルの変更とコミットを行わない
  - 委譲中に対象ファイルを変更した場合は、変更後の実装を対象として網羅レビューをやり直す

## 注意点

リリースとDockerイメージの再発行は[開発手順](docs/development/development.md#release)を参照する。
