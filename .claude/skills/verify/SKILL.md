---
name: verify
description: pyfltrのCLIとMCPを隔離した一時プロジェクトで起動し、変更後の実際の操作と副作用を確かめる。
---

# pyfltrの実行時検証

## 起動と状態確認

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
ツール能力がなければ操作へ進まない。

## 操作と観測

コマンド例の `run` の位置へ操作名を渡す。

| 操作名 | 操作と確認内容 |
| --- | --- |
| `run` | CLIの通常チェック。JSONLの結果と、実際のチェックが作った `checked` の内容を確認する。 |
| `ci` | CLIのCIモード。修正を伴わないローカルチェックを使い、コマンドの結果と `checked` を確認する。自動修正の検証には修正を行う別の入力が必要。 |
| `fast` | CLIの短縮チェック。設定したカスタムチェックは `fast = true` が必要。結果と `checked` を確認する。 |
| `grep` | CLIでサンプルの `before` を検索し、出力に一致がありファイルは変化しないことを確認する。 |
| `replace` | CLIで `before` を `after` へ置換する。既定では実書き込みなので、終了コードだけでなくファイルの変更を確認する。 |
| `mcp-run` | MCPの `tools/call` で `run` を呼び、応答の `exit_code` と `checked` を確認する。 |
| `mcp-replace` | MCPの `tools/call` で `replace` を呼ぶ。`dry_run`を省くとプレビューを返す。応答に置換後の内容があり、ファイルが変化しないことを確認する。実書き込みには `dry_run: false` が必要。CLIの結果では代用しない。 |
| `mypy` | CLIで開発環境の実mypyを起動する。 |
| `mcp-mypy` | MCPの `run` で開発環境の実mypyを起動する。 |

CLIでは`run.json`の標準出力にあるJSONLで、mypyの`command`レコードが`succeeded`であることを確認する。
MCPでは`rpc.jsonl`の`tools/call`の応答を開き、`structuredContent.exit_code`が0であり、`commands`のmypyが`succeeded`であることを確認する。
サーバーの終了コードはツールの成否とは別に扱う。
`mypy-cache.json`は書き込まれたキャッシュの一覧、`mypy-lock.json`は回収前のロックの場所と存在の記録である。
どちらも試行用の領域に収まることを確かめる。

補助スクリプトは親の`MYPY_CACHE_DIR`の指定がなくても、実装時と独立レビューのどちらでもmypyの保存先を隔離する。
親に指定がある状態で隔離を試す場合は、一時領域に番兵ファイルのある代用ディレクトリを作る。
その絶対パスと、まだ存在しない証拠先を次の例に渡す。

```bash
MYPY_CACHE_DIR="<代用ディレクトリ>" uv run --frozen python .claude/skills/verify/probe.py mypy "<証拠ディレクトリ>"
```

代用ディレクトリの配下だけを対象に、試行前後でファイル一覧と更新時刻が変わらないことを確認する。
標準の`run`や`mcp-run`はmypyを起動しないため、この確認の代わりにはならない。

補助スクリプトを使わずに実mypyを動かす場合も、検証用プロジェクトの設定を使い、子プロセスの保存先をその中に限定する。
Linuxの開発環境では、`work`にまだ存在しない絶対パスを指定し、`python`と`mypy`を開発環境から実行できる状態で次を実行する。

```bash
(
  set -e
  mkdir -- "$work"
  cd -- "$work"
  printf 'value: int = 1\n' > sample.py
  printf '[mypy]\n' > mypy.ini
  printf '[tool.pyfltr]\nmypy = true\nmypy-runner = "direct"\nmypy-extend-args = ["--config-file=mypy.ini"]\n' > pyproject.toml
  touch global.toml
  export MYPY_CACHE_DIR="$work/mypy-cache"
  export PYFLTR_CACHE_DIR="$work/pyfltr-cache" PYFLTR_GLOBAL_CONFIG="$work/global.toml"
  python -m pyfltr run sample.py --commands=mypy --no-cache
)
```

MCPを試す場合は手動例ではなく`mcp-mypy`を使う。
補助スクリプトが隔離した環境でサーバーを起動し、結果を保存する。
引数の`--cache-dir`やmypy設定の`cache_dir`で保存先を指定する場合も、一時プロジェクトの外を指さないようにする。
手動試行では標準出力・標準エラーと終了コード、キャッシュとロックの一覧を`work`の外に保存してから、自分で作った`work`を削除する。
`cleanup.txt`は手動試行では生成されない。

## 証拠と後始末

CLIの引数、終了コード、標準出力と標準エラーは、呼び出したサブコマンド名のJSONに残る。
MCPの送受信とサーバーの終了コードは `rpc.jsonl`、標準エラーは `server-stderr.log` に残る。
読み戻したファイルの内容は `observed.txt` に残る。
失敗時は既に書かれた証拠を読み、次回は別の証拠先で実行する。
実データや秘匿値を入力に使わない。

MCPの標準入力を閉じて自分が起動したサーバーの終了を待つ。
時間内に終了しなければそのプロセスを停止する。
一時プロジェクトは成功・失敗にかかわらず削除する。
成功時は `cleanup.txt` のパスが存在せず、証拠のファイルが引き続き読めることを確認する。
