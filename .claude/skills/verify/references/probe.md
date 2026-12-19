# CLIとMCPの操作別の観測例

実行した操作と副作用を比べるため、次の対応表を使う。

| 操作名 | 操作と確認内容 |
| --- | --- |
| `run` | CLIの通常チェック。JSONLの結果と、実際のチェックが作った `checked` の内容を確認する。 |
| `ci` | CLIのCIモード。修正を伴わないローカルチェックを使い、コマンドの結果と `checked` を確認する。自動修正の検証には修正を行う別の入力が必要。 |
| `fast` | CLIの短縮チェック。設定したカスタムチェックは `fast = true` が必要。結果と `checked` を確認する。 |
| `grep` | CLIでサンプルの `before` を検索し、出力に一致がありファイルは変化しないことを確認する。 |
| `replace` | CLIで `before` を `after` へ置換する。引数を省くと実書き込みなので、終了コードだけでなくファイルの変更を確認する。 |
| `mcp-run` | MCPの `tools/call` で `run` を呼び、応答の `exit_code` と `checked` を確認する。 |
| `mcp-replace` | MCPの `tools/call` で `replace` を呼ぶ。`dry_run`を省くとプレビューを返す。応答に置換後の内容があり、ファイルが変化しないことを確認する。実書き込みには `dry_run: false` が必要。CLIの結果では代用しない。 |
| `mypy` | CLIで開発環境の実mypyを起動する。 |
| `mcp-mypy` | MCPの `run` で開発環境の実mypyを起動する。 |

## mypyの隔離例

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
