# pyfltr: 多言語プロジェクトの品質チェック基盤

[![CI][ci-badge]][ci-url]
[![PyPI version](https://badge.fury.io/py/pyfltr2.svg)](https://badge.fury.io/py/pyfltr2)

[ci-badge]: https://github.com/ak110/pyfltr/actions/workflows/ci.yaml/badge.svg
[ci-url]: https://github.com/ak110/pyfltr/actions/workflows/ci.yaml

多言語プロジェクトの品質チェックを一元管理し、コーディングエージェントから扱える形で提供する基盤。
Python / Rust / .NET / TypeScript・JavaScript / ドキュメントなどの
formatter・linter・testerを単一コマンドで実行する。
プロジェクト固有のカスタムチェックも同一基盤へ統合できる。
（要Python 3.12以上）

## 特徴

- プロジェクト固有のカスタムチェック（独自スクリプト等）を組み込みツールと同一の実行基盤へ統合できる
  （実行時間の上限はチェックごとに指定できる）
- コーディングエージェント向けJSON Lines出力（`--output-format=jsonl`）とMCPサーバー（`pyfltr mcp`）を提供する
- formatter・linter・testerをまとめて呼び出し、複数ツールの並列実行で総実行時間を短縮する
- 全件実行の履歴から[変更の影響を受けるpytestテスト](docs/guide/configuration.md#pytest-impact-selection)を選べる
- 設定を`pyproject.toml`に集約する
- 除外指定（exclude）の書式差をツール間で吸収する
- 横断検索（`grep`）と置換（`replace`、世代管理付き`--undo`対応）を提供する
- シェル補完スクリプトを生成する

## インストール

`uvx --from pyfltr2 pyfltr`で実行する。
事前インストールやdev依存への追加なしで実行できる。

```shell
uvx --from pyfltr2 pyfltr --help
```

`uv`でバージョン管理する場合は`uv add --dev pyfltr2`または`uv add --dev "pyfltr2[python]"`で追加し、
`uv run pyfltr ...`で呼び出す。
pip環境では`pip install pyfltr2`を使う。
PyPIの配布名は`pyfltr2`で、旧配布名`pyfltr`とは同じ環境へ併存させない。
切り替え手順は[はじめに](docs/guide/getting-started.md)の「旧配布名pyfltrからの切り替え」を参照。

実行するツールはpyproject.tomlの`[tool.pyfltr]`セクションで指定する。
段階的な導入手順は[はじめに](docs/guide/getting-started.md)を参照。

## 使い方

チェック実行（`ci` / `run` / `fast`）・横断検索と置換（`grep` / `replace`）など。
実行履歴参照（`list-runs` / `show-run`）・設定操作（`config`）・MCPサーバー（`mcp`）も利用できる。

詳細は[CLIコマンド](docs/guide/usage.md)を参照。

### コーディングエージェント向け

`pyfltr run`をエージェントから直接呼び出すか、`pyfltr mcp`でMCPサーバーとして登録する。
`AI_AGENT` / `CODEX_CI` / `CLAUDECODE` / `CURSOR_AGENT`のいずれかが設定された環境では、
`run`の出力形式がJSON Lines、静音モードが既定値として有効になる。

```shell
# 直接呼び出し（JSONL出力）
uvx --from pyfltr2 pyfltr run

# MCPサーバーとして登録（Claude Code例）
claude mcp add pyfltr -- uvx --from pyfltr2 pyfltr mcp
```

詳細は[CLIコマンド](docs/guide/usage.md)の「コーディングエージェント連携」を参照。

プロジェクト固有のチェックを追加する方法は
[プロジェクト固有チェックの追加](docs/guide/custom-commands.md)を参照。

## ドキュメント

- [アクセシビリティ](ACCESSIBILITY.md)
- [貢献の案内](https://github.com/ak110/.github/blob/master/CONTRIBUTING.md)
- [脆弱性の報告](https://github.com/ak110/.github/blob/master/SECURITY.md)
- <https://ak110.github.io/pyfltr/>: はじめに・対応ツール一覧・設定リファレンス
- <https://ak110.github.io/pyfltr/llms.txt>: LLM向け構造化インデックス
- [docs/development/development.md](docs/development/development.md): 開発者向け情報
