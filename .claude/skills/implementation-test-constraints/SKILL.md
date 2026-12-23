---
name: implementation-test-constraints
user-invocable: false
description: >
  実装とテストの配置・実行条件を変更するときに使う。

  pyfltr配下のPythonファイル・tests配下のPythonファイル・
  .pre-commit-config.yaml を編集する際に使用する。
---

# pyfltrのテスト・実装制約

利用者の設定とデータを保ち、OSやサブプロジェクトによらず同じ契約で実行・検証できるようにする。

## 実装の制約

設定の読み書きを統一し、一部の依存の不具合で他の操作まで止まるのを防ぐ。

- TOML読み書きは`tomlkit`に統一して、読込と編集で異なるパーサーを使う不一致を防ぐ。
  `pyproject.toml`およびグローバル設定ファイル`config.toml`の読込・編集に適用する
- 実行内（プロセス全体で1回計算したい）キャッシュは`@functools.lru_cache(maxsize=1)`で実装する。
  モジュール変数＋`global`文の代替案よりpylint抑止が不要で、`monkeypatch.setattr`でテスト差し替えできる
- 関数内ローカルimportは「循環import発生時のみ」「オプショナル依存のtry/except内」の2用途に限定する。
  起動時間の最適化を目的とした関数内ローカルimportは行わない。
  動的フォーマッター登録のような構造的事情は、レジストリ初期化を呼び出し側へ集約して回避する
- 起動時間の最適化には、importをモジュール先頭に置いたまま、PEP 810の`__lazy_modules__`へ遅延させるモジュール名を列挙する。
  Python 3.15以上で遅延importとなり、それ未満のバージョンでは通常のimportとして動作する。
  `lazy import`構文は3.15未満で構文エラーとなるため使わない。
  対象はモジュール直下（基底クラス・デコレーター・定数の初期化など）で参照せず関数内でだけ使うモジュールに限る。
  遅延したimportの失敗は初回使用時に現れるため、前項のtry/exceptで捕捉するimportは対象外とする。
  遅延させたいモジュールの関数をパーサー構築など起動のたびに実行する処理で参照する場合は、
  その参照を軽いモジュールへ移してから遅延させる（`pyfltr/cli/parser.py`の`mcp`サブコマンド登録が該当する）
- 単一のサブコマンドだけが使うサードパーティ依存は、対象の依存が解決できない場合でも
  他サブコマンドと`--help`が起動するよう、importをモジュール先頭のtry/exceptで捕捉する。
  適用条件は「pyfltr配下のあるモジュールがトップレベルでimportするサードパーティパッケージのうち、
  対象のパッケージを必要とする処理が単一サブコマンドの実行本体に限られる」こととする。
  捕捉した状態はモジュール変数へ保持し、対象のサブコマンドの実行本体で判定して
  利用者向けのエラーメッセージと非ゼロ終了へ変換する。
  必須依存として宣言済みであっても適用する。
  配布物のバージョン指定は下流プロジェクトの依存解決の上書きで無効化されうるため、宣言だけでは防御にならない。
  捕捉はモジュール先頭で行い、関数内ローカルimportへは移さない。
  ただし、対象のパッケージの実体がモジュールの定義自体に必要な場合（基底クラス・デコレーターなど、
  import失敗時にクラス定義が成立しない用途）は捕捉が成立しないため対象外とする。
  `pyfltr/cli/mcp_models.py`の`pydantic`が該当する。
  対象外とする依存は、上書きで無効化されにくい緩いバージョン指定で直接宣言し、バージョン指定側で防御する
- 同一サブパッケージ内のモジュール間importは、`pyright`が関数内ローカルimportを未解決として誤検知する事象がある。
  特に`pyfltr/command/dispatcher.py`はモジュールレベルimportで統一し、
  循環import発生時のみローカルimportに切り替える
- インライン抑止コメント（`# pylint: disable=`・`# noqa`・`# type: ignore`等）は
  ルール本来の意図が対象の箇所に当てはまらない例外を局所的に示す目的に限定する。
  構造的問題は抑止で見逃さないよう実装を直す。
  やむを得ず残す場合は同一行または直前行に理由コメントを併記する。
  同じ抑止が複数箇所で必要なら設定での扱いも比較し、設定変更の可否はユーザーと相談する

