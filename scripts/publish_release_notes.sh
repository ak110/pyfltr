#!/usr/bin/env bash
set -euo pipefail

guide=https://ak110.github.io/pyfltr/guide/getting-started/#verification
notice="[来歴の検証手順]($guide) · [証明一覧](https://github.com/ak110/pyfltr/attestations)"

if body="$(gh release view "$TAG" --json body --jq .body)"; then
    if [[ "$body" == *"$guide"* || "$body" == *'<!-- pyfltr-release-verification:'* || "$body" == *'gh attestation verify '* ]]; then
        exit 0
    fi
    printf '%s\n\n%s\n' "$body" "$notice" >CHANGES.md
    gh release edit "$TAG" --notes-file=CHANGES.md
else
    printf '\n%s\n' "$notice" >>CHANGES.md
    gh release create "$TAG" --title="$TAG" --verify-tag --notes-file=CHANGES.md
fi
