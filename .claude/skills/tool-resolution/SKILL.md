---
name: tool-resolution
user-invocable: false
description: >
  依存と実行先の解決に関わる次のファイルを編集するときに使う。

  pyfltr/command/runner.py・pyfltr/command/invocation.py・pyfltr/command/tool_version.py・pyfltr/command/mise.py・pyfltr/config/config.py・
  pyfltr/tools.py・pyfltr/tool_types.py・pyfltr/tool_defs/・pyfltr/command/dispatcher.py・pyfltr/command/tool_resolution.py・
  pyfltr/cli/command_info.py・docs/guide/usage.md・
  docs/guide/recommended*.md・docs/guide/configuration*.md・
  tests/config/config_test.py・tests/cli/command_info_test.py を編集する際に使用する。
---

# pyfltrのツール解決方針

利用者の環境と明示指定に合うバージョンを起動し、実際の解決先を追跡できるようにする。

## 対応ツールの依存方針

導入の手軽さと依存衝突の回避を両立するため、次の基準で振り分ける。

- 本体依存（`dependencies`）: 本家公式かつ自己完結なPyPIパッケージ
  - 汎用的に有用なもの（例: `typos`、`pre-commit`）
  - Python系ツール一式（例: `ruff`、`mypy`、`pylint`、`pyright`、`ty`、`pytest`、`uv-sort`）。
    `uvx --from pyfltr2 pyfltr`単発で揃うようにし、`{command}-runner = "python-runner"`の既定値によりグローバル
    `python-runner = "uv"`へ委譲し、cwdの`uv.lock`検出時は利用者プロジェクトの登録済みバージョンへ切り替える。
    `pyright[nodejs]` extrasはNode.jsランタイム取得を伴うが、Python系ツール一式を`uvx --from pyfltr2 pyfltr`単発で
    揃える利便性を優先して同梱する
- uvx分離: 他の依存へ厳密ピンまたは上限制約を課し、pyfltr本体や他ツールの更新を妨げるもの
  - `{command}-runner`既定値を`"uvx"`とし、実行時に別環境で解決してpyfltrの依存グラフから切り離す
  - `semgrep`は`mcp`を厳密ピンし、`sqlfluff`は`click`へ上限を課すため本分類とする
  - 通常のPython環境へ別環境の取得を持ち込まないため、既定無効（opt-in）のツールに限り採用し、言語カテゴリ`python`に属するツールには適用しない
- 依存指定なし: 本家から独立した個人または別組織のメンテに依存するもの、
  インストール時に外部バイナリを取得するもの、Node.js等のランタイムを伴うもの

サードパーティの非公式PyPIラッパー（例: `shfmt-py`・`actionlint-py`・`shellcheck-py`）は
本家から独立した個人または別組織のメンテに依存するため本体依存に組み込まない。
本家公式であってもインストール時に外部バイナリを取得するパッケージ（例: `editorconfig-checker`）は
オフライン・プロキシ環境での導入失敗リスクを避けるため本体依存から除外する。
Node.js等のランタイムを伴うパッケージも、ランタイム導入とサプライチェーンの広さの観点から本体依存に含めない。

ネイティブバイナリツール（cargo系・dotnet系を含む）は`pyfltr/tool_defs/`の対象`CommandInfo`へ
mise backend付きの`runner`を登録する。
同じ定義の`defaults`で`{command}-runner`既定値を`"bin-runner"`に揃える。
グローバル`bin-runner`既定値`"mise"`へ委譲することで、追加ツール導入時もmise経由の自動セットアップが既定動作となる。
利用者は`{command}-runner = "direct"`または`{command}-path`の明示で個別に上書きできる。

`[python]` extrasは空配列エイリアスとして残す。
本体依存にPython系ツール一式が同梱されているため、`uv add --dev "pyfltr2[python]"`でも
`uv add --dev pyfltr2`でも利用者プロジェクトのvenvに同じものが入る。
extrasの空エイリアスは2つの目的で維持する。
1つは過去のリリースからの利用者環境の`[python]`指定をエラー化させず、
旧配布名からの切り替え（`pyfltr[python]`から`pyfltr2[python]`）でextrasの指定の形を変えずに済ませる互換維持である。
切り替えの手順（旧配布名を外してから導入し、併存させない）は`docs/guide/getting-started.md`の切り替え節が扱う。
もう1つは将来Python系ツールの依存配置を見直す際の表記予約である。
推奨表記はドキュメント側で`uv add --dev "pyfltr2[python]"`を採用し、
利用者に提示する表記を将来の方針変更に対しても安定させる。

利用者に起動方法を案内するときは`docs/guide/recommended.md`の「呼び出し方の使い分け」節を参照する。

## ツール解決の方針

`{command}-runner`は2分類の値を取り、両者は対等な選択肢として並ぶ。

- カテゴリ委譲値: `python-runner` / `js-runner` / `bin-runner`。
  各カテゴリのグローバル設定値へ委譲する。
  Python系tool・JS系tool・ネイティブ系toolの`{command}-runner`既定値はそれぞれ対応するカテゴリ委譲値とする
- 直接指定値: `direct` / `mise` / `uv` / `uvx` / `pnpx` / `pnpm` / `npm` / `npx` / `yarn`。
  per-toolで実装ツールを直接指定する場合に使う

