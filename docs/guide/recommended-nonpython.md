# 推奨設定例（非Pythonプロジェクト）

TypeScript/JS・Rust・.NETプロジェクト向けの推奨構成例。
設定して実行するところから始める場合は[はじめに](getting-started.md)を参照。

共通のポイントは以下のとおり。

- `preset = "latest"`: 各時点での推奨ツール構成。
  ドキュメント系（textlint / markdownlint / actionlint / pinact / typos）と統合系（prek / pre-commit）は
  言語カテゴリに属さない。
  プリセットでtrueになっているツールがそのまま有効化される
    - `preset = "20260413"`を指定し続ける場合は、追加設定なしでpre-commitを利用できる
    - `preset = "latest"`のままpre-commitを使う場合は、`prek = false`と`pre-commit = true`を指定する
- 言語カテゴリによる限定の詳細は[設定項目](configuration.md)を参照
- `uvx --from pyfltr2 pyfltr`: pyfltrをdev依存に含めず、`uvx`で取得して実行する
- 言語固有のツール + ドキュメント系lint（textlint / markdownlint / prettier）を組み合わせる
    - textlint / markdownlintの設定例（`.textlintrc.yaml`・`.markdownlint-cli2.yaml`）は
      [推奨設定例](recommended.md)を参照
- 日本語のMarkdownを含む場合は`[tool.pyfltr]`へ`colloquial-check = true`を追加する
    - 1文1行と全角丸括弧の入れ子のチェックもそろえる場合は`markdown-structure = true`も追加する
    - 導入時の注意は[推奨設定例](recommended.md)の「日本語Markdownを含むプロジェクトでの推奨設定」を参照
- `bin-runner`の既定は`"mise"`。
  actionlint等のネイティブバイナリツールはmise経由で呼び出されるため、mise導入を推奨
    - actionlintでワークフロー内のシェルスクリプトも確かめる場合は、actionlintが子プロセスとして起動するShellCheckも
      mise設定へ宣言する（[推奨設定例](recommended.md)の「mise.toml」を参照）
