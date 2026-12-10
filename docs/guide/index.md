# 利用者向けガイド

pyfltrが対応するformatter / linter / testerを言語・用途別に示す。
初めて使う場合は[はじめに](getting-started.md)を参照。
設定から実行までの導入手順を確認できる。

言語カテゴリ（Python / JS/TS / Rust / .NET）に属するツールの既定値はいずれも無効（opt-in）。
`preset = "latest"` + 言語カテゴリキー（`python` / `javascript` / `rust` / `dotnet`）の`true`指定だけで、
その言語の推奨ツール一式が有効化される。
追加ツールや個別の無効化が必要な場合のみ`{command} = true` / `{command} = false`を書き足す。
詳細は[設定項目](configuration.md)を参照。

## Python系

対応するPython系ツールはruff-format / uv-sort / pylint / mypy / ruff-check / pyright / ty / arid / pytestの9種。
このうちtyのみpreset非収録のため、必要に応じて`ty = true`を個別指定する。
Python系ツール一式は本体依存に同梱されているため、`uvx --from pyfltr2 pyfltr`単発で利用できる。

- Formatters: ruff format / uv-sort（依存定義のソート）
- Linters: pylint / mypy / ruff check / pyright / ty / arid（重複コード検出）
- Testers: pytest

## JS/TS系

対象はprettier / tsc / eslint / biome / oxlint / vitestの6種（TypeScriptも同カテゴリ）。
`js-runner`設定で起動方式（pnpx / pnpm / npx等）を切り替える。

- Formatters: prettier
- Linters: tsc（型チェック。`pass-filenames = false`でプロジェクト全体を対象）/ eslint / biome / oxlint
- Testers: vitest

## Rust系

推奨ツール一式はcargo-fmt / cargo-clippy / cargo-check / cargo-test / cargo-denyの5種。
プロジェクト全体（crate単位）を対象とし、`{command}-runner`既定値`"bin-runner"`に従い
グローバル`bin-runner`既定`"mise"`によりmise経由で起動する。
PATH上の`cargo`等を直接実行したい場合は`cargo-fmt-runner = "direct"`等を設定する。

- Formatters: cargo fmt
- Linters: cargo clippy / cargo check / cargo deny（依存ライセンス・脆弱性チェック）
- Testers: cargo test

## .NET系

推奨ツール一式はdotnet-format / dotnet-build / dotnet-testの3種。
プロジェクト全体（solution単位）を対象とし、`{command}-runner`既定値`"bin-runner"`に従い
グローバル`bin-runner`既定`"mise"`によりmise経由で起動する。
PATH上の`dotnet`を直接実行したい場合は`dotnet-format-runner = "direct"`等を設定する。
direct実行時は環境変数`DOTNET_ROOT`配下に`dotnet`実行ファイルがあれば優先採用する。

- Formatters: dotnet format
- Linters: dotnet build（ビルドエラーをlint段階で検出）
- Testers: dotnet test

## ドキュメント系

- Linters: markdownlint-cli2 / textlint / designmd / lychee

pyfltrの設定キーとコマンド名は`markdownlint`（例: `markdownlint = true`、`--commands=markdownlint`）だが、
実際に起動するのは`markdownlint-cli2`である。
これは設定キー名の簡潔さを優先した意図的な設計であり、利用者はこの対応関係を把握した上で設定・コマンド指定をする。

`designmd`の設定キーとコマンド名（例: `designmd = true`、`--commands=designmd`）は
内部識別子であり、実際に起動するnpmパッケージは`@google/design.md`である。
`@google/design.md`はpyproject.tomlのドット区切りキーと衝突するため、pyfltrは内部識別子として`designmd`を採用する。
対象ファイル名は仕様上`DESIGN.md`固定で、本リポジトリ内に該当ファイルがあれば自動的に対象となる。

`lychee`はRust製のリンク切れチェッカーで、Markdown・HTML中の外部URL到達性を検証する。
bin-runner経由（既定はmise）で起動する。
ネットワーク到達失敗による判定変動を抑えたい場合は`lychee-severity = "warning"`で警告扱いに切り替えられる。

## その他

