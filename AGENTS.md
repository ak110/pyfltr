# AGENTS.md: pyfltr

変更を担当するエージェントは、利用者がCLIから同じ品質チェックを再現できるよう、実装と案内をそろえて検証する。

## プロジェクト概要

多言語プロジェクトの品質チェックを一元管理し、コーディングエージェントから扱える形で提供する基盤。
組み込みのformatter・linter・testerとプロジェクト固有のカスタムチェックを同じ手順で実行できる。
JSON Lines出力（`--output-format=jsonl`）を利用できる。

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
- Python実装・テスト・pre-commit設定の変更時と、`[tool.pyfltr]`でのツール有効化や`fast`の対象変更時は`implementation-test-constraints`の制約を守る
- ツール定義・依存・実行先の解決には`tool-resolution`、出力・ログ・CLIの案内には`output-format`を使う
- 検索・置換には`grep-replace`、一括置換とundoの履歴保存・書込み・巻戻しの変更には`replace-undo-interleavings`も使う
- 文書・規範・機能・設定の変更、依存やCIの更新には`ssot`で定義元と連動更新先を確認する

### 検証

リポジトリの設定で変更と利用側を検証するため、検証計画・診断調査・実行の前に`verify`を起動する。
手元は`uv run pyfltr run <path>`で対象を指定し、全体の合否はプッシュ後のCIで判定する。
並列数やタイムアウトなどが変わるため、対応ツールを直接起動しない。
例外は利用者向け文書の挙動を裏付ける場合で、条件は`ssot`の「利用者向け文書と推奨ガイドの記述」に従う。
実行枠数や待機列の調停を変える場合は`execution-slot-interleavings`も使う。

## アーキテクチャの参照先

サブパッケージの構成と依存方向、設計判断の理由・制約・公開契約は[docs/development/architecture.md](docs/development/architecture.md)を参照する。
個々の動作は実装とテストで確かめる。

## 解析変更を渡す条件

不良を含む変更の取り込みと修正リリースを防ぐため、`pyfltr/parsing/`の解析処理または`pyfltr/tool_defs/`の解析定義を変更したら、統合先へ渡す（取り込みを頼む、または`master`へ取り込む・プッシュする）前に、次の順で網羅レビューを終える。
途中のコミットは、レビューを待たずに作ってよい。

1. 対象の変更を確定し、実装した担当とは別の担当を、使っている製品の委譲手段で起動する。
   `.claude/agents/error-parser-reviewer.md`を読んで従うよう頼み、実装に着手した時のコミット（完全なハッシュ）と変更内容の要約を渡す
2. 頼んだ担当の報告を受けるまで、対象ファイルの内容を保つ
3. 依頼した後に対象ファイルの内容が変わった場合は、判定が現物とずれるため、新しい実装で網羅レビューをやり直す

## 注意点

リリースとDockerイメージの再発行は[開発手順](docs/development/development.md#release)を参照する。
