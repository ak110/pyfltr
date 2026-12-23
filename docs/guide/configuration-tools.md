# 設定項目（ツール別）

ツールごとの起動方式（python-runner / uvx既定 / js-runner / bin-runner / 直接実行）・2段階実行を扱う。
基本設定（プリセット・言語カテゴリによる限定・並列実行等）は[設定項目](configuration.md)を参照。
導入手順は[はじめに](getting-started.md)を参照。

pyfltrは対応ツールを実行方式の観点から5カテゴリに分けて扱う。
カテゴリ委譲を採用する3カテゴリでは既定値が対応するカテゴリ委譲値になっている。
残る2カテゴリは共通の委譲先を持たず、`"uvx"`または`"direct"`を既定値とする。

- python-runner経由（既定`{command}-runner = "python-runner"`）。
  対象はPython系ツール一式に加え、banditが該当する。
  Python系ツール一式はmypy / pylint / pyright / ty / arid / pytest / ruff-format / ruff-check / uv-sortを指す。
  グローバル`python-runner`設定（`"uv"` / `"uvx"` / `"direct"`）へ委譲する。
  既定`"uv"`ではcwdに`uv.lock`があり`uv`バイナリが利用可能な場合に`uv run --frozen <bin>`でプロジェクトのvenv経由で起動する
- uvx既定のPython製ツール（既定`{command}-runner = "uvx"`）。
  対象はsemgrep / sqlfluff。
  本体依存から分離し、`uvx <bin>`で別環境へ解決する
- js-runner経由（既定`{command}-runner = "js-runner"`）。
  対象はeslint / prettier / biome / oxlint / tsc / vitest / markdownlint-cli2 / textlint / designmd。
  npm / pnpm / yarn等のJavaScriptパッケージマネージャー経由で起動する
- bin-runner経由（既定`{command}-runner = "bin-runner"`）。
  対象はec / shellcheck / shfmt / actionlint / pinact / glab-ci-lint / taplo / hadolint / gitleaks / lychee。
  さらにcargo系（cargo-fmt / cargo-clippy / cargo-check / cargo-test / cargo-deny）も対象。
  dotnet系（dotnet-format / dotnet-build / dotnet-test）も含む。
  グローバル`bin-runner`設定（既定`"mise"`）に従ってmiseまたはPATH経由でネイティブバイナリを解決する
- 直接実行（既定`{command}-runner = "direct"`）。
  対象はtypos・yamllint・pre-commit・prek・colloquial-check・markdown-structure・comment-check・test-copies・依存の脆弱性監査ツール（uv-audit・pnpm-audit・npm-audit・yarn-audit）。
  PATH上または`{command}-path`で指定した実行ファイルを直接呼び出す。
  監査ツールはパッケージマネージャー（uv・pnpm・npm・yarn）自体を解決し、`audit`サブコマンドを引数で付与する

`{command}-runner`はカテゴリ委譲値と直接指定値の対称12値を許容する（per-toolオーバーライドと委譲を対等に並べる設計）。

| 種別 | 値 | 解決方法 |
| --- | --- | --- |
| カテゴリ委譲 | `"python-runner"` | グローバル`python-runner`設定（`"uv"` / `"uvx"` / `"direct"`）へ委譲する |
| カテゴリ委譲 | `"js-runner"` | グローバル`js-runner`設定（`"pnpx"` / `"pnpm"` / `"npm"` / `"npx"` / `"yarn"` / `"direct"`）へ委譲する |
| カテゴリ委譲 | `"bin-runner"` | グローバル`bin-runner`設定（`"mise"` / `"direct"`）へ委譲する |
| 直接指定 | `"direct"` | PATH上または`{command}-path`で指定した実行ファイルを直接呼び出す |
| 直接指定 | `"mise"` | `mise exec <backend>@<version> -- <bin>`形式で起動する |
| 直接指定 | `"uv"` | cwdに`uv.lock`があり`uv`バイナリが利用可能なら`uv run --frozen <bin>`で起動。いずれかが欠ける場合はdirectフォールバック |
| 直接指定 | `"uvx"` | `uvx <bin>`形式で起動。`uv.lock`は参照せず`{command}-version`設定とも連動しない |
| 直接指定 | `"pnpx"` / `"pnpm"` / `"npm"` / `"npx"` / `"yarn"` | 各JSパッケージマネージャー経由で起動する |

個別ツール単位で起動方式を切り替えたい場合は`{command}-runner`を明示する。
例えば`cargo-fmt-runner = "direct"`でcargoをPATH経由で直接呼び出す形に切り替えられる。
`mypy-runner = "uvx"`を指定するとmypyだけuvx経由に切り替えられる。
カテゴリ横断の無意味な組み合わせ（例: Python系ツールに`pnpm`を指定）は実行時エラーになる。

`{command}-path`を非空に指定するとあらゆる`{command}-runner`設定より優先され、その値で直接実行する。
個別パスを指定して使っている場合の後方互換の手段として機能する。

PATHの解決はpyfltrが自動で管理する。
利用者側の追加設定は不要。

各ツールに共通する設定は[設定項目](configuration.md)、カスタムコマンドの仕様と事例は[プロジェクト固有チェックの追加](custom-commands.md)を参照。

## python-runner経由実行ツール（Python系）

対象はmypy / pylint / pyright / ty / arid / pytest / ruff-format / ruff-check / uv-sortのPython系ツールとbandit。
これらの`{command}-runner`既定値は`"python-runner"`（カテゴリ委譲値）で、
グローバル`python-runner`設定（既定`"uv"`）へ委譲して起動方式を解決する。

```toml
[tool.pyfltr]
# python-runner経路の解決先を切り替える（既定 "uv"）
python-runner = "uvx"
```

| `python-runner` | 挙動 |
| --- | --- |
| `"uv"`（既定） | cwdに`uv.lock`があり`uv`バイナリが利用可能なら`uv run --frozen <bin>`でプロジェクトのvenv経由で起動。いずれかが欠ける場合はdirectフォールバック |
| `"uvx"` | `uvx <bin>`形式でPyPI最新バージョンを都度取得して起動。`uv.lock`は参照せず`{command}-version`設定とも連動しない。`uvx`shim不在時はdirectフォールバック |
| `"direct"` | `shutil.which`で本体依存に同梱されたバイナリを直接呼ぶ |

cwdのuvプロジェクトに対象ツールが登録されていない場合、`uv run`側がエラーで失敗する。
その場合はツールをプロジェクトに追加するか、`{command}-path`で明示するか、
`{command}-runner`を`"direct"`へ切り替えて対応する。

ツール単位で個別に切り替えたい場合は`{command}-runner`へ直接指定値を書く
（例: `mypy-runner = "uvx"`でmypyだけuvx経由に切り替える）。

### uvx指定の特徴

`uvx`指定は他の指定と異なり、`uv.lock`を参照せず`{command}-version`設定とも連動しない。
`uvx`の特性（PyPI最新バージョンの都度取得）に合わせた仕様で、利用者プロジェクトの依存固定とは独立に動作する。
バージョン固定が必要な場合は既定のまま（`{command}-runner = "python-runner"`×グローバル`python-runner = "uv"`）で
利用者プロジェクトの`uv.lock`管理に乗せることができる。
個別ツールだけ別の指定へ切り替えたい場合は`{command}-runner`に直接指定値を書くか、
`{command}-path`で明示パスを指定する方法を使う。

### ruff-format の 2 段階実行

`ruff-format` は既定の動作として `ruff check --fix --unsafe-fixes` と `ruff format` の2ステップを連続実行する。
importソートや自動修正可能なlint違反を整形と同時に処理するための挙動。

ステップ1のlint違反（ruff checkのexit 1）は無視され、別途 `ruff-check` コマンドで検出される。
設定ミス等によるruffの異常終了（exit 2以上）は失敗と判定する。