## 実装上の不変条件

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
  `subprocess.Popen(cwd=...)`の引数、または`start_cwd`・`base_cwd`・`cwd`等の
  明示引数でcwdを渡す。
  並行処理の起点まで変わるため`os.chdir()`でグローバル状態を変更しない
- `pyfltr/command/core_.py`の`ExecutionParams.targets`と`CommandResult.target_files`は
  実際に処理対象となったファイル集合を表すフィールドである。
  マスク済み一時パスなど値の意味を変える差し替えをしない。
  一時パスへの差し替えが必要な用途は`ExecutionParams.cache_commandline`と
  `ExecutionParams.file_path_remap`で表現する
  （両フィールドの下流の流れは`docs/development/architecture.md`を参照する）
- 対象ファイル集合のパスを別の出所のパス（診断の`file`、保存済みの記録、外部コマンドの出力など）と比べる処理は、
  両側を`pyfltr/paths.py`の`to_match_key`で揃えてから比べる。
  対象集合は利用者が渡した起点外の相対パスを保持し、別の出所は異なる基準ディレクトリや正規化を経るため、
  片側だけを正規化済みと前提すると同じ実体を指すパスが一致せず、対象を取りこぼす
- サブプロジェクトごとに繰り返す処理が警告を発行する場合は、
  起点実行分を含めて同一の`source`と`message`の組が1件に収まることを確認する。
  モノレポ構成での確認手順は`docs/development/architecture.md`の
  「モノレポ対応」節を参照する
- 外部ツールの成否は`pyfltr/command/core_.py`の`CommandResult.status`が終了コードから導出する。
  終了コード0は`errors`を参照せず`succeeded`となるため、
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
  表示・直列化・MCPの各処理は同メソッドの戻り値だけを扱い、
  対象のファイルを直接参照する処理と、除去を経ないメタデータを出力へ展開する処理を設けない
- `show-run`が未知のキーを外部へ出力する範囲は`--commands`のjson形式とjsonl形式に限る。
  既存の表示項目を保つため、既定表示と`--commands`のtext形式は、表示するキーを列挙する現行動作を保ち、未知のキーを新たに表示しない

## テストの配置

実装から対応するテストをたどれるよう、単体と結合の置き場所を分ける。

- `pyfltr/<サブパッケージ>/<モジュール>.py`に対して、
  `tests/<サブパッケージ>/<モジュール>_test.py`として配置する。
  トップレベルのモジュールは`tests/<モジュール>_test.py`へ配置する。
  モジュール名の末尾`_`は除く（`command/core_.py`に対して`tests/command/core_test.py`）。
  単体テストが複数の実装モジュールを混載している場合は、検証対象のモジュールごとに分ける。
- 複数モジュールを横断する結合・構成検証とスモークテストは`tests/integration/`へ置く。
  共通補助は`tests/conftest.py`、`tests/execution_request_helper.py`へ置く。
  同じ層だけが使う補助はその層の`conftest.py`または補助モジュールへ置く。
  サンプルの`tests/smoke_data/`はpytestの収集対象から除く。
  テストのサブディレクトリに`__init__.py`を置く。

## テストの制約

実環境を試験から隔離し、Windowsだけで起きる退行も検出する。

- pyfltrがユーザー単位の保存先に持つ永続状態は、`PYFLTR_CACHE_DIR`配下の実行アーカイブ・結果キャッシュ・置換履歴と、
  `PYFLTR_GLOBAL_CONFIG`のグローバル設定である。
  `tests/conftest.py`のautouseフィクスチャ（`_isolate_cache_root`・`_isolate_global_config`）が
  上書き用の環境変数を試験用一時領域へ固定し、全試験を隔離する。
  試験と、試験から子プロセスとして起動したpyfltrは、試験作成者が隔離を選ばなくても開発者の実環境の状態を読み書きしない。
  隔離が欠けると、試験の実行が開発者の実行アーカイブを自動削除の上限まで埋めて過去の記録を失わせ、
  `--only-failed`が参照する直前runも取り違えさせる
  - ユーザー単位の保存先か上書き用の環境変数を新設する変更では、同じ変更でconftestの既定隔離を加え、
    新しい保存先の解決関数を`tests/integration/user_state_isolation_test.py`の対象へ加える
