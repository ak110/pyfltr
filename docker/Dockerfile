# syntax=docker/dockerfile:1
# GitHub Actions 等の CI 用に pyfltr と pyfltr が対応する formatter / linter / tester、
# および周辺ツール (uv / pnpm / mise / hadolint 等) を同梱する公式イメージ。
# ``ghcr.io/ak110/pyfltr`` として公開する。
#
# サプライチェーン攻撃対策として、ベースイメージは digest pin で固定し、
# uv 側は ``$XDG_CONFIG_HOME/uv/uv.toml`` の ``exclude-newer = "1 day"``、
# pnpm 側は ``minimum-release-age=1440`` 分で公開直後の新バージョン導入を抑止する。
# pyfltr 自身はリリース直後に本イメージをビルドするため、
# ``exclude-newer-package = { pyfltr2 = false }`` で除外対象から外す。
# uv / pnpm / mise の各キャッシュディレクトリは ``/cache/{uv,pnpm,mise}`` に集約する
# (GitHub Actions の ``actions/cache`` などから既知パスで参照しやすくするため)。
#
# 非 root ユーザー ``pyfltr`` で実行する。CLI ツール用途のため ``HEALTHCHECK`` は設定しない。
#
# 動作検証時の注意: ``ENTRYPOINT`` は ``pyfltr`` のため、``docker run`` で
# イメージ内の補助コマンド (``mise exec`` 等) を直接呼ぶ場合は
# ``docker run --entrypoint=bash <image> -c "..."`` で entrypoint を上書きする。
#
# マルチステージ構成: 頻繁に更新される pyfltr 導入レイヤーを ``final`` ステージ末尾に
# 切り出し、``base`` ステージで構築する基盤一式 (APT / uv / pnpm / mise / 各種ツール群 /
# 非 root ユーザー) のキャッシュを最大限再利用する。
#
# 同梱ツール一覧 (新ツール追加時は本リストと該当 RUN 層を更新する):
#   - Python (pyfltr 本体依存に同梱): ruff / mypy / pylint / pyright / ty / arid / pytest / uv-sort /
#     typos / yamllint / pre-commit / prek / bandit
#   - 内蔵linter (pyfltr 本体): colloquial-check / markdown-structure / comment-check / test-copies
#   - uv tool の独立環境: semgrep / sqlfluff
#   - mise 経由のネイティブバイナリ: node (LTS) / shfmt / actionlint /
#     editorconfig-checker / glab / taplo / hadolint / pinact / gitleaks / lychee
#     (Node.js は APT 由来の旧バージョンを避けて mise 管理に一本化する。
#      pnpm 11 系が要求する Node.js v22.13+ を mise の node@lts で確保する)
#   - npm グローバル経由 (mise の Node.js を使用): pnpm
#     (pnpm 自体は mise でも管理可能だがスタンドアロンバイナリのシステムライブラリ依存を避け、
#      JS 実装を npm 経由で導入する)
#   - APT 直結の補助ツール: shellcheck (direct runner フォールバック用)
#   - pnpm グローバル経由の JS / TS 系: prettier / markdownlint-cli / textlint / @google/design.md /
#     eslint / @biomejs/biome / oxlint / typescript / vitest
#
# 依存の脆弱性監査 (uv-audit / pnpm-audit / npm-audit / yarn-audit) はいずれも既定で無効 (opt-in) で、
# 同梱済みの uv / pnpm / npm (Node.js 同梱) のサブコマンドをそのまま使うため追加導入は不要。
# yarn は同梱しないため yarn-audit を有効化する場合のみ利用者側で yarn を導入する。
#
# Rust (cargo-*) と .NET (dotnet-*) のツールチェインはイメージサイズへの影響が大きいため
# 同梱しない。利用者側で `mise use rust@latest` 等を経由して導入する想定。

# hadolint global ignore: 未指定タグ警告は digest pin を使うため不要。
# hadolint global ignore=DL3007

# Stage 1: 基盤構築。
# Python 3.15 (slim) の digest を固定する。
# Renovate・Dependabot等の外部ツールと ``make update-docker-base`` が更新しやすいよう ``image:tag@sha256`` の素直な形にする。
# ``make update-docker-base`` は ``AS base`` のdigestピン付きFROM行1件を対象とするため、この書式と行末の識別子を保つ。
# base OS は CI 同梱バイナリ (mise 経由の lychee 等) の glibc 要件を満たす
# Debian stable を採用する。glibc 要件が満たされず CI 同梱バイナリが起動しない事象が
# 発生した場合は、対象のバイナリのバージョン固定よりも先に base OS 更新を検討する。
FROM python:3.15-slim-trixie@sha256:41ffdbb4535cfbbf0217721cee1e491b961b3e72f2bd53b5504317a11f3ad381 AS base

