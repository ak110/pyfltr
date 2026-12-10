#!/usr/bin/env bash
set -euo pipefail
distribution_instructions="$(
    cat <<EOF
<!-- pyfltr-release-verification: pypi -->
## PyPI配布物の署名とソースコミットを検証する

PyPIの配布名は\`pyfltr2\`です（import名とコマンド名は\`pyfltr\`のままです）。
wheelとsdistには、GitHubの署名付き来歴証明が付いています。
\`gh auth login\`または\`GH_TOKEN\`でGitHub CLIを認証してから、
次のコマンドで署名したワークフローと公開タグのコミットを照合できます。

\`\`\`shell
pip download --no-deps --only-binary=:all: --dest dist "pyfltr2==$VERSION" &&
source_sha="\$(gh api repos/ak110/pyfltr/commits/$TAG --jq .sha)" &&
gh attestation verify dist/pyfltr2-$VERSION-py3-none-any.whl \\
  --repo ak110/pyfltr \\
  --signer-workflow ak110/pyfltr/.github/workflows/release.yaml \\
  --source-digest "\$source_sha"
\`\`\`

sdist（PyPIの「Download files」から取得する\`pyfltr2-$VERSION.tar.gz\`）も同じオプションで検証できます。
証明が記録するソースコミットは、リリースタグが指すコミットと一致します。
コミットの取得や検証に失敗した場合、来歴は確認できていません。
PyPIのファイル詳細には、同じワークフローによるPEP 740の証明も表示されます。
[来歴証明の一覧](https://github.com/ak110/pyfltr/attestations)
EOF
)"
image_instructions="$(
    cat <<EOF
<!-- pyfltr-release-verification: image -->
## コンテナイメージの署名とソースコミットを検証する

GitHub Releaseの公開後にコンテナイメージを公開します。
イメージの公開後、\`gh auth login\`または\`GH_TOKEN\`でGitHub CLIを認証してから、
次のコマンドで署名したワークフローと公開タグのコミットを照合できます。

\`\`\`shell
source_sha="\$(gh api repos/ak110/pyfltr/commits/$TAG --jq .sha)" &&
gh attestation verify oci://ghcr.io/ak110/pyfltr:$TAG \\
  --repo ak110/pyfltr \\
  --signer-workflow ak110/pyfltr/.github/workflows/docker-build.yaml \\
  --source-digest "\$source_sha"
\`\`\`

証明が示すのはDockerfileを取得したコミットです。通常の公開ではリリースタグが指すコミットと一致します。
手動でイメージを再ビルドした場合は、Docker Buildの実行IDを使い、
1行目の \`gh api ...\` を \`gh run view RUN_ID --json headSha --jq .headSha --repo ak110/pyfltr\` に置き換えてください。
コミットの取得や検証に失敗した場合、来歴は確認できていません。
この証明は、イメージに同梱するPyPI配布物のビルド元を証明するものではありません。
[来歴証明の一覧](https://github.com/ak110/pyfltr/attestations)
EOF
)"

# 案内は配布物ごとのブロックに分け、既存のReleaseに案内が無いブロックだけを加える。 pyfltr: allow-comment
# 次のどちらかがあれば案内済みとみなす（説明文の編集や引用符の有無では二重に加えない）。 pyfltr: allow-comment
# - 各ブロックの先頭に置く識別コメント（Release上では表示されない）の行 pyfltr: allow-comment
# - 行末の`\`による継続を結合した1つのコマンドに、`gh attestation verify`、そのブロックの検証対象、 pyfltr: allow-comment
#   `--signer-workflow`とその値（期待する署名workflowと完全一致）が揃っていること pyfltr: allow-comment
# 見出し、署名workflowへの言及、別のworkflowを指定したコマンドだけの本文には案内を補う。 pyfltr: allow-comment
has_verify_command() {
    awk -v target="$1" -v signer="$2" '
    {
      line = $0
      sub(/\r$/, "", line)
      if (line ~ /\\$/) {
        buf = buf substr(line, 1, length(line) - 1) " "
        next
      }
      buf = buf line
      gsub(/["\047]/, "", buf)
      n = split(buf, t, /[ \t]+/)
      has_verify = 0; has_target = 0; has_signer = 0
      for (i = 1; i <= n; i++) {
        if (t[i] == "verify" && i > 2 && t[i - 1] == "attestation" && t[i - 2] == "gh") has_verify = 1
        if (t[i] == target) has_target = 1
        if ((t[i] == "--signer-workflow" && t[i + 1] == signer) || t[i] == "--signer-workflow=" signer) has_signer = 1
      }
      if (has_verify && has_target && has_signer) found = 1
      buf = ""
    }
    END { exit !found }
  '
}
if body="$(gh release view "$TAG" --json body --jq .body)"; then
    updated_body="$body"
    for kind in distribution image; do
        if [[ "$kind" == distribution ]]; then
            instructions="$distribution_instructions"
            target="dist/pyfltr2-$VERSION-py3-none-any.whl"
            signer="ak110/pyfltr/.github/workflows/release.yaml"
        else
            instructions="$image_instructions"
            target="oci://ghcr.io/ak110/pyfltr:$TAG"
            signer="ak110/pyfltr/.github/workflows/docker-build.yaml"
        fi
        marker="$(head -n 1 <<<"$instructions")"
        if grep -Fxq -- "$marker" <<<"${updated_body//$'\r'/}" ||
            has_verify_command "$target" "$signer" <<<"$updated_body"; then
            continue
        fi
        updated_body="$(printf '%s\n\n%s' "$updated_body" "$instructions")"
    done
    if [[ "$updated_body" == "$body" ]]; then
        exit 0
    fi
    printf '%s\n' "$updated_body" >CHANGES.md
    gh release edit "$TAG" --notes-file=CHANGES.md
else
    printf '\n%s\n\n%s\n' "$distribution_instructions" "$image_instructions" >>CHANGES.md
    gh release create "$TAG" --title="$TAG" --verify-tag --notes-file=CHANGES.md
fi
