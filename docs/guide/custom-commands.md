# プロジェクト固有チェックの追加

`[tool.pyfltr.custom-commands]`で任意のツール・独自スクリプトを追加できる。
追加したカスタムコマンドは組み込みのformatter・linter・testerと同じ実行の流れで動作する。
pyfltrは並列実行・fixステージ・severity・hints・JSON Lines出力を組み込みツールと同一に扱う。
コーディングエージェント向けの実行基盤へ、プロジェクト固有のチェックを統合する場合に利用する。

導入手順は[はじめに](getting-started.md)を参照。

`error-pattern`は名前付きグループ`file` / `line` / `message`が必須。
任意のグループは`col` / `end_line` / `end_col` / `rule` / `severity`である。
必須グループが欠ける正規表現は設定エラーとなる。

## カスタムコマンドの仕様

`[tool.pyfltr.custom-commands]`で任意のツールを追加できる。

```toml
[tool.pyfltr.custom-commands.mytool]
type = "linter"
path = "mytool"
args = ["-r", "-f", "custom"]
targets = "*.py"
error-pattern = '(?P<file>[^:]+):(?P<line>\d+):(?P<col>\d+):\s*(?P<message>.+)'
config-files = [".mytoolrc", "pyproject.toml"]
fast = true
```

設定項目。

- `type`（必須）: `"formatter"` / `"linter"` / `"tester"`
    - formatterは直列実行、linter/testerは並列実行
- `path`: 実行コマンド（省略時はコマンド名）。
  名前だけの値はPATHから探すため、起点cwdのファイルは`./mytool.cmd`のように区切りを付けて指定する
- `args`: 追加引数（省略時は空）
- `extend-args`: `args`の末尾へ追加する引数（省略時は空）。
  `args`既定値を保ったまま要素を足したい場合に使う
- `targets`: 対象ファイルパターン（省略時は`"*.py"`）
- `error-pattern`: エラーパース用正規表現（省略可）
    - 必須の名前付きグループは`file` / `line` / `message`で、診断の同名項目へ格納する
    - ファイル全体への指摘も出すツールでは、`(?::(?P<line>\d+))?`のように`line`を省略できる形にする。
      行番号のない指摘は`line`を0とする
    - 任意の名前付きグループは次の表を参照
    - 指定するとErrorsタブやエラー一覧に表示される
- `fast`: `fast`サブコマンドに含めるか否か（省略時は`false`）
- `fix-args`: fix段で`args`の後ろへ追加する引数（省略時はfix段の対象外）
- `pass-filenames`: ファイル引数をコマンドに渡すか否か（省略時は`true`）。
  プロジェクト全体を一括チェックするツールでは`false`に設定する
- `short-static`: 少数ファイル指定時に共有の実行枠を待たずに実行できる短い静的チェックか否か（省略時は`false`）。
  `pass-filenames = false`のコマンドでも`true`を指定すれば枠を待たずに実行できる
- `config-files`: このコマンドの設定ファイル候補のリスト（省略時は空、globパターン可）。
  どれもプロジェクトルート直下に見つからないとpyfltrが警告を発行する（ツール自体は実行する）。
  pre-commit・prekなどの「設定ファイル無しでは機能しないツール」の設定不備を可視化する用途
    - 判定するのは有効化したコマンドを実行するときで、`--commands`などで実行対象から外したコマンドは判定しない
    - モノレポでも起点cwd直下のみを対象とし、サブプロジェクトのディレクトリでは判定しない
