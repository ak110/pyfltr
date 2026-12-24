---
paths:
  - "pyfltr/tools.py"
  - "pyfltr/tool_defs/**"
  - "pyfltr/tool_types.py"
  - "pyfltr/parsing/entry.py"
  - "pyfltr/config/model.py"
---

# pyfltrのコマンド並び順方針

`pyfltr/tools.py`の`BUILTIN_COMMANDS`登録順はTUI・JSONL・command-info等の表示順と、
formatter群の実行順を兼ねる。
linter/tester群の実行順はLPT並列（推定実行時間の降順スケジューリング）で別管理されるため、
登録順は表示順としてのみ作用する。

## 並び順を揃える箇所

`BUILTIN_COMMANDS`登録順を基準に、設定キー・言語カテゴリ・エイリアス・解析登録を導出する。
各ツールの既定値、カテゴリ、パーサーは`pyfltr/tool_defs/`の同じ`CommandInfo`へ記録する。
登録先は順に`formatters.py`、`general_linters.py`、`python_linters.py`、`document_linters.py`、
`javascript_linters.py`、`native_linters.py`へ続く。
末尾は`sql_linters.py`、`audit.py`、`testers.py`とする。
`common.py`は種類をまたぐ定義値を持ち、`tools.py`が各登録表をこの順に連結する。
`pyfltr/config/model.py`の`DEFAULT_CONFIG`と`aliases`、`pyfltr/parsing/entry.py`の解析処理は
この登録を参照し、別の登録表を更新しない。
表示順の算出は`command_index()`を共用する。

`resolve_aliases()`が`command_names.index`で再ソートするため実行順への影響は無いが、
`aliases`などのコマンド名の並びは、上の登録の順に合わせる。
新しい領域を設ける場合は「領域別の末尾追加方針」へ配置順も追記する。

## formatter群

純粋formatterを先に、lint的性質を持つものを後ろに配置する。
最後尾は`prek`→`pre-commit`の順とする
（リポジトリ固有の各種チェックが幅広く実行されるため、他formatterで直せるものを先に修正してから呼ぶ意図）。
`prek`と`pre-commit`は同一の`.pre-commit-config.yaml`を読む代替系統のため隣接配置する。
代替系統内では`preset = "latest"`が有効化する`prek`を先に配置し、
旧presetが有効化する互換用の`pre-commit`を後に配置する。

- 先頭: `prettier`。
  多言語formatterで影響範囲が広く、最初に整形すると後続判定が安定する
- 中段: `ruff-format`・`uv-sort`・`shfmt`・`taplo`・`cargo-fmt`・`dotnet-format`（決定論的に整形する純粋formatter）
- 末尾: `prek`→`pre-commit`

## linter/tester群

実行順はLPT並列で別管理されるため、表示順のみを「モダン順（後ろほど新しい）」に並べる。

- Python: `pylint`→`mypy`→`ruff-check`→`pyright`→`ty`→`arid`
- JS/TS: `tsc`→`eslint`→`biome`→`oxlint`
- tester: `pytest`→`vitest`→`cargo-test`→`dotnet-test`

Rust（`cargo-clippy`・`cargo-check`・`cargo-deny`）はサブコマンドの機能差中心で並び替えの意義が薄い。
汎用ツール群は「モダン順」の判定が困難なため現状の登録順を維持する。
対象は`ec`・`typos`・`shellcheck`・`actionlint`・`hadolint`・`yamllint`・
`gitleaks`・`glab-ci-lint`・`markdownlint`・`textlint`である。

### 領域別の末尾追加方針

新規ツールは近接領域の末尾に置く。

- Markdown系の末尾は`textlint`→`designmd`→`lychee`
- セキュリティ系の末尾は`gitleaks`→`semgrep`→`bandit`
- SQL専用ツールはlinter群末尾に配置する（`sqlfluff`は`dotnet-build`の直後）
- 依存の脆弱性監査ツールは`sqlfluff`の直後に`uv-audit`→`pnpm-audit`→`npm-audit`→`yarn-audit`の順で配置する
- 日本語文体系（言語非依存）: `targets="*"`で全ファイル種別を対象とし特定言語・特定フォーマットに紐付かないため、
  Markdown系とは別区分として扱う。
  `colloquial-check`が該当し、`BUILTIN_COMMANDS`登録順は
  `lychee`の直後に配置する（Markdown系末尾への近接配置自体は維持しつつ分類ラベルのみ独立させる）
- Markdownの書式の内蔵チェック（`markdown-structure`）は日本語文体系の`colloquial-check`の直後に配置する
