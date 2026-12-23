---
name: verify
user-invocable: false
description: 変更の検証を計画・実行するとき、診断を調べるとき、CLIやMCPの実プロセスを試すときに使う。
---

# pyfltrの実行時検証

変更の影響を利用側まで確認し、手元で確認した範囲とCIで判定する範囲を区別する。

## 検証対象と実行方法

- 手元の検証は、変更したファイルと参照をたどって特定した利用側のテスト・lintを対象に指定した
  `uv run pyfltr run <path>`で行う。
  対象を渡さない全体の実行（`make test`、対象なしの`uv run pyfltr run`）は求めず、
  全体のlintとテストはpush後のCIの結果で判定する
  - 共通設定・`conftest.py`・依存のバージョン指定とlockファイルなど利用側を列挙しきれない変更でも、全体の実行へ広げない。
    列挙できた範囲だけを実行し、残りはCIの結果で判定する
  - commit時のフック（`pyfltr fast`）は従来どおり動く。
    手元で全体を確かめたい場合は`make test`を使ってよい
  - 並列数やタイムアウトを設定に合わせるため、対応ツール全般は個別に直接起動せず、
    `uv run pyfltr run <path>`（全体を確かめる場合は`make test`）を使う。
    設定で無効化しているツールも直接起動すれば動作するため、設定による無効化は直接起動への防御にならない
    - 例外は利用者向け文書の挙動記述を裏付ける場合に限る（`ssot`の「利用者向け文書と推奨ガイドの記述」を参照）
  - 対象を絞って実行する場合は`uv run pyfltr run <path>`にパスを渡す。
    渡すパスは変更したファイルに限定せず、その場で必要十分な範囲を決める
    - 変更したファイルを入力として消費するテストと、変更が期待値を変えるテストは、
      対象のテストファイル自体を変更していなくても対象へ含める
    - 例えば`mkdocs.yml`・`pyfltr/cli/parser.py`・`pyfltr/tools.py`のいずれかを
      変更した場合は、`tests/integration/llmstxt_test.py`を対象へ含める
    - `tests/integration/cli_option_reference_test.py`（CLIオプションの参照）は、`docs/`配下と`README.md`を読む。
      `tests/integration/documentation_test.py`は、`docs/guide/`の一覧・説明と実装定義の一致を確かめる。
      どちらも`pyproject.toml`の`pytest-always-targets`により、pytestを含む実行では毎回対象へ加わる。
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
        `{command}-version = "<バージョン>"`を一時的に指定する。
        `uv run pyfltr run <path> --commands=<command>`を実行し、確認後に設定を元へ戻す
    - この手順でもツールの実行ファイル・コンテナーイメージの直接起動は避け、pyfltr経由での実行を保つ
    - バージョンを指定できるのはbin-runner対応ツールに限られる
        （`docs/guide/configuration-tools.md`の「バージョン指定」を参照）
  - エージェント検出用の環境変数が設定された環境では`run`の出力形式が`jsonl`、
    静音モードが既定値として有効になるため、`run-for-agent`を明示指定する必要はない
  - MCPツールで同じ検証ができる場合は、構造化された結果を直接受け取れる。
    端末上の表示を確かめる場合や、出力先の制御、`--no-archive`、`--{tool}-args`群が必要な場合はCLIを使う。
    MCPサーバー（`pyfltr mcp`）を登録していない環境でもCLIで実行できる

## CLI・MCPの実プロセスの起動と状態確認

実データへの上書きを防ぐため、実際の操作と副作用は一時プロジェクトで確かめる。

リポジトリルートで、証拠を保存できる一時領域の下に、まだ存在しない絶対パスを選ぶ。
以下の `<証拠ディレクトリ>` を置き換えて実行する。
操作ごとに別のパスを指定する。

```bash
uv run --frozen python .claude/skills/verify/probe.py run "<証拠ディレクトリ>"
uv run --frozen python .claude/skills/verify/probe.py mcp-replace "<証拠ディレクトリ>"
```