- pyfltrテストでは`AGENT_INDICATOR_ENVS`のいずれかまたは`PYFLTR_OUTPUT_FORMAT`が
  予期せず設定されているとjsonl既定へ切り替わる。
  `tests/conftest.py`のautouseフィクスチャ`_isolate_output_format_envs`で一律に未設定化する。
  値を設定するテストでのみ`monkeypatch.setenv`で個別に上書きする
- テストで`pyfltr.config.config.load_config()`経由の設定値を差し替えたい場合は、関数自体を置換する。
  `monkeypatch.setattr(pyfltr.config.config, "load_config", lambda **_kw: <test_config>)`の形で書く。
  autouseフィクスチャ`_isolate_global_config`は`PYFLTR_GLOBAL_CONFIG`をtmpパスへ固定するのみで
  cwdの`pyproject.toml`は依然として読み込まれるため、`load_config`自体の差し替えが必要
- `os.path.expanduser`の`~`展開先をテストで固定する場合は、
  `monkeypatch.setenv("HOME", ...)`に加えて`monkeypatch.setenv("USERPROFILE", ...)`も同じ値で上書きする。
  Windowsの`ntpath.expanduser`は`USERPROFILE`を優先するため`HOME`単独では機能しない
- テストでツール解決パス（`shutil.which`戻り値・`commandline[0]`等）と特定ツール名を文字列比較するときは、
  `pathlib.Path(<path>).stem == "<tool>"`の形で比較する。
  Windows runnerでは`.EXE`等の拡張子が付いて返るためである
- テストでパスを比較する場合、比較対象の値が区切り正規化を経ているかを実装で確認してから比較方法を選ぶ。
  正規化を経た値は`as_posix()`との文字列比較で契約を固定し、経ていない値は`str()`によるOSネイティブ表現と比較する。
  値の生成箇所を確認できない場合は`pathlib.Path`同士の比較を用いず、生成箇所の実装を読んで確定する。
  `pathlib.Path`同士の比較はWindowsで区切りの差を吸収するため、契約からの退行を検出できない。
  公開する`file`値の区切り表現は`docs/development/architecture.md`が定める。
  ただしテストで使うパス自体がWindows区切りを含む場合（`pathlib.Path(r"nested\x.py")`のようなテスト入力）は、
  期待値を`pyfltr.paths.normalize_separators()`で生成する。
  POSIX環境では`as_posix()`が対象の区切りをファイル名の一部として扱い、正規化しないためである。
  この場合は実装と同じ関数を用いるため、対象の関数自体の退行は`tests/paths_test.py`が担保する
- 公開値の生成処理を変更する場合、対象の値を検証している既存テストを実装側から逆引きで洗い出し、
  期待値の表現を追随させる。
  洗い出しは変更した生成箇所ごとに行い、
  同一テストファイル内の類似記述を揃える形で代替しない。
  既存テストは作成時点では正しい期待値を持つため、実装側の契約変更で初めて誤りになる。
  区切り文字の表現差による不一致は、実際のパスを用いるテストではLinux上で両表現が一致するため、
  `make test`で検出できずWindows環境のCIで顕在化する。
  `pathlib.PureWindowsPath`で表現を模擬すればLinux上でも再現できる
- `scripts/`配下のスクリプトを`tests/`配下から参照する場合は`scripts/__init__.py`を設置する。
  mypyは`__init__.py`の有無でファイルパスからモジュール名を決めるため、
  設置しないと同一ファイルがトップレベル名とパッケージ配下名の双方へ割り当たりチェックが停止する。
  `[tool.pytest.ini_options]`の`pythonpath`は型チェッカーが参照しないため代替にならない
