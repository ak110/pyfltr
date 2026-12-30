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
- `pyfltr/`で外部コマンドを追加するときは、通常ツールは`pyfltr/command/process.py`の`run_subprocess`、補助コマンドは`run_probe`で起動する。
  どちらも`tracked_process_tree`を通してプロセス登録簿に載せる。
  `tests/integration/process_launch_test.py`で管理する例外を除き、`subprocess.run`・`subprocess.Popen`を直接呼ばない。
  起動時は`pyfltr/executable.py`の`launch_arguments`を通し、実行ファイルは`find_executable`で探す。
  理由は`docs/development/architecture.md`「外部コマンドの起動と実行ファイルの探索」にある
- subprocessの出力をテキストで取得する場合は`encoding`と`errors`を明示する。
  実行ホストの既定文字コードへ委ねると、CP932環境ではreader thread内の`UnicodeDecodeError`が
  ツールの実行が成功したときに表面化する。
  `run_subprocess`と`run_probe`では`encoding="utf-8"` / `errors="backslashreplace"`を既定とする。
  Gitとファイル名をやりとりする場合は、元のバイト列を保つために`errors="surrogateescape"`を使う。
  厳密なJSON検証など、不正な文字列を拒否する場合は`run_probe`に`errors="strict"`を指定し、呼び出し側でデコード失敗を扱う
- `pyfltr/command/process.py`の`run_subprocess`と`run_probe`では、`threading.Timer`でタイムアウトを監視する。
  時間切れ時は`_on_timeout`から`_kill_process_tree`を呼ぶ。
  `run_subprocess`は`separate_stderr=False`（既定）のとき、パイプをEOFまで読んでから`proc.wait()`で終了を待つ。
  `separate_stderr=True`のときと`run_probe`では、`proc.wait()`で終了を待ってから一時ファイルの出力を読む
