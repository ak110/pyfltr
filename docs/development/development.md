# 開発手順

## エージェントの共通品質基準

Claude Codeでは`claude plugin marketplace add ak110/dotfiles`の後に
`claude plugin install agent-basics@ak110-dotfiles`で共通品質スキルを導入する。
Codexでは`codex plugin marketplace add ak110/dotfiles`を実行し、`/plugins`から
`agent-basics@ak110-dotfiles`をインストールする。
リポジトリの`.claude/settings.json`と`.codex/config.toml`は導入済みプラグインを有効化する共有設定である。
Codexでは信頼したプロジェクトの設定が読み込まれる。
AGENTS.mdの「共通品質基準」が作業の対象ごとに指定するスキルを読む。
個人用のagent-toolkitは任意で利用できる。
導入仕様は[Claude Code](https://code.claude.com/docs/en/discover-plugins)と
[Codex](https://developers.openai.com/plugins/build/plugins)の公式資料を参照する。

## 開発環境の構築手順

`make setup`を実行するシェルで、あらかじめ`uv`と`mise`を呼び出せるようにする。
未導入の場合は、[uvの公式導入手順](https://docs.astral.sh/uv/getting-started/installation/)と
[miseの公式導入手順](https://mise.jdx.dev/installing-mise.html)で、利用するOSの手順を確認する。

1. 本リポジトリをクローンする
2. 初回セットアップを実行する

    ```bash
    make setup
    ```

## 開発コマンド

| コマンド | 用途 |
| --- | --- |
| `make format` | 整形 + 軽量lint（開発時の手動実行用） |
| `make test` | 全チェック実行（手元で全体を確かめる場合に使う。通常の検証は変更箇所を対象にした`uv run pyfltr run <path>`で行い、全体はCIで判定する） |
| `make update` | 依存更新 + prek autoupdate + アクション更新 + Dockerベースイメージdigest更新 |
| `uv run mkdocs serve` | ドキュメントのローカルプレビュー |

## サプライチェーン攻撃対策

ロック尊重・公開待機・ピン留め運用の3点を採用している。

- `uv.lock` を尊重するため `UV_FROZEN=1` を常時有効化している（Makefile・CI・pre-commitフック経由）。
  適用方法の詳細はMakefile側コメントに委ねる
- `pyproject.toml` の `exclude-newer` で公開直後パッケージを一定期間除外し、サプライチェーン汚染リスクを低減する
    - `.npmrc` の `minimum-release-age` で、pnpm経由で解決するパッケージにも同じ公開待機（1440分）を適用する。
      JS系ツールをmise・pnpm経由で起動するため、Python系の `exclude-newer` と対で必要となる
    - `make update`で他のファイルに差分が出た時は、GitHub ActionsとGitLab CIの設定にあるpnpmの公開待機の基準時刻（`PNPM_CONFIG_REFERENCE_TIME`）も進む（他のファイルに差分が出ない時は進まない）。
      textlint本体だけが待機を終えた時刻に固定すると、同じコミットでCIを再実行しても依存を解決できない。
      依存も公開から24時間を過ぎた後に基準時刻だけを進めたい時は、手元で`make update-pnpm-reference-time`を実行し、両方の設定を更新したコミットでCIを再実行する
- GitHub Actionsのサードパーティアクションはハッシュピン留めで固定する（`make update-actions`で更新）
- 公式Dockerイメージのベースイメージはdigestで固定する（`make update-docker-base`で更新し、`make update`から呼び出す）

`master` 宛てのPRでは、追加・更新された依存の既知の脆弱性をGitHub ActionsのDependency Reviewで確認する。
マージ可否のルールは変更しない。
導入後に公表された脆弱性はDependabot alertsと定期監査（`audit.yaml`）で確認する。
本リポジトリはPyPI配布のコマンドラインツールであり、利用者は`uvx`等で依存を解決したうえで実行するため、
依存の脆弱性が利用者の実行環境へ波及する。
ライブラリとは利用形態が異なるため検知の仕組みを設ける。
Dependabotによる自動修正PRの作成は無効とし、更新は`make update`の依存更新へ集約する。

`pyproject.toml`の`[tool.uv]`で`override-dependencies`を使えるのは、開発用の依存グループだけで使うパッケージに限る。
上書きは配布物に含まれないため、利用者に影響する脆弱性を依存の更新で解消できない場合は、上書きせずに上流の対応を待つ。
上書きを採用する場合も見送る場合も、判断の理由と解除条件を`pyproject.toml`の該当する依存指定のコメントに残す。

依存のバージョン指定を変えるときは、次の順で確認する。

1. `uv tree --frozen --universal --invert --package <名前>`で、他のOSでのみ使う依存元も含めて逆依存を調べる。
   環境ごとに適用される制約は、pyfltrの直接依存なら作業中の`pyproject.toml`で、外部パッケージが指定する依存ならPyPIの該当バージョンの`requires_dist`で確認する。
   上限があるだけで更新できないと決めず、すべての制約を満たす候補を探す
2. 指定を変えたら`uv lock`でロックファイルを更新する。
   制約を緩めるだけでは既存のバージョンは上がらないため、個別に更新するには`--upgrade-package <名前>`、全体には`--upgrade`を付ける
3. `uvx --exclude-newer "1 day" --from . pyfltr --version`で配布物の依存を上書きなしで解決できるか確かめる。
   `uv lock`や`make test`の成功だけでは判断できない。
   通信障害など指定以外の問題は解消後に再試行し、変更した指定が原因で解決できない場合はその指定を採用しない
4. 上書きを追加・変更したら、影響する開発用ツールをそれぞれ`uv run --locked <ツール名> --help`で起動し、終了コードが0になることを確かめる。
   `--frozen`では変更がロックファイルに反映されていなくても古い内容で起動する。
   起動失敗を許容する場合は、影響範囲・許容する理由・解除条件を該当する`override-dependencies`のコメントに残す

定期監査ワークフロー（`audit.yaml`）はLinux単独構成とし、プラットフォーム軸のマトリクスを設けない。
`uv audit`は`--python-platform`を受理するが、ロックファイルを持つプロジェクトでは
監査対象を対象のプラットフォームの依存へ限定しない。
2026-08-02にuv 0.11.7で実行して確認したところ、`--python-platform linux`と`--python-platform windows`は
いずれも`in 150 packages`を返した。
一方`uv tree`は限定する。
同じ確認で`--python-platform windows`にのみ`pywin32`・`colorama`が現れ、
`--python-platform linux`にのみ`h11`が現れる。
すなわちロックファイルにWindows固有依存は実在するが、`uv audit`はそれを除外も追加もしない。
そのためマトリクスを追加しても監査対象は広がらず、CI実行時間だけが増える。
`uv audit`は実験的機能であり、公式のCLIリファレンスは`--python-platform`を
対象プラットフォームの依存を監査するオプションとして説明する。
実装の挙動は対象の説明と一致しないため、uv側の更新で挙動が変わる可能性がある。
本節の根拠を更新する際は上記の確認を再実行し、確認した日付と使用したuvのバージョンを併記する。

## 設定ファイルの判断根拠

値のみのファイルやJSON形式のファイルは、判断根拠を対象のファイルへ残せないため本節へ記録する。

`.editorconfig-checker.json`はMarkdown（`\.md$`）を除外し`IndentSize`を無効化する。
Markdownの除外は、editorconfig-checkerがコードブロック内のタブ等を`.editorconfig`違反として
誤検知するためである。
Pythonのdocstring本文の継続行とYAMLのブロックスカラー内のシェル継続行を誤検出しないように、`IndentSize`を無効化する。
いずれも`.editorconfig`の`indent_size`の倍数から外れるが、構造を読み取れるように意図した字下げである。

`.python-version`の値はCIで全チェックを担う基準のバージョン（対応バージョンのうち最新のバージョン）に一致させる。
ローカルの`make test`とCIの基準のバージョンのジョブが同じバージョンの静的解析結果を返すようにするためである。
古いバージョンでのみ失敗する記述の混入は、CIマトリクスが下限のバージョンまで実行するpytestで検出する。
対応バージョンを追加する場合は`.python-version`とCIマトリクスの基準のバージョンも同時に更新する。
`requires-python`の下限を引き上げる場合はCIマトリクスの下限も同時に更新する。

## ドキュメントサイト運用

ドキュメントはMkDocsで管理し、GitHub Pagesでホスティングする。

`docs/guide/index.md`のH1は共通の文書分類である「利用者向けガイド」とする。
そのページの用途を表す「対応ツール」は、nav・リンクラベル・一覧の案内に使う。
分類を表す見出しと用途を表すラベルは役割が異なるため、同じ名前へ統一しない。
ページの配置は`guide/index.md`を保ち、公開URLの`guide/`とH1のアンカー`_1`を維持する。

### mkdocs.yml編集時の注意

`mkdocs.yml`の`nav`を変更した場合は`uv run mkdocs build --strict`で
リンク切れや設定ミスがないことを確認する。
`llmstxt`プラグインの`sections`設定もnavに合わせて更新する。

masterブランチへのプッシュ時にdocs/配下やmkdocs.ymlの変更があると自動デプロイする。

## リリース手順 {#release}

CIの`distribution`ジョブではwheelとsource distributionを、それぞれ開発環境から独立した環境へ導入する。
CLI起動、内蔵辞書による診断、最小のチェック実行を確認する。
同じ確認手順はカスタムtesterの`distribution-check`としてローカルでも実行できる。

```bash
uv run --frozen pyfltr ci --commands=distribution-check --enable=distribution-check --no-cache
```

通常は一時領域へ候補をビルドする。
`PYFLTR_DISTRIBUTION_DIR`を指定すると、そのディレクトリにあるwheelとsource distributionを使用する。
依存は配布メタデータから解決し、開発用ロックファイルや利用者のuv設定を参照しない。
ネットワークを使う独立した工程のため、通常のチェックでは無効とし、CI・リリースから明示実行する。

リリースワークフローは公開候補のバージョンを指定して配布物をビルドし、上記の動作確認が成功してからタグを作成する。
PyPIへ公開するのは動作確認済みの同じ配布物であり、再ビルドしない。
PyPIの配布名は`pyfltr2`で、import名・コマンド名・設定キーは`pyfltr`のままである。

`release.yaml`は次のジョブで構成する。

- `build`: 起動時のコミットを検収して配布物をビルド・動作確認し、
  候補wheelでDockerイメージを事前ビルドしてCLIの起動を確かめる。
  その後タグを作成して配布物をアーティファクトとして渡す。
  事前ビルドはPyPIへ未公開の候補を使うため、初回公開の前でも成立する
- `publish`: 渡された配布物に署名付き来歴証明とPEP 740証明を付け、Trusted PublishingでPyPIへ公開する。
  PyPIの公開に使うOIDCトークンの権限はこのジョブだけが持ち、APIトークンは使わない
  （`docker-publish`もGHCRのイメージの証明のために`id-token: write`を持つ）
- `github-release`: GitHub Releaseを作成し、PyPI配布物とコンテナイメージの検証方法を本文に加える
- `docker-publish`: `docker-build.yaml`でPyPIへ公開した版からコンテナイメージを公開する

PyPIのTrusted Publisherには、配布名`pyfltr2`に対してowner `ak110`、repository `pyfltr`、workflow `release.yaml`、environment `pypi`を登録する。
PyPIにプロジェクトがまだ無い初回は、アカウントの「Publishing」ページでpending publisherとして登録する。
プロジェクトの作成後は、プロジェクトの「Settings」の「Publishing」で確認・変更する。
GitHub側にも同名のenvironment `pypi`を置く。
失敗したジョブに応じて、元の実行の`Re-run failed jobs`で次のように再開する。

- `build`が失敗した場合: 再実行すると配布物を作り直す。
  `publish`は`build`の成功後にだけ動くため、PyPIへの公開はまだ行われていない
- `publish`が失敗した場合: `publish`以降が再実行され、`publish`は元の`build`が渡したアーティファクトを取得してPyPIへ公開する。
  PyPIに既にある同一のファイルは`--check-url`によりアップロードを省略する。
  再開できるのは元のアーティファクトを取得できる間だけで、`build`を再実行して作り直した配布物では代用しない
- `github-release`が失敗した場合: `github-release`と、それに続く`docker-publish`が再実行され、PyPIへは公開しない。
  `github-release`はReleaseの作成か、既存のReleaseに不足する検証方法の補完をやり直す
- `docker-publish`だけが失敗した場合: `docker-publish`だけが再実行され、GHCRの公開をやり直す。
  先に後述の「Dockerイメージの補完」のとおり確認する

通常のリリースには、対象のコミットを確認してから起動するdotfilesの`releaser`を使う。
pyfltrには同梱していない。
公開先`ak110/pyfltr`を操作できるように、GitHub CLIを導入し、`gh auth login`で認証しておく。

リリース前に次を確かめる。

1. 作業ツリーに未コミットの変更がなく、現在のブランチが`master`である。
2. 公開先が`ak110/pyfltr`であり、リモートの`master`の先端とローカルの`HEAD`が公開候補のコミットを指している。
3. 公開先の`master`で、同じSHAの`ci.yaml`が成功している。

未プッシュの変更がある場合は、先に通常のプッシュとCIの確認を済ませる。
`releaser`は未プッシュのコミットがある場合もプッシュして進むため、事前の確認には使わない。
準備が済んだら、`master`の作業ツリーで次のいずれかを実行する。
`releaser`は起動時に固定したブランチと完全なSHAをReleaseへ渡す。

```bash
releaser patch
releaser minor
releaser major
```

major更新はユーザーが明示した場合だけ実行する。
<https://github.com/ak110/pyfltr/actions> で状況を確認する。

### `releaser`を使えない環境での手動起動

`ak110/pyfltr`の`master`でCIが成功したコミットの、40桁の小文字16進数のSHAを控える。
次の`<検収済みSHA>`をその値に置き換える。
`bump`は更新種別に応じて`PATCH`、`MINOR`、`MAJOR`から選ぶ。

```bash
gh workflow run release.yaml --ref master --raw-field "bump=PATCH" --raw-field "expected_sha=<検収済みSHA>" --repo ak110/pyfltr
```

検収後に`master`が進んだ場合は、SHAだけを差し替えず、公開候補とCIを確認し直す。

### Dockerイメージの補完

補完する版のGitタグが指すコミットの完全なSHAを確認する。
Actionsで同じSHAの`master`のReleaseを開き、タグを作成または再利用したジョブで、そのタグが対象の版と一致することを確かめる。
タグを扱うジョブは、配布名を`pyfltr2`へ変えた後の実行では`build`、それより前の実行では`release`である。
そのジョブの`Verify release dispatch`ステップが成功していることも確かめる。
このステップは起動時に検収したSHAと実行対象のSHAの一致を確かめるもので、これが無い旧版のワークフローの実行は検収済みとみなさない。
後の実行では`build`・`publish`・`github-release`、前の実行では`release`が成功し、
`docker-publish`だけが失敗した元の実行で、`Re-run failed jobs`を選ぶ。
別の版の実行や、版を確認できない実行は選ばない。
対象コミットを確認していない旧実行は再実行しない。
タグをrefにしたReleaseの新規起動も行わない。
Release経由で旧版のDockerイメージを補完する場合は、版タグと証明を更新し、`latest`は更新しない。
元の実行で再実行できない場合は、次の単発ビルドで代用しない。
旧版を指定しても`latest`が更新されるためである。

リリースを伴わず`ghcr.io/ak110/pyfltr:latest`を更新する場合は、
`docker-build.yaml`を単発で起動する。
base OS更新や同梱ツールのglibc要件変動を`latest`へ反映するときの運用パス。

```bash
gh workflow run docker-build.yaml
gh workflow run docker-build.yaml --field="version=X.Y.Z"
```

`version`の指定を省くと、PyPIから最新のリリースを取得する。
手動で起動した場合は、ビルドしたバージョンのタグと`latest`の両方を更新する。
