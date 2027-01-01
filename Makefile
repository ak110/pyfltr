# サプライチェーン攻撃対策としてロックファイルを常に尊重する。依存を更新する場合のみ
# `env --unset UV_FROZEN` で一時的に無効化する（`UV_FROZEN=` の空文字代入はuvがエラー扱い）。
export UV_FROZEN := 1

help:
	@cat Makefile

clean-stale-dist-info:
	@for d in .venv/lib/python*/site-packages/pyfltr-*.dist-info .venv/lib/python*/site-packages/pyfltr2-*.dist-info; do \
		[ -d "$$d" ] || continue; \
		if [ ! -f "$$d/RECORD" ]; then \
			echo "古いdist-infoを自動削除します（対応不要）: $$d"; \
			\rm -rf "$$d"; \
		fi; \
	done

# 仮想環境を、ロックファイルが選ぶ全依存グループ・extrasと`.python-version`の基準とするPythonバージョンへそろえる。
# `uv sync`は余分なパッケージを除き、`--python`は`UV_PYTHON`などで別のバージョンが指定された環境でも
# 基準のバージョンで仮想環境を再作成する。`uv run`の自動同期は余分なパッケージを残すため、この同期に代えない（uv 0.13.1で確認）。
sync:
	$(MAKE) clean-stale-dist-info
	uv sync --all-groups --all-extras --python "$$(cat .python-version)"

# 開発環境のセットアップ
# --config明示指定はprekのworkspace再帰探索（サブディレクトリの.pre-commit-config.yamlも
# 実行対象へ含める仕様）を無効化するため（prek 0.4.11で確認）。
# prekはmise管理の実行ファイルを使う。uvxで導入するとフックへuvの取得キャッシュ内のパスが記録され、
# キャッシュの整理後にコミットが失敗するため。推奨ガイドのMakefile例はmiseを前提にしないためuvxのまま保つ。
setup: sync
	mise exec -- prek --config=.pre-commit-config.yaml install
	git config --local commit.template .gitmessage

# 依存パッケージ・prekのフック・GitHub Actionsのピン・Dockerベースイメージを更新する（lintとテストはCIで判定する）
update:
	$(MAKE) clean-stale-dist-info
	@set -eu; \
	git rev-parse --is-inside-work-tree >/dev/null; \
	before_diff=$$(git diff --no-ext-diff | git hash-object --stdin); \
	before_status=$$(git status --porcelain | git hash-object --stdin); \
	env --unset UV_FROZEN uv sync --upgrade --all-groups --all-extras; \
	mise exec -- prek --config=.pre-commit-config.yaml autoupdate; \
	$(MAKE) update-actions; \
	$(MAKE) update-docker-base; \
	after_diff=$$(git diff --no-ext-diff | git hash-object --stdin); \
	after_status=$$(git status --porcelain | git hash-object --stdin); \
	if [ "$$before_diff" != "$$after_diff" ] || [ "$$before_status" != "$$after_status" ]; then \
		$(MAKE) update-pnpm-reference-time; \
	fi

update-pnpm-reference-time:
	@set -eu; files=".github/workflows/ci.yaml .gitlab-ci.yml"; \
	for file in $$files; do test "$$(grep -c '^  PNPM_CONFIG_REFERENCE_TIME: ' "$$file")" = 1; done; \
	now=$$(date -u +%Y-%m-%dT%H:%M:%SZ); \
	sed -i "s/^  PNPM_CONFIG_REFERENCE_TIME: .*/  PNPM_CONFIG_REFERENCE_TIME: \"$$now\"/" $$files

# GitHub Actionsのアクションをハッシュピンで最新化（mise未導入時はスキップ）
update-actions:
	@command -v mise >/dev/null 2>&1 || { echo "mise未検出のためスキップします。アクションを更新する場合はmiseを導入して make update-actions を再実行してください。"; exit 0; }; \
	GITHUB_TOKEN=$$(gh auth token) mise exec -- pinact run --update --min-age=1

# Dockerベースイメージのdigestピンを最新化（docker未導入時はスキップ）
# 更新対象は ``AS base`` のdigestピン付きFROM行1件に限定し、対象の行のタグを取得して対象の行だけを置換する
# 対象行が1件でない場合、digestを取得できない場合、置換後の行が期待と一致しない場合は書き換えずに失敗させる
update-docker-base:
	@command -v docker >/dev/null 2>&1 || { echo "docker未検出のためスキップします。digestを更新する場合はdockerを導入して make update-docker-base を再実行してください。"; exit 0; }; \
	before=$$(grep -cE '^FROM python:[^@ ]+@sha256:[0-9a-f]+ AS base$$' docker/Dockerfile || true); \
	if [ "$$before" != "1" ]; then echo "digestピン付きのbase行が1件でない（$$before件）: docker/Dockerfile。digestピン付きの FROM python:... AS base 行を1件に直して再実行してください。" >&2; exit 1; fi; \
	image="$$(sed -nE 's|^FROM (python:[^@ ]+)@sha256:[0-9a-f]+ AS base$$|\1|p' docker/Dockerfile)"; \
	digest="$$(docker buildx imagetools inspect "$$image" | awk '/^Digest:/{print $$2; exit}')"; \
	case "$$digest" in sha256:*) ;; *) echo "digest取得に失敗: $$image。docker buildx imagetools inspect で対象イメージの取得可否を確認して再実行してください。" >&2; exit 1;; esac; \
	tmp="$$(mktemp)"; \
	sed -E "s|^FROM python:[^@ ]+@sha256:[0-9a-f]+ AS base$$|FROM $$image@$$digest AS base|" docker/Dockerfile > "$$tmp"; \
	after=$$(grep -cxF "FROM $$image@$$digest AS base" "$$tmp" || true); \
	if [ "$$after" != "1" ]; then rm -f "$$tmp"; echo "digestの置換に失敗（$$after件）: $$image。Dockerfileは変更していません。docker/Dockerfileのdigestピン付きの FROM python:... AS base 行を確認して再実行してください。" >&2; exit 1; fi; \
	cat "$$tmp" > docker/Dockerfile; rm -f "$$tmp"; \
	grep -nxF "FROM $$image@$$digest AS base" docker/Dockerfile

# `format`と`test`は`UV_PYTHON`を外してpyfltrを起動する。`sync`の`--python`は後続のuv起動へ引き継がれず、
# `UV_PYTHON`を継承するとpyfltr本体と、pyfltrがPython系ツールを起動する`uv run`がそのバージョンで仮想環境を再作成するため。
# 外すと各`uv run`は`.python-version`の基準のバージョンを選び、`sync`がそろえた仮想環境をそのまま使う（uv 0.13.1で確認）。

# フォーマット + 軽量lint（開発時の手動実行用。自動修正あり）
# pyfltr fast は fix ステージを内蔵するため、以前の `pyfltr fix` に相当する自動修正も実行される
format: sync
	env --unset=UV_PYTHON uv run pyfltr fast

# 全チェック実行
test: sync
	env --unset=UV_PYTHON uv run pyfltr run

docs:
	uv run mkdocs serve

.PHONY: help clean-stale-dist-info sync setup update update-actions update-docker-base update-pnpm-reference-time format test docs
