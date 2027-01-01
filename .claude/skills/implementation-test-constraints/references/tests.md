# テストの配置と実行条件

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
  Windowsランナーでは`.EXE`等の拡張子が付いて返るためである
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
  副作用を検証する2段呼び出しヘルパーの再利用などである。
  `pyfltr.command.process.run_subprocess`の差し替えと戻り値の構築は`tests/command/runner_test.py`を参照する
- bin-runnerの可用性判定は、`ensure_mise_available`が`mise exec <tool spec> -- <bin> --version`を起動して行う。
  この判定は`tests/conftest.py`のautouseフィクスチャ`_default_mise_exec_check_success`が既定値として成功へ固定する。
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