ステップ1に`--unsafe-fixes`を既定の引数へ含めているため、自動修正可能な違反を幅広く整形できる。
保守的に運用したい場合は後述のとおり`ruff-format-check-args`で上書きする。

fix段で使う`ruff-check-fix-args`（既定値`["--fix", "--unsafe-fixes"]`）も同様に`--unsafe-fixes`を含めている。

```toml
[tool.pyfltr]
# ステップ 1 をスキップしたい場合 (既定は true)
ruff-format-by-check = false
# ステップ 1 の引数を差し替えたい場合 (既定は ["check", "--fix", "--unsafe-fixes"])
ruff-format-check-args = ["check", "--fix"]
```

### uv-sort

`uv-sort`は`pyproject.toml`の依存定義をソートするformatter。
既定は無効。

```toml
[tool.pyfltr]
uv-sort = true
```

Python系ツールとして扱われ、`python = true`で有効化される（プリセット`20260411`以降に含まれる）。
`mypy` / `pylint` / `pytest`も全プリセットに含まれ、`python = true`だけで有効化される。

### bandit

`bandit`はPython専用source-level SAST。
pyfltr本体依存に同梱されるため、`uvx --from pyfltr2 pyfltr`単発でも利用できる。
既定は無効（opt-in）。

```toml
[tool.pyfltr]
bandit = true
```

`[tool.bandit]`例:

```toml
[tool.bandit]
skips = ["B101"]
```

bandit本体はYAML/TOML形式の設定ファイルを自動読み込みしない。
pyfltrが起点cwd直下の`pyproject.toml`・`.bandit.yaml`・`.bandit.toml`を順に探索し、
最初に見つかったファイルを`--configfile <絶対パス>`形式でbanditへ自動注入する。
利用者が`bandit-args`で`--configfile`を指定済みの場合は注入をスキップする。
INI形式の`.bandit`はbandit本体の`--recursive`時自動探索に委ねるため、pyfltr側からの注入対象外とする。
pyfltr既定の`bandit-args = ["--quiet", "--recursive", "--format=json"]`は出力パースのため必須引数を含む。
`--format=json`はJSON出力指定、`--quiet`は非JSONノイズ抑制、`--recursive`はディレクトリ指定時の再帰探索を行う。

### arid

`arid`はPython専用の重複コードチェッカー。
Rust実装で、pylintの`duplicate-code`（R0801）と同じ目的のチェックを担う。
pyfltr本体依存に同梱されるため追加の導入手順は不要で、`preset`と`python = true`の指定で有効化される。

チェック条件は`pyproject.toml`の`[tool.arid]`へ書く。

```toml
[tool.arid]
min-lines = 10
```

- `min-lines`は重複とみなす最小の実効行数で、既定値は4
- コメント・docstring・import・関数シグネチャは既定の動作として正規化の対象となり、行数の判定から除かれる
- 同一ファイル内の重複も既定の対象に含める（`same-file = false`で無効化できる）
- 設定の優先順位はコマンドライン引数・`[tool.arid]`・aridの組込み既定の順

pyfltr既定の`arid-args = ["--project-root", "."]`は出力パースのために必須の引数を含む。
aridは`--project-root`を省略すると、渡されたパスの共通の親ディレクトリを基準としてチェック結果のパスを組み立てる。
pyfltrは対象ファイルを明示して渡すため、省略した場合のパスは起点cwd基準にならない。
`arid-args`を上書きする場合は`--project-root`の指定を残す。

意図的な重複は`# arid: disable`と`# arid: enable`で囲んで抑制する。

対象ファイルを限定する実行（パスを明示指定した実行や`--changed-since`）では
限定の対象外となったファイルとの間の重複は検出されない。
重複はファイルを横断して集約するチェックであり、渡されたファイルの範囲だけで判定するためである。
リポジトリ全体を対象とする検出は引数なしの`run`・`ci`で行う。

## uvx既定のPython製ツール

semgrep / sqlfluffの既定値は無効（opt-in）で、`{command}-runner`の既定値は`"uvx"`。
これらが課す依存制約をpyfltr本体と他ツールの依存グラフから切り離すため、本体依存には同梱しない。
`uvx`と対象ツールのPATH上の実行ファイルがともに見つからない場合は`resolution_failed`になる。
利用者がバージョンを固定する場合は、対象パッケージを利用者プロジェクトへ個別に追加して
`{command}-runner = "direct"`へ切り替えるか、`{command}-path`で実行ファイルを明示する。

### semgrep

`semgrep`は多言語SAST。
他の依存へ厳密ピンを課すためpyfltr本体依存には同梱せず、
`semgrep-runner = "uvx"`の既定値により実行時に別環境へ解決する。
`uvx`が利用できる環境なら`uvx --from pyfltr2 pyfltr`単発でも利用できる。
`uv tool install semgrep`で導入済みの環境がある場合は`uvx`がその環境を再利用するため、
実行のたびの解決は発生しない。
公式Dockerイメージはこの手順で導入済みである。
導入済み環境が無い場合は実行のたびに依存を解決するため、バージョンを固定したい場合や
解決コストを避けたい場合は`uv tool install semgrep`で導入するか、
`semgrep-path`または`semgrep-runner`で上書きする。
ルールセット指定が必須のため既定は無効（opt-in）。

```toml
[tool.pyfltr]
semgrep = true
# 公開ルールセットを使う場合
semgrep-args = ["scan", "--json", "--error", "--config=auto"]
# 個別ルールセットを使う場合
# semgrep-args = ["scan", "--json", "--error", "--config=p/python", "--config=p/typescript"]
```

`semgrep-args`の既定値は空。
利用者は`scan`サブコマンド・出力形式・ルールセットをまとめて指定する。
`--json`は出力パースの前提条件で、含めないとpyfltrの違反抽出が機能しない。
`--error`は違反検出時にsemgrepを非0終了させる指定で、含めないとsemgrep側がexit 0を返しpyfltr側でfailed検出できない。

`uvx`がPython 3.15を選ぶ環境（uvで導入済みのPythonのうち最新が3.15の場合など）では、
スタック領域の上限が既定の8MBのとき、semgrepの解析エンジンが異常終了して結果が空になることを確認している。
pyfltrの出力にはsemgrepの`semgrep-core exited with -11!`と、エンジンが強制終了された旨のエラーが現れる。
semgrepが対応バージョンとして掲げるPython（3.14以前）を環境変数`UV_PYTHON`で指定すると解消する。

```sh
UV_PYTHON=3.14 uvx --from pyfltr2 pyfltr run --commands=semgrep
```

PowerShellでは次のように指定する。
実行前の`UV_PYTHON`を退避し、コマンドが失敗した場合も含めて実行後に元の値（未設定なら未設定）へ戻す。
プロファイルやユーザー・マシン単位の環境変数は変更しない。

```powershell
$savedUvPython = $env:UV_PYTHON
$env:UV_PYTHON = "3.14"
try {
    uvx --from pyfltr2 pyfltr run --commands=semgrep
} finally {
    if ($null -eq $savedUvPython) {
        Remove-Item Env:UV_PYTHON -ErrorAction SilentlyContinue
    } else {
        $env:UV_PYTHON = $savedUvPython
    }
}
```

`UV_PYTHON`は同じ実行で`uv`・`uvx`が解決する他のツールにも適用される。
semgrepの異常終了はLinuxで確認した事象であり、Windowsでの発生は確認していない。

### sqlfluff

