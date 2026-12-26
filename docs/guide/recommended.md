# 推奨設定例

Pythonプロジェクト向けの推奨構成例（pyproject.toml・prek・タスクランナー・CI設定）。
設定して実行するところから始める場合は[はじめに](getting-started.md)を参照。

## pytestの変更影響選択

pytestの実行時間を短縮したい場合は、[変更影響選択](configuration.md#pytest-impact-selection)を有効にできる。
CIでは信頼できる既定ブランチの全件成功後に`.testscope/`を保存し、差分実行ジョブの開始前に復元する。
キャッシュはプロジェクト、OS、Pythonのバージョン、依存のlockファイルで分ける。
復元できなければ全件実行になる。
マージ前や定期ジョブでは履歴にかかわらず全件を実行する。

## pyproject.toml

pyfltr本体の設定（`[tool.pyfltr]`）と、呼び出される各ツール（ruff / mypy / pytest）の設定を1つの`pyproject.toml`にまとめた例。

- `preset = "latest"`: 各時点での推奨ツール構成。
  詳細は[プリセット設定](configuration.md#preset)を参照
- `python = true`: 言語カテゴリ`python`に属する推奨ツール（ruff-format / ruff-check / mypy /
  pylint / pyright / pytest / uv-sort / arid）を一式有効化する
    - Python系ツール一式は本体依存に同梱されているため、`uvx --from pyfltr2 pyfltr`単発で利用できる
    - dev依存に固定する場合は`uv add --dev "pyfltr2[python]"`（pip環境では`pip install pyfltr2`）を使う
- `pylint-args`: pylintに追加で渡す引数。
  `--load-plugins=pylint_pydantic`はpyfltrが自動で追加するため個別指定不要
    - mypyの`--enable-error-code=unused-awaitable`もpyfltrが自動で追加するため、`mypy-args`への個別指定は不要
    - Python 3.15でpylintを実行する場合は`--jobs=4`を指定しない。
      並列実行が用いるdill（0.4.1時点）がPython 3.15に対応しておらず、pylintが`co_lnotab`の参照で異常終了する
- `[tool.pylint."messages control"]`: pylintのdisableリストを`pyproject.toml`に集約することで、
  `.pylintrc`を別途配置する必要がなくなり設定の所在が`pyproject.toml`1ファイルにまとまる
    - docstringを必須とするpylintのルール（`missing-module-docstring`・`missing-class-docstring`・`missing-function-docstring`）は無効にする。
      名前と型から読める内容を繰り返すだけのdocstringを、テストクラスや`__init__.py`にまで要求しないためである
    - [ソースコードのコメント](#comment-check)の`comment-check`はdocstringを不合格にするため、
      これらのルールを有効にしたままでは両立しない
- `[tool.pylint."messages control"]`のdisableリストへ`"duplicate-code"`（R0801）を追加し、
  重複コードの検出はaridへ委ねる
    - aridはRust実装の重複コードチェッカーで、R0801と同じ目的のチェックを大幅に短い所要時間で実行する。
      Python系ツール一式と同じくpyfltr本体依存に同梱されるため、追加の導入手順は不要である
    - 検出範囲はR0801と一致しない。
      R0801はファイルをまたぐ重複だけを対象とするのに対し、
      aridは同一ファイル内の重複も既定の対象に含める
- `[tool.arid]`: aridのチェック条件を`pyproject.toml`へ集約する。
  `min-lines`は重複とみなす最小の実効行数を指し、
  コメント・docstring・import・関数シグネチャを除いた行数で判定する
    - aridの既定値は4であり、そのままでは短い定型的な一致まで報告される。
      閾値10はpylintのR0801で運用していた値と同じで、ノイズ抑制と実重複の捕捉を両立する規模として選定した
    - 検出件数はコードベースの内容と閾値で変動する。
      閾値を自プロジェクト向けに見直す場合は手元で計測し直す
    - 検出時は実重複か否かを判別する。
      実重複であれば共通化のリファクタリングを第一候補とし、
      意図的な並行実装や共通化すべきでない類似は理由コメントを添えて
      `# arid: disable`と`# arid: enable`で囲んで個別抑制する。
      disableリストからの`"duplicate-code"`の除去や、根拠を示さない閾値変更はしない
- 実装コードとテストコードを分けず、対象全体を`min-lines = 10`でチェックする構成を第一推奨とする。
  テストコードの定型的な重複が多くこの構成を維持できない場合は、
  [テストコードを別系統でチェックする妥協案](#arid-split)へ切り替える
- ruffの`select`のS系8規則（`S102`・`S301`・`S306`・`S307`・`S602`・`S604`・`S605`・`S608`）:
  危険な構文を検出する。
  対象は`exec`と`eval`の呼び出し、`pickle`などの安全でない直列化復元、`tempfile.mktemp`、
  シェル経由のコマンド実行、文字列結合や書式化で組み立てたSQLである
    - flake8-bandit（`S`）全体を有効にすると、`assert`（`S101`）や`subprocess`の呼び出し（`S603`）など正当な用法も多く該当する。
      そのため危険な構文を検出する8規則に限定する
- ruffの `per-file-ignores`: テストコード（`**_test.py`）を対象にした除外
    - テストコードには試験用の入力として`exec`や`shell=True`を意図して使う箇所があるため、前述のS系8規則を除外する

`uvx --from pyfltr2 pyfltr`での実行では`pyproject.toml`にpyfltrを記述する必要はなく、`[tool.pyfltr]`セクションのみで完結する。
dev依存に固定する場合のみ`[dependency-groups] dev`に`"pyfltr2[python]"`を追加する（後置の併記例）。

```toml
[tool.uv]
exclude-newer = "1 day"
exclude-newer-package = { project-package = false, release-tool = false }

[tool.pyfltr]
preset = "latest"
python = true
pylint-args = ["--jobs=4"]

[tool.pylint."messages control"]
disable = [
    "broad-exception-caught",
    "duplicate-code",
    "fixme",
    "invalid-name",
    "line-too-long",
    "logging-fstring-interpolation",
    "logging-not-lazy",
    "missing-class-docstring",
    "missing-function-docstring",
    "missing-module-docstring",
    "no-else-return",
    "too-few-public-methods",
    "too-many-arguments",
    "too-many-boolean-expressions",
    "too-many-branches",
    "too-many-instance-attributes",
    "too-many-lines",
    "too-many-locals",
    "too-many-nested-blocks",
    "too-many-positional-arguments",
    "too-many-public-methods",
    "too-many-return-statements",
    "too-many-statements",
]

[tool.arid]
min-lines = 10

[tool.ruff]
# https://docs.astral.sh/ruff/configuration/
line-length = 128

[tool.ruff.lint]
# https://docs.astral.sh/ruff/linter/#rule-selection
select = [
    # pycodestyle
    "E",
    # Pyflakes
    "F",
    # pyupgrade
    "UP",
    # flake8-bugbear
    "B",
    # flake8-simplify
    "SIM",
    # flake8-import-conventions
    "ICN",
    # isort
    "I",
    # flake8-bandit（危険な構文の検出に限る）
    "S102", # exec
    "S301", # pickleなどの安全でない直列化復元
    "S306", # tempfile.mktemp
    "S307", # eval
    "S602", # subprocessのshell=True
    "S604", # shell=Trueを渡す関数呼び出し
    "S605", # os.systemなどシェルを起動する関数
    "S608", # 文字列結合・書式化で組み立てたSQL
]
# コードの幅は`ruff format`が保つ。折り返せない文字列とコメントの幅だけで失敗させない
ignore = ["E501"]
[tool.ruff.lint.per-file-ignores]
"**_test.py" = ["S102", "S301", "S306", "S307", "S602", "S604", "S605", "S608"]

[tool.mypy]
# https://mypy.readthedocs.io/en/stable/config_file.html
allow_redefinition = true
check_untyped_defs = true
ignore_missing_imports = true
strict_optional = true
strict_equality = true
warn_no_return = true
warn_redundant_casts = true
warn_unused_configs = true
show_error_codes = true

[tool.pytest.ini_options]
# https://docs.pytest.org/en/latest/reference/reference.html#ini-options-ref
addopts = [
    "--showlocals",
    "-p", "no:cacheprovider",
    "--maxfail=5",
    "--durations=30",
    "--durations-min=0.5",
    "--timeout=60",
    # コア数追従（-n auto 等）を採用せず固定値とする（CI環境での逆効果とメモリ消費増を避けるため）
    "-n", "4",
    # 未実行テストを動的分配し、特定ファイルへの偏りによる律速を回避する
    "--dist=worksteal",
]
log_level = "DEBUG"
xfail_strict = true
asyncio_mode = "strict"
asyncio_default_fixture_loop_scope = "session"
asyncio_default_test_loop_scope = "session"
filterwarnings = [
    "error::ResourceWarning",
    "error::pytest.PytestUnraisableExceptionWarning",
    "error::RuntimeWarning",
]
```

`[tool.mypy]`のうち`ignore_missing_imports`と`allow_redefinition`はチェックを緩和する指定である。
`ignore_missing_imports = true`は解決できないimportのエラーを抑止するため、
型スタブの欠落や誤ったモジュール名を検出しない。
`allow_redefinition = true`は注釈のない変数を無関係な型で再定義することを許容するため、
変数の使い回しによる型の取り違えを検出しない。
いずれもチェックは通過するが欠陥は残りうる。
厳格さを優先する場合は`false`とする。

`asyncio_default_fixture_loop_scope`・`asyncio_default_test_loop_scope`の`"session"`は
pytest-asyncioの既定（それぞれfixtureスコープ・functionスコープ）より分離を弱める指定である。
上記の例は`-n 4`でpytest-xdistの並列実行を行うため、workerごとに別プロセスのevent loopとなる。
同一worker内では割り当てられたテストが1つのevent loopを共有し、
loopを閉じるテストや解放されない非同期資源は同じworkerの後続テストへ波及する。
テスト間の独立性を優先する場合は、両設定へ`"function"`を明示指定する。
`asyncio_default_fixture_loop_scope`を未設定にすると、pytest-asyncioが非推奨警告を送出する。
この警告が表示されるかはpytest本体のバージョンで決まり、pytest 8.3.5では表示され、8.4.0以降は表示されない。
pytestがconfig段階の警告収集コンテキストを`record=False`で開くためである。
コマンドラインの`-W always`では復活せず、環境変数`PYTHONWARNINGS=always`を与えた場合のみ表示される。
警告の送出自体はバージョンによらず続くため、設定を削除せず値を変更する。

`-p no:cacheprovider`はpytestのcacheproviderプラグインを無効化する。
このプラグインは`--lf`・`--ff`・`--nf`・`--lfnf`・`--cache-show`・`--cache-clear`の各オプションと、
ini設定`cache_dir`および`cache` fixtureを提供する。
stepwiseプラグインは`--sw`・`--sw-skip`・`--sw-reset`を提供する。
pytestはcacheproviderを無効化した場合、これに依存するstepwiseも連動して無効化する。
上記の例のように`addopts`へ書いた場合、両プラグインが提供する上記のオプションは引数として受理されるが効果を持たない。
`--lf`を指定しても対象は全件実行となり、`--cache-show`を指定してもキャッシュ内容を表示せずテストを実行する。
pytestは組み込みプラグインを読み込むかどうかをコマンドラインの`-p`指定だけで決めるため、
`addopts`へ書いた無効化は読み込みより後に評価される。
このとき無効化が取り消すのはプラグインの登録だけで、定義済みのオプションは残る。
コマンドラインで`-p no:cacheprovider`を直接渡した場合は、読み込みより前に評価されるため
オプションが定義されず、`--lf`等を併せて指定すると`unrecognized arguments`でエラー終了する。
この差は組み込みプラグインに限る。
`pytest-xdist`のように外部パッケージとして読み込むプラグインは
`addopts`の評価より後に読み込まれるため、`addopts`へ書いた無効化でもオプションが定義されない。
`cache` fixtureを要求するテストは、`addopts`へ書いた場合は`AttributeError`で、
コマンドラインで渡した場合はfixture不存在で、いずれも失敗する。
これらを利用する場合は、この指定を外す。

`filterwarnings`の3件はテストの資源解放の抜けを検出する指定である。
ファイルやソケットを閉じないままGCされると`ResourceWarning`が、
awaitされないまま破棄されたコルーチンでは`RuntimeWarning`が送出される。
いずれもGC時の`__del__`内で送出されるため、エラー化した結果は例外として送出できない。
pytestのunraisableexceptionプラグインがこれを`PytestUnraisableExceptionWarning`へ包み直す。
テストの成否を決めるのは包み直した後の`PytestUnraisableExceptionWarning`であり、
`ResourceWarning`・`RuntimeWarning`だけをエラー化しても失敗しない。
3件は相互に依存し、いずれを欠いても検出できない。
全警告をエラー化する`filterwarnings = ["error"]`でも検出できるが、
外部ライブラリの`DeprecationWarning`まで失敗へ変えるため、除外エントリの継続的な保守を要する。
上記の3件へ限定すると、エラー化の対象は資源解放と非同期呼び出しの取りこぼしに限られる。
依存ライブラリが同じカテゴリの警告を送出する場合は、その警告が出たテストも失敗する。
導入時はまず全件を実行し、失敗するテストの警告の発生元を確認する。
自プロジェクトの解放の抜けはテスト側の資源解放で是正し、
依存ライブラリ由来のものは`ignore`エントリで個別に除外する。
pytestは`filterwarnings`を後勝ちで適用するため、`ignore`エントリは上記の3件より後ろへ置く。

`--timeout=60`は`pytest-timeout`プラグインが必要。
値60は個々のテストが1分以内に完了する前提に基づく。
統合テストや低速なCIランナーでは間欠失敗の原因となるため、
個別のテストで上書きする場合は`@pytest.mark.timeout(秒数)`を、無効化する場合は`@pytest.mark.timeout(0)`を指定する。
マーカーは`--timeout`より優先される。

`-n 4`は`pytest-xdist`プラグインが必要で、4プロセス並列でテストを実行する。
コア数追従（`-n auto`等）は採用せず固定値とする（CI環境で逆効果になり得ることと、メモリ消費の増大を避けるため）。
`--dist=worksteal`は`pytest-xdist`のwork-stealingスケジューラを有効化し、
テストファイル間の実行時間差が大きい場合でも特定workerへ偏らせない。
ランナー別の有効条件は次の通り。

- `python-runner = "direct"`の指定ではpyfltrのvenv配下のpytestを直接起動するため
  本体依存の`pytest-timeout`・`pytest-xdist`がそのまま利用できる
- `uvx --from pyfltr2 pyfltr`を`uv.lock`不在のディレクトリで実行する標準シナリオでは、`uv`指定の前提が満たされず
  `shutil.which`によるdirectフォールバックが発生する
    - この場合もpyfltrの本体venv同梱のpytestが採用されるため本体依存のプラグインが有効
- `uv`指定（既定）でcwdの`uv.lock`にpytestが登録されている場合は、
  利用者プロジェクトのvenvでpytestが解決される
    - プロジェクト側に`pytest-timeout`・`pytest-xdist`を導入する
    （`uv add --dev pytest-timeout pytest-xdist`等）
- `uvx`指定（per-tool直接指定でpytest用の独立環境が生成される場合）は、
  その環境側への`pytest-timeout`・`pytest-xdist`の導入が別途必要
- pytest-xdistの並列実行下では、ポート番号・一時ファイル名・グローバル状態の競合に注意する
    - 間欠失敗するテストは並列前提に修正する。
      切り分けのため一時的に並列を止める場合は`-n 0`で`addopts`の並列度を上書きする
    - `-p no:xdist`はプラグイン自体を無効化するため`-n`・`--dist`が未定義となる。
      上記の例のように`addopts`へ両者を書いた構成では`unrecognized arguments`でエラー終了する
    - 各workerは自身へ割り当たったテストだけを実行するため、
    1つのモジュールが複数workerへまたがるとworkerごとにモジュールスコープのfixtureが実行される
    - 初期化を1回しか許さないプロセス内のグローバル状態は、
    モジュールスコープのfixtureで初期化せずsessionスコープへ移す
    - sessionスコープのfixtureもworkerごとに1回実行されるため、
    プロセス外の共有資源をworker間で1回だけ初期化する用途には別途排他が必要となる
    - モジュール単位で同一workerへ割り当てたい場合は`--dist=loadfile`・`--dist=loadscope`を選ぶ

### テストコードを別系統でチェックする妥協案 {#arid-split}

テストコードには、同じ組み立てを並べる定型的な重複が実装コードより多く現れる。
第一推奨（対象全体を`min-lines = 10`でチェックする構成）を維持できない場合は、
実装コードとテストコードを別系統でチェックし、テストコード側の閾値だけを緩める。

aridはパスごとに閾値を変える設定を持たないため、2回の実行へ分けて実現する。
組込みの`arid`は`arid-exclude`でテストコードを対象から外し、
テストコード向けにはカスタムコマンドを登録する。

```toml
[tool.pyfltr]
preset = "latest"
python = true
pylint-args = ["--jobs=4"]
# 組込みのaridは実装コードだけを対象とする
arid-exclude = ["tests"]

# テストコード向けのarid。実装コードより緩い閾値で検査する
[tool.pyfltr.custom-commands.arid-tests]
type = "linter"
path = "uv"
args = ["run", "--frozen", "arid", "--project-root", ".", "--min-lines", "15"]
targets = "tests/*.py"
fast = true

[tool.arid]
min-lines = 10
```

前提条件と制約は次の通り。

- カスタムコマンドは`uv run --frozen arid`でaridを起動するため、
  プロジェクトのuv環境へpyfltrをdev依存として導入しておく（`uv add --dev pyfltr2`）。
  `uvx --from pyfltr2 pyfltr`単発で実行する構成では、その環境にaridが無く、カスタムコマンドの起動が失敗する
- `arid-exclude`とカスタムコマンドの`targets`はテストコードを`tests`直下へ置く構成を前提とする。
  別のディレクトリ構成では両方の値を合わせて変更する
- 実行を2回へ分けるため、実装コードとテストコードにまたがる重複は検出されなくなる
- カスタムコマンドへ`error-pattern`は指定しない。
  aridのテキスト出力は重複の要約と位置を別々の行へ出力するため、
  1行から`file`・`line`・`message`を取り出せないためである。
  重複の位置はツールの出力そのものから読む
- 前項の結果として、テストコード側の検出は構造化された診断にならない。
  終了コードは重複の検出を反映するためチェックの成否は変わらないが、
  `--output-format=github-annotations`と`--output-format=sarif`にはこの重複が現れず、
  重複の位置はツール出力のテキストとしてのみ得られる。
  出力が長い場合はそのテキストが末尾で切り詰められる。
  CIで重複の位置を機械的に扱う必要がある場合は、第一推奨の単一系統の構成を選ぶ
- テストコード側の閾値15はR0801の閾値10より緩い。
  R0801が検出していたテストコードの重複のうち、10行以上15行未満のものは検出されなくなる

### typosの許可語設定

プロジェクト固有の許可語がある場合は`pyproject.toml`の`[tool.typos]`セクションに追記する。
typos-cliは`pyproject.toml`の`[tool.typos]`を公式にサポートしているため、`_typos.toml`を別ファイルとして管理する必要はない。

```toml
[tool.typos.default.extend-words]
teh = "teh"
hte = "hte"
```

識別子（変数名・関数名）単位で許可したい場合は`[tool.typos.default.extend-identifiers]`を使う。
詳細は[typos公式ドキュメント](https://github.com/crate-ci/typos/tree/master/docs)を参照。

### 依存の脆弱性監査の有効化（任意）

依存パッケージの脆弱性を`pyfltr`の枠組みでまとめて監査したい場合は`uv-audit`を有効化する。
`uv audit`（uv 0.11.2以降）が`pyproject.toml`を対象にPython依存の既知脆弱性を調べる。
サブコマンド自体は0.10.8で追加されたが、0.10.8・0.10.9は監査対象の件数を報告するのみで
脆弱性を検出しない。
0.10.10以降は検出するが、0.11.1までは検出時も終了コード0を返す。
非0の終了コードを返すのは0.11.2以降である
（[uv 0.11.2のリリースノート](https://github.com/astral-sh/uv/releases/tag/0.11.2)と
[uv PR #18512](https://github.com/astral-sh/uv/pull/18512)）。
pyfltrは終了コード0のツールを出力によらず成功として扱うため、0.11.2未満は実行前チェックで拒否する。
0.10.10以上0.11.1以下で`uv-audit`を利用していた場合は、uvを0.11.2以降へ更新する。
更新しないまま実行すると解決失敗として扱われ、`uv-audit-severity`による警告への格下げもできない。
外部脆弱性データベースへ問い合わせるためネットワーク接続が必須で結果が変動する。
ネットワークが不安定なCIで失敗扱いを避けたい場合は`uv-audit-severity = "warning"`で警告扱いに切り替える。

```toml
[tool.pyfltr]
uv-audit = true
# ネットワーク不調時に失敗ではなく警告として扱う場合
# uv-audit-severity = "warning"
```

既定引数`uv-audit-args = ["audit", "--preview-features", "audit", "--frozen", "--no-progress"]`は
`--frozen`を含み、監査時に`uv.lock`を書き換えない。
`--preview-features audit`は`uv audit`が実験的機能である旨の警告を抑止する。

脆弱性監査の結果はコード変更と無関係に外部データベースの更新で変動する。
このためコミット毎やpre-commitではなく、日次・週次の定期実行に向く。
監査ツールのみをまとめて実行する場合は`--commands=audit`を指定する。
GitHub Actionsでは`schedule`トリガーの専用ワークフローへ切り出し、
通常のpush/PR用CIへ混在させない構成を推奨する。
SARIF出力（`--output-format=sarif`）と`github/codeql-action/upload-sarif`を
組み合わせると、GitHub Code Scanningにアラート管理を委ねられる。
同一の脆弱性は1件のアラートに集約され、解消後の定期実行で自動クローズされる。

この構成は公開リポジトリで利用できる。
非公開リポジトリでCode Scanningを使うにはGitHub Code Securityライセンスを要する
（[公式ドキュメント](https://docs.github.com/en/code-security/code-scanning/introduction-to-code-scanning/about-code-scanning)）。
非公開リポジトリでは、追加費用なく有効化できるDependabot alertsを脆弱性通知の主な手段とする。
そのうえでSARIFはファイルへ出力し、監査ツールの実行有無と検出結果の判別に用いる。
`pyfltr`はツール実行の失敗をすべて終了コード1へ正規化するため、終了コードだけでは脆弱性の検出とツールの異常を区別できない。
SARIF内にそのツールの`runs`要素が存在するかで実行がスキップされたかを検出する。
終了コードが非0の場合に限り、`results`が空かどうかで脆弱性の検出とツールの異常を区別する。
脆弱性を検出した場合はワークフローを失敗させて通知する。

### JS/TSを併用するプロジェクトでの推奨設定

JS/TSを併用するプロジェクトでは、`js-runner`をプロジェクトのパッケージマネージャーに合わせる。
既定の`pnpx`はツールを都度取得するため、CIで毎回ダウンロードが発生する。
`pnpm`や`npm`など、プロジェクトで使用しているパッケージマネージャーを指定すると、
`package.json`で管理済みのパッケージを再利用できる。

```toml
[tool.pyfltr]
js-runner = "pnpm"
```

`pnpm` / `npm` / `yarn` / `direct`では`textlint-packages`は無視される（`package.json`側でインストールする前提のため）。
textlintのプリセットやルールも`package.json`の`devDependencies`で管理する。

詳細は[設定項目（ツール別）](configuration-tools.md)の「js-runner経由で実行するツール」を参照。

### 日本語Markdownを含むプロジェクトでの推奨設定

日本語のMarkdownを含むプロジェクトでは`colloquial-check`を有効化する。
LLMが頻繁に出力する口語的な日本語表現を検出する内蔵linterで、既定は無効（opt-in）。

```toml
[tool.pyfltr]
colloquial-check = true
```

`colloquial-check-severity`の既定は`warning`のため、有効化してもCI・pre-commitは失敗しない。
警告を手掛かりに前後の文脈を読み、くだけた語調や曖昧な比喩を具体的な表現へ改める。
対象と動作が明確な和語や定着した技術用語など、自然な用法はそのまま保つ。
チェック対象の既定は全ファイル（`*`）であり、日本語Markdownだけでなくソースコードや設定ファイルに含まれる日本語もチェックする。
チェック対象をファイル単位で調整する場合は`colloquial-check-exclude`、
特定の拡張子へ限定する場合は`colloquial-check-targets`を指定する。

詳細は[設定項目（ツール別）](configuration-tools.md)の「colloquial-check」を参照。

Markdownを1文ごとに改行し、全角丸括弧を入れ子にしない書き方をそろえる場合は`markdown-structure`も有効化する。
1文1行の違反は`pyfltr run`・`pyfltr fast`のfix段で自動修正され、括弧の入れ子は報告だけを行う。

```toml
[tool.pyfltr]
markdown-structure = true
```

違反の重大度の既定は`error`のため、有効化するとCI・pre-commitで違反を拒否する。
既存の文書を一度に整形する場合は、有効化した後に`pyfltr run`を実行し、fix段が加えた改行を確認してからcommitする。
詳細は[設定項目（ツール別）](configuration-tools.md)の「markdown-structure」を参照。

### テストの文言・定数写し

テストの文言・定数写しをチェックするには、`[tool.pyfltr]`へ`test-copies = true`を加える。
導入時は`pyfltr run tests --commands=test-copies`で診断を確認し、候補を振る舞いのテストに置き換えるか、例外の理由を記録する。
対象範囲と例外の記法は[設定項目（ツール別）](configuration-tools.md#test-copies)を参照。

### ソースコードのコメント {#comment-check}

コード・型・lintで表せない情報だけをコメントとして残す運用にそろえる場合は、`comment-check`を有効化する。
ソースコードのコメントとPythonのdocstringを検出する内蔵linterで、既定は無効（opt-in）。

```toml
[tool.pyfltr]
comment-check = true
```

ruffの`D`規則（pydocstyle）など、docstringを要求するルールを有効にしている場合は、`comment-check`と衝突するため無効にする。
ruffでは`[tool.ruff.lint]`の`select`から`"D"`を外し、`[tool.ruff.lint.pydocstyle]`と`per-file-ignores`の`D`系の指定も削除する。

有効化した直後に、既存のコメントをリポジトリのルートで次のコマンドにより一度だけベースラインへ登録し、
作成された`.pyfltr-comment-baseline.json`をcommitする。
pyfltrをdev依存へ追加している場合は、`uvx --from pyfltr2 pyfltr`を`uv run pyfltr`に読み替える。

```shell
uvx --from pyfltr2 pyfltr run --commands=comment-check --comment-check-args=--init-baseline
```

登録した後は、新しく加えたコメントと、登録済みのコメントを書き換えたものが不合格になる。
登録済みのコメントを削除したら、`--comment-check-args=--update-baseline`を指定して同じコマンドを実行し、ベースラインから除く。
許可の手段と各オプションの挙動は[設定項目（ツール別）](configuration-tools.md#comment-check)を参照。

## .pre-commit-config.yaml

```yaml
default_language_version:
  python: python3

repos:
  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: v6.0.0
    hooks:
      - id: check-ast
      - id: debug-statements
  - repo: local
    hooks:
      - id: pyfltr
        name: pyfltr
        entry: uvx --from pyfltr2 pyfltr fast
        types_or: [python, markdown, toml, yaml]
        require_serial: true
        language: system
```

注意: `default_language_version`にはプロジェクトが要求するPythonバージョンを指定する。
`python3`は実行環境が解決するPythonを使う指定であり、バージョンを固定する場合は`python3.12`のように書く。
この指定が適用されるのは`language: python`のフックに限る。
上記の例では`pre-commit/pre-commit-hooks`側の2件が対象で、`language: system`のpyfltrは対象外である。
PEP 695型パラメーター構文（`def f[T](): ...`）を使用するプロジェクトではPython 3.12以上が必要となる。
指定したバージョンが古いと、`check-ast`や`debug-statements`などPythonで実装されたフックがSyntaxErrorで失敗する。
メッセージはバージョンにより異なり、Python 3.11では`SyntaxError: expected '('`、
3.9・3.10では`SyntaxError: invalid syntax`となる。
いずれも終了コード1で終わる。
指定したバージョンをprek・pre-commitのいずれも解決できない場合は、フックの実行前に
`failed to find interpreter`で終了コード3となる。
prekは指定したバージョンを自動取得するため、この形になるのはuv管理のPythonも見つからない場合に限る。

ポイント。

- `uvx --from pyfltr2 pyfltr fast`: uvがキャッシュするため2回目以降は実用速度で動作する
    - dev依存にpyfltrを加えている場合は`entry: uv run --frozen pyfltr fast`に置き換えてもよい
    - 使われるバージョンの決まり方は[呼び出し方の使い分け](#calling-style)を参照する。
      常に最新バージョンを使う場合は`entry: uvx --from pyfltr2@latest pyfltr fast`と指定する
    - キャッシュが更新されてバージョンが上がると、コードを変更していなくても追加されたルールによりコミットが失敗しうる。
      バージョンの変化に伴う失敗を避ける場合はdev依存へ固定し、上記の置き換えを採用する
    - `uvx`は`pyproject.toml`の`[tool.uv]`を読まないため、`exclude-newer`による公開直後のバージョンの回避はこの起動方法へ適用されない
- `fast`: mypy / pylint / pytestなど重いコマンドを除外した高速サブセット
    - 変更ファイルに依らず毎回確かめたいテストがある場合は、任意で`pytest-fast-targets = ["*_invariant_test.py"]`のように対象のテストファイルを指定すると、そのテストだけをfastで実行できる（[設定](configuration.md#pytest-fast-targets)）
    - formatterがファイルを修正しただけではフックを失敗と判定しない
- `types_or`: 必要な種別を列挙する
    - markdownはtextlint / markdownlint、TOML（pyproject.toml）でuv-sort、YAMLはactionlint
    - pre-commit・prekは`types_or`に一致するファイルがコミットに含まれない限りhook自体が起動されない。
      有効化したツールの対象種別が欠けていると、その種別だけを変更したコミットでチェックが実行されない
    - 有効化するツールを増やした場合は`types_or`の追随要否を確認する。
      `hadolint`（Dockerfile）・`shellcheck`・`shfmt`（シェル）などは`preset`に含まれないため、個別に有効化したときは対応する種別を追加する
- `require_serial: true`: pyfltr自身が内部で並列化するため、pre-commit側での多重起動を抑止する

### Windowsで通常ファイル化するGit symlinkを保護する

Git indexで`.agents/skills`をsymlinkとして管理するプロジェクトでは、
`git ls-files --stage .agents/skills`の先頭が`120000`となる。
Windowsなどの`core.symlinks=false`環境ではこのsymlinkはリンク先文字列を内容とする通常ファイルとしてcheckoutされる。
詳細はGit公式資料の[`core.symlinks`](https://git-scm.com/docs/git-config/2.50.0#Documentation/git-config.txt-coresymlinks)を参照。

同じプロジェクトで`end-of-file-fixer`を採用する場合は、次のhook単位の除外を追加する。
通常ファイル化したリンク先文字列へ末尾改行が追加され、Git symlinkのblob相当と異なる内容になることを防ぐ。

```yaml
repos:
  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: v6.0.0
    hooks:
      - id: end-of-file-fixer
        exclude: '(^|/)\.agents/skills$'
```

pre-commitは`exclude`をPython正規表現の`re.search`で判定する。
prekはRustの`fancy-regex`を検索形式で判定し、高度な正規表現機能はPythonの`re`と異なる場合がある。
ここで示した指定は両方で利用でき、リポジトリ直下と入れ子の`.agents/skills`へ一致する。
類似名や配下のファイルには一致しない。
詳細はpre-commit公式資料の[正規表現](https://pre-commit.com/#regular-expressions)と、
prek公式資料の[`files`・`exclude`設定](https://github.com/j178/prek/blob/v0.4.12/docs/reference/configuration.md#files)を参照。
実行して確認した結果、同じ通常ファイルを変更しなかった`trailing-whitespace`と`mixed-line-ending`は除外しない。

pre-commit・prek統合の自動スキップなど双方向の挙動は[トラブルシューティング](troubleshooting.md)を参照。

## pyfltrとpre-commit・prekの呼び出し方法

推奨構成はpyfltrをlocal hookとして登録し、通常実行ではpre-commit・prekのhookも統合する。
フックの登録、実行系の選択、スキップ設定は[pre-commit・prekとの統合](usage.md#precommit-integration)を参照。

## タスクランナー

pyfltrを呼び出すタスクランナーの設定例。
言語を問わず`uvx --from pyfltr2 pyfltr`を利用できる。
pre-commit・prekはいずれもpyfltrの依存に含まれる。
`uvx pre-commit`・`uvx prek`で利用可能になる。
以降の例はprekを既定として示すが、`prek`関連コマンドを`pre-commit`へ置き換えても同様に動作する。
prekはworkspace rootからサブディレクトリの設定ファイルも再帰探索するため、
例では`--config=.pre-commit-config.yaml`で対象設定を固定している。
pre-commitへ置き換える場合は、この指定を削除する。

### Makefile

`uvx`方式ではuvがキャッシュするため2回目以降は実用速度で動作する。
使われるバージョンの決まり方は[呼び出し方の使い分け](#calling-style)を参照する。
常に最新バージョンを使う場合は`uvx --from pyfltr2@latest pyfltr ...`と指定する。

```makefile
.PHONY: setup format test

# 開発環境のセットアップ
setup:
	uvx prek --config=.pre-commit-config.yaml install

# フォーマット + 軽量lint（開発時の手動実行用。自動修正あり）
format:
	uvx --from pyfltr2 pyfltr fast

# 全チェック実行（これを通過すればコミット可能）
test:
	uvx --from pyfltr2 pyfltr run
```

この例は`uv.lock`を持たず、pyfltr本体が同梱するPython系ツールを使う構成を想定する。
プロジェクトの仮想環境を使わないため、検証前の同期は要らない。

`uv.lock`を持ち、Python系ツールをdev依存で導入するプロジェクトでは、`uvx --from pyfltr2 pyfltr`で本体を呼んでも、
Python系ツールは`python-runner`の既定値`uv`により`uv run`経由でそのプロジェクトの仮想環境から起動する。
`uv run`の自動同期は、ロックファイルが選ばなくなったパッケージを仮想環境から除かない（uv 0.13.1で確認）。
このため検証の前に`uv sync`で仮想環境をロックファイルへ厳密に同期する。
`.python-version`で基準のPythonバージョンを指定するプロジェクトでは、その値を`--python`へ渡す。
環境変数`UV_PYTHON`などで別のバージョンが指定された環境でも、同期は基準のバージョンで仮想環境を再作成する。

`--python`の指定は同期だけに作用し、後続の`uvx --from pyfltr2 pyfltr`と、pyfltrがPython系ツールを起動する`uv run`へは引き継がれない。
これらは`UV_PYTHON`を読んでバージョンを選び直すため、別のバージョンを継承したまま起動すると、同期済みの仮想環境をそのバージョンで再作成する。
そのため`format`と`test`は`env --unset=UV_PYTHON`でバージョンの指定を外してpyfltrを起動する。
外すと後続の`uv run`は`.python-version`の基準のバージョンを選び、同期済みの仮想環境をそのまま使う（uv 0.13.1で確認）。

```makefile
export UV_FROZEN := 1

# 仮想環境をロックファイルと基準のPythonバージョンへそろえる
sync:
	uv sync --all-groups --all-extras --python "$$(cat .python-version)"

# 開発環境のセットアップ
setup: sync
	uvx prek --config=.pre-commit-config.yaml install

# フォーマット + 軽量lint（開発時の手動実行用。自動修正あり）
format: sync
	env --unset=UV_PYTHON uvx --from pyfltr2 pyfltr fast

# 全チェック実行（これを通過すればコミット可能）
test: sync
	env --unset=UV_PYTHON uvx --from pyfltr2 pyfltr run

.PHONY: sync setup format test
```

dev依存にpyfltrを固定する運用では`UV_FROZEN`でlockfileを尊重しつつ、
同じ同期の後に`uv run pyfltr ...`を呼び出す形に置き換えることができる。
この形ではpyfltr本体を起動する`uv run`も`UV_PYTHON`を読むため、同じく`env --unset=UV_PYTHON`でバージョンの指定を外す。

```makefile
export UV_FROZEN := 1

help:
	@cat Makefile

# 仮想環境をロックファイルと基準のPythonバージョンへそろえる
sync:
	uv sync --all-groups --all-extras --python "$$(cat .python-version)"

# 開発環境のセットアップ
setup: sync
	uvx prek --config=.pre-commit-config.yaml install

# 依存パッケージとprekのhookを更新する（lintとテストはCIで判定する）
update:
	env --unset UV_FROZEN uv sync --upgrade --all-groups --all-extras
	uvx prek --config=.pre-commit-config.yaml autoupdate

# フォーマット + 軽量lint（開発時の手動実行用。自動修正あり）
format: sync
	env --unset=UV_PYTHON uv run pyfltr fast

# 全チェック実行（これを通過すればコミット可能）
test: sync
	env --unset=UV_PYTHON uv run pyfltr run

.PHONY: help sync setup update format test
```

`.python-version`を置かないプロジェクトでは、`sync`ターゲットから`--python`の指定を除く。
この場合は同期が`UV_PYTHON`などの指定に従ってバージョンを選ぶ。
`format`と`test`の`env --unset=UV_PYTHON`はそのまま残せ、後続の`uv run`は同期済みの仮想環境のバージョンを使い続ける（uv 0.13.1で確認）。

pre-commitのフックを導入済みの作業ツリーで`prek install`を実行すると、
既存のフックは`.git/hooks/pre-commit.legacy`へ退避され、以後のコミットではprekのフックと併せて実行される。
退避したフックはpre-commitを導入した環境を参照するため、その環境からpre-commitを外すとコミットのたびに失敗する。
移行時は`uvx prek --config=.pre-commit-config.yaml install --force`を1回実行し、退避したフックを除去する（prek 0.5.5で確認）。
`--force`は既存のフックを無条件に上書きするため、`setup`ターゲットへは含めない。

uv 0.12.3では、プロジェクト設定と利用者設定にあるmap型の`exclude-newer-package`がキー単位で合成される。
同じパッケージ名を両方へ記述した場合は、プロジェクト設定の値が優先される。
これはuv 0.12.3で実行して確認した結果であり、uv公式文書は辞書のキー単位での合成を明記していない。

利用者設定から追加されたキーも`uv.lock`の`[options]`へ記録される場合がある。
追跡する`uv.lock`の生成に必要なキーは、利用者設定へ依存させずプロジェクトの`[tool.uv]`へ全て列挙する。
上記の`project-package`と`release-tool`は例であるため、各プロジェクトで公開待機の対象外にするパッケージ名へ読み替える。

利用者設定を含まない環境でもロックを再現できることは、空の一時ディレクトリを指定して確認できる。

```bash
empty_xdg="$(mktemp -d)"
(
  env --unset UV_FROZEN XDG_CONFIG_HOME="$empty_xdg" uv lock --check
  lock_status=$?
  rmdir "$empty_xdg"
  exit "$lock_status"
)
```

この手作業による隔離チェックは、任意の時点でロックの再現性を診断するために使う。
後掲のCI例では、matrixの最小Pythonバージョンでワークフロー実行ごとに同じ条件を継続してチェックする。

### mise.toml

言語を問わず利用可能。

```toml
[tools]
# 既存のツール指定は残したまま追記する
uv = "latest"

[tasks.setup]
description = "開発環境のセットアップ"
run = [
  "...",
  "uvx prek --config=.pre-commit-config.yaml install",
]

[tasks.format]
description = "フォーマット + 軽量lint（開発時の手動実行用。自動修正あり）"
run = [
  "uvx --from pyfltr2 pyfltr fast",
]

[tasks.test]
description = "全チェック（pyfltr runがprekまたはpre-commitを内部で呼び出す）"
run = [
  "uvx --from pyfltr2 pyfltr run",
]

[tasks.ci]
description = "CI向け全チェック (差分検知で失敗)"
run = [
  "uvx --from pyfltr2 pyfltr ci",
]
```

ポイント:

- `setup`: 開発環境のセットアップ
- `format`: `pyfltr fast`（fix段→formatter段→軽量linter段 + 内部prek・pre-commit統合）を実行する
    - `prek-fast`と`pre-commit-fast`が既定値`true`のため、有効化しているprekまたはpre-commitのhookもこの1コマンドで実行される
- `test`: ローカル開発用
    - `pyfltr run`が有効なprekまたはpre-commitを内部で呼び出すため、1コマンドで全チェックが完結する
- `ci`: CI用
    - `pyfltr ci`はformatter差分も含めて失敗扱いにする

actionlintのようにインストールrootへ実行ファイル以外を展開するツールの配置設定は、
[推奨設定例（非Pythonプロジェクト）](recommended-nonpython.md)の「miseで配置を変えるツール設定」を参照。
インストール実体は同一マシンの全プロジェクトで共有されるため、言語を問わず同じ方針をとる。

actionlintでワークフロー内のシェルスクリプトも確かめる環境では、`[tools]`へ`shellcheck = "latest"`も宣言する。
actionlintは`run:`ステップのシェルスクリプトを、PATH上の`shellcheck`へ子プロセスとして渡して確かめる。
miseのshimをPATHへ加えた環境で宣言が無いと、`shellcheck`のshimがバージョン未設定のエラーで終わり、actionlintも失敗する（終了コード3）。
宣言すると、ShellCheckの指摘がactionlintの指摘として報告される。
この宣言はactionlintが使うコマンドを用意するもので、pyfltrの`shellcheck = true`（シェルスクリプトのファイルを
ShellCheckへ直接渡す独立したツール）を有効にするものではない。
両者は別に設定する。

```toml
[tools]
shellcheck = "latest"
```

## .markdownlint-cli2.yaml

markdownlint-cli2が読み込む設定ファイル。
`$schema`を指定してエディタ補完を有効化する。

```yaml
$schema: https://raw.githubusercontent.com/DavidAnson/markdownlint-cli2/v0.20.0/schema/markdownlint-cli2-config-schema.json
config:
  # 行幅上限は設けず、1文1行運用（writing-standards準拠）で可読性を確保する
  line-length: false
  # コードブロック内でタブ文字を許可(Makefileなど用)
  no-hard-tabs:
    code_blocks: false
```

## .textlintrc.yaml

textlintで技術文書向けの複数プリセットと誤用語チェックを併用する例。
対応する`textlint-packages`の設定例は本ページ後半の「textlint-packagesのカスタマイズ」節を参照。

文脈上明確な自然な書き言葉を保つため、次のいずれかに当たるルールは該当する辞書や閾値に限定して緩和する。
自動修正が原文の表記を書き換え、修正の往復を生むもの。
他のルールまたは文書側の規範と同一の観点を重複して扱うもの。
専門用語の複合語や技術文の記述量で機械的な閾値超過が頻発するもの。
文書側で採る記法や自然な表現を誤って検出するもの。

文脈ごとの判断材料として有用な指摘は、severityを`warning`へ下げて残せる。
textlintは警告だけの場合に終了コード0で終わり、pyfltrもtextlintを`succeeded`として扱ったうえで指摘を表示する。
AIが書いた日本語に出やすい語を検出する`preset-ai-words-ja`がこれに当たる。

```yaml
rules:
  preset-ja-technical-writing:
    # 読点を含む自然な列挙や条件の並記を保つため上限を緩和する
    max-ten:
      max: 5
    # 「操作を実行する」や名詞を並べた「〜を行う」を自然な書き言葉として保つ
    ja-no-redundant-expression:
      dictOptions:
        dict6:
          disabled: true
    # ラベル型見出し（"ポイント:", "例:" など）のため、文末句点の強制を無効化する
    ja-no-mixed-period: false
    # 技術文書における自然な助詞連結（「〜かどうかを検討するか」など）が頻出するため無効化する
    no-doubled-joshi: false
    # 全角丸括弧の閉じが改行をまたぐ書き方をfalse positiveとして誤検出するため無効化する
    no-unmatched-pair: false
    # 入れ子括弧の閉じ`））`連続をfalse positiveとして誤検出するため無効化する
    ja-no-successive-word: false
    # 引用文や詳細な技術説明で既定値超過が避けられないため緩和する。
    # 文長の抑制自体は冗長表現の抑止に寄与するため上限は残す
    sentence-length:
      max: 150
    # 専門用語の複合語で機械的な閾値超過が頻発し、回避に言い換えの手作業を要するため無効化する
    max-kanji-continuous-len: false
    # ドキュメントを常体（である調）で統一する方針のため
    no-mix-dearu-desumasu:
      preferInHeader: ""
      preferInBody: "である"
      preferInList: "である"
      strict: false
  preset-jtf-style:
    # no-mix-dearu-desumasuと同一の観点を重複検出するため無効化する
    "1.1.1.本文": false
    # 見出しの書き方は文書側の規範で扱うため無効化する
    "1.1.2.見出し": false
    "1.1.3.箇条書き":
      shouldUsePoint: false # 箇条書きは「。」をつけない
    # 和文の半角ピリオド・カンマ禁止ルール。`.gitignore`等のコード識別子の半角ピリオドを
    # 句点へ自動変換して破壊するため無効化する（lintは通過し検出できないため）
    "1.2.1.句点(。)と読点(、)": false
    "4.1.3.ピリオド(.)、カンマ(,)": false
    # 半角大かっこの全角自動変換がコード識別子・記法ラベルを破壊するため無効化する
    "4.3.2.大かっこ［］": false
    # 和文に隣接する半角丸かっこを全角へ自動変換し、表記の修正往復が頻発するため無効化する
    "4.3.1.丸かっこ（）": false
    # 改行折り返し時に全角括弧の前後スペースをfalse positiveとして誤検出するため無効化する
    "3.3.かっこ類と隣接する文字の間のスペースの有無": false
    # コロン終端のラベル記法を多用するため無効化する
    "4.2.7.コロン(：)": false
  ja-no-abusage: true
  preset-ai-words-ja:
    # 言い換えの適否は文脈ごとに書き手が判断するため、検査を止めない警告として扱う
    no-ai-words:
      severity: warning
    # プリセットの説明と異なりpresetの有効化だけで動作し、severityを明示しないとerrorのまま残る
    no-short-topic-comma:
      severity: warning
```

## textlint-packagesのカスタマイズ

追加のtextlintプリセットを使う場合は`textlint-packages`にパッケージ名を列挙する
（pnpx / npx起動時に`--package` / `-p`として展開される）。

```toml
[tool.pyfltr]
textlint-packages = [
    "textlint-rule-preset-ja-technical-writing",
    "textlint-rule-preset-jtf-style",
    "textlint-rule-ja-no-abusage",
    "textlint-rule-preset-ai-words-ja",
]
```

共通のコマンドライン引数を追加したい場合は `textlint-args` を使う。
lint専用のオプション（`--format=compact` など）は `textlint-lint-args` に分離する。

```toml
[tool.pyfltr]
textlint-args = []
textlint-lint-args = ["--format", "compact"]
```

lint専用の引数を分離できるようになる前の設定（`textlint-args = ["--format", "compact", ...]`）を引き継いでもクラッシュしない。
pyfltrはfix段の起動コマンドから`--format`ペアを自動除去するため。
ただし新規設定では`textlint-lint-args`に書くことを推奨する。

lint段を高速化するために`textlint-args`へ`--cache`を設定してよい。
pyfltrはfix段の起動コマンドへ`--no-cache`を加えるため、自動修正ではtextlintのキャッシュを使わない。

## 呼び出し方の使い分け {#calling-style}

状況に応じて`pyfltr`の呼び出し方を以下のいずれかから選ぶ。
コンテナ外では次のいずれかをプロジェクト判断で選択する。
「キャッシュ済みのバージョンを使う」（`uvx --from pyfltr2 pyfltr ...`）、「常に最新バージョンを使う」（`uvx --from pyfltr2@latest pyfltr ...`）、
「dev依存にバージョンを固定する」（`uv run pyfltr ...`）の3つである。

| 状況 | 呼び出し方 | 補足 |
| --- | --- | --- |
| 公式Dockerイメージ内（CI推奨構成） | `pyfltr ...` | イメージ同梱の本体を直接呼ぶ。uvキャッシュ経由の解決を経由しない |
| コンテナ外・キャッシュ済みのバージョンを使う | `uvx --from pyfltr2 pyfltr ...` | `uv tool install`で導入済みの版があればそれを使い、無ければ初回に解決した版のキャッシュを再利用する。ローカル開発で使用 |
| コンテナ外・常に最新バージョンを使う | `uvx --from pyfltr2@latest pyfltr ...` | 毎回キャッシュをリフレッシュして最新を解決する。軽量CIで使用 |
| コンテナ外・dev依存に固定する | `uv run pyfltr ...` | `uv add --dev "pyfltr2[python]"`済みのプロジェクトで使う。`UV_FROZEN`との併用が有効 |

## CI

### 検証と公開の分担 {#ci-release-design}

まず、安定ブランチの更新前にも全体CIの成功を必須にするか、配布前に必須とするだけでよいかを決める。
どちらの方式でも、変更担当者は統合前に変更箇所・利用側・競合解消に関係するテストとlint、CIの対象外のチェックを行う。
CIは統合後の変更群を対象に、変更間の干渉や対応環境での互換性を確かめる。
公開担当者は配布前に、公開する候補の内容やインストール後の動作をリリース工程で確かめる。

- **pyfltr**: 担当者は関連検証を済ませた変更群を`master`へ直接pushし、push後に全体CIが実行される。
  CIはPRでも動くが、直接pushでは`master`の更新前に全体CIの成功を要求しない。
  公開担当者が必要に応じて起動するリリースworkflowは、対象SHAのCI成功を確認する。
  その後、候補のwheelとsdistを独立環境で確かめてから、同じ配布物を公開する。
  安定ブランチの一時的なCI失敗を許容し、配布前の確認で必要な品質を満たす場合に向く。
  統合用ブランチの同期やリリースPRの操作が不要になる。
- **dotfiles**: 作業レーンを`develop`へ集約し、push時の全体CIと`master`向けリリースPRの必須チェックを経てマージする。
  共通チェックは`develop`のpush側が担い、リリースPRではstatuslineのバージョン番号とタグも確認する。
  安定ブランチを更新する前にCIの成功が必要な場合に向くが、PRとブランチ同期の操作が増える。
  マージ後も`master`でCIを実行し、その成功を契機に、対象の変更があればstatuslineのLinux・Windows向け配布物を公開する。

必要な品質を維持できる範囲で、現状維持と次の案を比べる。

1. **削除**: 同じ内容・環境・範囲を調べるチェックが重なっていれば、必要な確認を残して片方を外す。
2. **集約**: レーンごとに同じ横断テスト全量を実行しているなら、レーンでは関連検証を残し、全量は統合後にまとめて実行する。
3. **再利用**: 検証対象の内容、実行環境、確認する範囲が一致し、信頼できる実行で必要な全ジョブが成功した場合だけ、結果を使い回す。
   スキップや欠落は成功とみなさず、条件がそろわなければチェックを実行する。

同じ変更群・品質条件で、最初の1件ではなく全件の公開までの時間、runnerの合計実行時間、人の操作、移行と保守の費用を比べる。
時間や費用を測る場合は変更群と実行条件をそろえ、未実施の案は見込みとして区別する。
たとえば横断テストの重複をなくせばrunnerの実行量は減る見込みだが、統合後の待ちも含めて公開が早まるかは別に確かめる。
ブランチ名や起動イベントを変えたり、同じチェックを別の段階へ移したりするだけでは、実行する仕事は減らない。

### 配布物の来歴証明 {#artifact-attestations}

公開リポジトリから配布するGitHub Releaseの添付ファイル、PyPIのwheelとsdist、コンテナイメージには、
[GitHubの署名付き来歴証明](https://github.com/actions/attest)を付ける。
利用者は配布物の内容が証明と一致することに加え、どのワークフローが署名し、どのコミットをソースとして記録したかを検証できる。
非公開リポジトリはGitHub Enterprise Cloudが必要なため、ここでの推奨の対象外とする。

1. 配布物の公開方法ごとに、ビルド元のコミットと証明に記録されるコミットの関係を決める。
   通常のリリースでは、ワークフロー起動時の`github.sha`をチェックアウトし、そのコミットをリリースタグで指す。
   手動起動や再利用ワークフローでも、起動時のソースと実際にビルドしたソースの関係を確認する。
   証明のソースコミットがタグと異なりうる場合は、どのコミットが記録されるかを案内する。
2. `actions/attest`で証明を作成するジョブに限って`id-token: write`と`attestations: write`を付与する。
   GHCRにイメージと証明を公開するジョブは、さらに`packages: write`を指定する。
   再利用ワークフローに公開を任せる場合は、呼び出し元のジョブにも同じ権限を宣言する。
3. ファイルをビルドして公開に必要なチェックを済ませたら、`subject-path`で証明を付けて公開する。
   既存Releaseへの補完・再添付、手動起動、失敗後の再試行にも適用する。
   再実行で既存の添付ファイルを維持する場合は、そのファイルの証明を検証する。
4. コンテナイメージはpush直後に、タグを含まないイメージ名を`subject-name`、pushで確定したdigestを`subject-digest`に渡す。
   `push-to-registry: true`で証明もレジストリに登録する。
   ストレージレコード（イメージの公開先などを記録するGitHub上のメタデータ）は、組織が所有するリポジトリでのみ作成できる。
   レコードを作成するジョブには`artifact-metadata: write`を付与する。
   個人が所有するリポジトリでは`create-storage-record: false`を指定し、証明だけを登録する。
   バージョンタグと`latest`が同じdigestを指す場合は1回だけ署名する。
   BuildKitが付与する未署名の来歴メタデータは残し、署名付き証明を追加する。
   証明に失敗したらワークフローを失敗させ、配備などの後続処理へ進めない。
5. Release本文の先頭に変更内容を置く。
   末尾には見出しを付けず、利用者向け文書の検証手順と証明一覧（`https://github.com/OWNER/REPO/attestations`）へのリンクを1行にまとめる。
   配備したイメージのdigestなど、リリースごとに決まり文書にあらかじめ書けない値だけは、末尾にもう1行加えてよい。
   検証手順は利用者向け文書の1か所にまとめる。
   GitHub CLIの認証方法（`gh auth login`または`GH_TOKEN`）と、証明のソースコミットと公開タグの関係を載せる。
   検証コマンドは、`gh attestation verify`に`--repo OWNER/REPO`と`--signer-workflow OWNER/REPO/.github/workflows/sign.yml`を指定した形で載せる。
   再利用ワークフローが署名した場合は、そのワークフローを指定する。
   イメージの案内には`oci://`で始まるバージョンタグを使い、公開後の検収では実際にpushしたdigestと期待するコミット（`--source-digest`）を指定する。
   既存Releaseを補完する際にも案内がなければ加え、過去に公開した他のバージョンのReleaseは書き換えない。

PyPIへ公開する場合は、[Trusted Publishing](https://docs.astral.sh/uv/guides/integration/github/#publishing-to-pypi)を使う。
PyPIに登録したGitHub Actionsのenvironmentと`id-token: write`を公開ジョブに設定する。
GitHubの来歴証明に加え、`astral-sh/attest-action`で公開前のチェックを通過したwheelとsdistのPEP 740証明を生成する。
`uv publish`は`dist/`に生成された`*.publish.attestation`を配布物と同時にアップロードする。

### GitHub Actionsの設定例

GitHub Actionsでpyfltrを実行する構成の例。
リリース時に発行する公式Dockerイメージ`ghcr.io/ak110/pyfltr`を`container:`として利用する形が標準的。
`uv` / `pnpm` / `mise` / `hadolint` / `pinact` / `shellcheck`等が同梱されているため、
セットアップステップを毎回実行する必要がない。
キャッシュディレクトリは`/cache`配下にまとめて配置済み（`uv`は`/cache/uv`、`pnpm`は`/cache/pnpm`、`mise`は`/cache/mise`）。

Dockerイメージにpyfltr本体を同梱しているため、CI内では`pyfltr`を直接呼び出す。
`uvx --from pyfltr2 pyfltr`を使うとコンテナ起動ごとにuvキャッシュ経由のツール解決が実行され、コンテナ同梱のバージョンを使う利点が薄れるため。

```yaml
jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.12", "3.13", "3.14", "3.15"]
    container:
      image: ghcr.io/ak110/pyfltr:latest
    defaults:
      run:
        shell: bash
    env:
      UV_PYTHON: ${{ matrix.python-version }}
    steps:
      - uses: actions/checkout@v7

      - name: 利用者設定に依存しないロック検証
        if: ${{ matrix.python-version == '3.12' }}
        run: |
          set -euo pipefail
          config_dir="$(mktemp -d)"
          trap 'rmdir "$config_dir"' EXIT
          # UV_FROZENではlockfileの最新性を検査しないため、この検査だけ解除する。
          env --unset=UV_FROZEN XDG_CONFIG_HOME="$config_dir" uv lock --check

      - name: イメージ同梱のpyfltrのバージョン
        id: image
        run: |
          set -euo pipefail
          # pyfltrのバージョン表示を標準エラーへ書くイメージにも対応するため、両方を受け取る。
          version="$(pyfltr --version 2>&1 | sed -n 's/^pyfltr //p')"
          test -n "$version"
          echo "pyfltr-version=${version}" >> "$GITHUB_OUTPUT"

      - name: Restore /cache/mise
        id: mise-cache
        uses: actions/cache/restore@v6
        with:
          path: /cache/mise
          key: pyfltr-mise-${{ runner.os }}-${{ steps.image.outputs.pyfltr-version }}-${{ hashFiles('pyproject.toml', 'mise.toml') }}

      # 静的解析は基準とする1つのバージョンだけで実行し、他のバージョンはpytestで実行時互換性だけを検証する。
      - name: Run pyfltr（全検査）
        if: ${{ matrix.python-version == '3.15' }}
        run: pyfltr ci --output-format=github-annotations

      - name: Run pyfltr（pytestのみ）
        if: ${{ matrix.python-version != '3.15' }}
        run: pyfltr ci --commands=pytest --output-format=github-annotations

      - name: Save /cache/mise
        if: ${{ matrix.python-version == '3.15' && steps.mise-cache.outputs.cache-hit != 'true' }}
        uses: actions/cache/save@v6
        with:
          path: /cache/mise
          key: ${{ steps.mise-cache.outputs.cache-primary-key }}
```

ポイント。

- `image: ghcr.io/ak110/pyfltr:latest`: `vX.Y.Z`タグも併発行されるため、再現性を重視する場合は固定タグを指定する
    - イメージには`UV_FROZEN=1`と、uvの`exclude-newer = "1 day"`・pnpmの`minimum-release-age 1440`が事前設定されているため、
    CIワークフロー側で同じ環境変数や設定を再指定する必要はない
    - `container:`のジョブでは`HOME`が`/github/home`へ上書きされるため、
      イメージは利用者設定の読込先を`XDG_CONFIG_HOME=/home/pyfltr/.config`で固定している。
      この固定を含まないv3.33.2以前のイメージでは、`container:`のジョブでuvとpnpmの公開待機の設定が読まれない。
      v3.33.3以降へ更新するのが望ましい。
      固定タグでv3.33.2以前を使い続ける場合は、ジョブの`env`へ`XDG_CONFIG_HOME: /home/pyfltr/.config`を指定する。
      `UV_EXCLUDE_NEWER`などの環境変数で値を与えると、プロジェクト側で設定した公開待機より優先されるため避ける
    - ジョブで`XDG_CONFIG_HOME`を別の値へ変えると、uvとpnpmはイメージの公開待機の設定を読まない。
      gitのXDG側の設定（`git/config`）やpyfltrの利用者設定も`/home/pyfltr/.config`配下から読むため、
      前段のstepが`$HOME/.config`へ置いたこれらの設定は読まれない（`~/.gitconfig`は従来どおり読まれる）
    - 依存同期では`UV_FROZEN=1`を維持し、ロックの最新性を調べる追加ステップの`uv`子プロセスだけで解除する
- `defaults.run.shell: bash`: GitHub Actionsの`container:`既定シェルは`sh`であり、
  既存ワークフローで多用される`set -euo pipefail`等のbash前提の記述を通すために指定する
- `UV_PYTHON`: `uv run`が必要なCPythonをロックファイルとmatrix値に従って自動取得する
    - `actions/setup-python`は不要
    - 単一バージョンで十分な場合は`strategy.matrix`と`UV_PYTHON`を省ける
- キャッシュ: ジョブがイメージ同梱分に加えて書き込むサブディレクトリだけを、内容を決める入力のハッシュをキーにして保存する
    - イメージは`/cache`配下に同梱分（数百MB単位）を持つため、`/cache`全体を保存するとジョブのたびに同梱分を圧縮・保存し直す
    - キャッシュなしでジョブを実行したときの`/cache`配下の増分（`du -s /cache/*`の差）を測り、
      増分の再取得が復元より遅いサブディレクトリだけを対象に選ぶ。
      例は`pyfltr ci`がツールを導入する`/cache/mise`を対象にする。
      PyPIやnpmから取得する依存（`/cache/uv`・`/cache/pnpm`）は短時間で再取得でき、同梱分も大きいため対象外にしている
    - `key`は対象の内容を決める入力（イメージ同梱のpyfltrのバージョン、`pyproject.toml`・`mise.toml`・ロックファイルなど）で構成し、
      `github.run_id`のような実行ごとの値を含めない。
      主キーが完全一致した実行では保存を省くため、入力が変わらない実行で保存処理が起きない
    - `restore-keys`による前方一致の復元は使わない。
      古い内容を引き継ぐと、uv・pnpm・miseの内容アドレス型のストアに
      不要になったバージョンが累積し続けるためである。
      入力が変わった実行は空の状態から作り直して保存する
    - 対象のサブディレクトリはイメージ同梱分も含む。
      イメージのバージョンをキーへ含めることで、
      イメージを更新した後の実行は新しいキーで同梱の新しいツールから作り直し、復元が同梱ツールを古いバージョンで上書きしない
    - 内容がPythonのバージョンに依存しないため、復元を`actions/cache/restore`、保存を`actions/cache/save`に分け、
      全チェックを担う1つのバージョンのジョブだけが保存する。
      同じキーを複数のジョブが同時に保存しようとする競合を避けるためである
    - イメージには`zstd`を同梱しており、`actions/cache`はzstdで圧縮・展開する
- `pyfltr ci`: イメージ同梱のpyfltrをそのまま使う
    - uvキャッシュを介した解決を毎回経由せず、コンテナビルド時に確定したバージョンで実行できる
    - 特定バージョンに固定したい場合は`image:`のタグ（`vX.Y.Z`）で揃える
- 基準のバージョンだけの全チェック: 静的解析（型チェック・pylint・文書チェックなど）はPythonのバージョンにより結果が変わり得るが、
  対応バージョンごとに重複実行すると所要時間がバージョン数に比例して増える。
  利用比重が最も高い最新の安定リリースだけで`pyfltr ci`を実行し、
  他のバージョンは`--commands=pytest`で実行時互換性だけを検証する
    - `tokenize`・`ast`などPythonのバージョンで解析結果が変わる標準ライブラリを使うプロジェクトでは、
      pytestを全対応バージョンで実行してバージョン間の差を検出する
    - 対応バージョンを追加・変更する場合は、全チェックを担うバージョンが1つだけになるよう両ステップの`if`を更新する
    - 全対応バージョンで静的解析まで実行する場合は、pytestのみのステップを削除し、
      全チェックステップの`if`を外す
- `--output-format=github-annotations`: `::error file=...` / `::warning file=...`形式の行を標準出力へ出力する
    - プル要求の該当ファイル行にコメントとして表示される
- GitHub Actionsのピン留め: `preset = "latest"`で有効になる`pinact`が、`pyfltr ci`の中で`uses:`のピン留めを確かめる
    - `pinact run --check`をworkflowの独立したstepとして置かない。
      `pyfltr run`・`pyfltr fast`もpush前に同じ内容を確かめるため、ピン留めしていない`uses:`をpush前に見つけられる
    - 本ページの設定例は読みやすさのため`uses:`をタグで書いている。
      そのまま写すと`pinact`が失敗するため、写した後に`pinact run`を実行してSHAへピン留めする

### 失敗時のログ保存（任意）

CIログのみでは失敗原因を特定できない場合（手元で再現しづらい環境固有の失敗等）に備え、
実行アーカイブを失敗時のジョブ成果物として保存する構成を追加できる。

````yaml
    env:
      UV_PYTHON: ${{ matrix.python-version }}
      PYFLTR_CACHE_DIR: /tmp/pyfltr-ci-archive
    steps:
      # pyfltrを実行するステップは前掲の構成のまま

      - name: 失敗時に実行アーカイブを保存
        if: failure()
        uses: actions/upload-artifact@v7
        with:
          name: pyfltr-archive-${{ runner.os }}-py${{ matrix.python-version }}
          path: ${{ env.PYFLTR_CACHE_DIR }}/runs
          retention-days: 7
````

`PYFLTR_CACHE_DIR`を明示するのは、既定の保存先（`platformdirs.user_cache_dir`）が
`container:`ジョブでは`$HOME`上書きの影響を受け不安定になり得るため。
依存キャッシュ
（`/cache`配下）とは別パスを選び、アーカイブが依存キャッシュへ混入しないようにする。
保存先をジョブの`env`へ置くのはpyfltrを実行するステップがバージョンごとに分かれても保存先の指定を1箇所に保つためである。

### 追加のシステムパッケージが必要な場合

公式Dockerイメージの既定ユーザーは非root（sudo無し）のため、`apt`でシステムパッケージを追加するには
`container.options`で`--user root`を指定する。
ただし`--user root`実行時はcheckoutステップが用意したワークスペースの所有者と、コンテナ実行ユーザー（root）が一致しない。
この不一致により`pre-commit`等の`git`操作が`dubious ownership`で停止する。
`git config --global --add safe.directory`で対象ワークスペースを信頼対象に追加して回避する。
PDFを画像化する`pdf2image`が必要とする`poppler-utils`の導入と`safe.directory`設定を含めた例を次に示す。

```yaml
    container:
      image: ghcr.io/ak110/pyfltr:latest
      options: --user root
    steps:
      - uses: actions/checkout@v7
      - name: safe.directory の設定
        run: git config --global --add safe.directory "$GITHUB_WORKSPACE"
      - name: システムパッケージ導入
        run: |
          apt-get update
          apt-get install -y --no-install-recommends poppler-utils
```

### Dockerイメージを使わない場合（setup-uv方式）

自前runner制約等でDockerイメージを使用できない場合は、`astral-sh/setup-uv`でuvを導入し、Node.js / pnpmを別途セットアップする。
`UV_FROZEN`・`PYTHONDEVMODE`等の環境変数や`pnpm config set minimum-release-age 1440`は
ワークフロー側で個別指定が必要となる（Dockerイメージでは事前設定済み）。

```yaml
env:
  PYTHONDEVMODE: "1"
  UV_FROZEN: "1"
  # uvxはプロジェクトの[tool.uv]を読まないため、公開待機を環境変数で指定する
  UV_EXCLUDE_NEWER: "1 day"

jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.12", "3.13", "3.14", "3.15"]
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v10
        with:
          python-version: ${{ matrix.python-version }}
          enable-cache: false
      - uses: actions/setup-node@v7
        with:
          node-version: "lts/*"
      - uses: pnpm/action-setup@v6
        with:
          version: latest
      - run: pnpm config set minimum-release-age 1440 --global
      # bin-runnerの既定（mise）で起動するツールを導入する
      - uses: jdx/mise-action@v5
      - if: ${{ matrix.python-version == '3.15' }}
        run: uvx --from pyfltr2 pyfltr ci --output-format=github-annotations
      - if: ${{ matrix.python-version != '3.15' }}
        run: uvx --from pyfltr2 pyfltr ci --commands=pytest --output-format=github-annotations
```

依存が全てwheelで配布されていれば、uvのキャッシュは使わない。
GitHubが提供するrunnerでは、キャッシュの復元より取り直しの方が短く済むことが多い。
ソースからビルドする依存がある場合は、`enable-cache: true`とし、最後のステップに`uv cache prune --ci`を加える。
ビルド済みの結果だけがキャッシュに残り、次の実行でビルドを省ける。
PyPIからの取得が遅い自前runnerでは、`enable-cache: true`とし、`uv cache prune --ci`は加えずにwheelもキャッシュに残す。

### コンテナ実行とホスト実行を比べる場合

標準はDockerイメージを使うコンテナ実行とする。
ホスト実行（前節のsetup-uv方式）はコンテナの初期化を省ける代わりに、セットアップのstepと設定をワークフロー側で保つ。
切り替えを検討する場合は、同じチェックが成功することを前提に次の条件で比べる。

- チェックの対象をそろえる: 同じソース・ロックファイル・`pyfltr ci`の対象ツールで比べ、両方式で全ツールの成功を確かめる。
  実行環境に依存するテストは方式によって結果が変わることがあり、失敗した方式は所要時間が短くても採らない
- 公開待機を弱めない: uvの`exclude-newer`とpnpmの`minimum-release-age`が、両方式のジョブで実際に起動するコマンドで同じ値のまま有効であることを確かめる。
  ユーザー単位の設定ファイルは`HOME`の位置で読込先が変わり、GitHub Actionsは`container:`のジョブで`HOME`をイメージの既定と別の場所へ設定する。
  イメージやrunnerへ設定ファイルを置いただけでは有効である根拠にならない
- 実行条件をそろえる: 同じpushで両方式を実行し、runnerの種類をそろえ、各方式の通常のキャッシュ構成を記録する。
  待ち行列の時間を除き、準備（コンテナの初期化またはセットアップのstep）・チェック・ジョブ全体の時間と成否を分けて比べる
- 結果の適用範囲を限る: 所要時間はrunnerの負荷やキャッシュの状態で変動するため、複数回の試行で確かめる。
  準備時間の差はジョブ全体に占める割合がチェックの所要時間で変わるため、軽いジョブの比較結果を重いジョブへ当てはめない
- 保守の費用も含める: ホスト実行ではイメージが担う設定とツールの導入をワークフローごとに保つ

### PRの差分ファイルのみを対象にする

PR（プルリクエスト）で変更したファイルだけを対象に実行する場合は`--changed-since`を使う。
ベースブランチとの差分ファイルのみにチェック対象を限定し、大規模リポジトリでの実行時間を短縮できる。

```yaml
      - uses: actions/checkout@v7
        with:
          # 既定の単一コミット取得ではorigin/mainのリモート追跡refを生成しないため全履歴を取得する
          fetch-depth: 0

      - name: Test with pyfltr (changed files only)
        run: uvx --from pyfltr2 pyfltr ci --changed-since=origin/main --output-format=github-annotations
```

`--changed-since=origin/main`は`origin/main`からの差分ファイルに限定して実行する。
対象は`git diff --name-only`が返すコミット差分・trackedファイルの作業ツリー差分・staged差分の和集合となり、
untrackedの新規ファイルは対象外。
gitが不在またはrefが解決できない場合は警告を出力して全体実行へフォールバックする。

`actions/checkout`の既定は`fetch-depth: 1`で、リモート追跡refはトリガーとなったref分だけを生成する。
pull_requestイベントでは`refs/remotes/pull/`配下だけを生成し`origin/main`が存在しないため、
`fetch-depth: 0`を指定しないと差分の基準refを解決できない。
この場合もジョブは失敗せず全体実行へフォールバックするため、短縮効果が失われた状態に気付きにくい。

### GitLab CIでMerge Requestへ表示する

GitLab CIでは`--output-format=code-quality`でCode Climate JSON issue形式のサブセットを出力する。
これを`artifacts:reports:codequality`としてアップロードするとMerge Request画面のCode Quality widgetに反映される。
MR diffインライン表示はUltimate tier限定。

```yaml
stages:
  - lint

pyfltr:
  stage: lint
  image: ghcr.io/astral-sh/uv:python3.13-bookworm
  variables:
    PYTHONDEVMODE: "1"
    UV_FROZEN: "1"
  script:
    - uvx --from pyfltr2 pyfltr ci --output-format=code-quality --output-file=code-quality-report.json --pytest-args=--junitxml=$CI_PROJECT_DIR/pytest-report.xml
  artifacts:
    when: always
    reports:
      codequality: code-quality-report.json
      junit: pytest-report.xml
```

ポイント。

- `--output-format=code-quality`: Code Climate JSON issue形式の配列を出力する
    - `--output-file`を指定するとstdoutには従来の`text`整形出力が並行して出るため、ジョブログで進捗を確認できる
- `artifacts:reports:codequality`: 生成したJSONファイルをGitLabに取り込む
    - Merge Request画面のCode Quality widget（全tier）とMR diffインライン表示（Ultimate tier）に反映される
- `--pytest-args=--junitxml=...`: pytestの結果をJUnit形式のXMLファイルへ出力させる
    - `--pytest-args`の値は`pyproject.toml`の`pytest-args`の後ろへ追加されるため、手元の実行を変えずにCIだけで結果ファイルを出力できる
    - 値が`--`で始まるため、オプション名と値を`=`でつなぐ
    - 出力先を`$CI_PROJECT_DIR`起点の絶対パスにし、pytestの作業ディレクトリによらず`artifacts`の指定と同じ場所へ出力する
- `artifacts:reports:junit`: JUnit形式のXMLファイルをGitLabに取り込む
    - Merge Requestとpipelineのテストレポートに、個々のテストの合否が表示される
    - pytestが実行されなかった回は結果ファイルが無く、ジョブログに`no matching files`の警告が出る。
      ジョブの成否は変わらない
- `when: always`: ジョブが失敗してもアーティファクトを残す指定
    - lintエラーで`exit 1`したときもレポートを取り込めるようにする
- `image: ghcr.io/astral-sh/uv:python3.13-bookworm`: Node.js・pnpm・miseのいずれも含まないため、
  Python以外のツールの扱いに注意する
    - `textlint`・`markdownlint`は言語カテゴリに属さず、`preset`を指定すると有効になる
    - `js-runner`の既定値`pnpx`は論理設定値であり、PATH上の`pnpm`を使う`pnpm dlx`形式へ解決される
    - Markdownを含むリポジトリでは`pnpm`が見つからず、textlintは終了コード127の`failed`となる
    （解決失敗ではないため`{command}-severity = "warning"`で警告へ格下げできる）
    - このイメージはmiseも含まないため、初期状態で有効な`lychee`はbin-runnerでの解決に失敗し
    `resolution_failed`となる。
      解決失敗は`{command}-severity`による格下げの対象外のため、
    `markdownlint`・`textlint`を`false`にしてもジョブは`exit 1`のままとなる
    - `before_script`でNode.js・pnpm・miseを導入するか、`lychee`を含む該当ツールを`false`に設定する

---

Python以外のプロジェクトでの推奨設定例については[推奨設定例（非Pythonプロジェクト）](recommended-nonpython.md)を参照。

### 形式検証の記録

形式検証の対象を変更したときに古い記録のまま変更が通るのを防ぐには、
[形式検証の記録を追従させる](usage.md#verification-sync)を参照する。
