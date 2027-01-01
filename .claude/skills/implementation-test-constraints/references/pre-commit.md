# pre-commitの設定の制約

コミット時にロックを尊重し、変更した種別に必要なチェックを起動する。

- pre-commitフックの`entry:`で`uv run`を起動する場合、必ず`--frozen`を明示する。
  pre-commitは親の環境変数を引き継がない構成のため`UV_FROZEN`が未設定で到達する可能性がある
- `.pre-commit-config.yaml`の`types_or`は`fast`サブセットに含まれ対象種別を特定できるツールの
  種別を漏らさず列挙する。
  pre-commit・prekは一致するファイルがコミットに含まれないとフック自体を起動しないため、
  欠けた種別だけを変更したコミットでは対象のツールが実行されない。
  `[tool.pyfltr]`でツールを追加で有効化した場合は`types_or`の追随要否を確認する。
  `prek`・`ec`・`typos`・`colloquial-check`のような全ファイル対象のツールは列挙では網羅できず、
  CIの全体チェック（`pyfltr ci`）で担保する