`sqlfluff`はSQL専用linter。
他の依存へ上限制約を課すためpyfltr本体依存には同梱せず、
`sqlfluff-runner = "uvx"`の既定値により実行時に別環境へ解決する。
`uvx`が利用できる環境なら`uvx --from pyfltr2 pyfltr`単発でも利用できる。
`uv tool install sqlfluff`で導入済みの環境がある場合は`uvx`がその環境を再利用するため、
実行のたびの解決は発生しない。
公式Dockerイメージはこの手順で導入済みである。
導入済み環境が無い場合は実行のたびに依存を解決するため、バージョンを固定したい場合や
解決コストを避けたい場合は`uv tool install sqlfluff`で導入するか、
`sqlfluff-path`または`sqlfluff-runner`で上書きする。
dialect指定が必須のため、`.sqlfluff`をプロジェクトルートに配置する前提のopt-in。
`sqlfluff lint`サブコマンドをlinterとして起動する（`sqlfluff format`サブコマンドは対象外）。

```toml
[tool.pyfltr]
sqlfluff = true
```

`.sqlfluff`例:

```ini
[sqlfluff]
dialect = postgres
```

pyfltr既定の`sqlfluff-args = ["lint", "--format=json"]`は出力パースのため必須引数を含む。
変更する場合も`lint`サブコマンドと`--format=json`は維持する。

## 直接実行ツール

対象はtypos・yamllint・pre-commit・prek・colloquial-check・markdown-structure・comment-check・test-copies・依存の脆弱性監査ツール（uv-audit・pnpm-audit・npm-audit・yarn-audit）。
`{command}-runner`既定値は`"direct"`で、PATH上または`{command}-path`で指定した実行ファイルをpyfltrが直接呼び出す。

### typos

`typos`はスペルチェッカー。
PyPI経由でインストールされるため、`uv add pyfltr2`だけで利用可能。

```toml
[tool.pyfltr]
typos = true
```

既定の引数は`typos-args = ["--format", "brief"]`。
`typos-path`を変更したい場合は明示的に指定する。

```toml
[tool.pyfltr]
typos-path = "/path/to/typos"
```

プロジェクト固有の許可語がある場合は`[tool.typos]`セクションも追記する
（詳細は[推奨設定例](recommended.md)の「typosの許可語設定」を参照）。

### yamllint

`yamllint`はPython製のYAMLリンター。
PyPI経由でインストールされるため、`uv add pyfltr2`だけで利用可能。
直接実行（PATH上または`yamllint-path`で指定した実行ファイル）で動作する。
actionlintの`.github/workflows/*.yaml`対象とは独立して、YAML全般を対象とする。

```toml
[tool.pyfltr]
yamllint = true
# 設定ファイルを指定したい場合
yamllint-args = ["-c", ".yamllint.yml"]
```

無指定時は`yamllint`コマンドを直接呼び出す。
パスを変更したい場合は`yamllint-path`を指定する。

```toml
[tool.pyfltr]
yamllint-path = "/path/to/yamllint"
```

違反を位置・ルール・重大度付きの診断として抽出するため、pyfltrは`yamllint-parsable`設定（初期値`true`）により`-f parsable`を注入する。
この注入は`yamllint-args`とは独立しており、`yamllint-args`を上書きしても出力形式は変わらない。
`yamllint-args`へ指定した`-f`・`--format`は注入時に取り除かれる。
`yamllint-parsable = false`とすると注入せず、yamllintの既定の出力形式になる。
この場合もyamllintの終了コードによる成否は変わらないが、違反は診断として抽出されない。

### pre-commit