- `severity`: `"error"`（既定）または`"warning"`。
  詳細は[severityによる失敗の警告化](configuration.md#severity)を参照
- `timeout`: このコマンドの実行時間の上限（秒単位の整数）。
  `0`は無期限、省略時は`command-timeout`に従う。
  `[tool.pyfltr]`の`{command}-timeout`も指定すると、そちらを優先する
    - 整数以外を指定すると、定義内の`timeout`ならコマンドの登録を、`{command}-timeout`ならその設定だけをスキップする
    - `{command}-timeout`が既存の設定（`command-timeout`、`pytest-impact-timeout`）や別のカスタムコマンド名と重なると、
      そのキーは従来の用途に使う。
      この場合、定義内に`timeout`を書くと登録をスキップするため、個別に上限を指定するには名前を変える
- `hints`: LLM向けの追加文言（文字列の配列、省略時は空）。
  詳細は[hintsによるLLM向け補足](configuration.md#hints)を参照

`error-pattern`の任意グループは、診断の同名項目へ格納する。

| グループ | 診断に格納する値 |
| --- | --- |
| `col` | 開始列（1起点。`line`も1起点） |
| `end_line` | 範囲の最終行（その行を含む）。終了列が次行の先頭を指す場合は直前の行へ補正する |
| `end_col` | 終了列（1起点・終端排他。範囲の最後の文字の次の列）。終了行を補正した場合は省略する |
| `rule` | ルール名。カスタムコマンドではルールのURLは付かない |
| `severity` | `error` / `warning` / `info`へ正規化した重要度。解釈できない値は省略する |

ビルトインコマンド（mypy等）は自動的にエラーパースされる。

設定ファイルを変更せずに引数を追加するには、`run`、`ci`、`fast`、`run-for-agent`で
`--{name}-args='引数1 引数2'`のように指定する。
設定済みの引数は残り、指定した引数が追加される。

- 値がハイフンから始まる場合も、オプション名に等号でつなげて1つの値として渡す
- コマンド名は実行起点の設定に登録されている必要がある。
  `--work-dir`を指定した場合はそのディレクトリの設定を使う
- 実行前の予定を表示する `--plan` では、カスタムコマンドの追加引数を指定できない

カスタムコマンドも`--enable`と`--disable`で有効・無効を切り替えられる。

`pyfltr run` / `pyfltr ci` のように`--commands`を省略したサブコマンドでは、
登録済みの有効なカスタムコマンドもビルトインと同様にデフォルトの実行対象に含まれる。
特定のツールだけを動かしたい場合は`--commands=svelte-check`のように明示指定する。

### カスタムコマンドでの fix モード対応

autofix機能を持つツールをカスタムコマンドとして登録する場合は、`fix-args`を定義しておくと`run`/`fast`のfix段に含まれる。

```toml
[tool.pyfltr.custom-commands.my-linter]
type = "linter"
path = "my-linter"
args = ["--check"]
fix-args = ["--fix"]
```

fixモードでは`args`の後に`fix-args`が追加され、`my-linter --check --fix <files>`として実行される。

## 実運用例（リポジトリ固有スクリプトの統合）

生成ファイルの同期・エンコーディング・リンク切れなどをチェックする独自スクリプトを、
組み込みツールと並列に実行するカスタムコマンドとして登録できる。
`type = "linter"`かつ`pass-filenames = false`を指定すると、対象ファイル引数を渡さずにリポジトリ全体をチェックする。

```toml
[tool.pyfltr.custom-commands.project-check]
type = "linter"
path = "uv"
args = ["run", "--no-frozen", "--script", "scripts/check_project.py"]
targets = "*"
pass-filenames = false
```

uv 0.14.0以降で`UV_FROZEN=1`を設定すると、インラインメタデータ付きのスクリプトはロックファイルがないと実行に失敗する。
この例ではロックファイルなしで実行するために`--no-frozen`を付けている。
依存バージョンを固定する場合は、`UV_FROZEN`を一時的に解除して`uv lock --script scripts/check_project.py`でロックファイルを作成する。
実行時は`UV_FROZEN=1`に戻し、`args`から`--no-frozen`を外す。

## Pythonセキュリティ・品質ツール

`bandit`は組み込みツールとして利用する。
[banditの設定](configuration-tools.md#bandit)を参照。

### deptry（未使用・不足依存の検出）

```toml
[tool.pyfltr.custom-commands.deptry]
type = "linter"
path = "deptry"
args = ["."]
targets = "*.py"
pass-filenames = false
```

### vulture（未使用コードの検出）

```toml
[tool.pyfltr.custom-commands.vulture]
type = "linter"
path = "vulture"
args = []
targets = "*.py"
error-pattern = '(?P<file>[^:]+):(?P<line>\d+):\s*(?P<message>.+)'
fast = true
```

### detect-secrets（シークレット検出）

`detect-secrets`に含まれる`detect-secrets-hook`をPATHに用意する。
対象のPythonファイルを調べ、シークレットの候補があればチェックが失敗する。
`--no-verify`で候補が実際に使えるかどうかの検証を省く。

```toml
[tool.pyfltr.custom-commands.detect-secrets]
type = "linter"
path = "detect-secrets-hook"
args = ["--no-verify"]
targets = "*.py"
```

## 汎用ツール

### codespell（スペルチェック）

`fix-args`を定義するとfix段で`args`の後ろに追加されて`--write-changes`付きで実行される。

```toml
[tool.pyfltr.custom-commands.codespell]
type = "linter"
path = "codespell"
args = []
fix-args = ["--write-changes"]
targets = ["*.py", "*.md", "*.rst", "*.txt"]
fast = true
```

### cspell（スペルチェック、npm系）

`package.json`のあるディレクトリで`pnpm add -D cspell`を実行する。
カスタムコマンドの`path`にはPATH上の`pnpm`を指定し、`pnpm exec`でプロジェクトに導入したcspellを起動する。

```toml
[tool.pyfltr.custom-commands.cspell]
type = "linter"
path = "pnpm"
args = ["exec", "cspell", "lint", "--no-progress", "--no-summary"]
targets = ["*.py", "*.md", "*.ts", "*.js"]
error-pattern = '(?P<file>[^:]+):(?P<line>\d+):(?P<col>\d+)\s*-\s*(?P<message>.+)'
fast = true
```

## JS/TSプロジェクト向け

### svelte-check（Svelteの型チェック）

```toml
[tool.pyfltr.custom-commands.svelte-check]
type = "linter"
path = "svelte-check"
args = ["--tsconfig", "./tsconfig.json"]
targets = "*.svelte"
pass-filenames = false
```

### commitlint（コミットメッセージチェック） {#commitlint}

`@commitlint/cli`の`commitlint`をPATHに用意し、プロジェクトのルールを設定する。
次の例では`HEAD~1`を含めずに`HEAD`までのコミットメッセージを調べる。
CIでも`HEAD~1`を参照できる深さまで履歴を取得する。

`targets`はチェックを起動する条件で、コミットの範囲は`args`で指定する。
`targets = "*"`なら、Pythonファイルがなくても対象ファイルが1つ以上あれば起動する。

```toml
[tool.pyfltr.custom-commands.commitlint]
type = "linter"
path = "commitlint"
args = ["--from=HEAD~1", "--to=HEAD"]
targets = "*"
pass-filenames = false
```