- Formatters: shfmt（既定は無効）/ taplo（TOML formatter、既定は無効）
- Linters
    - 一般: typos（PyPI依存）/ actionlint / pinact / ec（editorconfig-checker、既定は無効）/
      shellcheck（既定は無効）/ glab-ci-lint（既定は無効）
    - ソースコード: comment-check（コメントとPythonのdocstring、既定は無効）
    - 日本語文体: colloquial-check（既定は無効）/ markdown-structure（Markdownの1文1行と全角丸括弧の入れ子、既定は無効）
    - テスト品質: test-copies（文言・定数写し候補の検出、既定は無効）
    - YAML / Dockerfile / シークレット系: yamllint（既定は無効）/ hadolint（Dockerfile、既定は無効）
    - シークレット検出・SAST: gitleaks（既定は無効）/ semgrep（既定は無効）/ bandit（既定は無効）
    - SQL: sqlfluff（既定は無効）
    - 依存の脆弱性監査: uv-audit / pnpm-audit / npm-audit / yarn-audit（いずれも既定は無効）
- 統合: pre-commit・prek（`.pre-commit-config.yaml`のhookを統合実行する代替系統。prekはRust製）
    - `preset = "latest"`ではprekが有効、pre-commitが無効になる
    - 両方を有効にすると、同一フックの二重実行についてpyfltrが警告を発行する

既定値が無効（opt-in）のツールは、利用時に`pyproject.toml`で`{command} = true`を設定する。
特記事項を以下に示す。

- `taplo`: Rust製のTOMLフォーマッター/リンター。
  bin-runner経由で実行し、shfmtと同様の2段階実行（check→format）を行う
- `yamllint`: Python製のYAMLリンター。
  PATH上または`yamllint-path`で指定した実行ファイルを直接呼び出す
- `hadolint`: Dockerfileに特化したリンター。
  bin-runner経由で実行する
- `gitleaks`: Goバイナリのシークレット検出ツール。
  `gitleaks detect`でリポジトリ全体を対象に実行する
- `semgrep`: Python製の多言語SAST。
  ルールセット指定が必須のため既定は無効。
  利用時は`semgrep-args = ["scan", "--json", "--error", "--config=auto"]`等で実際のルールセットを指定する
- `sqlfluff`: Python製のSQL専用linter。
  dialect指定が必須のため`.sqlfluff`配置を前提とする。
  `sqlfluff lint`サブコマンドをlinterとして起動する（`sqlfluff format`サブコマンドは対象外）
- `bandit`: Python製のsource-level SAST。
  既定は無効（opt-in）。
  検出された違反は`test_id`（B101等）とseverity（LOW/MEDIUM/HIGH）で識別する。
  起点cwd直下の設定ファイルを`--configfile <絶対パス>`形式でbanditへ渡す（bandit本体は自動読み込みしない）。
  探索対象は`pyproject.toml`・`.bandit.yaml`・`.bandit.toml`。
  `.bandit`（INI形式）はbandit本体の`--recursive`時自動探索に委ねる
- `glab-ci-lint`: `glab ci lint`経由でGitLab CI設定を構文検証する。
  GitLab API認証とネットワーク接続が必須なため、CIや初学者環境で誤って失敗しないよう既定値で無効化している
- `uv-audit` / `pnpm-audit` / `npm-audit` / `yarn-audit`: 依存パッケージの脆弱性を監査する。
  それぞれパッケージマネージャーのauditサブコマンドを起動し、外部脆弱性データベースへの問い合わせを伴うため既定は無効
- `colloquial-check`: LLMが頻繁に出力する口語的な日本語表現を検出する内蔵linter。
  既定は無効（opt-in）。
  有効化時も`colloquial-check-severity = "warning"`既定により
  CI/pre-commitを失敗させない。
  対象ファイルは全種別（`*`）とし、pyfltr既定のexclude・`.gitignore`尊重に従う。
  辞書ファイル（denylist・allowlist）はpyfltrに同梱する
- `markdown-structure`: Markdownの1文1行と全角丸括弧の入れ子をチェックする内蔵linter。
  既定は無効（opt-in）。
  違反の重大度の既定は`error`で、1文1行の違反はfix段で自動修正する
- `test-copies`: テストの文言・定数写し候補を検出する内蔵linter

プリセット指定と言語カテゴリによる限定の詳細は[設定項目](configuration.md)を参照。

個別に有効化・無効化する方法や`python-runner`/`js-runner`/`bin-runner`などの補助設定は
[設定項目（ツール別）](configuration-tools.md)を参照。
