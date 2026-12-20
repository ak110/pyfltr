# fastの計測例と比較値

起動費用とファイル数による差を分けて提示するため、条件をそろえて計測する。

```bash
# 少数ファイル（対象種別のファイルを1〜2個指定）
uv run pyfltr run --output-format=jsonl --no-quiet --no-cache <file1> [file2] 2>/dev/null

# 全ファイル（引数なしでリポジトリ全体を対象）
uv run pyfltr run --output-format=jsonl --no-quiet --no-cache 2>/dev/null
```

## 参考計測値（2026-04-13、ウォーム状態）

比較時は測定時点と対象を区別する。

| ツール | 固定コスト a | 可変コスト b (s/file) | 現状fast | 備考 |
| -------- | :---: | :---: | :---: | ------ |
| ruff-format | ~0.02s | ~0 | True | |
| ruff-check | ~0.01s | ~0 | True | |
| ty | ~0.05s | ~0.01 | True | |
| typos | ~0.04s | ~0.005-0.009 | True | |
| uv-sort | ~0.2s | N/A | True | 単一ファイル対象 |
| actionlint | ~0.1-0.3s | ~0 | True | |
| shfmt | ~0s | ~0 | True | |
| shellcheck | ~0s | ~0.03 | True | |
| oxlint | ~0.7s | ~0 | True | |
| markdownlint | ~0.9s | ~0.02-0.05 | True | pnpx起動コスト |
| prettier | ~1.5s | ~0.02 | True | pnpx起動コスト |
| textlint | ~1.6-3.0s | ~0.2-0.6 | True | 重いが意識しにくいルールを検出する重要度から採用 |
| eslint | ~2.3s | ~0.05 | False | |
| mypy | ~0.2s | ~0.004-0.23 | False | 可変コストがプロジェクト依存で不安定 |
| pylint | ~1-2.5s | ~0.2-0.4 | False | 固定・可変とも高い |
| pyright | ~0.5-1.1s | ~0.13-0.18 | False | |
| pytest | - | - | False | テスト実行 |
| vitest | - | - | False | テスト実行 |

計測対象: pytilpack（148py/10md）、pyfltr（22py/15md）、dotfiles（53py/38md）、glatasks（70ts/13md）。
