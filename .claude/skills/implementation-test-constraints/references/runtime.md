# 実装上の不変条件

サブプロジェクト間の干渉を防ぎ、実際の対象・成否と記録を一致させる。

- `subproject_aware=True`ツールはサブプロジェクトループの内側で動く前提で実装する。
  ツール起動時のcwdは`ExecutionContext.subproject_cwd`（指定時）または起点cwdを採用する。
  対象ファイル集合は`ExecutionContext.all_files`から取得する。
  同プロパティはサブプロジェクト分割実行時に対象のサブプロジェクト分だけを返すため、
  起点cwd全体を母数として構築した集合をそのまま対象へ渡さない。
  `ExecutionContext`へファイル集合を保持する状態を追加する場合は、
  対象の集合を`all_files`と交差させる処理を持たせる
- `subproject_aware=True`ツールは複数のサブプロジェクトで同時に起動されうる。
  ツールを追加・変更するときは、同時起動したプロセス間で共有されうる永続状態（キャッシュ、データベース、設定の書込み先）を
  同時に使えるかを確かめる。
  使えないツールは保存先をサブプロジェクトごとに分けるか、
  `pyfltr/command/mypy_cache.py`のように保存先ごとの排他で同時利用を防ぐ
- subprocess・git・mise・ファイル走査などcwd依存処理はプロセスのcwdに依存しない実装にする。
  `start_cwd`・`base_cwd`・`cwd`等の引数でcwdを明示する。
  外部コマンドを追加する前に`.claude/rules/subprocess.md`で起動方法を確認する。
  並行処理の起点まで変わるため`os.chdir()`でグローバル状態を変更しない
- `pyfltr/command/core_.py`の`ExecutionParams.targets`と`CommandResult.target_files`は
  実際に処理対象となったファイル集合を表すフィールドである。
  マスク済み一時パスなど値の意味を変える差し替えをしない。
  一時パスへの差し替えが必要な用途は`ExecutionParams.cache_commandline`と
  `ExecutionParams.file_path_remap`で表現する。
  理由は`docs/development/architecture.md`の「`ExecutionParams.targets`と`CommandResult.target_files`の意味」節にある
- 対象ファイル集合のパスを別の出所のパス（診断の`file`、保存済みの記録、外部コマンドの出力など）と比べる処理は、
  両側を`pyfltr/paths.py`の`to_match_key`で揃えてから比べる。
  対象集合は利用者が渡した起点外の相対パスを保持し、別の出所は異なる基準ディレクトリや正規化を経るため、
  片側だけを正規化済みと前提すると同じ実体を指すパスが一致せず、対象を取りこぼす
- サブプロジェクトごとに繰り返す処理が警告を発行する場合は、
  起点実行分を含めて同一の`source`と`message`の組が1件に収まることを確認する。
  モノレポ構成での確認手順は`docs/development/architecture.md`の
  「モノレポ対応」節を参照する
- 外部ツールの成否は`pyfltr/command/core_.py`の`CommandResult.status`が終了コードから導出する。
  `pyfltr/parsing/entry.py`が抽出した診断は正常終了したツールの成否を変えない。
  成否を判断する処理は`pyfltr/command/core_.py`が公開する成否述語だけを参照する。
  `CommandResult`を扱う処理は`CommandResult.failed`と`CommandResult.needs_rerun`を、
  実行アーカイブから読んだstatus文字列を扱う処理は`is_failed_status`を用いる。
  status値の比較を各処理へ書かず、成否と同じ事実を表す別のフィールドも新設しない。
  `CommandResult.formatter_failed`はformatter型の非ゼロ終了が書き換えではなく失敗であることだけを表し、
  linterとtesterの成否判断に用いない。
  ツールが期待する処理を実施しないまま正常終了する事象への対策は、出力解析ではなく
  `pyfltr/command/dispatcher.py`の`_prepare_execution_params`が呼ぶ実行前チェックで
  `resolution_failed`へ倒す実装を採用する。
  `resolution_failed`は`status`の最優先分岐で確定するため、
  `{command}-severity = "warning"`による格下げの対象外とする。
  ツールの成否を変えず警告の発行に留める対策は、
  「実行前チェックで`resolution_failed`へ倒す実装を採用する」規定の対象外とし、出力解析を採用してよい。
  ツール自身が競合や設定の無効化を出力へ明示する場合は、対象の出力を読む方が
  pyfltr側で判定条件を再実装するより誤検出が生じにくい
- 実行アーカイブの`tool.json`の取得は`pyfltr/state/archive.py`の`ArchiveStore.read_tool_meta`だけが行い、
  撤去した値を再公開しないよう、同メソッドは撤去済みのフィールドだけを除いた結果を返す。
  除去の対象は`TOOL_META_REMOVED_KEYS`が定め、対象の集合に無いキーは、
  別のバージョンが保存した未知のキーを含めて呼び出し元へそのまま渡す。
  表示・直列化の各処理は同メソッドの戻り値だけを扱い、
  対象のファイルを直接参照する処理と、除去を経ないメタデータを出力へ展開する処理を設けない
- `show-run`が未知のキーを外部へ出力する範囲は`--commands`のjson形式とjsonl形式に限る。
  既存の表示項目を保つため、既定表示と`--commands`のtext形式は、表示するキーを列挙する現行動作を保ち、未知のキーを新たに表示しない
