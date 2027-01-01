# はじめに

pyfltrを設定して実行するまでの導入手順。
インストール・設定・実行・コーディングエージェント連携・次のステップの順に並ぶ。
既にpyfltrを使っている場合は[CLIコマンド](usage.md)や[設定項目](configuration.md)を参照。

## インストール

`uvx --from pyfltr2 pyfltr`で実行する。
事前インストールやdev依存への追加なしで実行できる。

```shell
uvx --from pyfltr2 pyfltr --help
```

`uv`でバージョン管理する場合は`uv add --dev pyfltr2`または`uv add --dev "pyfltr2[python]"`で追加し、
`uv run pyfltr ...`で呼び出す。
pip環境では`pip install pyfltr2`を使う。

呼び出し方の使い分けは[呼び出し方の使い分け](recommended.md#calling-style)を参照。

### 旧配布名pyfltrからの切り替え {#migrate-from-pyfltr}

PyPIの配布名は`pyfltr2`である。
import名、コマンド名、`[tool.pyfltr]`の設定、コンテナイメージ名（`ghcr.io/ak110/pyfltr`）は従来どおり`pyfltr`を使う。

旧配布名`pyfltr`と`pyfltr2`は同じimport名と実行ファイルを持つため、同じ環境へ併存させない。
片方を削除すると、もう片方が使うファイルも消える。

旧配布名で動いている環境は、導入先の手段で`pyfltr2`を取得できることを確かめるまでそのまま使い続ける。
確認のコマンドは旧配布名を外さずに実行でき、取得できない場合は失敗して環境を変えない。

- `uvx`で実行している場合は、`uvx --from pyfltr2 pyfltr --version`が成功したら、
  `uvx pyfltr ...`を`uvx --from pyfltr2 pyfltr ...`へ置き換える。
  `uvx pyfltr`のままでは旧配布名を取得する。
  pre-commitの`entry`、Makefile、CI設定も同様に置き換える
- dev依存の場合は、`uv add --dev "pyfltr2[python]" --no-sync`で`pyfltr2`を依存へ加える。
  このコマンドはプロジェクトの設定どおりに依存を解決し、取得できなければ失敗して変更しない。
  成功したら`uv remove --dev pyfltr`を実行し、旧配布名を外して`pyfltr2`を導入する
- `uv tool install`で導入している場合は、`uvx --from pyfltr2 pyfltr --version`が成功したら、
  `uv tool uninstall pyfltr`の後に`uv tool install pyfltr2`を実行する
- pip環境では、対象の環境の`pip`で`pip download --no-deps --dest <一時ディレクトリ> pyfltr2`が成功したら、
  `pip uninstall pyfltr`の後に`pip install pyfltr2`を実行する

### PyPI配布物の来歴を検証する {#verification}

[GitHub Release](https://github.com/ak110/pyfltr/releases)にPyPI配布物の来歴証明の案内があるバージョンは、
wheelとsdistを署名したワークフローと、証明に記録されたコミットを確認できる。
`gh auth login`または`GH_TOKEN`でGitHub CLIを認証し、`X.Y.Z`を利用するバージョンに置き換えて実行する。
証明に記録されたコミットは、バージョンタグの指すコミットと一致する。

```shell
version=X.Y.Z
pip download --no-deps --only-binary=:all: --dest dist "pyfltr2==$version" &&
source_sha="$(gh api "repos/ak110/pyfltr/commits/v$version" --jq .sha)" &&
gh attestation verify "dist/pyfltr2-$version-py3-none-any.whl" \
  --repo ak110/pyfltr \
  --signer-workflow ak110/pyfltr/.github/workflows/release.yaml \
  --source-digest "$source_sha"
```

sdist（PyPIの「Download files」から取得する`pyfltr2-X.Y.Z.tar.gz`）も同じオプションで検証できる。
コミットの取得や検証に失敗した場合、来歴は確認できていない。

PyPIのファイル詳細には、同じワークフローによるPEP 740の証明も表示される。
証明の一覧は[来歴証明の一覧](https://github.com/ak110/pyfltr/attestations)で確認できる。

### コンテナイメージの来歴を検証する

[GitHub Release](https://github.com/ak110/pyfltr/releases)に来歴証明の案内があるバージョンは、
イメージの公開後に、署名したワークフローと証明に記録されたコミットを確認できる。
`gh auth login`または`GH_TOKEN`でGitHub CLIを認証し、`vX.Y.Z`を利用するバージョンタグに置き換えて実行する。
通常の公開では、証明に記録されたコミットがバージョンタグの指すコミットと一致する。

```shell
tag=vX.Y.Z
source_sha="$(gh api "repos/ak110/pyfltr/commits/$tag" --jq .sha)" &&
gh attestation verify "oci://ghcr.io/ak110/pyfltr:$tag" \
  --repo ak110/pyfltr \
  --signer-workflow ak110/pyfltr/.github/workflows/docker-build.yaml \
  --source-digest "$source_sha"
```

証明が示すのはDockerfileを取得したコミットであり、同梱するPyPI配布物のビルド元とは別である。
手動でイメージを再ビルドした場合は、`RUN_ID`をDocker Buildの実行IDに置き換え、
検証手順の`gh api ...`の代わりに次のコマンドで起動時のコミットを取得する。

```shell
gh run view RUN_ID --json headSha --jq .headSha --repo ak110/pyfltr
```

コミットの取得や検証に失敗した場合、来歴は確認できていない。

## 設定 {#setup}

Pythonの推奨ツールを使うには、`pyproject.toml`に次の設定を書く。

```toml
[tool.pyfltr]
preset = "latest"
python = true
```

各設定の役割。

- `preset = "latest"`: 各時点での推奨ツール構成のスナップショット。
  Python系一式（ruff-format / ruff-check / mypy / pylint / pyright / pytest / uv-sortなど）を取り込む
- `python = true`: プリセットのPython系ツールを有効にする。
  `pylint-args`などで引数を指定するだけでは、そのツールは有効にならない

JS/TS・Rust・.NETを併用する場合は対応する言語カテゴリキー（`javascript` / `rust` / `dotnet`）を追加する。

```toml
[tool.pyfltr]
preset = "latest"
python = true
javascript = true
```

ドキュメント系（textlint / markdownlint / actionlint / pinact / typos）と統合系（prek / pre-commit）は
言語カテゴリに属さない。
プリセットで`true`になっているものがそのまま有効化される。

pre-commitを使う場合の設定はプリセットによって異なる。

- `preset = "20260413"`を指定し続ける場合: 追加設定なしで利用できる
- `preset = "latest"`のまま使う場合: `prek = false`と`pre-commit = true`を指定する

プリセット・言語カテゴリによる限定の詳細は[設定項目](configuration.md)を参照。

## 実行

空のディレクトリに最初の設定例を保存した`pyproject.toml`と、`print(missing)`と書いた`example.py`を置く。
そのディレクトリで次を実行すると、`ruff-check`が未定義の名前`missing`を報告する。
このコマンドは`ruff-check`だけを実行し、ファイルを書き換えない。

```shell
uvx --from pyfltr2 pyfltr run --no-fix --commands=ruff-check example.py
```

この例では`uvx`が用意した環境のRuffを使う。
一方、`uv.lock`があり`uv`が使えるプロジェクトでは、既定の設定では`uv run --frozen`を通してプロジェクトの環境でPython系ツールを起動する。
ツールをまとめて導入するには`uv add --dev "pyfltr2[python]"`を使う。

パスと`--commands`を省くと、カレントディレクトリ配下のファイルに対して推奨構成のチェックを実行する。
`README.md`も対象になる場合は、既定の設定ではmarkdownlintとtextlintの起動に`pnpm`、リンクを調べるlycheeの起動に`mise`を使う。
textlintのルールやprekのフックを用意していない場合は、使わないツールを`[tool.pyfltr]`で`textlint = false`や`prek = false`に設定する。

```shell
# ローカル開発用：自動修正あり、formatter差分は成功扱い
uvx --from pyfltr2 pyfltr run

# CI・コミット前用：linterのfixステージを省き、formatterによる書き換えを失敗扱いにする
# 既定のruff-formatは整形前に未使用のimportを削除することもある
uvx --from pyfltr2 pyfltr ci

# pre-commitフック向け軽量チェック：重いツール（mypy / pylint / pytest等）を除外
uvx --from pyfltr2 pyfltr fast
```

特定ツールだけ実行したい場合は`--commands`で限定する。

```shell
uvx --from pyfltr2 pyfltr run --commands=ruff-check src/
uvx --from pyfltr2 pyfltr run --commands=mypy,pyright path/to/file.py
```

サブコマンドの違いと全オプションは[CLIコマンド](usage.md)を参照。

## コーディングエージェントから使う

JSON Lines出力（`--output-format=jsonl`）でコーディングエージェント運用に対応する。

エージェントがシェルコマンドを実行できる環境では`pyfltr run`を直接呼ぶ。
`AI_AGENT` / `CODEX_CI` / `CLAUDECODE` / `CURSOR_AGENT`のいずれかが設定され、`PYFLTR_OUTPUT_FORMAT`が未指定の環境では
出力形式がJSON Linesとなり、そのまま読み込める。
呼び出し元はシェル実行のタイムアウトとstdout・stderrからの出力取得を扱う必要がある。

```shell
uvx --from pyfltr2 pyfltr run
```

出力の読み方は[JSONL形式の使い方](usage.md#jsonl)を参照。

## 次のステップ

利用シナリオに応じて次のページを参照。

- 設定項目の全体像と詳細 → [設定項目](configuration.md) /
  [設定項目（ツール別）](configuration-tools.md)
- 推奨設定例（pyproject.toml・prek・タスクランナー・CI）
    - Pythonプロジェクト → [推奨設定例](recommended.md)
    - 非Pythonプロジェクト（TypeScript/JS・Rust・.NET）→
      [推奨設定例（非Pythonプロジェクト）](recommended-nonpython.md)
- カスタムコマンドの追加 → [プロジェクト固有チェックの追加](custom-commands.md)
- 対応ツール一覧と各ツールの位置づけ → [対応ツール](index.md)
- トラブルが起きたとき → [トラブルシューティング](troubleshooting.md)