既定の引数は`pre-commit-args = ["run", "--files"]`。
pyfltr関連hookの自動検出と`SKIP`環境変数の構築を含む共通仕様は[pass-filenames設定](configuration.md#pass-filenames)を参照。
`prek`と同時に有効化すると同一フックを二重実行するため、pyfltrが警告を発行する。

### prek

`prek`はRust製の`.pre-commit-config.yaml`実行系。
PyPI wheel配布のため、`uvx prek`またはpyfltrと同じ環境の`uv run prek`で利用できる。

```toml
[tool.pyfltr]
prek = true
```

既定の引数は`prek-args = ["run", "--config=.pre-commit-config.yaml", "--files"]`。
`--config`明示指定はprekによるworkspace rootからの設定ファイル探索を抑止する。
prekの除外機能には依存せず、pyfltrが対象ファイルを選別して`--files`で渡す。
`pre-commit`と同時に有効化すると同一フックを二重実行するため、pyfltrが警告を発行する。

### 依存の脆弱性監査ツール（uv-audit / pnpm-audit / npm-audit / yarn-audit）

依存パッケージの脆弱性を監査するツール群。
それぞれパッケージマネージャー自体（uv / pnpm / npm / yarn）を直接実行し、`audit`サブコマンドを引数で付与する。
マニフェスト（`pyproject.toml` / `package.json`）の存在をトリガーにプロジェクト単位で実行し、対象ファイルは渡さない。
外部脆弱性データベースへの問い合わせでネットワーク接続が必須かつ結果が変動するため、いずれも既定は無効（opt-in）。

```toml
[tool.pyfltr]
uv-audit = true     # Python依存をuv auditで監査する
npm-audit = true    # JavaScript依存をnpm auditで監査する
# pnpm-audit = true # pnpmプロジェクトの場合
# yarn-audit = true # yarn classicプロジェクトの場合
```

既定引数は次のとおり。

- `uv-audit-args = ["audit", "--preview-features", "audit", "--frozen", "--no-progress"]`。
  `--frozen`で監査時に`uv.lock`を書き換えない。
  `--preview-features audit`は
  `uv audit`が実験的機能である旨の警告を抑止する
- `pnpm-audit-args`・`npm-audit-args`・`yarn-audit-args`はいずれも既定値`["audit", "--json"]`。
  `--json`はpyfltrが脆弱性情報を構造化して抽出するために必須

`uv audit`はuv 0.10.8で追加されたサブコマンドだが、0.10.8・0.10.9は監査対象の件数を報告するのみで
脆弱性を検出しない。
0.10.10以降は検出するが、0.11.1までは検出時も終了コード0を返す。
非0の終了コードを返すのは0.11.2以降であり、`uv-audit`利用時はuv 0.11.2以降が必要
（[uv 0.11.2のリリースノート](https://github.com/astral-sh/uv/releases/tag/0.11.2)と
[uv PR #18512](https://github.com/astral-sh/uv/pull/18512)）。
この要件はpyfltr側でも強制する。
`uv-audit`の起動前にuvのバージョンを取得し、0.11.2未満の場合と
バージョンを判別できなかった場合は実行せず解決失敗として扱う。
解決失敗は`{command}-severity = "warning"`を設定しても格下げされない。
監査を実施しないまま成功として報告される事態を防ぐため、判定できない場合も実行しない。
要件を満たすuvが別の場所にある場合は`uv-audit-path`で実行ファイルを指定する。
`uv audit`はuv側の実験的機能であり、仕様が予告なく変わる可能性がある。

`yarn-audit`はyarn classic（1.x）のJSON Lines出力を前提とする。
yarn berry（2+）はサブコマンド体系が異なるため、利用時は引数を上書きする。

```toml
[tool.pyfltr]
yarn-audit = true
yarn-audit-args = ["npm", "audit", "--json"]
```

## js-runner経由で実行するツール

markdownlint-cli2 / textlint / designmd / eslint / prettier / biome / oxlint / tsc / vitestは
`js-runner`設定で起動方式を切り替える。
既定は`pnpx`で、グローバル/キャッシュから都度取得する挙動となる。
`pnpx`は公開設定名であり、実行時はPATH上の`pnpm`を使って
パッケージを取得する。
markdownlintはpyfltrが配布するbracesのパッチを適用した専用キャッシュから起動し、
他のツールは`pnpm --package <パッケージ> dlx <コマンド>`形式へ解決される。
`textlint-packages`などの追加パッケージも`dlx`より前の`--package`へ展開される。

プロジェクトの`package.json`で既にこれらのツールをインストール済みの場合は、
`js-runner`を`pnpm` / `npm` / `npx` / `yarn` / `direct`に切り替えるとよい。
これによりCIなどでの再ダウンロードを避けられる。

eslint / prettier / biomeはプラグイン（`typescript-eslint`・`prettier-plugin-svelte`等）を`package.json`で管理するのが一般的。
これらのツールを使うプロジェクトでは`js-runner = "pnpm"`（もしくは`npm` / `yarn` / `direct`）を推奨する。

```toml
[tool.pyfltr]
# プロジェクトの node_modules を使う (pnpm exec 経由)
js-runner = "pnpm"
```

| `js-runner` | 挙動 |
| --- | --- |
| `pnpx` | pnpmで取得して起動する（既定）。markdownlintはパッチ適用済みの専用キャッシュ、他のツールは`pnpm --package ... dlx ...`を使う |
| `pnpm` | `pnpm exec`経由で起動する。パッケージは`package.json`側で管理する |
| `npm` | `npm exec --no --`経由で起動する |
| `npx` | `npx --no-install`経由で起動する。`textlint-packages`は`-p`で展開される |
| `yarn` | `yarn run`経由で起動する |
| `direct` | `node_modules/.bin/`配下の実行ファイルを直接起動する |

`{command}-path`を明示的に設定した場合はその値が優先され、自動解決は無効化される。
グローバルインストール済みのtextlintを直接使いたい場合などに利用する。

markdownlintの専用キャッシュは、パッチ・取得定義・pnpmの実効設定に対応して選ばれる。
依存は日ごとに再解決され、導入を終えた環境は再利用される。
`.npmrc`の`minimum-release-age`などの公開待機設定も取得へ引き継ぐ。
実際の文書lintは呼び出し元のディレクトリで行う。
取得やパッチ適用に失敗した場合は`resolution_failed`となるため、出力にあるpnpmの設定・導入エラーを確認して再実行する。
`markdownlint-path`の明示や`pnpm`などのローカルrunnerを選んだ場合は、指定先の依存管理を使う。

```toml
[tool.pyfltr]
textlint-path = "textlint"
# 共通引数 (lint/fix 両モードで付与)
textlint-args = []
# lint モード専用の引数 (既定値は ["--format", "compact"]。ただし textlint-json = true の間は
# --format json へ差し替わるため、この既定値は実効しない)
textlint-lint-args = ["--format", "compact"]
```

`textlint-lint-args`の既定値は`["--format", "compact"]`だが、初期状態で有効な`textlint-json`設定が
lint段へ`--format json`を注入し、既存の`--format`指定を除去する。
このため既定の構成ではcompactではなくJSON出力が使われ、pyfltrはJSONを解析して違反を取得する。
compact出力を使う場合は`textlint-json = false`を設定する。

textlintのfix実行 (`textlint --fix`) では `@textlint/fixer-formatter` が使われ、`compact` フォーマッタを解決できない。
このため `--format` 指定は `textlint-args`（共通）ではなく `textlint-lint-args`（lintモード専用）に分離している。

fix段では、pyfltrはtextlintのfix適用（`--fix`）を実行する。
残存違反はfix段の後の通常のlint段で取得される。
fix適用が非0で終わり、通常のlint段で違反が見つからなかった場合は、fix処理の失敗として報告する。
`--fail-fast`の指定時にfix適用が非0で終わった場合は通常のlint段へ進まないため、fix段の中で続けてlintチェックを実行し、残存違反を報告する。
`textlint-args`（共通）に `--format` ペアを書いた場合、pyfltrはfixステップの起動コマンドから
`--format` ペアを自動除去するためクラッシュしない。
`--format` 指定は `textlint-lint-args`（lintモード専用）に書くことを推奨する。

`textlint-args`へ`--cache`を書くと、lint段と後段のlintチェックはtextlintのキャッシュを使う。
fixステップでは、pyfltrが起動コマンドの末尾へ`--no-cache`を加えてキャッシュを無効化する。
textlintはキャッシュに一致したファイルを修正しようとすると例外で終了する場合があるためである。
`command-info textlint`の`fix_commandline`にも同じ引数が現れる。

fixステップが失敗した場合（終了コード1の例外を含む）は、後段のlintチェックが成功しても
textlintを`failed`として扱い、fixステップの出力を結果へ残す。
`show-run`やMCPの`show_run_output`でfixステップの出力を確認できる。

### prettier の 2 段階実行

`prettier`は`--check`（読み取り専用）と`--write`（書き込み）が排他のため、pyfltrは2段階で実行する。

まず`prettier --check`を実行する。

- `rc == 0` → `succeeded`（整形済み）
- `rc == 1` → 続けて`prettier --write`を実行し、`rc == 0`なら`formatted`、それ以外は`failed`
- `rc >= 2` → `failed`（設定ミス等の致命的エラー、`--write`は実行しない）

引数は`prettier-check-args` / `prettier-write-args`で個別に上書きできる（既定はそれぞれ`["--check"]` / `["--write"]`）。
共通引数`prettier-args`は両ステップの先頭に付与される。

```toml
[tool.pyfltr]
prettier = true
# キャッシュ等の共通引数
prettier-args = ["--cache"]
```

### textlintのプリセット/ルール指定

textlintで利用するルール/プリセットパッケージは`textlint-packages`に列挙する。
既定値として次のパッケージを持つ。

```toml
[tool.pyfltr]
textlint-packages = [
    "textlint-rule-preset-ja-technical-writing",
    "textlint-rule-preset-jtf-style",
    "textlint-rule-ja-no-abusage",
    "textlint-rule-preset-ai-words-ja",
]
```

`textlint-packages`は`pnpx` / `npx`モード時に`--package` / `-p`展開される。
`pnpm` / `npm` / `yarn` / `direct`モードでは`package.json`側でインストールする前提のため無視される。

#### 保護対象の識別子の破損検知 {#textlint-protected-identifiers}

`textlint --fix`の自動修正が、コードブロック外の`.NET` / `Node.js`などの識別子を破損させることがある。
pyfltrは`textlint --fix`のステップ直後に識別子の減少を調べる。
破損の疑いがあれば`textlint-identifier-corruption`ソースの警告を発行する。
識別子リストは`textlint-protected-identifiers`で上書きでき、空リスト`[]`を指定すると検知を無効化できる。
警告は注意喚起のみで、ツールの成否判定には影響しない。

```toml
[tool.pyfltr]
textlint-protected-identifiers = [".NET", "Node.js", "Vue.js", "Next.js", "Nuxt.js"]
```

### designmd

`designmd`は`@google/design.md`によるDESIGN.md形式仕様チェック。
js-runner経由で起動する。
対象ファイル名は仕様上`DESIGN.md`固定であり、リポジトリ内にDESIGN.mdが無い場合は自動的にスキップされる。
既定値として有効化されているが、対象ファイル不在のプロジェクトでは実行されない。

設定キー名・コマンド名は内部識別子`designmd`を採用する
（`@google/design.md`はpyproject.tomlのドット区切りキーと衝突するため）。
npmパッケージ`@google/design.md`への対応付けはpyfltrが内部で行う。

```toml
[tool.pyfltr]
# 既定で有効。明示無効化したい場合のみ false を指定する
designmd = false
```

既定の`designmd-args = ["lint"]`は`design.md lint <files>`サブコマンドを構築する。
出力はJSON形式（`@google/design.md`の既定）で、pyfltrのパーサーが`findings`配列から違反を抽出する。

### eslint / prettier / biomeの設定

eslint / prettier / biomeの既定値はいずれも無効（opt-in）。
全プリセットにJS/TS系ツールが含まれるため、`preset = "latest"` + `javascript = true`だけで一式が有効化される。
プラグインは`package.json`管理が前提のため、通常は`js-runner = "pnpm"`と併用する。

```toml
[tool.pyfltr]
preset = "latest"
js-runner = "pnpm"
javascript = true
```

既定の引数は以下のとおり。
必要に応じて上書きできる。

- eslint:
    - `eslint-args = []`（既定は空。`--format json`は既定`true`の`eslint-json`設定が
      lint / fix両モードへ注入する）
    - `eslint-fix-args = ["--fix"]`
    - 注: ESLint 9系以降で`compact` / `unix` / `tap`等のコアフォーマッタは除去されたため、コア標準の`json`を採用している
    - `eslint-args`を上書きする際は非コアフォーマッタを使わないこと
- prettier:
    - `prettier-check-args = ["--check"]` / `prettier-write-args = ["--write"]`
    - 2段階実行の詳細は「prettierの2段階実行」を参照
- biome:
    - `biome-args = ["check"]`（`check`サブコマンドを共通argsで常時適用。
      `--reporter=github`は既定`true`の`biome-json`設定が注入する）
    - `biome-fix-args = ["--write", "--unsafe"]`（ruffの`--unsafe-fixes`採用方針に準拠）
    - safe fixのみに戻したい場合は`biome-fix-args = ["--write"]`に上書き
    - 注: `biome-args`の先頭からサブコマンド（`check` / `lint` / `format`）を外すと、
      biomeは``flag `--reporter` is not valid in this context``で始まるエラーをstderrへ出力し、
      終了コード1で失敗する。
      引数が完全に空の場合はヘルプ本文を表示して終了コード0を返すが、
      pyfltrは対象ファイルを必ず末尾へ付与するためその形にはならない。
      いずれもチェックは行われないため、必ずサブコマンド名を残すこと
    - 注: biomeの診断severityは各lintルールの既定値で決まり、fixのsafe / unsafeとは独立である。
      `useLiteralKeys`と`noDoubleEquals`はいずれもunsafe fixを持つが、既定severityは前者がinfo、
      後者がerrorとなる。
      `--reporter=github`ではinfoの診断が`::notice`として出力され、
      pyfltrの出力（JSONL・github-annotations等）にもinfoとして反映する。
      [biome公式ドキュメント](https://biomejs.dev/linter/)のとおり、infoは`--error-on-warnings`を
      渡しても終了コードに影響しないためCIの失敗扱いにはならない。
      `--diagnostic-level`は表示対象の限定のみに作用する。
      既定severityがinfoのルールをコマンドラインから昇格させる手段は無い。
      個別ルールをCIの失敗対象に変更したい場合は`biome.json`の`linter.rules.*`でseverityを上げる

### oxlint / tsc / vitest

oxlint / tsc / vitestもjs-runner対応のツールで、既定値はいずれも無効（opt-in）。
全プリセットに含まれるため、`preset = "latest"` + `javascript = true`でeslint / prettier / biomeと同時に一式が有効化される。

```toml
[tool.pyfltr]
preset = "latest"
js-runner = "pnpm"
javascript = true
```

既定の引数は以下のとおり。

- oxlint: `oxlint-args = []`
- tsc: `tsc-args = ["--noEmit"]`、`tsc-pass-filenames = false`（プロジェクト全体をチェックするためファイル引数を渡さない）
- vitest: `vitest-args = ["run", "--passWithNoTests"]`（`run`サブコマンドが必須、filter結果ゼロ時もsuccess扱い）

個別に無効化したい場合のみ`{command} = false`を指定する。

## bin-runner経由で実行するツール

ページ冒頭に示した実行方式の5カテゴリのうち、ここではbin-runner経由で起動するツールを扱う。
グローバル`bin-runner`設定（既定`"mise"`）で起動方式を切り替える。

ecはeditorconfig-checkerの略称。
既定は`mise`で、GitHub Releasesから取得した
`editorconfig-checker`実行ファイルをバージョン管理付きで実行する。
PATH上の`cargo` / `dotnet` / `cargo-deny`等をPATH直接実行したい場合は、
個別ツールに`{command}-runner = "direct"`を設定するか`{command}-path`に明示的なパスを指定する。

```toml
[tool.pyfltr]
# mise経由で実行する（既定）
bin-runner = "mise"
```

| `bin-runner` | 挙動 |
| --- | --- |
| `mise` | `mise exec <tool>@<version> -- <command>`で起動する（既定）。ツールの自動インストールにも対応 |
| `direct` | PATH上のバイナリを直接実行する |

ツールが見つからない場合はエラー扱い（`failed`）となる。

`mise`モードでも、miseバイナリ自体がPATH上に存在しない場合に限り`direct`相当のPATH解決へ静かにフォールバックする。
ディストロパッケージで`shellcheck`等のネイティブバイナリだけを導入した環境でも追加設定なしで動作させるための救済挙動である。

ただし、miseは存在するが`mise exec`が失敗する場合（バージョン解決失敗・config未信頼など）はフォールバックせず、
従来どおり`failed`扱いとなる。

### CIでの設定

GitHub ActionsでCIを実行する場合は[jdx/mise-action](https://github.com/jdx/mise-action)でmiseをセットアップする。

```yaml
jobs:
  ci:
    runs-on: ubuntu-latest
    env:
      # mise等がGitHub APIを呼び出す際のレート制限（403）回避。
      GITHUB_TOKEN: ${{ github.token }}
    steps:
      - uses: actions/checkout@v7
      - uses: jdx/mise-action@v5
      - run: uvx --from pyfltr2 pyfltr ci
```

`GITHUB_TOKEN`を渡さないと、mise本体やツールのリリース取得時にGitHub APIの匿名レート制限へ達する。
結果として、mise-actionの`mise install`およびpyfltr経由の`mise exec`実行時の自動インストールが失敗する。
`${{ github.token }}`と`${{ secrets.GITHUB_TOKEN }}`は等価。
GitHub Actionsで自動発行されるため追加のシークレット設定は不要。

`container:`指定ジョブでは`secrets.GITHUB_TOKEN`がコンテナ内へ自動で渡らないため、上記のとおり`env:`への明示が必須。
ジョブレベル`env:`に置けばmise-actionステップとpyfltr実行ステップの両方をまとめてカバーできる。

miseを使わず、PATH上のバイナリを直接使う場合は`bin-runner = "direct"`を設定する。

### mise-auto-trust

`mise`モードではworktreeやdotfiles配下のディレクトリなど、`mise.toml`が未信頼扱いになっている場合に
事前チェックが失敗することがある。
`mise-auto-trust`の既定値は`true`であり、未信頼configを検出すると`mise trust --yes --all`を自動実行して
信頼を確立してからリトライする。
`--all`オプションはcwdおよびその親ディレクトリにある全configを対象とするため、
プロジェクト外の親ディレクトリに`mise.toml`が存在する場合もまとめて信頼される点に注意する。

`mise-auto-trust`が不要な場合は無効化できる。

```toml
[tool.pyfltr]
mise-auto-trust = false
```

無効化した場合、未信頼configが原因の失敗はmise由来のエラーメッセージとともに`failed`扱いとなる。
手動で`mise trust`を実行して対処する。

### バージョン指定

`{command}-version`でbin-runner対応ツールのバージョンを指定できる。
既定は`"latest"`。
cargo系・dotnet系も同枠組みで指定できる。

```toml
[tool.pyfltr]
shellcheck-version = "0.10.0"
shfmt-version = "3.10.0"
cargo-fmt-version = "1.83.0"
dotnet-format-version = "9.0.100"
```

`{command}-path`を明示した場合は、runner種別を問わず最初に評価され、その値で直接実行する（`bin-runner`設定を無視）。

miseモードでの起動コマンドの優先順位は次のとおり（`{command}-path`未指定時）。

1. `{command}-version`に具体値を明示（`"latest"`以外）→
   `mise exec <tool>@<version> -- <command>`を組み立てる
2. `{command}-version`が既定`"latest"`のまま、かつmise設定にそのツールの記述がある →
   tool specを省略し`mise exec -- <command>`を組み立てる。
   mise設定の対象はプロジェクトmise.tomlとグローバル設定の両方
3. いずれも該当しない → `mise exec <backend>@latest -- <command>`を組み立てる

2の挙動により、mise設定に記述したバージョン固定やcomponents指定が`pyfltr`経由の実行にもそのまま反映される。
`cargo-fmt-version`等をpyfltr側で別途明示する二重管理は不要。

`{command}-version`に具体値を明示した場合は常に`mise exec <backend>@<version> -- <command>`を組み立てる。

```toml
[tool.pyfltr]
# rust@1.83.0 を明示して起動する場合
cargo-fmt-version = "1.83.0"
```

directモードではバージョン指定は無視される。

値に`:`または`@`を含む場合は、miseの[tool spec](https://mise.jdx.dev/dev-tools/#tool-options)全体として扱う。
`<bin_name>@`接頭辞や既定backendの付与は行われず、値がそのまま`mise exec`に渡る。
mise registryに無いツールへ切り替えたい場合や、既定backendを上書きしたい場合に利用する。

```toml
[tool.pyfltr]
# aquaレジストリ経由で取得（cargo-denyの既定値）
cargo-deny-version = "aqua:EmbarkStudios/cargo-deny@0.16.0"
# 既定backend（aqua）を上書きしてmise registry経由を維持する場合は次を指定する
# cargo-deny-version = "cargo-deny@latest"
```

### {command}-runnerによる個別ツール切替 {#command-runner}

ツール単位で起動方式を変更したいときは`{command}-runner`を指定する（対称12値の意味はページ冒頭の早見表を参照）。

`"mise"`を明示できるのは本カテゴリ（bin-runner対応のec系・cargo系・dotnet系）に限る。
typos / yamllint / Python系ツールなどbackend未登録のツールに`"mise"`を明示すると、設定読み込み時または
解決時に明確なエラーとして拒否する（typo・誤設定の早期検知のため）。

```toml
[tool.pyfltr]
# cargo系をPATH直接実行に戻す
cargo-fmt-runner = "direct"
cargo-clippy-runner = "direct"
# 個別ツールだけmise経由（グローバルはdirectのまま）
shellcheck-runner = "mise"
```

direct実行時、対象が`dotnet`バイナリの場合は環境変数`DOTNET_ROOT`配下の`dotnet`実行ファイルを優先採用する
（PATHに`dotnet`が無くてもSDK配置場所で起動できる運用を救済するため）。
miseモードでは`DOTNET_ROOT`は参照せず、miseが管理する環境に委ねる。

### bin-runner対応ツールの設定

`lychee`の既定値は有効で、ほかのツールは無効。
有効化には`pyproject.toml`で切り替える。

```toml
[tool.pyfltr]
ec = true
shellcheck = true
shfmt = true
actionlint = true
pinact = true
glab-ci-lint = true
taplo = true
hadolint = true
gitleaks = true
lychee = true
cargo-fmt = true
cargo-clippy = true
cargo-check = true
cargo-test = true
cargo-deny = true
dotnet-format = true
dotnet-build = true
dotnet-test = true
```

既定の引数は以下のとおり。
必要に応じて上書きできる。

- ec: `ec-args = ["-format", "gcc", "-no-color"]`
- shellcheck: `shellcheck-args = ["-f", "gcc"]`
- shfmt: `shfmt-check-args = ["-l"]` / `shfmt-write-args = ["-w"]`（2段階実行。共通引数は`shfmt-args`で指定）
- actionlint: `actionlint-args = []`
- pinact: `pinact-args = ["run", "--no-api", "--format", "sarif"]`（`.github/workflows/`配下のworkflowを対象とする）。
  `uses:`が40文字のSHAとバージョンを示すコメントでピン留めされているかだけを確かめ、GitHub APIを呼ばないため`GITHUB_TOKEN`を要しない。
  ピン留めの有無を報告するだけで、ファイルを書き換えない。
  タグからSHAへの書き換えはGitHub APIを要し、結果が実行時点の最新リリースで変わるため、pyfltrの自動修正の対象にしない。
  ピン留めは`pinact run`を直接実行して行う
- glab-ci-lint: `glab-ci-lint-args = ["ci", "lint"]`（`glab ci lint`サブコマンドを既定値として保持）。
  GitLabリモートが未登録または未認証の環境では`glab`自身がエラー終了するため、pyfltrが自動でスキップ扱いに変換する
- taplo: `taplo-check-args = ["check"]` / `taplo-write-args = ["format"]`（2段階実行。共通引数は`taplo-args`で指定）
- hadolint: `hadolint-args = []`（Dockerfileを対象とするため`targets`に`Dockerfile`・`Dockerfile.*`・`*.Dockerfile`を含む）
- gitleaks: `gitleaks-args = ["detect", "--no-banner"]`（`detect`サブコマンドを既定値として保持）。
  `pass-filenames = false`によりリポジトリ全体を対象とする
- lychee: `lychee-args = ["--format", "json", "--no-progress"]`（出力パースのためJSON必須、`--no-progress`で
  プログレスバーを抑止）。
  既定は有効。
  5xx・応答タイムアウトは有限回の再試行後に警告として扱い、404等のリンク切れは失敗として扱う
- cargo-fmt: `cargo-fmt-args = ["fmt"]`（常時書き込みモード。pyfltr規約によりformatterは`--fix`なしでも強制修正する）
- cargo-clippy:
    - `cargo-clippy-args = ["clippy", "--all-targets"]`（共通前半部）
    - `cargo-clippy-lint-args = ["--", "-D", "warnings"]`（lintモードで末尾に付与）
    - `cargo-clippy-fix-args = ["--fix", "--allow-staged", "--allow-dirty", "--", "-D", "warnings"]`（fixモードで末尾に付与）
- cargo-check: `cargo-check-args = ["check", "--all-targets"]`
- cargo-test: `cargo-test-args = ["test"]`
- cargo-deny: `cargo-deny-args = ["check"]`
- dotnet-format: `dotnet-format-args = ["format"]`（常時書き込みモード）
- dotnet-build: `dotnet-build-args = ["build", "--nologo"]`
- dotnet-test: `dotnet-test-args = ["test", "--nologo"]`

cargo系・dotnet系はそれぞれ`serial_group = "cargo"` / `serial_group = "dotnet"`で自動的に直列化される
（同一ワークスペース・solutionを操作する競合を避けるため）。
利用者が`--jobs=1`などを指定する必要はない。
mise backendの既定値は、cargo系が`rust`、cargo-denyが`aqua:EmbarkStudios/cargo-deny`、dotnet系が`dotnet`である。
cargo-denyはmise registryから消失したため本家[aqua](https://aquaproj.github.io/)レジストリ経由を既定とする。

`{command}-path`を明示的に設定した場合はその値が優先され、bin-runnerによる自動解決は無効化される。

### shfmtの2段階実行

`shfmt`はprettierと同様に2段階で実行する。

まず`shfmt -l`（チェックのみ）を実行する。

- `rc == 0` → `succeeded`（整形済み）
- `rc != 0` → 続けて`shfmt -w`（書き込み）を実行する

引数は`shfmt-check-args` / `shfmt-write-args`で個別に上書きできる（既定はそれぞれ`["-l"]` / `["-w"]`）。
共通引数`shfmt-args`は両ステップの先頭に付与される。

```toml
[tool.pyfltr]
shfmt = true
shfmt-args = ["-i", "2"]
```

### taploの2段階実行

`taplo`はshfmtと同様に2段階で実行する。

まず`taplo check`（チェックのみ）を実行する。

- `rc == 0` → `succeeded`（整形済み）
- `rc != 0` → 続けて`taplo format`（書き込み）を実行する

引数は`taplo-check-args` / `taplo-write-args`で個別に上書きできる（既定はそれぞれ`["check"]` / `["format"]`）。
共通引数`taplo-args`は両ステップの先頭に付与される。

```toml
[tool.pyfltr]
taplo = true
taplo-args = ["--config", "taplo.toml"]
```

### ec（editorconfig-checker） {#ec}

`ec`は`.editorconfig`違反を検出するGo製のチェッカー。
bin-runner経由で実行する。
プロジェクト固有の除外設定は`.editorconfig-checker.json`で行う。
設定キーはPascalCase、`Exclude`は正規表現の配列で指定する。

```json
{
  "Verbose": false,
  "Disable": {
    "IndentSize": true
  },
  "Exclude": [
    "\\.min\\.(js|css)$",
    "^vendor/",
    "^docs/_build/"
  ]
}
```

設定キーの全一覧は
[editorconfig-checker公式ドキュメント](https://github.com/editorconfig-checker/editorconfig-checker#excluding-files)
を参照。

### hadolint

`hadolint`はHaskell製のDockerfileリンター。
bin-runner経由で実行する。
既定の対象ファイルは`Dockerfile` / `Dockerfile.*` / `*.Dockerfile`。
対象パターンを変更したい場合は`hadolint-targets`で上書きするか`hadolint-extend-targets`で追加する。

```toml
[tool.pyfltr]
hadolint = true
# 対象パターンを追加したい場合
hadolint-extend-targets = ["*.dockerfile"]
```

### gitleaks

`gitleaks`はGoバイナリのシークレット検出ツール。
bin-runner経由で実行する。
`pass-filenames = false`により、ファイル一覧ではなくリポジトリ全体を対象として`gitleaks detect`を実行する。

```toml
[tool.pyfltr]
gitleaks = true
```

### lychee

`lychee`はRust製のリンク切れチェッカー。
bin-runner経由で実行する。
Markdown・HTML中の外部URL到達性を検証するため、ネットワーク到達失敗で判定結果が変動することがある。

```toml
[tool.pyfltr]
# 既定で有効。
lychee = true
# 同時接続数（既定: 4）。0以下でlychee既定値（128）へ委ねる
lychee-max-concurrency = 4
# 404等も含め全失敗を警告にしたい場合だけ指定する
# lychee-severity = "warning"
# 非公開リポジトリ等で特定URLが認証なしで404になる場合の除外例
lychee-extend-args = ["--exclude=github\\.com/owner/repo/actions"]
# 外部URLを検証せずローカルリンクのみ検査する例（CI環境などで利用）
# lychee-extend-args = ["--offline"]
```

既定対象は`*.md`・`*.html`。
`lychee-extend-targets`で対象を追加できる。

HTTP(S)リンクの5xxと接続系の失敗（`Network error`。接続拒否・名前解決の失敗など）は初回に加えて最大3回再試行し、
応答タイムアウトはlychee自身の再試行を使う。
lychee自身の再試行は接続系の失敗を対象にしないため、pyfltrが再実行する。
最後まで残った失敗が5xxと応答タイムアウトだけなら、URLと原因を警告として表示し、pyfltrは正常終了する。
接続系の失敗は恒久的に到達できないリンクと区別できないため、再試行後も残れば失敗として扱う。
追加設定は不要で、途中で復旧したリンクは成功として扱う。
警告が残ったリンクは、次回のチェックまたは`pyfltr run --commands=lychee`で再確認する。
404等のリンク切れが混在すれば失敗として扱う。
結果のJSONを完全に分類できない場合と、ツール起動やpyfltr側の実行時間上限に関する異常も失敗のまま保持する。
再試行と待機は`lychee-timeout`（省略時は`command-timeout`）の時間上限に含まれる。

`lychee-max-concurrency`の既定値`4`はCI環境でgithub.com宛リンクのチェックが
`Network error: HTTP/2 protocol error. Server may not support HTTP/2 properly`で
失敗する事象を緩和するための値。
チェックの所要時間を優先する場合は大きな値、または`0`以下
（lychee既定値の128）を指定する。
`lychee-args`・`lychee-extend-args`で
`--max-concurrency`を指定した場合は自動追加せず、指定値をそのまま使う。

### colloquial-check

`colloquial-check`はLLMが頻繁に出力する口語的な日本語表現を検出する内蔵linter。
起動方法は`python -m pyfltr.colloquial`。
既定は無効（opt-in）とし、
`colloquial-check-severity = "warning"`が既定のため有効化してもCI/pre-commitを失敗させない。

```toml
[tool.pyfltr]
colloquial-check = true
# 辞書ファイル自身やテスト用サンプル文言など、誤検出を招くファイルを除外する例
colloquial-check-exclude = ["pyfltr/colloquial/words.txt"]
# 対象ファイル種別を絞り込む例（既定は全ファイル`*`）
colloquial-check-targets = "*.md"
```

### markdown-structure

`markdown-structure`はMarkdown文書の1文1行と全角丸括弧の入れ子をチェックする内蔵linter。
句点（`。`）の後に同じ行で文が続く箇所と、全角丸括弧の中に全角丸括弧がある箇所を報告する。
起動方法は`python -m pyfltr.markdown_structure`。
既定は無効（opt-in）で、違反の重大度の既定は`error`とする。

```toml
[tool.pyfltr]
markdown-structure = true
# 検査から外すファイルの例
markdown-structure-exclude = ["docs/legacy"]
```

- 対象の既定はMarkdownファイル（`*.md`）。
  `markdown-structure-targets`で変更できる
- 1文1行の違反は`run`と`fast`のfix段で自動修正する。
  修正は改行とリスト継続の字下げの追加だけで、他の文字は変えない。
  全角丸括弧の入れ子は自動修正しない
- コード（インライン・ブロック）、HTMLコメント、HTMLタグ、表、引用、`逐語引用:`で始まる段落、frontmatterは1文1行のチェックから除く。
  括弧の入れ子は表と見出しもチェックする
- 重大度は`markdown-structure-severity`（`"warning"`など）で変えられる

### test-copies

`test-copies`は実装から読んだ文言や定数と固定値を比べるだけのテストを検出する内蔵linterである。
使う場合は次の設定を加える。

```toml
[tool.pyfltr]
test-copies = true
```

対象はPythonの`*_test.py`・`*_spec.py`、TypeScriptの`*.test.ts`・`*.test.tsx`・`*.spec.ts`・`*.spec.tsx`、
および`#[test]`の付いたテストを含む`*.rs`である。
テストは実行せず、Pythonは構文木、TS/TSXとRustはテスト宣言や比較式の部分解析で判定する。
動的に組み立てる比較などは検出できない場合がある。
TS/TSXとRustでは、テストファイル内で定義した補助関数へ渡す実引数の区切りも部分解析で求める。
実引数に型引数のカンマを含む式（union型を経た型アサーション、関数式やクロージャの型注釈など）があると、実引数と仮引数の対応がずれ、候補を取りこぼすか誤った候補を出すことがある。
`expect`や`assert_eq!`へ直接書いた比較は、この影響を受けない。

候補は自動修正しない。
実装とは独立に定めた契約を確かめるテストは、その直前か本文先頭に理由を書いて除外できる。

```python
from app import PUBLIC_IDENTIFIER


# test-copy-contract: 先に公開したバージョンがこの識別子を使うため、値を固定する
def test_identifier():
    assert PUBLIC_IDENTIFIER == "sample"
```

TS/TSXとRustでは`// test-copy-contract: <理由>`を使う。
理由を省くと`invalid-exception`、解析できない入力や読取失敗は`input-error`となる。
`pyfltr run`・`pyfltr ci`では、これらの入力不良も写し候補も重大度`error`の個別診断を出して終了コード1を返す。

ファイルを指定して単体で起動する場合は`python -m pyfltr.test_copies <path> ...`と実行する。
診断は`<file>:<line>: error: <rule>: <message>`形式で出力し、`--json`を指定するとJSONで出力する。
単体起動の終了コードは正常時0、写し候補があるとき1、入力不良があるとき2である。

### comment-check

`comment-check`はソースコードのコメントとPythonのdocstringを検出する内蔵linterで、初期設定では無効。
コード・型・lintで表せない情報だけをコメントとして残す運用を、許可していないコメントを不合格にする形で保つ。
推奨設定での導入手順は[推奨設定例](recommended.md#comment-check)を参照。

有効にすると`pyfltr fast`でも動く。
コミット時のフックで`pyfltr fast`を呼ぶプロジェクトでは、許可していないコメントを含むコミットが止まる。
フックに`types_or`を指定している場合は、プロジェクトにある対象ファイルの種別を加える。
例えばシェルは`shell`、PowerShellは`powershell`、CSSは`css`、HTMLは`html`である。
種別が欠けていると、その種別だけを変更したコミットではフックが起動せず、コメントが見つからない。
`pyfltr run`や`pyfltr ci`だけでチェックする場合は、`comment-check-fast = false`を指定する。

対象の拡張子は`.py`・`.pyi`・`.ts`・`.tsx`・`.js`・`.jsx`・`.mjs`・`.cjs`・`.svelte`・`.css`・`.html`・`.rs`・`.cs`・`.sh`・`.bash`・`.ps1`・`.psm1`・`.psd1`である。
Pythonでは`#`のコメントに加え、式文として置いた文字列リテラルを検出する。
モジュール・クラス・関数の先頭のdocstring、属性の直後に置く属性docstring、関数の途中に置いた文字列が該当する。
f文字列だけの式文は、埋め込んだ式の評価に副作用がありうるため検出しない。
文字列リテラルの中の`#`や`//`はコメントとして扱わない。

ruffの`D`規則（pydocstyle）やpylintの`missing-*-docstring`のように、docstringを要求するルールとは両立しない。
併用している場合は、それらのルールを無効にする。

#### 設定せずに許可するコメント

- Shebang、Pythonのエンコーディング宣言、PEP 723のスクリプトメタデータ（`# /// script`から`# ///`まで）、
  Userscriptのメタデータ（`// ==UserScript==`から`// ==/UserScript==`まで）
- lint・型チェック・フォーマッター・カバレッジなどのディレクティブ。
  主な例は次のとおり。
    - Python: `noqa`、`type: ignore`、`pyright: strict`、`mypy: disable-error-code=...`、`pylint: disable=...`、`isort: skip_file`、`fmt: off`、`nosec`
    - シェル・PowerShell: `shellcheck disable=...`、`shellcheck source=...`、`#Requires`
    - JavaScript・TypeScript・Svelte: `eslint-disable-next-line`、`biome-ignore`、`@ts-expect-error`、`/// <reference ... />`、`svelte-ignore`
    - 言語共通: `nosemgrep`、`gitleaks:allow`、`test-copy-contract:`
- `SAFETY:`、`Copyright`、`SPDX-License-Identifier:`などの安全性の根拠と法的表記

これらの免除は`#`・`//`などのコメントにだけ適用し、Pythonのdocstringには適用しない。
`"""Copyright 2026 ..."""`のようにdocstringへ書いたライセンス表記は、次の手段で個別に許可するか、`#`のコメントへ移す。

#### 個別に許可するコメント

次のように機械的に判別できないコメントは、利用者が個別に許可する。

- 外部制約: 外部のツール・仕様・実行環境の制約が理由で、コードだけでは理由が分からない処理の説明。
  特定のバージョンのツールの不具合を避ける分岐の理由などが該当する
- 変更連動の案内: 同時に変更しなければならない別の箇所の所在。
  「この一覧を変えたら`docs/guide/usage.md`の表も直す」のような案内が該当する
- 実行時に参照される文書: `__doc__`・`argparse`の`description=__doc__`・MCPツールの説明など、プログラムが実行時に読むdocstring

許可の手段は次の3つである。

- コメントの本文へ`pyfltr: allow-comment`を書き加える
- `--allow-pattern`で、許可するコメントの本文を正規表現で指定する。
  連続する空白を1つにまとめた本文の中を検索し、複数指定できる
- ベースラインへ登録する（導入前からあるコメント向け）

`comment-check-extend-args`を使うと、`--allow-pattern`と`--baseline`（ベースラインの場所の変更）を`pyfltr run`などの通常の実行へ渡せる。

```toml
[tool.pyfltr]
comment-check = true
comment-check-extend-args = ["--allow-pattern=^外部制約:", "--baseline=config/comment-baseline.json"]
```

#### ベースライン

`--baseline`を指定しなければ、カレントディレクトリの`.pyfltr-comment-baseline.json`をベースラインとして使う。
pyfltr経由では、pyfltrを起動したディレクトリ（`--work-dir`の指定時はそのディレクトリ）がカレントディレクトリになる。
ファイルはこのディレクトリからの相対パスで記録し、ファイルごとに、連続する空白を1つにまとめた本文と許可件数の組を持つ。
コメント1件ごとに許可件数を1つずつ消費するため、登録済みのコメントを書き換えたものや、同じ本文のコメントを増やしたものは不合格になる。

- `--init-baseline`: 指定したファイルの許可を、現在のコメントで置き換える。
  指定しなかったファイルの許可はそのまま残す
- `--update-baseline`: 指定したファイルの許可から、ファイルに無くなったコメントを除く。
  許可は増えない
- どちらも、読み取れないファイルや構文エラーのファイルが1件でもあるとベースラインを書き換えない。
  書き換えるときは、存在しなくなったファイルの許可を除く

pyfltr経由では、`--comment-check-args`でこれらのオプションを渡す。
対象のパスを省くと、pyfltrの対象になる全てのファイルを1回で渡す。
`pyproject.toml`でcomment-checkを有効にしていない場合は、`--enable=comment-check`も指定する。

```shell
pyfltr run --commands=comment-check --comment-check-args=--init-baseline
pyfltr run src/app.py --commands=comment-check --comment-check-args=--update-baseline
```

#### 単体での起動

pyfltrを導入した環境では`python -m pyfltr.comment_check [オプション] <ファイル>...`で起動する。
プロジェクトの環境にpyfltrが無い場合は`uvx --from pyfltr2 python -m pyfltr.comment_check [オプション] <ファイル>...`を使う。

引数にはファイルを指定する。
ディレクトリを指定すると続行できないエラーになる。
ただし、ディレクトリへのシンボリックリンク、`.git`を持つディレクトリ（submoduleなど）、空のディレクトリ（未初期化のsubmoduleなど）は、対象の拡張子に当たらないファイルと同じくチェックしない。
リポジトリの全ファイルを渡す場合は`git ls-files -z | xargs -0 python -m pyfltr.comment_check`のように実行する。
`--init-baseline`と`--update-baseline`は渡されたファイルの許可だけを書き換えるため、`xargs`が複数回に分けて起動しても、全てのファイルを読み取れれば1回で渡した場合と同じ結果になる。
読み取れないファイルや構文エラーのファイルがあると、そのファイルを含む回だけがベースラインを書き換えず、他の回は書き換える。

診断は`<file>:<line>:<column>: error: <メッセージ>`の形式で標準出力へ書く。
終了コードは、許可していないコメントが無いとき0、許可していないコメントか、読み取れないファイル・構文エラーのファイルがあるとき1、続行できないとき2である。
`--init-baseline`と`--update-baseline`の指定時はベースラインを使った合否の判定をしないため、許可していないコメントがあっても0になる。
1になるのは読み取れないファイルや構文エラーのファイルがあるときだけで、終了コード0は新しいコメントが無いことを示さない。
続行できない場合は、ベースラインがJSONとして不正なとき、`--allow-pattern`の正規表現が不正なとき、ディレクトリを指定したときなどで、
原因と直し方を標準エラーへ書く。

## 起動方式の確認

ツールごとの実際の起動方式（runner種別・実行ファイルパス・最終コマンドライン）は
`pyfltr command-info <tool>`で副作用無しに確認できる。
`{command}-runner`設定や`bin-runner` / `js-runner`の効果が想定どおりかを点検する用途で使う。
詳細は[CLIコマンド](usage.md#command-info)を参照。
