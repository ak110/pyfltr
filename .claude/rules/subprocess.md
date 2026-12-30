---
paths:
  - "pyfltr/executable.py"
  - "pyfltr/verification_sync.py"
  - "pyfltr/command/**/*.py"
  - "pyfltr/cli/main.py"
  - "pyfltr/cli/pipeline.py"
  - "tests/command/process_test.py"
---

# pyfltrのsubprocess関連の方針

- CLI起動時に`os.environ["PATH"]`を順序先勝ちで重複排除する。
  CLIからの呼び出し時に限って実行し、ライブラリ用途では実行しない。
  詳細は`pyfltr/cli/main.py`の`main()`docstring
  および`pyfltr/command/env.py`の`dedupe_environ_path`に集約する
- mise経由のsubprocess（`bin-runner = "mise"`等）に限り、PATHからmiseが注入したtoolパスを除外したenvを渡す。
  `ensure_mise_available`内の`mise exec --version` / `mise trust`にも同じ除外envを明示的に渡す。
  対症療法であり、mise側の修正後は撤去または維持を再検討する余地がある。
  詳細は`pyfltr/command/env.py`の`build_subprocess_env` / `build_mise_subprocess_env`に集約する
- 外部コマンドは`pyfltr/executable.py`の`launch_arguments`を通して起動し、実行ファイルは`find_executable`で探す。
  理由は`docs/development/architecture.md`「外部コマンドの起動と実行ファイルの探索」にある
- subprocessの出力をテキストで取得する場合は`encoding`と`errors`を明示する。
  実行ホストの既定文字コードへ委ねると、CP932環境ではreader thread内の`UnicodeDecodeError`が
  ツールの実行が成功したときに表面化する。
  指定は`encoding="utf-8"` / `errors="backslashreplace"`で揃え、
  `pyfltr/command/process.py`の通常ツール用`run_subprocess`と補助コマンド用`run_probe`で共用する。
  Gitとファイル名をやりとりする場合は、元のバイト列を保つために`errors="surrogateescape"`を使う。
  厳密なJSON検証など、不正な文字列を拒否する場合は`run_probe`に`errors="strict"`を指定し、呼び出し側でデコード失敗を扱う
- subprocess経過時間ベースのタイムアウト監視は`threading.Timer`分離方式で組む。
  本体ループの非ブロック化は不要、停止後はEOF到達で解放される標準パターンに揃える。
  実装パターンは`pyfltr/command/process.py`の`run_subprocess` / `_on_timeout` / `_kill_process_tree`を参照する