`uv run`を起動できない場合は、構築済みの開発環境のPythonで、同じ引数をスクリプトに渡す。
Linuxでは`.venv/bin/python`、Windowsでは`.venv\Scripts\python.exe`を使う。
CLIはインストールされた`pyfltr`と同じように動く`python -m pyfltr`で起動する。
MCPは`pyfltr mcp`と同じ引数で起動し、stdioへ接続する。
補助スクリプトは渡された証拠先の隣に空のプロジェクトを作り、`PYFLTR_CACHE_DIR`、`PYFLTR_GLOBAL_CONFIG`、`MYPY_CACHE_DIR`をその内側へ固定する。
実ユーザーのデータや設定を読み込まない。
標準の操作はサンプルとローカルのPythonを使うので、追加の対応ツールやポートは要らない。

`state.json` のモジュールパスと `PYTHONPATH` が検証対象のworktreeであり、キャッシュと設定が一時プロジェクトの下にあることを確認する。
全操作で `--version.json` のバージョンと終了コードも確認する。
MCPは `tests/cli/mcp_transport_test.py` と同じく改行区切りJSON-RPCで `initialize` に応答した後に `notifications/initialized` を送る。
未対応の要求を送らないよう、ツール能力を確認できた場合に操作を続け、なければ初期化応答を調べる。

## 操作と観測

応答と副作用の両方を確かめるため、実プロセスの試験では`.claude/skills/verify/references/probe.md`の対応表で操作と期待値を選び、起動例の`run`を置き換える。
置換の既定動作はCLIが実書き込み、MCPがプレビューなので、MCPの検証にはMCPを使う。

### mypyの隔離

実環境のキャッシュやロックを変えないよう、親の指定にかかわらず検証用プロジェクト内で実mypyを動かす。
通常の`run`と`mcp-run`ではmypyを起動しないため、`mypy`と`mcp-mypy`を使う。
親の保存先を模擬する場合や手動で試す場合は同資料「mypyの隔離例」で代用ディレクトリと観測方法を確認する。

CLIでは`run.json`の標準出力にあるJSONLで、mypyの`command`レコードが`succeeded`であることを確認する。
MCPでは`rpc.jsonl`の`tools/call`の応答を開き、`structuredContent.exit_code`が0であり、`commands`のmypyが`succeeded`であることを確認する。
サーバーの終了コードはツールの成否とは別に扱う。
`mypy-cache.json`は書き込まれたキャッシュの一覧、`mypy-lock.json`は回収前のロックの場所と存在の記録である。
どちらも試行用の領域に収まることを確かめる。

MCPの応答まで記録するには`mcp-mypy`を使う。

引数の`--cache-dir`やmypy設定の`cache_dir`で保存先を指定する場合も、一時プロジェクトの外を指さないようにする。
手動試行では標準出力・標準エラーと終了コード、キャッシュとロックの一覧を`work`の外に保存してから、自分で作った`work`を削除する。
`cleanup.txt`は手動試行では生成されない。

## 証拠と後始末

検証結果を再確認できるように証拠を残し、自分の試験環境を片付ける。

CLIの引数、終了コード、標準出力と標準エラーは、呼び出したサブコマンド名のJSONに残る。
MCPの送受信とサーバーの終了コードは `rpc.jsonl`、標準エラーは `server-stderr.log` に残る。
読み戻したファイルの内容は `observed.txt` に残る。
失敗時は既に書かれた証拠を読み、次回は別の証拠先で実行する。
ログへの漏洩を防ぐため、実データや秘匿値を使わず試験専用の値を入力する。

MCPの標準入力を閉じて自分が起動したサーバーの終了を待つ。
時間内に終了しなければそのプロセスを停止する。
一時プロジェクトは成功・失敗にかかわらず削除する。
成功時は `cleanup.txt` のパスが存在せず、証拠のファイルが引き続き読めることを確認する。