# パイプを使う RUN で `set -o pipefail` 相当の挙動を得るため、SHELL を明示する
# (hadolint DL4006 対応)。
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# uv 側のサプライチェーン攻撃対策は ``$XDG_CONFIG_HOME/uv/uv.toml`` で
# ``exclude-newer = "1 day"`` を指定する (非 root ユーザーへの切り替え後に配置)。
# 実行時はユーザーが ``UV_EXCLUDE_NEWER`` 環境変数で上書きできる。
# PATH 先頭の ``/home/pyfltr/.local/bin`` は ``uv tool install`` が配置する CLI shim を解決する。
# 続く ``/home/pyfltr/.local/share/uv/tools/pyfltr2/bin`` は ``uv tool install pyfltr2``
# が pyfltr 本体の venv に同梱する依存ツール (pre-commit / typos など) を直接 PATH 解決させるため。
# 非 uv プロジェクトで ``pyfltr ci`` を起動した際、pyfltr が subprocess で呼び出すこれらの
# ツールが PATH に無いと ``実行ファイルが見つかりません`` で失敗する。
# ``MISE_GLOBAL_CONFIG_FILE`` は ``/cache`` 配下の固定パスに置く。
# GitHub Actions が ``container:`` 配下で実行する際 ``HOME`` を上書きするため、
# 既定の ``$HOME/.config/mise/config.toml`` だと ``mise use --global`` で書いた
# バージョン指定をシムが見失い ``No version is set for shim`` で失敗する。
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_CACHE_DIR=/cache/uv \
    UV_LINK_MODE=copy \
    UV_FROZEN=1 \
    PNPM_HOME=/usr/local/pnpm \
    PNPM_STORE_DIR=/cache/pnpm \
    MISE_DATA_DIR=/cache/mise/data \
    MISE_CACHE_DIR=/cache/mise/cache \
    MISE_GLOBAL_CONFIG_FILE=/cache/mise/config.toml \
    PATH=/home/pyfltr/.local/bin:/home/pyfltr/.local/share/uv/tools/pyfltr2/bin:/cache/mise/data/shims:/usr/local/pnpm/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# 必要な APT パッケージをまとめてインストールする。
# ``--no-install-recommends`` で推奨パッケージを除外し、イメージサイズを抑える。
# BuildKit のキャッシュマウントで apt キャッシュをビルド間で再利用する
# (cf. <https://docs.docker.com/build/cache/optimize/#use-cache-mounts>)。
# Debian 公式イメージは ``/etc/apt/apt.conf.d/docker-clean`` で apt キャッシュを
# 自動削除するため、キャッシュマウント有効時のみそれを除去する。
# Node.js は mise 管理 (root で導入) に集約し、pnpm はその npm 経由で導入するため APT には含めない。
# ``libatomic1`` は mise が導入する Node.js 26 系の公式バイナリが実行時に読み込む共有ライブラリであり、
# 欠けると ``node`` が起動できず後段の ``mise use --global node@lts`` が失敗する。
# ``zstd`` は ``container:`` ジョブの ``actions/cache`` が圧縮に使い、無いとgzipへ切り替わって保存・復元が遅くなる。
# hadolint ignore=DL3008
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    rm -f /etc/apt/apt.conf.d/docker-clean \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        git \
        gnupg \
        jq \
        libatomic1 \
        shellcheck \
        zstd

# uv を astral 公式インストーラ経由で導入する。
RUN curl -LsSf https://astral.sh/uv/install.sh | sh \
    && mv /root/.local/bin/uv /usr/local/bin/uv \
    && mv /root/.local/bin/uvx /usr/local/bin/uvx

# mise バイナリを導入する。
# Node.js などのネイティブバイナリ群を mise で一元管理する
# (APT の Node.js v18 は pnpm 11 系の要求バージョン v22.13+ を満たさないため採用しない)。
RUN curl -fsSL https://mise.run | sh \
    && mv /root/.local/bin/mise /usr/local/bin/mise

# 非 root ユーザーを作成し、キャッシュ・pnpm ホームの所有権を移譲する。
# UID 1001 は GitHub Actions の runner ユーザーと一致させるため固定する。
# ``container:`` 配下で動かす際、runner が用意する ``/__w/_temp`` 等のホストマウント領域は
# UID 1001 所有で作成されるため、コンテナー側ユーザーが UID 1001 でないと
# ``actions/checkout`` 等が ``EACCES`` で失敗する。
# pnpm 11 系は global bin を ``PNPM_HOME/bin`` に配置するため、その bin ディレクトリも先に作成する。
RUN useradd --create-home --shell /bin/bash --uid 1001 pyfltr \
    && mkdir -p /cache/uv /cache/pnpm /cache/mise/data /cache/mise/cache /usr/local/pnpm/bin \
    && chown -R pyfltr:pyfltr /cache /usr/local/pnpm