直接指定値のカテゴリ横断バリデーション（例: `mypy-runner = "pnpm"`）は拒否しない。
無意味な組み合わせは実行時に解決ロジックがエラー終了する（実装簡潔さ優先）。

各値の解決方法と各runner（カテゴリ委譲値・直接指定値）の優先順位は
`pyfltr/command/runner.py`の`build_commandline`のdocstringに集約する。
runnerの許容値は`pyfltr/tools.py`の`COMMAND_RUNNERS`・`PYTHON_RUNNERS`・`JS_RUNNERS`・`BIN_RUNNERS`を参照する。
グローバル既定値は`pyfltr/config/model.py`の`DEFAULT_CONFIG`、ツール別既定値は対象`CommandInfo.defaults`を参照する。

ツール解決の追跡情報は次の3系統で確認できる。

- JSONL header（`uv.lock`・`uv.available`・`uv.x_available`）: プロセス全体でuvを用いて起動するための前提条件
- JSONL commandレコード: fallback発生時のみ`effective_runner`・`runner_source`・`runner_fallback`を出力する。
  通常の解決では省略しトークン消費を抑える
- `pyfltr command-info <command>`: 通常の解決を含む詳細な解決状態（runner・effective_runner・mise/uv診断）を取得する。
  `--check`指定時は実行時と同じ事前確認を実施し、成功した場合は実行時のバージョンを取得して`check_installed_version`として返す。
  設定値の`version`（`{command}-version`）とは別のフィールドである

JSONLレコードでfallbackを能動通知し、必要時にcommand-infoで詳細確認するという責務分担とする。
JSONLフィールドの追加・名称変更は`output-format`に従う。

### パッケージマネージャーのサブコマンドを呼ぶツール

`uv audit`・`pnpm audit`・`npm audit`・`yarn audit`はツール単体のバイナリではなく
パッケージマネージャー自体のサブコマンドを起動する。
これらは専用の解決表（`pyfltr/command/runner.py`の`PACKAGE_MANAGER_TOOL_BIN`）でバイナリ名へ対応付け、
`runner = "direct"`でPATH上のバイナリを直接呼び出す。
Python系ツール解決表（`PYTHON_TOOL_BIN`）へ相乗りさせると、未検出時の案内文がuv経由起動を案内する構造になるため分離する。
`{command}-version`キーは設けない（バージョン固定はパッケージマネージャー側に委ねる）。
機能が成立する最低バージョンの要件は`pyfltr/command/tool_version.py`の`PACKAGE_MANAGER_MIN_VERSION`へ登録し、
`ensure_package_manager_version`が起動前にチェックして`resolution_failed`へ倒す。
機能を持たないツールが処理を実施しないまま終了コード0を返す事象は、終了コード0が無条件に成功となり
出力解析の結果が成否へ関与しないため、出力解析では検知できない。

## pnpx論理値のpnpm dlx解決

公開設定値と`effective_runner`の`pnpx`は維持し、実行ファイルを`pnpm`へ写像する。
設定オプション、主パッケージ、`{command}-packages`の全パッケージを`dlx`より前へ置く。
この`pnpm --package ... dlx ...`形式はpnpm 10.0.0から同じ形で成立することを確認済みとする。
追加パッケージがある場合はprefix先頭に`--config.enableGlobalVirtualStore=false`を付与する。
背景（pnpm 11既定変更・textlintのrequire解決失敗）と適用条件は
`pyfltr/command/runner.py`の`_resolve_js_commandline`内コメントに集約する。

markdownlintは例外とし、`{command}-path`を明示せず`pnpx`に解決された場合は`pnpm dlx`を使わない。
`pyfltr/command/markdownlint_env.py`が取得定義と配布パッチ（`pyfltr/command/braces-3.0.3.patch`）を所有し、
pnpmの通常導入と`patchedDependencies`で構築した専用の取得環境から起動する。
`pnpm dlx`のキャッシュはパッチ内容を区別せず、未修正の依存を再利用しうるためである。
公開設定値と`effective_runner`の`pnpx`は維持する。
取得とパッチ適用に失敗した場合は`resolution_failed`へ倒し、未修正の`pnpm dlx`へフォールバックしない。
明示した`{command}-path`とローカルrunner（`pnpm`・`npm`・`npx`・`yarn`・`direct`）は従来の解決方法を使う。
取得環境の選択・保持・回収の詳細は`docs/development/architecture.md`の「markdownlintのpnpx取得環境」に集約する。

## `~`展開の対象キーと適用タイミング

利用者ホームディレクトリ依存のパス（例: `~/dotfiles/.../tool.py`）を設定値として記述できるよう、
パス以外の値を変えないよう、対象のper-toolキーに`~`展開を適用する。
変える時は次の所を直し、どの場合も`pyfltr/config/model.py`の`EXPAND_USER_KEY_SUFFIXES`のdocstringを合わせる。
ここへは書き写さない。

- 対象キー範囲: `EXPAND_USER_KEY_SUFFIXES`定数と、そのキーの値を読んで展開する所（定数だけでは展開されない）
- 展開規則: `pyfltr/command/invocation.py`の`expanduser_args`
- 適用タイミング: `expanduser_args`の呼び出し元