- テストコードからの実装参照には2系統があり、リファクタリング時は両方を漏れなく追従させる。
  `import`文・`from ... import ...`は静的解析で検出できる。
  一方、`monkeypatch.setattr("pyfltr.command.xxx....")` / `mocker.patch("pyfltr.command.xxx....")` /
  `caplog`等のlogger名指定の文字列引数は静的解析で検出できない。
  サブパッケージ移動・リネームのたびに`grep -rn 'pyfltr\.<旧パス>'`で全文検索して網羅置換する
- monkeypatchの個別事例は`tests/command/runner_test.py`等の該当テストコード内コメントに集約する。
  対象は`lru_cache`付き判定関数の差し替え方法・`shutil.which`mockのモジュールパス指定・
  `run_subprocess_with_timeout`戻り値型の構築・副作用検証2段呼び出しヘルパー再利用などである
- bin-runnerの可用性判定は、`ensure_mise_available`が`mise exec <tool spec> -- <bin> --version`を起動して行う。
  この判定は`tests/conftest.py`のautouseフィクスチャ`_default_mise_exec_check_success`が既定値として成功へ固定する。
  同判定は`pyfltr.command.process.run_subprocess`を通らないため`run_subprocess`のモックでは抑止できず、
  既定モックが無い状態では実行環境のツール導入状態とネットワークへ依存して所要時間が変動する
  - miseの解決処理の実挙動を検証するテストは`@pytest.mark.real_mise_subprocess`を付けて既定モックを外す。
    同フィクスチャはマーカー判定で早期returnするため、外した側では実装本体がそのまま呼ばれる
  - 集約フィルターなど言語非依存の動作は、既存テストで検証済みの言語（現状は`cargo`系統合テスト）1件で
    代表検証し、他言語は`discover_subprojects`単体テストで検証する
- pyfltrテストで`pyfltr.cli.main.run([subcmd, <target>])`のスモークテストを`--commands`未指定で書く場合、
  `<target>`と`--work-dir`にリポジトリルートを渡さない。
  代わりに`tests/conftest.py`の`_isolated_target`フィクスチャの`tmp_path`を使う。
  外側`uvx --from pyfltr2 pyfltr ci`のdogfoodingと同一のリポジトリツリーへ実I/Oでアクセスする構造条件をテストが持たない形に保つため
- pytest全体の`--timeout`（`pyproject.toml`の`addopts`で指定）より長い実行を要するテストは、
  `@pytest.mark.timeout`で個別に上限を指定する。
  外側のpytestタイムアウトはテスト内部の`subprocess.run(timeout=...)`より長く保つ。
  外側が先に発火すると内部タイムアウトの明確なエラーが得られず、原因不明の失敗として現れる
  - pytest組み込みの`faulthandler_timeout`は全テスト共通の秒数を使い、個別の`timeout`マーカーとは独立して動作する。
    `faulthandler_timeout`より長い正常実行を許容するテストでは、
    `@pytest.mark.usefixtures("_disable_faulthandler_timeout")`を付けて通常実行中のダンプ予約を解除する

## pre-commitの設定の制約

コミット時にロックを尊重し、変更した種別に必要なチェックを起動する。

- pre-commit hookの`entry:`で`uv run`を起動する場合、必ず`--frozen`を明示する。
  pre-commitは親の環境変数を引き継がない構成のため`UV_FROZEN`が未設定で到達する可能性がある
- `.pre-commit-config.yaml`の`types_or`は`fast`サブセットに含まれ対象種別を特定できるツールの
  種別を漏らさず列挙する。
  pre-commit・prekは一致するファイルがコミットに含まれないとhook自体を起動しないため、
  欠けた種別だけを変更したコミットでは対象のツールが実行されない。
  `[tool.pyfltr]`でツールを追加で有効化した場合は`types_or`の追随要否を確認する。
  `prek`・`ec`・`typos`・`colloquial-check`のような全ファイル対象のツールは列挙では網羅できず、
  CIの全体チェック（`pyfltr ci`）で担保する