- 個別ツールをPATH直接実行へ戻すには`{command}-runner = "direct"`または`{command}-path`を指定する
 （[ツール別設定](configuration-tools.md#command-runner)を参照）
- タスクランナー（Makefile / mise.toml）の設定例は[推奨設定例](recommended.md)の「タスクランナー」を参照

以下の`.pre-commit-config.yaml`はpre-commit・prekの双方で利用できる。
各言語節では、対象言語に応じた`types_or`を指定する。

## CIと公開手順の選び方

変更担当者は統合前に、変更箇所と利用側の関連検証を行う。
たとえばRustでは、変更担当者が関連するクレートをテストし、統合後にCIがワークスペース全体をテストする。
公開担当者は配布前に、公開するバイナリが起動することをリリース工程で確かめる。

統合と公開の進め方には、次の2つの例がある。

- pyfltr: 担当者が関連検証を済ませた変更群を`master`へ直接プッシュし、プッシュ後に全体CIが実行される。
  公開担当者が必要に応じて起動するリリースワークフローは、対象SHAのCI成功と配布候補を確認してから公開する。
  PRやブランチ同期が不要な一方、`master`の更新前に全体CIの成功を要求しないため、
  安定ブランチの一時的なCI失敗を許容し、配布前の確認で必要な品質を満たす場合に向く
- dotfiles: 作業レーンを`develop`へ集約し、プッシュ時の全体CIと`master`向けPRの必須チェックを経てマージする。
  statuslineの配布は、マージ後の`master`のCI成功を契機とする。
  安定ブランチの更新前に品質を確かめたい場合に向くが、PRと同期の操作が増える

重複するチェックは削除するか統合後に集約し、同じ内容・環境・範囲で必要なジョブが実行されて成功した結果だけを再利用する。
構成名を変えるか同じチェックを移すだけでは、仕事は減らない。

方式を選ぶ時は、同じ変更群がすべて公開されるまでの時間、ランナーの合計実行時間、人の操作、移行と保守の費用を比べる。
測った結果と見込みは分けて扱う。
各方式とCI結果の再利用条件の詳細は[検証と公開の分担](recommended.md#ci-release-design)を参照。

## miseで配置を変えるツール設定

actionlintのように、配布物がインストールrootへ実行ファイルと並べて`man`や`docs`を展開するツールがある。
miseは`bin`サブディレクトリを持たないツールのインストールrootをそのままPATHへ加えるため、
展開された`man`がPATH上で先に解決され、mise経由の`man`がディレクトリを実行しようとして失敗する。
このようなツールには`symlink_bins = true`を宣言し、実行ファイルだけを集めたディレクトリをPATHへ加える。

```toml
[tools.actionlint]
version = "latest"
symlink_bins = true
```

宣言はinline tableではなく別テーブル形式で書く。
`mise upgrade --bump`はinline tableを単一の文字列へ平坦化し、optionsを失うためである。
別テーブルは`[tools]`の最後のキーより後に置く。
より前へ移すと、後続のキーが`[tools]`ではなく`[tools.actionlint]`のキーとして解釈される。

この設定には次の2つの性質がある。

- 配置の生成は導入時にだけ働き、導入済みのバージョンへ遡及しない
- インストール実体は同一マシンの全プロジェクトで共有される

導入済みの環境へ後から宣言を加える場合は、同じ変更で`mise install --force <ツール名>`を1回成立させる。
遡及しないため、宣言だけを加えるとそのツールの解決が失敗する。

対象の環境には、開発者の手元だけでなく、インストール実体を外部から受け取る実行環境も含める。
ツールを導入済みのコンテナイメージでCIを動かす構成がこれに当たり、
リポジトリの設定を書き換えても、そのイメージが持つ導入済みのバージョンの配置は変わらない。

この構成でCI定義へ工程を足すかどうかは、イメージ側が同じ設定で導入しているかで決まる。
イメージ側が同じ設定で導入している場合は、供給の時点で配置がそろうため何も足さない。
イメージ側がその設定を持たない場合だけ、チェックアウトの後に`mise install --force <ツール名>`を実行する工程をCI定義へ置く。
`ghcr.io/ak110/pyfltr`イメージは前者に当たり、actionlintを`symlink_bins`付きで導入する。

イメージを配布する側は、導入の時点で同じ設定を適用する。
miseで導入する場合は`mise use --tool-option symlink_bins=true <ツール名>@latest`のように、
設定を適用するツールの直前へ指定を置く。
この指定が後続の何件目のツールまでに及ぶかは定義されていないため、対象のツールだけを渡す呼び出しへ分ける。

同じツールを使う全プロジェクトで宣言の有無をそろえる。
宣言を持たないプロジェクトの設定から再インストールが起きると、その時点で配置が失われる。
宣言した側のプロジェクトも、以降はそのツールを解決できなくなる。

## TypeScript/JS専用プロジェクト

TypeScript/JS用の`pyproject.toml`の例を以下に示す。

```toml
[tool.uv]
exclude-newer = "1 day"

[tool.pyfltr]
preset = "latest"
javascript = true
js-runner = "pnpm"

extend-exclude = [
    ".svelte-kit",
    "node_modules",
    "dist",
    "build",
]
```

`exclude-newer = "1 day"`は公開から1日を経過していないパッケージを依存解決の候補から除く。
公開直後のパッケージの取り込みを遅らせ、サプライチェーン汚染のリスクを下げる目的で指定する。
以降のRust・.NETの例に現れる`exclude-newer`も同じ指定である。

`"1 day"`は固定日付ではなく実行時刻からの相対値であるため、解決結果は実行日によって変わる。
解決結果を実行日によらず一定にする場合は、RFC 3339のタイムスタンプ（例: `2026-04-13T00:00:00Z`）を指定する。

直近に公開された緊急の修正を含むリリースも、指定した期間が経過するまで取り込めない。
待たずに取り込む場合は次のように緩和する。

- 一時的に緩和する: 解決の時に限り、コマンドラインで指定する
    - 指定したパッケージだけを緩和する: `--exclude-newer-package <パッケージ>=<値>`を使う。
      値には日付を指定する運用が一般的である
    - その解決に含まれる全てのパッケージを緩和する: `--exclude-newer="0 days"`を使う
- 恒常的に除外する: `pyproject.toml`の`exclude-newer-package`で、そのパッケージに`false`を指定する

パッケージごとの値には、コマンドラインと`pyproject.toml`のどちらでも日付または`false`を指定できる。

TypeScript/JS用の`.pre-commit-config.yaml`の例を以下に示す。

```yaml
repos:
  - repo: local
    hooks:
      - id: pyfltr
        name: pyfltr
        entry: uvx --from pyfltr2 pyfltr fast
        types_or: [javascript, jsx, ts, tsx, json, css, yaml, markdown]
        require_serial: true
        language: system
```

ポイント:

- `javascript = true`: JS/TS系ツール一式（eslint / biome / oxlint / prettier / tsc / vitest）が
  有効化される
- `js-runner = "pnpm"`: pnpmワークスペース経由でJS系ツールを呼ぶ
    - `textlint-packages`は無視される
- oxlintはeslintコアおよび主要eslintプラグイン由来のルールをRust実装で高速に実行する。
      - 公式はeslintの置き換えを第一の推奨とし、併用する場合は`oxlint`を先に実行してから
        `eslint`を実行する構成を案内している。
      - 両者はルールの多くを共有するため、併用時は`eslint-plugin-oxlint`で
        eslint側の重複ルールを無効化し、同一の指摘が二重に報告される状態を避ける
- tsc: TypeScript型チェックを実行する
    - svelte-checkなどフレームワーク固有のチェッカーと併用する場合は、いずれか一方のみ有効化する
- vitest: `vitest-args = ["run", "--passWithNoTests"]`が既定のため追加引数を指定する必要はない
      - `--passWithNoTests`はvitestの既定（テスト0件で失敗）を反転させる指定である。
        テストファイルの配置誤りやglobの不一致で1件も収集されない場合も成功扱いとなる。
        テストの存在をCIで担保する場合は`vitest-args = ["run"]`へ上書きする
- 使わないツールは個別に`{command} = false`で無効化できる
- svelte-checkなどフレームワーク固有のツールはカスタムコマンドで追加する
 （[プロジェクト固有チェックの追加](custom-commands.md)の「svelte-check」を参照）
- 依存の脆弱性監査は任意で追加できる（既定無効）。
  `js-runner`に合わせて`pnpm-audit` / `npm-audit` / `yarn-audit`のいずれかを有効化する

```toml
[tool.pyfltr]
pnpm-audit = true
# ネットワーク不調時に失敗ではなく警告として扱う場合
# pnpm-audit-severity = "warning"
```

`pnpm audit` / `npm audit` / `yarn audit`が`package.json`を対象にJavaScript依存の既知脆弱性を調べる。
外部脆弱性データベースへ問い合わせるためネットワーク接続が必須で結果が変動する。
yarn berry（2+）利用時は`yarn-audit-args = ["npm", "audit", "--json"]`へ上書きする。

監査結果はコード変更と無関係に変動するため、コミット毎ではなく定期実行に向く。
監査ツールのみをまとめて実行する場合は`--commands=audit`を指定し、`schedule`トリガーの専用ワークフローへ切り出す構成を推奨する。
SARIF出力と`github/codeql-action/upload-sarif`を組み合わせると、
同一の脆弱性が1件のアラートに集約され、重複通知を回避できる。

Code Scanningへのアップロードは公開リポジトリで利用できる構成である。
非公開リポジトリではGitHub Code Securityライセンスを要するため、Dependabot alertsとSARIFのファイル出力による代替構成を採用する。
詳細は[推奨設定例](recommended.md)の「依存の脆弱性監査の有効化（任意）」を参照。

## Rustプロジェクト

`cargo fmt` / `cargo clippy` / `cargo test` / `cargo deny`と、
ドキュメント系lint（`textlint` / `markdownlint-cli2` / `prettier`）をpyfltrに一元化する例。
言語カテゴリはすべてopt-inのため、非Rustプロジェクトでcargo系が実行されることはない。

Rust用の`pyproject.toml`の例を以下に示す。

```toml
[tool.uv]
exclude-newer = "1 day"

[tool.pyfltr]
preset = "latest"
rust = true
js-runner = "pnpm"
# prettier はドキュメント系を pnpm で実行するために個別に opt-in する
# (javascript は有効化せず、Rust 専用プロジェクトで不要な JS 系 linter / tester を実行しない)
prettier = true

extend-exclude = [
    "target",
    "node_modules",
    "dist",
]
```

プロジェクト固有の許可語がある場合は`[tool.typos]`セクションも追記する
（詳細は[推奨設定例](recommended.md)の「typosの許可語設定」を参照）。

Rust用の`mise.toml`の例を以下に示す。
cargo系をmise経由で固定バージョン・固定コンポーネントで起動する。

```toml
[tools]
# rust backend経由でcargo fmt / cargo clippyを確実に解決するためcomponentsを明示する
rust = { version = "1.83.0", components = "rustfmt,clippy" }
# cargo-denyはmise coreレジストリ非収録のためaquaレジストリ経由で取得する
"aqua:EmbarkStudios/cargo-deny" = "latest"
```

mise設定に`rust`の記述がある場合、バージョン固定・components指定がそのまま反映されるため
`cargo-fmt-version`等をpyfltr側で別途明示する二重管理は不要。
PATH上のcargoを使いたい場合は`cargo-fmt-runner = "direct"`等を指定する。

Rust用の`.pre-commit-config.yaml`の例を以下に示す。

```yaml
repos:
  - repo: local
    hooks:
      - id: pyfltr
        name: pyfltr
        entry: uvx --from pyfltr2 pyfltr fast
        types_or: [rust, markdown, toml, yaml, javascript, ts]
        require_serial: true
        language: system
```

ポイント:

- `pyfltr fast`: fix段を内蔵するため、
  linterのautofix（`cargo-clippy --fix`、`markdownlint --fix`等）→ formatter → 軽量linterの順で実行される
- `pyfltr run`: formatter差分を自動修正し、linter/tester通過で成功する（ローカル開発向け）
- `pyfltr ci`: formatter差分も含めて失敗扱いにする（CI向け）
- `js-runner = "pnpm"`: pnpmワークスペース経由でJS系ツールを呼ぶ
    - `textlint-packages`は無視される
- タスクランナーの設定例は[推奨設定例](recommended.md)の「タスクランナー」を参照

### Pythonルート＋非Pythonサブディレクトリのハイブリッド構成

Pythonプロジェクトルート直下に`rust/<crate>/Cargo.toml`のようなRust crateを
サブディレクトリとして持つ構成にも対応する。

サブプロジェクト検出はマーカー（`pyproject.toml`・`Cargo.toml`・`*.csproj`・`*.sln`・`*.slnx`）の存在で判定する。
そのため`Cargo.toml`単独ディレクトリもサブプロジェクトとして認識し、
`cargo-clippy`・`cargo-check`・`cargo-test`・`cargo-deny`はそのディレクトリをcwdとして起動する。
同じ仕組みはPythonルート＋`.NET`のプロジェクトファイル
（`*.csproj`・`*.sln`・`*.slnx`）単独ディレクトリにも適用される。

PythonルートとRustサブディレクトリを併用する`pyproject.toml`の例を以下に示す。
`rust/<crate>/`側への`pyproject.toml`追加は不要である。

```toml
[tool.pyfltr]
preset = "latest"
python = true
rust = true
```

`Cargo.toml`単独ディレクトリは`[tool.pyfltr]`の記述先を持たないため、
cargo系コマンドのON/OFF・除外設定はルート`pyproject.toml`の値をそのまま継承する。
PythonとRustの両方を対象にする`.pre-commit-config.yaml`の例を以下に示す。

```yaml
repos:
  - repo: local
    hooks:
      - id: pyfltr
        name: pyfltr
        entry: uvx --from pyfltr2 pyfltr fast
        types_or: [rust, python, markdown, toml, yaml]
        require_serial: true
        language: system
```

`package.json`は汎用ファイルのため単独ではサブプロジェクトとして検出しない。
JS専用サブディレクトリを独立サブプロジェクトとして分離したい場合は、
そのディレクトリへ`pyproject.toml`（`[tool.pyfltr] javascript = true`等）を
追加配置する。

## .NETプロジェクト

`dotnet format` / `dotnet build` / `dotnet test`と、ドキュメント系lintをpyfltrに一元化する例。
Rustプロジェクト節の構成を基準に、cargo系コマンドをdotnet系に置き換える。

.NET用の`mise.toml`の例を以下に示す。
dotnet SDKをmise経由で固定バージョンで起動する。

```toml
[tools]
dotnet = "9.0.100"
```

mise設定に`dotnet`の記述がある場合、バージョン固定がそのまま反映されるため
`dotnet-format-version`等をpyfltr側で別途明示する二重管理は不要。
direct実行へ戻したい場合は`dotnet-format-runner = "direct"`等を指定する。
direct実行時、pyfltrは環境変数`DOTNET_ROOT`配下の`dotnet`実行ファイルを優先する。

.NET用の`pyproject.toml`の例を以下に示す。

```toml
[tool.uv]
exclude-newer = "1 day"

[tool.pyfltr]
preset = "latest"
dotnet = true
js-runner = "pnpm"
# prettier はドキュメント系を pnpm で実行するために個別に opt-in する
# (javascript は有効化せず、.NET 専用プロジェクトで不要な JS 系 linter / tester を実行しない)
prettier = true

extend-exclude = [
    "bin",
    "obj",
    "publish",
    "node_modules",
]
```

.NET用の`.pre-commit-config.yaml`の例を以下に示す。

```yaml
repos:
  - repo: local
    hooks:
      - id: pyfltr
        name: pyfltr
        entry: uvx --from pyfltr2 pyfltr fast
        types_or: [c#, csproj, sln, msbuild, editorconfig, markdown, toml, yaml]
        require_serial: true
        language: system
```

ポイント:

- `types_or`にC#関連のタグ（`c#`、`csproj`、`sln`、`msbuild`、`editorconfig`）を含める。
  `.slnx`は`msbuild`に含まれる
    - dotnet系コマンドは`pass-filenames = false`でプロジェクト全体をチェックするが、
    pre-commitはtypes_orに一致するファイルがコミットに含まれないとフック自体を起動しない
    - identifyライブラリのタグ名は`csharp`ではなく`c#`であることに注意
- `dotnet-build`: ビルドエラーをlint段階で検出するためlinterとして分類している
- `dotnet-format`: formatterとして常時書き込みモードで動作する
- タスクランナーの設定例は[推奨設定例](recommended.md)の「タスクランナー」を参照
