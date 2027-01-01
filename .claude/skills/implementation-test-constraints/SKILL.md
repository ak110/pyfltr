---
name: implementation-test-constraints
user-invocable: false
description: >
  Python実装・テスト・pre-commit設定の変更時と、[tool.pyfltr]でのツール有効化やfastの対象変更時に使う。
---

# pyfltrのテスト・実装制約

利用者の設定とデータを保ち、OSやサブプロジェクトによらず同じ契約で実行・検証できるようにする。

## 作業前に読む資料

下の共通の注意を読み、次の条件に当たる資料をすべて読む。
作業が広がったら、追加の変更をどう進めるか決める前に条件を見直す。

- Pythonの実装を変えるときや、テストでTOML、実行内キャッシュ、import、依存を扱うときは、`.claude/skills/implementation-test-constraints/references/python.md`で設定と依存の扱いを確認する
- ツールの追加・変更、サブプロジェクト、cwdに依存する処理、外部コマンド、対象ファイル集合を扱うときは、`.claude/skills/implementation-test-constraints/references/runtime.md`で実行の分離と対象の決め方を確認する
- 診断、成否や再実行の判定、実行アーカイブ、`show-run`を扱うときも、`.claude/skills/implementation-test-constraints/references/runtime.md`で結果の記録・表示の条件を確認する
- テストや試験環境を変えるときは、`.claude/skills/implementation-test-constraints/references/tests.md`でテストの配置と隔離、OS差、実行条件を確認する
- ユーザー単位の保存先や上書き用の環境変数の新設、公開値の生成処理の変更、リファクタリング（移動・改名を含む）も、`.claude/skills/implementation-test-constraints/references/tests.md`で既存試験の参照・期待値と追加試験を確認する
- pre-commit設定を変えるとき、`[tool.pyfltr]`でツールを有効にするとき、`fast`の対象を変えるときは、`.claude/skills/implementation-test-constraints/references/pre-commit.md`でロックとフックの対象種別を確認する

## 共通の注意

- pyfltrがユーザー単位の保存先に持つ永続状態は、`PYFLTR_CACHE_DIR`配下の実行アーカイブ・結果キャッシュ・置換履歴と、
  `PYFLTR_GLOBAL_CONFIG`のグローバル設定である。
  `tests/conftest.py`のautouseフィクスチャ（`_isolate_cache_root`・`_isolate_global_config`）が
  上書き用の環境変数を試験用一時領域へ固定し、全試験を隔離する。
  試験と、試験から子プロセスとして起動したpyfltrは、試験作成者が隔離を選ばなくても開発者の実環境の状態を読み書きしない。
  隔離が欠けると、試験の実行が開発者の実行アーカイブを自動削除の上限まで埋めて過去の記録を失わせ、
  `--only-failed`が参照する直前runも取り違えさせる
  - ユーザー単位の保存先か上書き用の環境変数を新設する変更では、同じ変更でconftestの既定隔離を加え、
    新しい保存先の解決関数を`tests/integration/user_state_isolation_test.py`の対象へ加える
- インライン抑止コメント（`# pylint: disable=`・`# noqa`・`# type: ignore`等）は
  ルール本来の意図が対象の箇所に当てはまらない例外を局所的に示す目的に限定する。
  構造的問題は抑止で見逃さないよう実装を直す。
  やむを得ず残す場合は同一行または直前行に理由コメントを併記する。
  同じ抑止が複数箇所で必要なら、個別の抑止と設定の変更を、見逃す違反の範囲と保守の手間で比べて担当が決め、設定を変えたら理由とともに報告する