# Node.js を mise で先に導入し、その npm 経由で pnpm をシステム共通領域に配置する。
# pnpm スタンドアロンバイナリは libatomic 等のシステムライブラリ依存があるため、
# JS 実装の pnpm を npm 経由で導入することで依存範囲を広げない。
# mise の global 設定は ``MISE_GLOBAL_CONFIG_FILE`` で /cache/mise/config.toml に集約しており、
# root の解決結果を後段の pyfltr ユーザーがそのまま参照できる。
# 所有者の変更を後の RUN へ分けると、導入した全ファイルが新しいレイヤーへ複製される。
# このため、導入と同じ RUN で pyfltr へ移す。導入後に使わない取得物の控えも、同じ RUN で消す。
RUN mise use --global node@lts \
    && npm install -g --prefix=/usr/local pnpm@latest \
    && rm -rf /cache/mise/cache/downloads-cas /root/.npm \
    && chown -R pyfltr:pyfltr /cache/mise

# ユーザー名ではなく数値 UID で切り替える (hadolint DL3066 対応)。
# ホスト側がコンテナー内のユーザー名を解決できない環境（Kubernetes 等）でも実行 UID が定まる。
# ``/etc/passwd`` に UID 1001 のエントリがあるため ``HOME`` は ``/home/pyfltr`` に解決され、
# 名前指定時と実行時の uid・gid・``HOME`` は一致する。
USER 1001
WORKDIR /workspace

# uv・pnpm のユーザー設定 (公開待機と store-dir) の読込先を ``HOME`` から切り離す。
# GitHub Actions は ``container:`` 配下で ``HOME`` を ``/github/home`` へ上書きするため、
# ``~/.config`` 配下へ書いた設定が読まれず、公開待機が無効になっていた。
# 設定ファイルの読込先だけを固定し、プロジェクト側の設定が優先される順位を保つ。
# 採らなかった案: ``pnpm_config_`` などの環境変数はプロジェクト側の設定より優先される。
# uv のシステム設定 ``/etc/uv/uv.toml`` は ``XDG_CONFIG_HOME`` を空の一時ディレクトリへ
# 差し替えても読まれ、推奨ガイドの利用者設定から独立したロック検証が成り立たなくなる。
# この固定は git・pyfltr などの利用者設定の読込先も同じ場所へ移す。
ENV XDG_CONFIG_HOME=/home/pyfltr/.config

# uv のサプライチェーン保護設定を ``$XDG_CONFIG_HOME/uv/uv.toml`` に配置する。
# ``exclude-newer = "1 day"`` で公開から 1 日経過していないパッケージを除外し、
# pyfltr 自身はリリース直後の本イメージビルドで毎回除外対象になるため
# ``exclude-newer-package`` で例外指定する (自リポジトリの成果物のため対象外でよい)。
RUN mkdir -p "${XDG_CONFIG_HOME}/uv" \
    && printf '%s\n%s\n' \
        'exclude-newer = "1 day"' \
        'exclude-newer-package = { pyfltr2 = false }' \
        > "${XDG_CONFIG_HOME}/uv/uv.toml"

