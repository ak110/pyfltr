# AGENTS.md: pyfltr

変更を担当するエージェントは、利用者がCLIとMCPから同じ品質チェックを再現できるよう、実装と案内をそろえて検証する。

## プロジェクト概要

多言語プロジェクトの品質チェックを一元管理し、コーディングエージェントから扱える形で提供する基盤。
組み込みのformatter・linter・testerとプロジェクト固有のカスタムチェックを同じ手順で実行できる。
JSON Lines出力（`--output-format=jsonl`）とMCPサーバー（`pyfltr mcp`）を利用できる。

## 共通品質基準

作成と修正の前に、対象に合うスキルを起動する。

- 設計: `agent-basics:design-standards`
- コード・スクリプト・CI設定: `agent-basics:coding-standards`「実装の共通基準」（言語別の資料は、同スキル「適用する基準の選び方」の表に当たる時に読む）
- テスト: `agent-basics:testing-standards`
- CLI・TUIの画面と通知: `agent-basics:ui-ux-standards`
- 文書・コメント・文言: `agent-basics:writing-standards`

レビューする時は`agent-basics:review-standards`、受けた指摘の採否を決めて直す時は`agent-basics:reviewee-standards`を起動する。
導入方法は[開発ガイド](docs/development/development.md)を参照する。
本書の固有規約も併用する。

## 開発手順

目的・要件・選好・認可や利用者固有の値が未確定なら、その判断をユーザーに求める。
その範囲での実現手段は担当が効果と保守費用を比べて選ぶ。

作業を始める前に、該当する各スキルを `.claude/skills/<名前>/SKILL.md` から起動する。

- formatter・linter・testerの追加は`.claude/skills/add-pyfltr-tool/SKILL.md`で登録から検証まで進める
- Python実装・テスト・pre-commit設定では`implementation-test-constraints`で実行時の不変条件、テスト配置と隔離を守る
- ツール定義・依存・実行先の解決には`tool-resolution`、出力・ログ・CLIやMCPの案内には`output-format`を使う
- 検索・置換には`grep-replace`、一括置換とundoの履歴保存・書込み・巻戻しの変更には`replace-undo-interleavings`も使う
- 文書・規範・機能・設定の変更、依存やCIの更新には`ssot`で定義元と連動更新先を確認する

### 検証

リポジトリの設定で変更と利用側を検証するため、検証計画・診断調査・実行の前に`verify`を起動する。
手元は`uv run pyfltr run <path>`で対象を指定し、全体の合否はプッシュ後のCIで判定する。
並列数やタイムアウトなどが変わるため、対応ツールを直接起動しない。
例外は利用者向け文書の挙動を裏付ける場合で、条件は`ssot`の「利用者向け文書と推奨ガイドの記述」に従う。
実行枠数や待機列の調停を変える場合は`execution-slot-interleavings`も使う。

## アーキテクチャの参照先

サブパッケージ・モジュールごとの構成詳細とサブパッケージ間の依存方向、
format別のlogger stream/level切替の詳細は[docs/development/architecture.md](docs/development/architecture.md)を参照する。

## 解析変更のコミット条件

不良を含むコミットと修正リリースを防ぐため、`pyfltr/parsing/`の解析処理または`pyfltr/tool_defs/`の解析定義を変更したら、コミット前に次の順で網羅レビューを終える。

1. 対象の変更を確定し、`error-parser-reviewer`サブエージェントへ直前のコミットと作業ツリーの比較を委譲する
2. 完了報告を受けるまで比較対象を保ち、対象ファイルの変更とコミットを待つ
3. 委譲時点から対象が変わった場合は判定が現物とずれるため、新しい実装で網羅レビューをやり直す

## 注意点

リリースとDockerイメージの再発行は[開発手順](docs/development/development.md#release)を参照する。