# pyfltr が呼び出す対応ツール群を pyfltr ユーザー権限で事前導入する。
# 単一 RUN にまとめてレイヤー数とイメージサイズを抑える (新ツール追加時はここに追記する)。
#
# - mise 経由 (bin-runner=mise 既定): pyfltr のネイティブバイナリ群。インストール先は
#   ``MISE_DATA_DIR=/cache/mise/data`` に集約され、レイヤーに持続する。
#   Node.js は前段 (root レイヤー) の ``mise use --global node@lts`` で導入済みのため
#   ここでは追加ツールのみを宣言する (重複指定しても害は無いが冗長になるため省く)。
# - actionlint だけ別呼び出し: 配布物がインストール root へ実行ファイルと並べて ``man``・``docs``
#   を展開するため、``symlink_bins`` で実行ファイルだけを ``.mise-bins`` へ集める。
#   この設定は導入の時点でだけ配置を生成するため、イメージ側で適用して
#   利用側の CI 定義から再インストール工程 (``mise install --force actionlint``) を不要にする。
#   ``--tool-option`` は直後のツールへ適用する指定であり、後続の何件目までに及ぶかは定義されていない。
#   呼び出しを分けて適用範囲を 1 ツールへ確定させる (同じ RUN の内側のためレイヤーは増えない)。
# - pnpm 設定: ``minimum-release-age=1440`` 分 = 24 時間で公開直後の新バージョン導入を抑止。
#   ``store-dir`` は明示しないと cwd のドライブ (ルート) 依存で決まるため設定へ固定する。
#   pnpm 11 は ``PNPM_STORE_DIR`` を設定として解釈しない (設定用の環境変数は
#   ``pnpm_config_`` プレフィックスを要する)。下の ``pnpm config set`` では
#   ``PNPM_STORE_DIR`` を単なるシェル変数として参照している。
# - pnpm グローバル経由 (js-runner=pnpx 既定): JS / TS 系ツール。pnpx は公開論理値であり、
#   実行時は pnpm dlx 形式へ写像して同一ストアを参照するため初回起動コストが下がる。
# - uv tool install: pyfltr2 に含まれない Python 単独ツール。
#   semgrep は依存の ruamel-yaml-clib に Python 3.15 の wheel が無く、gcc の無い slim ではビルドできないため 3.14 で導入する。
# GitHub Actions では GITHUB_TOKEN をシークレットで受け取り mise に渡す。
# 未指定時（ローカルビルド等）も動くよう required=false とする。
# GITHUB_TOKEN なしだと未認証 API 呼び出し（60 req/h）でレート制限に達するため必須。
# `env=GITHUB_TOKEN` 修飾子（Dockerfile syntax 1.10+）で BuildKit が直接環境変数として
# 注入するため、非 root ユーザーへの切り替え後でも secret ファイルの uid/mode に依存せず参照できる。
# （ファイルマウント方式では既定の uid=0/mode=0400 のため非 root ユーザーから読めず、
# 旧実装の `cat` 経由は permission denied を黙殺して空文字を渡していた。）
RUN --mount=type=secret,id=GITHUB_TOKEN,env=GITHUB_TOKEN,required=false \
    mise use --global \
        shfmt@latest \
        github:editorconfig-checker/editorconfig-checker@latest \
        glab@latest \
        taplo@latest \
        hadolint@latest \
        pinact@latest \
        gitleaks@latest \
        lychee@latest \
    && mise use --global --tool-option symlink_bins=true actionlint@latest \
    && pnpm config set store-dir "${PNPM_STORE_DIR}" --global \
    && pnpm config set minimum-release-age 1440 --global \
    && pnpm add -g \
        prettier \
        markdownlint-cli \
        textlint \
        "@google/design.md" \
        eslint \
        "@biomejs/biome" \
        oxlint \
        typescript \
        vitest \
    && uv tool install yamllint \
    && uv tool install --python 3.14 semgrep \
    && uv tool install sqlfluff \
    && rm -rf /cache/mise/cache/downloads-cas

# Stage 2: pyfltr 本体導入。
# このステージは ``PYFLTR_VERSION`` の更新ごとに再実行されるため、``base`` のキャッシュを
# 汚さないように末尾の 1 レイヤーに局所化する。
FROM base AS final

ARG PYFLTR_VERSION=""
ARG PYFLTR_WHEEL=""

# pyfltr 本体（PyPI配布名 ``pyfltr2``）を ``uv tool install`` で導入する。
# ``PYFLTR_WHEEL`` を指定した場合は、ビルドコンテキスト内の候補wheel（コンテキストからの相対パス）を導入する。
# リリース前の事前検査がPyPIへ未公開の候補を検査するための経路である。
# それ以外で ``PYFLTR_VERSION`` が空の場合はリリース最新版、指定時は対象のバージョンを固定する。
# 非 root ユーザー ``pyfltr`` 配下に配置されるため、所有権の調整は不要。
# comment-check は pyfltr 自身の Python で構文を解析するため、semgrep 用に入る 3.14 ではなく 3.15 を指定する。
RUN --mount=type=bind,source=.,target=/tmp/pyfltr-context \
    if [ -n "${PYFLTR_WHEEL}" ]; then \
        uv tool install --python 3.15 "/tmp/pyfltr-context/${PYFLTR_WHEEL}" ; \
    elif [ -n "${PYFLTR_VERSION}" ]; then \
        uv tool install --python 3.15 "pyfltr2==${PYFLTR_VERSION}" ; \
    else \
        uv tool install --python 3.15 "pyfltr2" ; \
    fi

ENTRYPOINT ["pyfltr"]
CMD ["--help"]
