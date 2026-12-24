# アーキテクチャ概要

pyfltrの実装構造と主要な設計判断をまとめる。
本ページは保守・拡張に携わる開発者向け。
利用者向けの機能解説は[CLIコマンド](../guide/usage.md)・[設定項目](../guide/configuration.md)を参照する。

## 実行パイプライン

`pyfltr.cli.pipeline.run_pipeline()`がCLI/MCPの双方から呼び出される最上位エントリ。
CLIはプロセスのcwd、MCPは`start_cwd`引数で明示したディレクトリを実行起点として渡す。
TUI/非TUIの分岐はこの関数の内側で行い、パイプライン共通の前処理（ファイル展開・`--only-failed`フィルタリング・
アーカイブ初期化など）はTUI起動より前に集約する。

実行ステージは次の3段で構成する。

1. fixステージ: `{command}-fix-args`が定義された有効なlinterを順次`--fix`付きで実行する（`ci`サブコマンドは無効）
2. formatterステージ: `ruff-format`・`prettier`等のformatterを直列実行する
3. linter/testerステージ: 残りのlinter/testerを並列実行する

各ステージの結果は`CommandResult`に集約され、ステージ完了ごとに`archive_hook`へ渡される。
ステージ間の中断（`--fail-fast`時の打ち切りなど）は`stage_runner`の共通ヘルパーで吸収する。

fixステージの結果は同じツールの通常ステージと重複するため、成功時は最終結果へ含めず保存だけを行う。
fixステージが失敗した場合は、同じツールの通常ステージの結果（成功・スキップを含む）へ失敗と出力を統合した1件を
最終結果とし、表示・終了コード・`retry_command`・アーカイブへ同じ結果を渡す。
`--fail-fast`で停止する場合もfixステージの失敗を記録し、同じツールのスキップ結果を重ねない。
通常ステージの成功でfixステージの失敗が消えると、修正処理の失敗が利用者へ届かないためである。

## 層順とサブパッケージの責務 {#modules}

依存は次の下位から上位への7層に整理する。
同じ層または下位だけをimportし、
関数内と`TYPE_CHECKING`内のimportにも同じ規則を適用する。
サブパッケージは10個で、`command/two_step/`はコマンド実行の内部構成である。

| 層 | 配置 | 責務 |
| --- | --- | --- |
| 汎用 | `text/`・`colloquial/`・`parsing/`・`tool_defs/`とトップレベルモジュール | フェンス走査・口語表現の検出・診断解析、`tool_types.py`の型・`tool_defs/`の登録・`tools.py`の導出定義、`diagnostics.py`の型、`rule_urls.py`のURL生成、パス・警告・実行オプション、`user_cache.py`のキャッシュルート解決、`file_lock.py`のプロセス間ロック |
| 設定 | `config/` | 読込・統合・検証・編集・選択・プリセット。組込みツールの値は`tools.py`から導出する |
| コマンド実行 | `command/` | 実行要求・振り分け・プロセス管理・runner解決・対象選定、`executor.py`と`stage_runner.py`の実行制御、`execution_slot.py`の実行枠、キャッシュ判定 |
| 出力 | `output/` | text・JSONL・SARIF・GitHub Annotations・GitLab Code Quality・TUI、診断表示・logger設定 |
| 保存 | `state/` | アーカイブとキャッシュの永続化・読取、run_id解決と再実行情報 |
| 検索と置換 | `grep_/` | 対象解決・走査・置換・履歴・適応的出力 |
| CLIとMCP | `cli/` | 公開入力の解析、パイプライン、サブコマンド表示、出力形式選択、MCP接続 |

`command`はキャッシュストア等をProtocolやコールバックで受け取り、`state`と`output`へ依存しない。
`output`と`state`は実行結果の`command/core_.py`を参照する。
`command/only_failed.py`の`ToolTargets`は保存診断から渡された対象を解決し、
保存メタやdiagnosticsの読取は`state/only_failed.py`が担う。

`__init__.py`ではre-exportせず、具体モジュールから直接importする。
Pythonモジュールパスは、公開を明記したものを除いてCLIツールの内部実装として扱う。
内部モジュールを移すときは利用側も合わせて直す。
公開したモジュールには実行枠のAPIと、利用ガイドに記載した`pyfltr.verification_sync.parse_frontmatter`および`pyfltr.verification_sync.matches_path`がある。
`tests/integration/layers_test.py`が全PythonファイルのASTから逆方向のimportを検出する。

```mermaid
flowchart LR
    cli[CLI・MCP] --> grep[検索・置換]
    grep --> state[保存]
    state --> output[出力]
    output --> command[コマンド実行]
    command --> config[設定]
    config --> common[汎用]
```

図は層の許容順序を示す。
隣接層を経由する必要はなく、任意の下位を参照できる。

### 必須依存は最小化

本体へ同梱する各チェックツールを除き、基盤の必須依存は次の役割に限定する。

- 骨組み: `textual`（TUI）・`natsort`（自然順ソート）・`pyyaml`（pre-commit・prek設定）
- run_id生成: `python-ulid`
- MCP同梱: `mcp`・`platformdirs`
- プロセス判定: `psutil`（`git commit`経由起動を親系列で検出し、formatterの修正がワークツリーには書き込まれる一方でindexには反映されない状態、すなわちMM状態の案内を出力する用途）

`mcp`を本体必須に含めるのはサーバー同梱体験（`pyfltr mcp`が即座に起動できる）を保つため。
pre-commitとprekは同じ設定形式を使う代替実行系である。
既存環境との互換性を保ちつつ高速な実行系を選択できるよう、双方を本体へ同梱する。

汎用処理を同じ作者のユーティリティ集pytilpackへ寄せる案は採用しない。
置き換えられる処理は、実行アーカイブの原子的なJSON書き込み（`state/archive.py`）と、
世代削除時のサイズ計測・削除（`state/retention.py`）に限られる。
サイズ計測と削除には挙動差もある。
pytilpackの`ad19b5a`では、`pathlib.get_size`が読めないディレクトリに警告とトレースバックを出し、
`pathlib.rmtree`がディレクトリへのシンボリックリンクに対して`ignore_errors=True`でも`NotADirectoryError`を送出した。
pyfltrはどちらもメッセージを出さず続行する。

pytilpackは開発依存に`pyfltr[python]`を持ち、hatch-vcsでGitタグからバージョンを決める。
uv 0.13.7による同構成の一時プロジェクトでの確認では、開発依存が自プロジェクトへ依存する構成は、
バージョンを静的に記述すると解決できたが、Gitタグから決める場合はタグとバージョンの条件が揃っていても`uv lock`が失敗した。
pyfltrがpytilpackへ依存すると、pytilpack側で新しいpyfltrを選べなくなる。
ファイルロック・パスの比較・Markdownのフェンス処理・PATHの重複排除はpyfltrの仕様と結び付いている。
これらを移すと、不具合の是正と待ち合わせが2つのリポジトリにまたがるため対象にしない。
pytilpackがバージョンを静的に管理するか開発依存からpyfltrを外し、かつ寄せる価値のある汎用処理が増えた場合に再検討する。

### モジュール分割の方針

retry系ヘルパー・`--only-failed`フィルター・パス正規化・TUI/CLI共通ヘルパーは専用モジュールへ分離し、
各ファイルの肥大化を抑える。
`run_pipeline()`本体は`cli/pipeline.py`に集約し、argparse構築は`cli/parser.py`に、
エントリポイントとdispatchは`cli/main.py`に置く。
対象の準備とpytest固有の規則は`cli/pipeline_targets.py`、保存の初期化とフックは`cli/run_storage.py`が担う。
MCPツール本体は`cli/mcp_run_tools.py`・`cli/mcp_runs_tools.py`・`cli/mcp_grep_tools.py`へ領域別に置き、
`cli/mcp_server.py`は登録と起動、設定と起動方式の参照ツールを持つ。

具体的な分割先と内容は[モジュール構成](#modules)を参照。

## 設定の設計判断

### 言語カテゴリによる有効化の限定

`python` / `javascript` / `rust` / `dotnet`の各言語カテゴリに属するツールの既定値は無効（カテゴリキーの既定値も`false`）。
対象外プロジェクトで意図しないツール実行が起こることを避けるため、対応する言語カテゴリキー（例: `python = true`）で
有効化するか、`{command} = true`の個別明示が必要。

プリセットは各時点の推奨ツール構成を示すスナップショットで言語別ツールも含むが、
カテゴリキーが`false`のままだとプリセット由来の該当ツール`true`は`false`に上書きされる。
個別`{command} = true`は言語カテゴリ設定に関わらず最優先される。
Python系ツール一式は本体依存に同梱されており、`uvx --from pyfltr2 pyfltr`単発で利用できる。
JavaScript / Rust / .NET系は各言語のツールチェイン（Node.js・cargo・dotnet CLI）が前提のため、
pyfltr本体はこれらの依存を抱えない。

代替案として「完全別パッケージ（`pyfltr-python`）に分離」も検討したが、リポジトリ・リリース・バージョン整合の
複雑度が増し、利用者体験も劣るため不採用とした。

## コマンド実行の設計判断

### pre-commit・prek統合で相互呼び出しを止める {#precommit-recursion}

コミット時とpyfltrの通常実行で同じ`.pre-commit-config.yaml`を使えるようにする。
抑えるのは相互呼び出しが入れ子になることであり、別々の実行で同じフックが動くことは妨げない。
二方向で呼び直しを止める位置が異なる。

1. Gitのコミット時は、pre-commit・prekが登録されたフックから`pyfltr fast`を起動する。
   pyfltrは`PRE_COMMIT=1`を検出したとき、統合をスキップしてpre-commit・prekを呼び直さない。

2. `pyfltr run`ではpyfltrが有効なpre-commit・prekを起動する。
   pyfltrは手動指定のフックIDを既存の`SKIP`に追加し、自動検出が有効なら、設定ファイルで`entry`に`pyfltr`を含むフックのIDも追加する。
   固定のIDではなく実際のフックIDを使うため、別名で登録されたフックも除外できる。
   `entry`に`pyfltr`が現れない間接起動は自動検出できない。
   自動検出を無効にした場合も、手動指定か既存の`SKIP`に含まれるフックだけが除外対象になる。

コミット時の起動順を次の図に示す。

```mermaid
sequenceDiagram
    participant U as git commit
    participant PC as pre-commit / prek
    participant PH as pre-commit-hooks
    participant PF as pyfltr fast

    U->>PC: フック起動
    PC->>PH: check-yaml, trailing-whitespace等
    PC->>PF: pyfltr fast（local hook）
    Note over PF: PRE_COMMIT=1 検出で<br/>統合をスキップ
    PF->>PF: ruff-format, ruff-check等
```

判定とIDの選定は`command/precommit_guidance.py`、実行時の`SKIP`の組み立ては`command/precommit.py`を参照。
フックの登録、使う実行系の選択、スキップ設定は[pre-commit・prekとの統合](../guide/usage.md#precommit-integration)を参照。

### 検証の実行枠 {#execution-slot}

同一ホスト・同一OSアカウントで独立した検証がツールを実行する区間を、`command/execution_slot.py`の実行枠で同時に2つ（`DEFAULT_SLOTS`）までに限る。
一時領域の容量・inotify上限・CPUなどの共有資源は起動ごとの`jobs`では調停できず、
別worktree・別リポジトリ・MCPから起動した検証の並列数がホスト上で積み上がるためである。

- `command/stage_runner.py`の`run_stages`は対象ファイルが存在し得ないツール（`command/executor.py`の`has_no_candidate_targets`）を
  枠の取得前に実行して結果を確定し、残りのツールを`hold`の内側で実行する。
  全ツールを回収するまで枠を保持し、途中では譲らない。
  全ツールが対象を持たない実行は枠を取得しない。
  枠の外で外部ツールを起動しないよう、事前実行の判定は母集合とglobで0件が確定するものに限る。
  CLI・TUI・MCP（要求ごとのworker）とcommit hookからの起動は、いずれもこの関数を通るため個別の接続を要しない。
  対象ファイルの展開・設定解決・実行アーカイブの初期化は枠の外で先に進め、TUIの結果画面での入力待ちは枠の解放後になる。
  外部ツールを起動する処理を新設・変更する場合も`run_stages`の内側で起動し、枠の外で長い処理や入力待ちを行わない
- 枠の内側では既存の`jobs`、ツール自身のworker数、サブプロジェクト分割をそのまま使う
- 保持者記録（pid・プロセス生成時刻・cwd）のプロセスが呼出元の祖先なら、取得せずに所有を継承する。
  検証コマンドから起動した子のpyfltrやpytest経由のpyfltrが自己待機で止まらないようにするためであり、
  環境変数を引き継がない子孫にも働くよう、祖先の判定はプロセスツリーで行う
    - Linuxの同一性はPID・`/proc/<pid>/stat`のstarttime・boot IDを比べて判定する。
      祖先の列挙も同じstatのPPIDとstarttimeで親子関係をたどり、列挙中のPID再利用や親の変更がないか確かめる。
      壁時計を含むpsutilの`create_time()`は時計補正で変化するため、識別には使わない。
      旧形式の記録は、`/proc/<pid>/fdinfo`で記録されたPIDが対象の排他flockを保持していると確認できた場合に、
      読取時のstarttimeとboot IDを補って継承を判定する。
      記録ファイル自体は書き換えない。
      旧形式の生存表示は、生存するPIDを終了済みと誤表示しないよう保守的に判定する。
      枠の排他は記録の生存判定によらずOSロックで保つ
    - WindowsとmacOSは従来の`create_time()`による判定を保つ。
      Windowsの生成時刻は時計補正で変化しない。
      macOSの時計補正への耐性は保証しない。
      `create_time`を使って同一性を判定する実装でも記録を読めるよう、この値を引き続き保存する。
      その実装では時計補正による誤判定は解消しない
- 同じプロセスの別スレッドは別の要求として扱い、枠が全て埋まっていれば待つ。
  同じスレッドの入れ子は再入する
- 枠ごとにロックと保持者記録を分け、待機列は全枠で1本を共有する。
  調停で先頭になった要求が空いている枠を取得する。
  1つ目の枠は枠を1つだけ扱う実装と同じファイル名（`execution.lock`・`execution.owner.json`）、2つ目は`execution-1.lock`・`execution-1.owner.json`とする。
  枠を1つだけ扱う実装と同じ保存先を共有しても、共有相手は1つ目の枠だけを使うため、全体の同時実行は2件を超えない。
  先に並んだ要求が全て枠を1つだけ扱う実装の要求なら、2つ目以降の空いた枠を先に取得する。
  1つ目の枠しか取得できない要求に対して登録順を守ると、先頭の要求が待つ間は他の枠が空いたままになるためである。
  複数の枠を扱える実装は要求ファイル名に目印を入れ、1つ目の枠しか使わない要求と区別する。
  祖先の判定は空いた枠の取得より先に、全枠の保持者記録に対して行う。
  検証コマンドから起動した子のpyfltrが空いた枠を使い、別の検証の枠を減らさないようにするためである
- 環境変数`PYFLTR_EXECUTION_SLOTS`は枠の数を1から`DEFAULT_SLOTS`までへ下げる。
  2件の並行で資源が不足するホストの退避手段であり、上げる指定と整数でない指定はエラーにする。
  未設定と空白だけの値は既定値として扱う
- 待機要求には短い調停ロックの内側で到着順の連番を割り当てる。
  優先はCLIの `--slot-priority`、MCPの `slot_priority`、Pythonの `hold(priority=True)` から要求単位で指定し、既定は通常とする。
  優先指定を扱う実装どうしでは、空いた枠を取得できる要求の中で優先要求を先に扱う。
  同じ優先区分の中は登録順とし、保持中の枠は譲らせない。
  優先の印は待機ファイルの連番と複数枠マークを変えずに記録する。
  優先指定を扱わない2枠の実装は従来の複数枠要求として判定するため、混在しても枠数と排他は変わらないが、取得の優先順は保証しない。
  到着順で判定する枠を1つだけ扱う実装との待ち合いを避けるため、枠を1つだけ扱う実装の待機要求をまたいで優先を繰り上げない。
  末尾への登録は連番を`2**20`ずつ進める。
  区切りで待機者へ枠を譲って取り直す実装は、同じ保存先を共有すると新規要求を空き番号へ置くため、間隔を保つ。
  要求ごとのOSロックで生存を判定し、取消時は回収し、異常終了後は次の走査で回収する。
  取り消された優先要求は以後の判定に残らず、他の要求が進む
- `PYFLTR_RESERVE_SHORT_SLOT=1` かつ総枠が2の場合だけ、待機ファイルの名前に通常・短い要求の区分を記録する。
  通常の要求は枠0だけを取得でき、短い要求は枠1から試す。
  短い要求は通常の待機要求を枠1の順序判定から除き、通常の要求は短い待機要求を枠0の順序判定から除く。
  通常の要求が待機している間は短い要求が枠0を新たに取得しない。
  待機中の区分だけを使い、枠の取得には既存の調停・枠ロックを使うため、保持中の枠や保持者記録の形式は変わらない。
  区分を持たない旧版・無効設定の要求は既存の順序判定と枠ロックに従うが、この混在時に短い要求用の空きを保証しない
- 待機は一定間隔の再試行で行い、待機の開始時に`execution-slot`の警告を出力する。
  待機が10秒を超えると`SlotWaitReporter`が全保持者・待機中の要求数・完了したツール数と見込みを示せない理由を30秒ごとにtext出力へ出し、取得時に再開を出す。
  保持者記録のプロセスが終了済みなら、その旨を併記する（保持者が強制終了するとOSはロックを解放するが記録は残るため）。
  保持者はPID・cwd・取得時刻で示し、任意の長さを持つ`label`は連結しない（外部の呼出元が検証の引数全文を渡すと、繰り返す表示がその長さに比例するため）。
  `label`の全文は保持者記録（`execution.owner.json`・`execution-<番号>.owner.json`）から読めるよう、ロックディレクトリを通知ごとに1回示す。
  TUIの協調停止は待機を止めて全コマンドをスキップ扱いにし、CLIのCtrl+Cは例外として伝播する。
  例外で抜ける場合も起動中の子プロセスを停止してから枠を解放する
- ツールのtimeoutは枠の取得後のツール実行だけに働く
- ロックは`<キャッシュルート>/locks/`に置く。
  `PYFLTR_CACHE_DIR`で保存先を変えた実行どうしは別の枠になる。
  保持者が強制終了した場合はOSがロックを解放する
- 待機の内訳は`hold`の`on_wait_interval`が`SlotWait`（`initial`、番号0）として通知する。
  開始時に未完了の値、終了時に経過秒数と終了理由（`acquired`・`inherited`・`aborted`・`interrupted`・`failed`）を持つ値を1回ずつ渡す。
  待機が無くても取得までの短い区間を通知し、待ちの無い実行と未計測を区別する。
  入れ子の`hold`は取得しないため通知せず、祖先から所有を継承した子は`inherited`の1区間だけを通知する。
  `run_stages`は区間を`StageCallbacks.on_slot_wait`へ渡し、CLI・TUIは実行アーカイブの`meta.json`の`slot_waits`へ逐次保存する。
  区切りで枠を譲って取り直す実装の実行アーカイブには取り直しの区間（`reacquire`）も残るため、読取側は両方を扱う。
  各ツールの本体区間は`run_stages`が`execute`の前後で`CommandResult.started_at`・`finished_at`へ設定する
- テスターは起動前に、同じ`run_stages`で起動したfix段・formatter段の最終終了時刻を含む1秒の区間が終わるまで待つ。
  待った後の時刻は`CommandResult.launch_boundary_at`へ設定する（`stage_runner._with_tester_launch_boundary`）。
  更新時刻が秒単位のファイルシステムでも、整形で書き換えたファイルと試験の開始を消費側が区別できるようにするためである。
  待機は本体区間の外で行い、起動しなかった結果・キャッシュ復元・テスター以外には設定しない
- 公開する外部仕様は`pyfltr.command.execution_slot`の`hold`・`read_owner`・`read_owners`・`waiter_count`と`SlotWait`・`SlotOwner`・`WaitAborted`とする。
  保持者は最大2件になり、`read_owners`が全保持者を枠の順に、`read_owner`が1件（1つ目の枠を優先）を返す。
  実行枠を一律に無効にする設定は設けない（`PYFLTR_EXECUTION_SLOTS`は下げる方向だけを受け付ける）。
  CLIの`--short-static`は明示した少数ファイルと短い静的ツールだけに適用する。
  枠を取るかどうかは対象の展開後、実行対象のある段について判定する。
  枠を使う場合と使わない場合で、実行順を決める処理とツール結果を扱う処理は共通とする。
  実行枠が進まない障害時は、既存の挙動（`PYFLTR_CACHE_DIR`で別の保存先を指定した実行は待ち合わせない）を手段として`docs/guide/usage.md`で案内する
- `command`層から`state`層を参照できないため、キャッシュルートの解決は最上位の`user_cache.py`、
  ロックの基本処理は最上位の`file_lock.py`が所有する

### mypyのキャッシュ保存先 {#mypy-cache}

`pyfltr/command/mypy_cache.py`はpyfltrが起動する`mypy`の実効のキャッシュ保存先を決め、保存先ごとに実行を排他する。
利用者向けの説明は`docs/guide/configuration.md`の「mypyのキャッシュ保存先」にある。

- `dispatcher._dispatch_command`が子プロセスの環境変数を組み立てた後に`apply`を呼ぶ。
  `apply`はmypy 2.4.1の`process_options`と同じ優先順位（コマンドラインの`--cache-dir`、環境変数`MYPY_CACHE_DIR`、設定ファイルの`cache_dir`）とパスの展開で明示を判定する。
  明示が無い場合だけ`--cache-dir`を起動部分の直後へ挿入し、排他の対象を`ExecutionParams.cache_lock_target`へ入れる
- 利用者の明示は尊重し、上書きしない。
  利用者が指定した共有保存先を無断で分割しないためである。
  明示した保存先も排他の対象とし、同時利用による内部エラーを防ぐ
- Git内の既定の保存先は、共通Gitディレクトリとサブプロジェクトの位置で候補をまとめ、worktreeの絶対パスで分ける。
  宛先の排他中に依存の版を調べ、管理対象の候補を調べる。
  宛先にロック領域以外のデータがない場合に限り、同じ依存を記録した候補の排他を待たずに取得し、使用可能な最も新しいキャッシュを一時ディレクトリ経由で複写する。
  既定の保存先で起動するたびに、元のworktreeがなくなった候補で排他を取得できた場合だけ、そのデータを削除する。
  旧方式の共有キャッシュは整理対象外とする。
  保存先を明示しても管理対象には追加せず、既に管理している保存先を明示しても管理を解除しない。
  既定の保存先の識別子には、鍵のパス文字列のSHA-256の先頭16桁を使う。
  全プロジェクトで1つの保存先にしないのは、別のプロジェクトどうしが待ち合わず、同名のモジュールを持つプロジェクトどうしが互いのキャッシュを無効にしないためである
- 排他は`_run_plain_command`が`record_execution`へ渡す実行関数の中で取る。
  Git内の既定先では依存の確認と複写・整理の前から実行後の記録まで保持する。
  準備も記録も伴わない明示先などでは、プロセスの起動前から終了まで保持する。
  同じプロセスのスレッド間は保存先ごとの`threading.Lock`で排他する。
  プロセス間のロックはmypyの保存先の`.pyfltr-lock/mypy.lock`に置き、保持者の情報は同じ場所の`mypy.owner.json`に記録する。
  初回の複写と古いキャッシュの削除では、ロック領域を残してデータだけを扱う。
  mypyの実効保存先が同じなら、同じロックを使う。
  ロックの保持中に実行枠など他のロックを待たない。
  タイムアウトの計時は`run_subprocess`がプロセスの起動後に始めるため、排他の待ち時間を含まない
- 別のプロセスを待つ時だけ`mypy-cache-lock`の警告を出す。
  同じ実行のサブプロジェクトどうしの待ちは変更前の順次実行に当たるため表示しない。
  待機区間は実行アーカイブの`slot_waits`へ記録しない（`slot_waits`は実行枠の待機区間を表す公開の欄であるため）
- 内部エラーでの自動の再実行は組み込まない。
  終了コード2と`INTERNAL ERROR`の行は通常の阻止エラーやmypy自身の不具合でも生じ、キャッシュの競合だけを示す印にならないためである
- コマンドラインの判定は完全な綴りの`--cache-dir`・`--config-file`だけを対象とし、argparseの省略形と`@`ファイルは対象外とする。
  実行器（mise等）が実行時に設定する`MYPY_CACHE_DIR`はpyfltrが組み立てる環境変数から観測できないため明示として扱えない

### ツール解決の失敗扱い

`bin-runner` / `js-runner`によるツール起動解決は、対象ファイル0件のときは省略する。
mise等の解決はネットワーク制約・プラットフォーム制約で失敗し得るため、
解決不要な状況で副作用的な失敗を発生させないように早期returnする。

対象ファイルがあるにもかかわらず解決に失敗した場合は、`resolution_failed`という専用ステータスで返す。
通常の実行失敗（`failed`）と区別することで、CIログから
「対象0件で実行をスキップした」のか「対象はあったが解決時点で失敗した」のかを判別可能にする。
exit code判定・`--only-failed`の対象抽出・UI表示はいずれも両者を同等の失敗系として扱う。

### 実行コンテキストに応じた子プロセスenvの正規化

CLI起動時に`os.environ["PATH"]`の重複エントリを順序先勝ちで除去し、
mise経由のsubprocessにはmiseが注入したtoolパスを除外したPATHを渡す。
親PATHにmise自身のtoolエントリが見つかると、miseがtools解決をスキップしてPATH解決へフォールバックするため、
これを避けるための対症療法である。

実効runnerが`uv`のsubprocessには、継承した`VIRTUAL_ENV`を除いたenvを渡す。
uvは実効cwdからプロジェクト環境を解決するため、実効cwdと結び付かない親の`VIRTUAL_ENV`が残ると、
正常終了した実行にも環境不一致警告が出る。
除去だけを行い環境パスを算出しないのは、uvの解決規則をpyfltr側へ重複実装しないためである。

実行コンテキスト（実効cwdと実効runner）に結び付く親由来の環境変数は、起動箇所ごとに加工せず
`build_subprocess_env`へ集約して正規化する。
起動箇所で個別に加工すると、
子プロセスを起動する箇所を追加するたびに同じ判断が必要になり、正規化しないまま起動する箇所が残る。
詳細な判定ロジックと比較キーは`pyfltr/command/env.py`の`build_subprocess_env`を参照。

### Python系ツールのpython-runner経由解決

Python系ツールの`{command}-runner`既定値は`"python-runner"`とする。
対象は`python = true`で有効化されるruff-format / ruff-check / mypy / pylint / pyright / ty / arid / uv-sort / pytestの9ツールに、
既定無効のbanditを加えた10ツールとする。
`"python-runner"`はグローバル`python-runner`設定（既定`"uv"`、許容値`direct` / `uv` / `uvx`の3値）へ委譲する。
`uv`指定ではcwdに`uv.lock`があり`uv`が利用可能な場合にプロジェクトのvenv経由で起動する。
いずれかが欠ける場合は本体依存に同梱されたバイナリへdirectフォールバックする。
`uvx`指定は`uv.lock`を参照せず`{command}-version`設定とも連動しない。

uv / uvx指定の追跡情報はJSONL headerと各commandレコードに出力する。
commandレコードの`effective_runner` / `runner_source` / `runner_fallback`は
「期待した解決先と実際の解決先が乖離した場合」のみ出力する（fallback検出用）。
通常の解決では省略してLLM入力のトークン消費を抑え、通常時の解決状況の確認は
`pyfltr command-info`の責務とする。
利用者プロジェクトに対象のツールが未登録の状態で`uv run --frozen`が失敗した場合は、
`uv add --dev "pyfltr2[python]"`を案内する警告を発行する。

### uvx既定のPython製ツール

`DEFAULT_CONFIG`で`{command}-runner = "uvx"`を既定とするPython製ツールは、
python-runnerへ委譲せず`uvx <bin>`で別環境へ解決する。
対象はsemgrepとsqlfluffで、pyfltr本体の依存グラフには含めない。
解決失敗時の分類は`DEFAULT_CONFIG`から導出し、runner既定値と独立したツール一覧を持たない。

本分類の対象は、既定値が無効であり`python = true`でも有効化されないツールである。
さらに、他の依存へ厳密ピンまたは上限制約を課すことを採用条件とする。
利用者がバージョンを固定する場合は対象パッケージを利用者プロジェクトへ追加してdirect指定へ切り替えるか、
`{command}-path`で実行ファイルを明示する。

### Windowsの大規模プロジェクトでのty・arid

組み込みのty・aridをプロジェクト全体に実行するときは、引用符を含むコマンドラインがUTF-16で30,000コード単位を超えると、個別のパスの代わりに実行ディレクトリ（`.`）を渡す。
実行ファイルの絶対パスへの展開などに余裕を残し、ファイル間の重複を検出できるように実行を分割しない。
この場合の探索範囲は各ツールの設定に従い、実行記録ではファイル引数を空にする。
パス指定・変更分・失敗分に限定するときは範囲を広げないため省略しない。

### Windowsの`.cmd`ラッパーの引数の上限

cmd.exeの1行の上限は8,191文字で、`pnpm`などのラッパーと`node_modules/.bin`の`.cmd`を通す起動に適用される。
`command/argument_split.py`が、上限を超える要求を対象ファイルごとに分け、dispatcherが実行方式によらず分けた要求を順に実行して`CommandResult.merge`で1つにする。
Windowsで`js-runner`系の値（`direct`を除く）に解決されたツールと、実行ファイルが`.cmd`・`.bat`のツールだけを分ける。
子の`.cmd`を起動する時に付く引用符と`^`も長さに数える。
`command-timeout`は起動ごとに適用する。
`pass-filenames = false`のツールは分けない。

### markdownlintのpnpx取得環境

`command/markdownlint_env.py`が取得定義と`command/braces-3.0.3.patch`を所有する。
両資源はwheelとsource distributionへ含める。
bracesのcompile・expand・stringifyのAST処理、expandのappend、utilsのflattenを反復処理へ置き換える。
パッチを更新する場合は、distribution-checkとスモークテストで実際に選ばれたbracesのコードと浅い公開API・AST入力を確認する。

`runner.build_commandline`がpnpxに解決されたmarkdownlintへ専用環境を割り当て、
`dispatcher._prepare_execution_params`が実行前に導入完了を確認する。
`command-info --check`も同じ導入を通る。
公開設定と`effective_runner`はpnpxのままとし、取得はpnpmの通常導入と`patchedDependencies`で行う。
pnpmの設定は呼び出し元のcwdで解決し、値を導入プロセスへ渡す。
認証情報を含みうる設定値はキャッシュへ複製しない。

導入先はパッチ・取得パッケージ・実効設定・UTC日付に対応して区別する。
解決のたびに設定と日付を読み直し、MCP等の長寿命プロセスでも次の実行へ変更を反映する。
実効設定が同じプロジェクトは環境を共有し、実行cwdは呼び出し元のものを使う。
Windowsのラッパーとジャンクションが参照する絶対パスを保つため、確定したディレクトリで導入する。
導入・再利用の判定と回収は同じロックで排他し、検証後に完了印の`.ready`を置く。
完了印のない環境は次回の導入時に作り直す。
環境の再利用時に最終使用時刻を更新する。
導入前と成功・再利用時に、同じ親の下の現行以外の環境と
残留した`install-*`のうち7日間使われていないものを回収する。
当日・前日に使った環境は保持する。
容量は導入中の領域を含む通常ファイルの論理サイズで数え、新規公開前に1 GiBを超えた場合は
導入を失敗として未完成の環境を回収する。
ジャンクションの先はたどらない（3.37.5以前の版が残した環境のジャンクションは、存在しない導入元を指す）。
最近の他環境は保持し、不要な環境の削除を案内する。
既存環境の再利用は容量を増やさないため継続できる。
導入中は一時的に上限を超える場合がある。
既存のdlxキャッシュとは配置を分け、失敗した導入は次回作り直す。
取得やパッチ適用の失敗は`resolution_failed`へ渡す。
文書lintのcwd・設定・対象ファイルは既存の実行要求を使い、明示pathとローカルrunnerはその所有先の依存を使う。

### モノレポ対応

起点cwd配下に複数のマーカー（`pyproject.toml`・`Cargo.toml`・`*.csproj`・`*.sln`）を検出した場合、
サブプロジェクト単位でツールを分割実行する。
検出ロジック・分類・uv workspace解釈・`uv.lock` 親方向探索は `pyfltr/command/subprojects.py` に集約する。

設計上の判断:

- 検出はマーカー（固定ファイル名`pyproject.toml`・`Cargo.toml`、globパターン`*.csproj`・
  `*.sln`）の存在で判定する（`[tool.pyfltr]`の有無は問わない）。
  これにより既存モノレポを
  移行する際、各サブプロジェクトに設定追加を強いない。
  マーカー一覧は
  `_SUBPROJECT_MARKER_NAMES`・`_SUBPROJECT_MARKER_GLOBS`（`pyfltr/command/subprojects.py`）を
  典拠とする。
  `package.json`はプロジェクト境界を持たない汎用ファイルとして
  誤検出リスクが高いため対象外とする
- 検出結果が0件または1件の場合はモノレポモード非適用とし、従来通り単一実行する
- ツール×サブプロジェクトの分割は `CommandInfo.subproject_aware` フラグで個別制御する。
  プロジェクトローカル設定・モジュール解決・lockfileをcwd起点で読むツール
 （Python系・JS系・Rust系・.NET系のlinter/testerなど）は既定`True`。
  リポジトリ単位で動作するツール（`typos`・`shellcheck`・`shfmt`・`pre-commit`・`prek`）は既定`False`
- 同一ツールのサブプロジェクト実行は`jobs`から導いた件数まで同時に開始する（`resolve_subproject_workers`）。
  同時起動したプロセス間で共有されうる永続状態を同時に使えないツールは、
  ツールごとに保存先を分けるか、保存先ごとの排他で同時利用を防ぐ。
  `mypy`は同じキャッシュ保存先の同時利用で内部エラーで終了するため、
  `pyfltr/command/mypy_cache.py`が実効の保存先ごとに排他する（[mypyのキャッシュ保存先](#mypy-cache)）
- サブプロジェクト別の設定は対象のディレクトリで `load_config(config_dir=cwd)` を解決する。
  `pyproject.toml`を持たないサブプロジェクト（`Cargo.toml`単独・`*.csproj`単独等）は
  `[tool.pyfltr]`の記述先が存在しない。
  この場合、最も近い祖先の`pyproject.toml`から継承元configを決定する。
  探索対象は検出済みサブプロジェクトの真の祖先で深度が最も深いものとする。
  該当祖先が無ければ起点configを継承する。
  起点と同一のCLIオーバーライドを再適用して `ExecutionBaseContext.subproject_configs` へ事前構築する。
  ツールのON/OFF・除外・targets等をサブプロジェクト単位で尊重する
  （継承時は継承元の値がそのまま適用される）
- Cargo workspace root配下の登録member crateは重複実行防止のため候補集合から除外する。
  workspace rootは`[workspace]`テーブルを持つ`Cargo.toml`で判定する。
  除外対象は`members`glob展開結果から`exclude`glob展開結果を差し引いたディレクトリとする。
  無登録crateは独立サブプロジェクトとして残す。
  `.sln`（.NET solution）所在ディレクトリでは、`.sln`ファイル内で登録されたproject所在ディレクトリのみ除外する。
  無登録csprojは独立サブプロジェクトとして残す。
  登録member・登録projectであっても、他のマーカー（`pyproject.toml`・
  登録csproj所在ディレクトリの`Cargo.toml`）を併有するディレクトリは、
  対象のディレクトリ固有の設定を尊重するため除外せず独立サブプロジェクトとして残す。
  この場合はworkspace・solutionルート側の一括実行と対象のディレクトリの個別実行が重複し得る。
  重複を避けたい場合は対象のディレクトリへ他のマーカーを配置しない運用とする
- 実行対象コマンドは起点と各サブプロジェクトの有効集合の和で確定する。
  `subproject_aware=True` のツールは起点またはいずれかのサブプロジェクトで有効なら対象に含め、
  ループ内で各サブプロジェクトの設定によりON/OFFを再判定する（親OFF・子ON、親ON・子OFFの両方向に対応）。
  和集合判定は `config.is_command_enabled_anywhere` に集約し、コマンド一覧の確定・
  ステージ分割（`split_commands_for_execution`）・fix段抽出（`filter_fix_commands`）で共用する
- `subproject_aware` の判定はツール特性を表すメタ設定のため起点設定で固定する。
  リポジトリ単位ツール（`subproject_aware=False`）のON/OFFも起点設定で固定する。
  起点設定のON/OFFは、外部パス（起点cwd配下にない絶対パス）への適用にも用いる
- `classify_files_by_subproject`は全ファイルを各サブプロジェクト・起点cwd・外部パスの3区分へ過不足なく分類する。
  外部パスの判定は利用者向けの定義を実装する`pyfltr.paths.is_external_path`だけで行い、
  サブプロジェクトへの所属の不成立を外部パスの判定に代用しない。
  起点cwdがマーカーを持たない場合や、マーカー付きディレクトリが`subproject-exclude`・`.gitignore`で候補から外れた場合も、
  所属の無い起点cwd内のファイルは起点cwdの区分へ入り、起点cwdの設定で起点cwdから実行する（区切り行は`# subproject: .`）
- 親で有効でも全サブプロジェクトで無効化された場合、起点cwdで全ファイルをまとめて実行しない
 （「対象ファイル0件」と「設定による無効スキップ」を区別し、後者ではskipped結果で誤実行を抑止する）
- ファイル所属判定は実体パスの「最深一致」で行い、ネストする子サブプロジェクト配下の
  ファイルは親側の集合に含めない
- 出力スキーマは現行を維持する（JSONL・SARIF・archive・MCP読み取り系APIでサブプロジェクト
  識別フィールドを新設しない）。
  サブプロジェクト境界をまたぐ実行結果は `CommandResult.merge` で
  1件に集約し、人間向け `output` には `# subproject: <相対パス>` の区切り行のみ挿入する
- 診断の`file`は解析境界（`pyfltr.parsing.entry.parse_errors`）で起点相対へ揃え、統合時には付け替えない。
  通常・fix・2段階などの各実行処理は`ExecutionRequest.parse_errors`を通じてツールの実行cwd（`path_base`）と実行起点（`start_cwd`）を渡す。
  `pyfltr.paths.to_start_relative`が相対パスを実行cwd基準で絶対化してから起点相対へ変換する。
  起点外を指すパスは`../`相対を含めて`/`区切りの絶対パスで返す。
  各パーサーはツール出力のパスを区切りの統一だけで返し、基準変換を持たない。
  診断メッセージにもパスを埋め込むaridは`CommandInfo.path_resolving_parser`として同じ変換関数を受け取る。
  一時ファイルから元ファイルへの付け替え（`file_path_remap`）は変換の後に適用し、付け替え後の値は再変換しない。
  基準が子プロジェクト相対のまま残ると、`--only-failed`と`retry_command`が失敗ファイルを選べない
- 対象ファイル集合（`expand_all_files`の結果）は起点内の`..`を畳み込んだ表現を保持し、起点外を指す相対パスは利用者が渡した表現のまま残す。
  このため対象集合と診断の`file`、Gitの出力などは同じ実体でも表現が異なりうる。
  `--only-failed`・`retry_command`・`--changed-since`を含め、対象集合のパスを別の出所のパスと比べる処理は、
  両側を`pyfltr.paths.to_match_key`で揃えてから比べる。
  `--changed-since`は`git diff --name-only`が返す
  Gitリポジトリroot相対のパスを、`git rev-parse --show-toplevel`のrootで絶対化してからキーへ変換する
- 診断を起点相対へ揃える前のバージョンが保存したアーカイブは、ツールを問わず子プロジェクト相対の診断を持つ。
  `ArchiveStore.read_tool_diagnostics`は保存済み生出力の`# subproject:`区間ごとに解析をやり直し、
  `file`・行・メッセージが一致する区間が1件だけの診断を起点相対へ補正して返す。
  補正の対象はツール名で限定せず、この再解析で所属を一意に決められるかだけで定まる。
  生出力から同じ解析結果を得られない診断（Vitestのように解析入力を別ファイルから得るツール、
  利用者独自のパターンなど）は一致区間が無いため保存値のまま返る。
  区間を一意に決められない診断は変えず、保存ファイルも書き換えない。
  診断を起点相対で保存する実装はrunの`meta.json`へ`diagnostic_paths: start-relative`を書き、このキーを持たないrunだけを補正の対象にする。
  起点相対で保存したrunを補正すると、起点直下の診断を同じ位置・メッセージを持つ子の診断と取り違えるためである。
  診断のbasenameや末尾一致で所属を推測する案は、子プロジェクト間で同じ相対名を持つファイルを誤選択するため採らない
- `subprocess.Popen` へのcwd切り替えは引数渡しのみで実現する。
  `os.chdir()` を
  サブプロジェクトループで使うとプロセスcwdが並列実行中の他ツールへ干渉するため、
  cwd依存処理（mise・git・ファイル走査・snapshot等）は明示引数で起点cwdを取得する形に統一する
- `uv workspace` のmemberではcwd直下に `uv.lock` がない場合のみworkspace rootまで
  親方向探索を許可する。
  無関係な祖先ディレクトリは越境しない
- サブプロジェクトループ全体を警告重複の抑止スコープとする。
  スコープ内では`emit_warning`の同一`source`・`message`組と、
  `add_filtered_direct_file`の同一`path`・`reason`組を1件だけ保持する。
  独立project間で同一文言を発行する既存仕様と、
  不在ターゲット件数に基づく終了判定を維持するため、スコープ外は重複を許容する

サブプロジェクト単位で繰り返す処理へ警告を追加する場合は、次の手順で件数を計測する。

1. 同じツールを有効化したサブプロジェクトを2件以上用意する
2. 起点と複数のサブプロジェクトで、同一の`source`と`message`を持つ警告を意図的に発生させる
3. `collected_warnings()`から対象組を抽出し、件数が1件であることを確認する
4. 外部パス除外を伴う場合は、`filtered_direct_files(reason="external")`の同一パスも1件であることを確認する

却下した代替案:

- サブプロジェクトごとに別プロセスで `pyfltr` を起動する案。
  mise再解決・起動コスト・出力統合の複雑化が、得られる独立性に見合わない
- archive・JSONL・show-run・MCP読み取り系に `subproject` 識別フィールドを新設する案。
  出力スキーマへサブプロジェクトの識別情報を含めず、現行の表示に近い形を保つという要件を満たさない
- `[tool.pyfltr]` セクションを持つ `pyproject.toml` のみを検出する案。
  既存モノレポを移行する際に各サブプロジェクトに設定追加を強いる
- 1個の設定ロード結果から警告組の静的な積集合を作成し、
  後続サブプロジェクトの抑止対象へ固定する案。
  起点projectがglobalの不正値を正常値で上書きした場合は起点の結果に警告組が現れず、
  不正値を上書きしない複数サブプロジェクト間の重複を防げない

### pytest用の実行基盤（fast置換と常時追加）

`pytest-fast-targets`を持つ設定がある場合、fast実行ではpytestだけが位置引数・`--changed-since`に依らない母集合を使う。
fast実行は`fast`サブコマンドと、`--commands`にfastトークンを含む実行を指す。
`pytest-always-targets`を持つ設定がある場合は、fastに限らずpytestの母集合へプロジェクト全域から同設定のglobに一致したファイルを加える。
`run_pipeline`はプロジェクト全域を走査した集合からpytest用の`ExecutionBaseContext`を別に作成し、
`ExecutionBaseContext.pytest_base`へ保持する。
`dispatcher.execute_command`はpytestの実行時だけ`ExecutionContext.base`をこの基盤へ差し替える。
`_prepare_execution_params`は`pytest_fast_targets_active`が真の基盤で、対象globを`pytest-fast-targets`へ置き換える。
`pytest_always_targets_active`が真の基盤では、対象globの結果へ`pytest-always-targets`に一致するファイルを和集合として加える。
`ExecutionContext.all_files`がサブプロジェクト分だけを返す契約は差し替え後の基盤でも保たれる。
指定を持たない設定（起点か各サブプロジェクト）の集合は差し替え前と同じものを保持する。
`--only-failed`は失敗ファイルと対象の交差で再実行対象を決めるため、`pytest-always-targets`の一致ファイルも交差の候補へ加える。

却下した代替案:

- dispatcherの対象globだけを差し替える案。
  母集合が変更ファイルのままのため、Markdownだけの変更や
  変更ファイルの無いサブプロジェクトで対象テストを取りこぼす
- 全コマンドへ全域の集合を渡す案。
  formatterとlinterの範囲まで広がる

### `ExecutionParams.targets`と`CommandResult.target_files`の下流の流れ

両フィールドは実際に処理対象となったファイル集合を表す。
値の意味を変える差し替えを禁じ、意味論的な整合性を保つ必要がある。
下流の流れは次のとおり。

- `ExecutionParams.targets`
    - キャッシュキー計算（`state/cache.py`の`compute_key`）
    - fix時のargv組み立て（`command/textlint_fix.py`）
- `CommandResult.target_files`
    - キャッシュエントリのシリアライズ・復元（`state/cache.py`）
    - `retry_command`再構成と失敗集合との交差（`state/retry.py`の`build_retry_command`・`filter_failed_files`）
    - dispatcher側の設定処理（`command/dispatcher.py`の`_run_plain_command`と`_with_targets`が
    `ExecutionParams.targets`から値を設定する）
    - サブプロジェクト結果統合時の和集合再構成（`command/core_.py`の`CommandResult.merge`）

マスク済み一時パスなど値の意味を変える差し替えが必要な場合の代替手段は次の2つ。

- `ExecutionParams.cache_commandline`: キャッシュキー計算用の元パス基準commandline
- `ExecutionParams.file_path_remap`: 一時パスから元パスへの変換辞書

両フィールドは元パス基準でキャッシュキーとJSONL診断出力を安定化させるために設ける。

### 専用実行方式の追加

通常のツール追加は`tool_defs/`の種類別登録表へ`CommandInfo`を1件登録し、
既存の`execution_kind`と解析方式を選ぶ。
実行方式そのものを追加する場合は、次の接続を更新する。

1. `tool_types.py`の`ExecutionKind`へ種別を追加する。
2. `command/`の担当モジュールに`ExecutionRequest`を受け取り`CommandResult`を返す実行関数を実装する。
   要求にある設定・対象・実行文脈を使い、対象展開と共通の完了判定を再定義しない。
3. `command/dispatcher.py`の`_EXECUTORS`へ種別と実行関数を登録する。
4. 対象`CommandInfo.execution_kind`へ種別を指定する。
   fix段階の方式を追加した場合は
   `fix_execution_kind`へ指定する。
5. 担当実行モジュールに対応する`tests/command/`で要求の受渡しと結果を検証する。

dispatcherの`execute_command`はこの登録表を使い、通常実行とfix段階を同じ要求型で接続する。

### 完了判定 {#completion}

対象到達と実行完了の判定は、`pyfltr/command/completion.py`の`evaluate_completion`が1回の実行につき1度だけ導出する。
`summary`の`completion`・`files_reached`・`completed_commands`・`incomplete_commands`はこの値を返す。
MCP `run`の同名4項目と`missing_targets`・`fully_excluded_files`も同じ値を返す。
`run_pipeline`がearly exitを含む全ての終了箇所で導出し、JSONLへは出力文脈を通して、MCPへは戻り値として渡す。
出力側では判定条件を書かず、同じ入力から2つの出力が別々の結論を返す状態を構造的に防ぐ。

対象ファイルが無いためのskip（`CommandResult.not_applicable`）を未完了に数えるのは、`--commands`でコマンド名を明示した場合だけとする。
未指定時の全コマンド実行では対象の言語を持たないツールのskipが常に生じ、未完了に数えると区分が常に`incomplete`となって判断に使えないためである。

pytestの変更影響選択が正常に終わり、影響するテストが無いと判定して起動しなかった結果（`CommandResult.evaluated_without_launch`）を、
実行したファイルが0件でも完了に数える。
選択の範囲までは到達して評価を終えており、`not_applicable`の対象なしskipとは異なるためである。
サブプロジェクトの結果の統合では、他の結果がすべて同じ判定か対象なしの場合に限ってこの値を保つ。
CLIの`run`・`run-for-agent`の位置引数か、MCPの`run`（`mode: run`）の`paths`で個々のテストファイルを指定した場合が対象となる。
対応する起動方式でpytestの実際の除外を観測し、設定ファイルの`addopts`の`-m`だけで全テストを除外したと確認できたときに限り、理由付きのskipとする。
ディレクトリだけの指定、CLI・環境変数によるフィルターの指定、ほかの収集処理による除外には適用しない。
テストそのものは実行されていないため、終了コードが0でも完了一覧には含めない。
`--fail-fast`・中断によるskipと、対象があるのにツールを起動できなかったskipは明示の有無によらず未完了とする。

数値終了コードと完了区分は役割を分ける。
終了コードは診断・formatterによる書き換え・ツール失敗を表す既存の契約である。
完了区分は指定したチェックが対象へ到達して評価を終えたかを表す。
診断を検出して終了コードが1になった実行も完了区分は`completed`となり、
一部の対象が不在のまま他の対象のチェックが成功した実行は終了コード0でも`incomplete`となる。

判定の入力は実行アーカイブではなく、パイプラインが保持する最終`CommandResult`列とする。
通常段の結果をキャッシュから復元する場合、修正段で計測した時間がなければ通常段の結果をアーカイブへ保存しない。
例えばtextlintの修正段が全ファイルを省いたときは、その段の中間結果だけが履歴に残ることがある。
したがって履歴の各ツールの行が最終結果を含むとは限らない。

コーディングエージェントが主に使う呼び出し手段はMCP `run`とする。
CLI JSONLでは`header`・`command`・`summary`・`warning`の複数レコードと不在・全除外の情報を組み合わせないと
完了を判断できず、エージェントが同じ再集計をシェルで繰り返していたためである。
CLI JSONLはシェルしか使えない消費側向けの代替手段として残す。
同じ判定値を`summary`へ加えるため、CLI専用の判定分岐を持たずに同じ結論を返す。

### retry_command

対象のツール1件を再実行するshellコマンド文字列で、`command`レコードに埋め込む。
構成要素は次の3点。

- 起動プレフィックス: 次の順に判定する。
  `uvx`経由の場合は、配布名が実行ファイル名と異なるため`uvx --from pyfltr2 pyfltr`を返す。
    - `python -m pyfltr`で起動した場合は、使用中のPythonを指定したモジュール起動を返す
    - 親プロセスを読める場合（Linuxの`/proc/self/status`）は、親が`uv run`なら`uv run pyfltr`を、`uvx`（`uv tool uvx`・`uv tool run`を含む）なら`uvx`経由を返す
    - 親プロセスを読めない場合（macOS・Windows）と親から判別できない場合は、uvが起動時に設定する環境変数`UV`があり、
    実行環境がuvキャッシュの`archive-v0`配下の一時環境か、受領記録`uv-receipt.toml`を持つ`uv tool install`の環境なら`uvx`経由を返す。
    それ以外はargv basename（取れなければ`pyfltr`）を返す
    - `uvx`経由の前置きはpyfltrの配布名だけを指定し、起動時に`uvx`へ渡した版指定やオプションは保持しない
- ベーステンプレート: 起動時のargvをコピーし、`--commands`値を対象のツールへ差し替え、位置引数を除去する
- ターゲット: 対象のツールで失敗したファイルを絶対パス化して末尾に追加する。
  `--work-dir`適用前の元cwdを基準とすることで、再実行時のcwd二重解釈を避ける

このため`pyfltr ci`失敗時の`retry_command`に`pyfltr run`が混入してfixステージが暴発することは無い。
キャッシュ復元結果（`cached=True`）では`retry_command`を埋めない。
生成対象は`CommandResult.needs_rerun`が真の結果（`status`が`failed`・`warning`・`resolution_failed`のいずれか）に限る。

### `--only-failed`

直前runから失敗ツールを抽出し、ツール別に対象ファイルを限定して再実行する。
対象の決め方は直前runの診断がファイルを持つかで分かれ、
`pyfltr/state/only_failed.py`の`_extract_failed_files_for_tool()`が判定する。
`command/only_failed.py`の`ToolTargets.resolve_files()`が対象を返す。

- 診断に`file`を持つ失敗ツールは`mode="files"`とし、失敗ファイル集合と現在の対象ファイル一覧の交差を対象とする。
  交差が空のツールは対象から除く
- 診断に`file`を持たない失敗ツール（pytestなど`pass-filenames=False`系）は`mode="fallback"`とし、
  現在の対象ファイル一覧（`all_files`）をそのまま対象とする
- 現在の対象ファイル一覧は位置引数`targets`と`--changed-since`を適用した後の一覧である
- 直前runは、`ArchiveStore.list_runs()`の新しい順で、実行起点（`RunSummary.cwd`）が現在の`start_cwd`と
  同じ最初のrunを採用する。
  実行起点の比較は`pyfltr/paths.py`の`is_same_location()`で行い、実行起点を記録していないrunと、
  完了していない（`finished_at`の無い）runは候補から除く。
  並行して実行中のrunはツール結果が揃っておらず、失敗したツールが無いと誤判定しうるためである
  `--from-run latest`も同じ規則で解決し、前方一致・完全一致の`--from-run`だけが別の実行起点のrunを参照できる
- 早期終了の警告と再実行開始の表示は、参照したrunの実行起点を併記し、参照先の取り違えに利用者が気付けるようにする
- 失敗ツール・失敗ファイルはアーカイブのtoolメタとdiagnosticsから抽出する
- 直前runが存在しない、失敗ツールが無い、ターゲット交差が空となった場合は、理由と対処を
  `source="only-failed"`の警告として発行して成功終了（rc=0）する。
  JSONL出力でもheader・warning・summaryを出力する。
  text_loggerのINFOだけではJSONL出力（textはWARN以上）とMCPへ理由が届かないため、警告として発行する
- モノレポ分割実行では、`command/only_failed.py`の`ToolTargets.resolve_files()`が対象のサブプロジェクトの対象ファイル一覧
  （`ExecutionContext.all_files`）を受け取る。
  `files`モードではこの一覧と交差させ、
  起点cwd全体で抽出した失敗ファイル集合を所属しないサブプロジェクトへ渡さない。
  `fallback`モードではサブプロジェクト単位の一覧をそのまま返す

フィルタリングは`run_pipeline`内のファイル展開直後・archive/cache初期化前に行う。
今回のrunのrun_id/cache_storeに影響させないため。

## 出力フォーマット {#output-formats}

`--output-format`は`text`（既定）・`jsonl`・`sarif`・`github-annotations`・`code-quality`の5種を持つ。
利用者向けのレコード書式は[CLIコマンド](../guide/usage.md#jsonl)を参照。
本節では設計判断を中心に扱う。

### 公開するファイル位置の表現

利用者へ公開するファイル位置の値は、生成方法によらず区切りを`/`へ統一する。
対象はJSON Lines出力・CLIテキスト出力・CLIのJSON出力・MCPツール応答・SARIF・Code Quality・
GitHub Annotationsの各出力で返すファイルパスである。
除外対象や欠落対象として警告へ載せるパスも含む。
生成時は`pyfltr.paths.normalize_separators`・`pyfltr.paths.to_cwd_relative`・`pyfltr.paths.to_start_relative`のいずれかを経由する。
公開値を`str()`で直接文字列化しない。
pyfltr自身が実装するツール（`colloquial-check`など）の標準出力に含めるファイル位置も、
生成時点で同じ正規化を経由する。
これらのツールの生標準出力は`show-run --commands <name> --output`と
MCPツール応答へ解析を経ずに載るため、`pyfltr.parsing.entry`の解析による
正規化だけでは契約を満たさない。
利用者や対話するエージェントが値を別の入力へ再利用するため、出力ごとの表現差は突合を失敗させる。

環境情報として提示する絶対パスはこの契約の対象外とし、OSネイティブ表現のまま返す。
該当する値はJSON Linesの`header.cwd`、実行アーカイブのメタ情報の`cwd`、
`config`サブコマンドが返す設定ファイルパス、`command-info`が返す実行ファイルパスである。
これらの値は利用者が実行環境を把握するために読み、出力をまたいだ突合には用いない。

コマンドライン引数、キャッシュキー、並び順キー、ファイルパスのremap辞書のキーなど、
内部処理で用いるパス文字列もこの契約の対象外とする。

### LLM向けガイダンス

JSONLはLLMエージェントが入力として読むケースが多いため、失敗時の次アクションと修正ヒントを明示的に同梱する。
`summary.guidance`・`command.hints`はいずれも英語で記す（トークン効率と汎用性のため）。
粒度・性質の異なる2種で使い分ける。

各フィールドの役割は粒度・性質で使い分ける。
フィールド単位の意味は自己説明性を優先する方針のため、別途のドキュメント記述は持たない。

- `command.hints`: ruleごとの修正ヒント短文の辞書（ruleの識別子→1文ヒント）。
  textlintコマンドの場合は`messages[].col`キーで`col`/`end_col`が累積位置である旨の仕様も同梱する。
  空の場合はフィールドごと省略する
- `command.hint_urls`: ruleごとのドキュメントURL辞書（ruleの識別子→URL）。
  URLを生成できたruleのみ含み、空の場合はフィールドごと省略する
- `summary.applied_fixes`: fixステージ・formatterステージで実際にファイル内容が変化した対象のパス一覧（ソート済み）。
  変化がなかった場合は省略される
- `summary.guidance`: `failed + resolution_failed > 0`のとき、または`applied_fixes`が非空のときに付与する英語の配列。
  パイプライン全体の次アクションをbullet配列で示す。
  失敗時は`command.retry_command`の参照、`--only-failed`再実行、`diagnostic.fix`の解釈、
  `pyfltr show-run <run_id>`の案内を並べる。
  アーカイブを参照する`--only-failed`再実行と`show-run`の2項目は`run_id`がある場合だけ並べる。
  `resolution_failed`が1件以上ある場合は、再実行だけでは解消しないため、`tool-resolve`警告に従って
  ツールを導入するか設定を変える旨を先頭に加える。
  `applied_fixes`非空時はformatter/fix-stageの書き換えだけでは再実行が不要である旨の注記を末尾に追加する。
  `warning`のみで`failed`/`resolution_failed`が0件のケースでは付与しない（警告はパイプライン失敗を伴わないため）。
  MCPの`run`ツールも同じ生成関数（`pyfltr.output.guidance.build_summary_guidance`）からMCPの引数・ツール名で`RunResult.guidance`を返す
- `warning`レコードの`hint`: 個別の警告の対処。
  警告の本文（`msg`）とは別のキーで持つ。
  テキスト表示のwarnings節・stderr・MCPの応答では`pyfltr.warnings_.format_warning_text`が本文に続けて
  対処を連結した文字列を用い、どの出力先でも対処が欠けないようにする

### command.hints / hint_urls 集約

修正ヒントとルールドキュメントURLは`diagnostic`本体に含めず、`command`レコードの`hints` / `hint_urls`辞書に集約する。
キーはrule IDで、形式は`<plugin>/<rule>`または単一rule名。
textlintコマンドの場合のみ、`hints`に`messages[].col`参照記法のキーで`col`/`end_col`の累積位置仕様を追加する。

集約は先勝ちで行う。
複数の`diagnostic`レコードで同一ruleに異なるhintが現れた場合は最初の値を採用し、
debugログを出力する。

`hint_urls`はURLを生成できたruleのみ含み、空であればフィールドごと省略する。
`hints`もヒントが1件も無ければフィールドごと省略する。
JSONL本体・`tool.json`・Pydanticモデルのいずれもキー名を`hint_urls` / `hints`（アンダースコア）で統一する。
JSON consumerが`record["hint_urls"]`等へドット記法アクセスできるようにするため、ハイフンは採用しない。

### summary.commands_summary の0件省略

`summary.commands_summary`配下の統計フィールドは、状態判定に使う項目と付加情報で省略規則を使い分ける。

- 常時出力（0件でも省略しない）: `succeeded` / `formatted` / `skipped` / `failed` / `warning`。
  特に`failed`/`warning`は0件であること自体がエラーなし / 警告なし判定に直結するため、省略は不可
- 0件で省略する: `resolution_failed`。
  ツール解決が成功する通常プロジェクトでは常に0件となる付加情報のため

`warning`は`{command}-severity = "warning"`設定またはツール固有の一時障害分類によって失敗結果が
`status="warning"`に格下げされたものを集計する（パイプライン全体exit codeには影響しない）。
ツール起動自体に失敗したケース（`resolution_failed` / `timeout_exceeded`）は`severity`の影響を受けない。
実行時警告（`kind:"warning"`レコード）の件数は`commands_summary`の外の条件付きキー`warnings`で表し、
1件以上のときだけ出力する。
`commands_summary.needs_action.warning`とは集計対象が異なる。

### summaryレコードのフィールド順序

LLMが上から読み下したときに「結論→集計→指摘総数→警告件数→ガイダンス→ファイル情報」の流れで
把握できる順序に揃える。

- 必須キー: `kind` → `exit` → `completion` → `files_reached` → `completed_commands` → `incomplete_commands` →
  `commands_summary` → `diagnostics`
- 条件付きキー: `warnings` → `guidance` → `applied_fixes` → `fully_excluded_files` → `missing_targets`

コマンド単位の集計（statusカテゴリ別件数およびコマンド総数 `total`）は `commands_summary` 配下に集約し、
`total` は `no_issues` / `needs_action` の末尾へ置く。
指摘総件数 `diagnostics` はコマンド単位の集計ではなく `commands_summary` の外に並べる。
完了判定の4キーは終了コードと並ぶ結論として`exit`の直後に置く（定義は[完了判定](#completion)を参照）。

### テスター失敗時の生出力併記

テスター（`command_type == "tester"`）はリンター・フォーマッターと異なり、診断1件が
`assert`の等価比較や例外メッセージの要約に留まり、失敗原因の特定に生出力（スタックトレース・
xdistワーカークラッシュの詳細等）を要することが多い。
このためtext/TUI/JSONLの3出力方式
いずれも、テスター失敗時は診断一覧の有無にかかわらず生出力を併記する設計とする
（linter・formatterは従来どおり診断が有れば生出力を省略する）。

CI（GitHub Actions）では`--output-format=github-annotations`使用時、text出力の生出力
併記部分に`::`を含む行があるとワークフローコマンドとして誤解釈される恐れがある。
そのためGitHub公式の`::stop-commands::<token>` / `::<token>::`で該当ブロックを囲む
（`pyfltr/output/render.py`の`_write_raw_output`）。

CIワークフロー側では実行アーカイブ（`PYFLTR_CACHE_DIR`配下）を`if: failure()`条件で
`actions/upload-artifact`によりジョブ成果物として保存する構成を推奨する。
生出力併記だけでは
JSONL側のsmart truncationで長大な出力が切り詰められる場合があり、アーカイブ成果物化により
切り詰め分も含めた全文を事後参照できる。

### heartbeat出力

heartbeatは長時間実行中の生存確認をJSONLストリームへ追加する。
監視は`pyfltr/output/heartbeat.py`、書き込みと最終出力時刻は`pyfltr/output/jsonl_emit.py`が担う。
レコード生成は`pyfltr/output/jsonl_records.py`、開始と停止は`pyfltr/cli/pipeline.py`に置く。
利用者向けの条件とレコードの読み方は[CLIコマンド](../guide/usage.md#jsonl)を参照。

### smart truncationとアーカイブ復元

JSONL側で次の上限を適用する（`pyproject.toml`で調整可能）。

- `jsonl-diagnostic-limit`: 1ツールあたりの出力上限（集約前の個別指摘の合計で判定）。
  既定`0`（無制限）
- `jsonl-message-max-lines`: `command.message`（生出力末尾）の行数上限。
  既定`30`
- `jsonl-message-max-chars`: `command.message`の文字数上限。
  既定`2000`

切り詰めの可否はアーカイブ書き込み成功フラグで判定する。
書き込み成功時のみ切り詰めを適用し、失敗時は全文をJSONLに出力する（復元不能な情報欠落の防止）。
fixステージと通常ステージを区別する必要があるため、判定単位はステージごとのCommandResult単位とする。

`command.message`の切り詰めはハイブリッド方式で行う。
書式は「先頭ブロック + 中略マーカー `\n... (truncated)\n` + 末尾ブロック」。
冒頭にエラー要約を出力するツール（editorconfig-checker等）と、末尾にスタックトレースを出力するツール
（pytest・mypy等）の双方を取りこぼさない狙いがある。

`--quiet`指定時はheaderレコードを`run_id`・`commands`・`files`へ縮約する。
`run-for-agent`は常に既定有効で、エージェント検出用の環境変数がある環境では実行系全体で既定有効となる。
成功時commandレコードも抑止する。

### SARIF / GitHub Annotation / Code Quality

`severity`からの変換マップ。

- SARIF level: `error`→`"error"` / `warning`→`"warning"` / `info`→`"note"` / 未設定→`"warning"`
- GitHub Annotation: `error`→`::error` / `warning`→`::warning` / `info`→`::notice` / 未設定→`::warning`
- Code Quality: `error`→`"major"` / `warning`→`"minor"` / `info`→`"info"` / 未設定→`"minor"`

診断位置の契約は`pyfltr.diagnostics.ErrorLocation`が持つ。
`line`と`col`は1起点、`end_line`は診断範囲の最終行を含む値、`end_col`は1起点・終端排他とする。
ツールが返す終了位置は範囲末尾の次の位置を指す場合があり、範囲が行末で終わると次行が渡される。
終了列が次行の先頭（1起点で1）を指し、終了行が開始行より後にある場合、
`_to_inclusive_end_position`が終了行を直前の行へ補正し、診断範囲の最終行として格納する。
補正前の終了列は次行上の値であり、直前行の終端列をツール出力から算出できないため、
終了行を補正する場合は`end_col`を省略する。
行と列を1つの関数が組で返すため、開始行の渡し違いで両者が別の行を指す事態が成立しない。
各出力形式は補正済みの値を消費するため、形式側で行の包含・排他を変換しない。

列を出力してよいかの判定は`pyfltr.output.positions.is_publishable_column`へ集約する。
SARIFとGitHub Annotationsが同じ関数を用いるため、両形式の列ガードは常に一致する。
Code Qualityは列を出力しないため対象の関数を使わない。

SARIFの`region`は正規化済みの開始位置に加え、診断が保持する終了行・終了列を
`endLine`・`endColumn`へ反映する。
列は1起点・終端排他とする。

Code Qualityの仕様は5段階（`info` / `minor` / `major` / `critical` / `blocker`）だが、
pyfltr側に対応情報が無く過大評価を避けるため上位2段階は使わない。

Code Qualityの`location`は`lines.begin`に加え、診断が終了行を保持する場合に`lines.end`を出力する。
Code Climate仕様の行範囲は両端を含むため、`begin`補正後の値より前の終了行は範囲として成立せず出力しない。
列は開始列・終了列とも出力しない。
GitLabの取り込み実装は`location.lines.begin`と
`location.positions.begin.line`だけを参照し、列を保持するフィールドを読まないためである
（`lines`が優先され、欠落時のみ`positions`へフォールバックする）。
列を伝えるには`lines`を`positions`へ置き換える必要があり、読まれない情報のために
開始行の表現をフォールバック側へ移すことになるため採らない。
`lines.end`もGitLabは読まないが、Code Climate仕様が定める行範囲の表現であり、
`lines.begin`の表現を変えずに追加できる。

GitHub Annotationのプロパティは`file` / `line` / `endLine` / `col` / `endColumn` / `title`の順に積む。
終了位置は診断が保持する場合のみ出力する。
列は1起点・終端排他の値を無変換で渡す。
GitHubの仕様は列の起点だけを定め終端の包含・非包含を明示しないため、SARIFと同じ保持値を
渡して形式間の突合を成立させる。
生ログ視認用に本文へ前置する`{file}:{line}[:{col}]:`はログビューアーでの判読を目的とする
別契約であり、列ガードと終了位置を適用しない。
`title`は`{tool}: {rule}`形式（ruleが無ければtool名のみ）。
本文は仕様に沿って`%`/改行をパーセントエンコードする。

Code Qualityの`fingerprint`はtool・file・line・col・rule・msgをタブ区切りで連結した文字列の
SHA-256全桁を採用する。
同一指摘の重複統合に足るユニーク性を確保しつつ、配置順の変化に頑強にする。

### logger 3系統と出力形式 {#logger}

pyfltrは3系統のloggerを使い分ける。

- root（system logger）: stderrへ設定エラー・アーカイブ初期化失敗などを送出する
- `pyfltr.textout`: 人間向けテキスト出力（進捗・詳細・summary・warnings・`--only-failed`案内）
- `pyfltr.structured`: 構造化出力（JSONL / SARIF / Code Quality）

`pyfltr.textout`のformat別振る舞い（`pyfltr.output.logging_.configure_text_output`で設定）。

| `output_format` | `output_file` | text stream | text level |
| --- | --- | --- | --- |
| `text`（既定） | 任意 | stdout | INFO |
| `github-annotations` | 任意 | stdout | INFO |
| `jsonl` | 未指定 | stderr | WARN |
| `jsonl` | 指定 | stdout | INFO |
| `sarif` | 未指定 | stderr | INFO |
| `sarif` | 指定 | stdout | INFO |
| `code-quality` | 未指定 | stderr | INFO |
| `code-quality` | 指定 | stdout | INFO |
| 任意 | 任意（MCP実行） | stderr | INFO |

`pyfltr.structured`のhandler設定（`pyfltr.output.logging_.configure_structured_output`で設定）。

- `jsonl` / `sarif` / `code-quality` + `--output-file`未指定 → `StreamHandler(sys.stdout)`
- `jsonl` / `sarif` / `code-quality` + `--output-file`指定 → `FileHandler(output_file, mode="w", encoding="utf-8")`
- `text` / `github-annotations` → handler未設定（構造化出力は発生しない）

JSONL出力へ`warning`レコードとして配送した警告はroot loggerからstderrへ重複出力しない。
構造化出力への書き込みが完了しなかった警告は保留スコープの終了時にstderrへ出力し、警告自体を失わない。
MCPの`run`は構造化出力を無効化し、内部一時ファイルを生成しない。
MCPの`run`は代わりに、応答の`warnings`へ含めた警告を配送済みとして扱う。
配送保留スコープを応答の組み立てまで広げ、例外で応答に至らなかった警告だけをstderrへ出力する。
stderrへ出力する警告は、`hint`を持つ場合に本文へ対処を連結した形で出力する。

stdout占有が起きるのは`jsonl` / `sarif` / `code-quality`かつ`--output-file`未指定時のみ。
MCPの`run`は要求固有のworkerプロセス内で`run_pipeline`を呼ぶ。
`force_text_on_stderr=True`を渡してtextloggerをstderrに強制する。
`jsonl_warnings_reach_consumer=False`で構造化出力を無効化し、stdoutを汚染しない。
workerは処理中の標準出力を標準エラーへ向け、親への送信だけを元の標準出力へ種類付きのJSON行で書く。
`run`ではコマンドの完了ごとの進捗の行（`type: progress`）を書き、最後に結果の行（`type: response`）を1行書く。
進捗の出所は`StageCallbacks.on_progress`で、親の`mcp_transport._call_worker`が行ごとに読んで`Context.report_progress`へ中継する。

## 実行アーカイブとファイルhashキャッシュ {#archive-and-cache}

pyfltrは2系統のユーザーキャッシュ基盤を持つ。
利用者向けの設定キーは[設定項目](../guide/configuration.md)を、OS別の既定パスは
[トラブルシューティング](../guide/troubleshooting.md)を参照。

保存ルートは`user_cache.py`の`default_cache_root`が`platformdirs.user_cache_dir("pyfltr", appauthor=False)`で解決し、
環境変数`PYFLTR_CACHE_DIR`で上書きできる。
置換履歴と[検証の実行枠](#execution-slot)のロックも同じルートの配下に置く。
プロジェクトローカルにキャッシュを生成しない方針を採用するのは、`.gitignore`運用の負担を増やさず、
複数プロジェクト横断での参照を可能にするため。

### 実行アーカイブ

エージェント連携時にJSONL出力のsmart truncationで除外された情報やツール生出力を事後参照可能にする。
`list-runs`/`show-run`サブコマンドおよびMCPの読み取り系ツール群は本アーカイブを単一の真実源とする。

run_idにはULIDを採用する。
タイムスタンプ由来で辞書順ソート＝時系列順ソートとなり`list-runs`の実装が簡潔になる、
人が見たときに新旧の判別がしやすい、十分な衝突耐性を持つ、の3点が選定理由。

自動クリーンアップは世代数（`archive-max-runs`）・合計サイズ（`archive-max-size-mb`）・
保存期間（`archive-max-age-days`）の3軸で制御する。
いずれかの閾値を超過した時点で、基準時刻（完了したrunは`finished_at`、完了記録の無いrunは`started_at`）の古い順に削除する。
長い実行は完了した時点で最新の世代になり、終了後の参照に使える保持期間を持つ。
各設定値に0以下を指定すると対象の軸の自動削除が無効化される。

実行中のrunは`runs/<run_id>.lock`のロックを保持し、どの軸でも削除しない（世代数と合計サイズの計数には含める）。
ロックはrunディレクトリより先に取得し、`finalize_run`か、例外で抜けた場合の`release_run`で解放する。
保護の判定は保存側（`state/archive.py`）だけが行い、CLI・MCP・hook・TUIの呼出元は個別の保護を実装しない。
強制終了したrunはOSがロックを解放するため、保存済みの内容を参照できる状態のまま、保持上限で通常どおり回収される。
共通のクリーンアップ（`state/retention.py`）は稼働中判定と基準時刻を呼出元から受け取り、
置換履歴は従来どおりディレクトリ名の順と作成時刻で判定する。
ロックを確認しない実装と保存先を共有すると、その実装のcleanupが実行中のrunを削除し得る。

`meta.json`の`slot_waits`は[検証の実行枠](#execution-slot)の待機区間の一覧で、区間の開始時に未完了の要素を、終了時に完了した要素を保存する。
強制終了したrunにも開始済みの区間が未完了のまま残る。
`slot_waits`キーを持たないrunは待機区間を計測しなかった実行の記録であり、読み取り側は空の一覧（計測したが区間なし）や0秒と区別して未計測として返す。
各ツールの`tool.json`は保存した結果の処理秒数を`elapsed`に持つ。
`started_at`・`finished_at`は、それぞれ対応する時刻を記録した場合だけ保存する。
修正段でツールを起動した場合は、その時間と時刻を`fix_stage`へ別に保存する。
修正段でツールを起動し、通常段をスキップしたり通常結果をキャッシュから復元したりした場合は、通常段の時刻を保存せず、`elapsed`を`null`とする。
修正段が全対象を省略した場合は、ツールを起動していなくても中間結果に省略の処理秒数と時刻が付く。
`fix_stage`は付かない。
通常段をキャッシュから復元し、その復元結果を保存しない場合、アーカイブにはこの中間結果だけが残る。
起動したテスターの`tool.json`は開始境界`launch_boundary_at`も持ち、その値を記録しない実行の履歴には無い。
`show-run`とMCPの`show_run`は`state/runs.py`の`summarize_timing`でrun全体の経過・待機の合計・未完了の区間数を求め、
確定しない値は`null`とする。
並行したツールの`elapsed`の合計はrun全体の経過と一致しないため合算しない。
`meta.json`の更新は一時ファイルからの置き換えで行い、実行中のrunを読む`show-run`へ書きかけの内容を見せない。

書き込みはツール実行結果を受け取った直後の独立フックとして提供し、TUI・非TUI・
JSONL stdout有無のいずれでも発生する。
JSONL stdoutストリーミングとは独立した仕組みにすることで、どちらか一方を切り替えても他方が失われない。

既定は有効。
`--no-archive`または`archive = false`設定で無効化できる。
オプトイン化（既定無効）は却下した。
エージェント連携時のUXを損なうため、既定有効＋自動削除で肥大化を抑える設計とした。

アーカイブの診断は`output/jsonl_records.py`の`aggregate_diagnostics`で集約して保存する。
ヒントとURLも同じ処理で辞書へ集約し、JSONL出力と診断の表現を共有する。

### ファイルhashキャッシュ

同じ入力に対するツール再実行をスキップし、エージェント連携時の待ち時間と無駄な再計算を削減する。
対象は「ファイル間依存を持たず、設定ファイルもCWDでのみ解決するlinter」に限り、
`CommandInfo.cacheable=True`で明示する（現状はtextlintのみ）。

キャッシュキーには次の要素をsha256で連結する。

- ツール固有: ツール名・実効コマンドライン・fix段かlint段か・構造化出力の設定値
- 入力依存: 対象ファイル群のsha256・ツール固有設定ファイル群のsha256
- 互換性: pyfltrのMAJORバージョン

textlintは本体・規則・プリセットと、依存する規則の実効バージョンをキーに含める。
規則の設定と名前はtextlintが使うloaderで解釈する。
設定のJavaScriptや規則本体はキャッシュキーを求める段階では実行しない。
規則の依存はNodeの `require` と `import` の両方で解決し、入口が異なる場合は両方の依存を調べる。
導入先や版を確定できないrunnerや設定では、修正段・通常段ともにキャッシュを読み書きしない。
設定の `textlint-args` と `textlint-extend-args` を合わせた引数が `--rules-base-directory` と実行先の `node_modules` の2要素だけなら、
解決できた版を基に通常段の結果を再利用できる。
修正段の省略と通常段の確認キーは使わない。
CLIの追加引数で同じ探索先を指定した場合は再利用しない。

ヒット時はツール実行をスキップして`CommandResult`を完全復元し、`cached=True`/`cached_from=<ソースrun_id>`を設定する。
通常段がキャッシュヒットした場合、ツールを起動した修正段の実測を含む結果はアーカイブに書き込む。
修正段でツールを起動していなければ復元した通常結果は書き込まず、`retry_command`も出力しない。

`<cache_root>/cache/<tool>/<hash>.json`形式で保存する。
クリーンアップは期間軸（既定`cache-max-age-hours=12`）のみ。
サイズ・世代数の軸は採用しない（短期破棄前提でストレージ暴発リスクが小さいため）。

既定は有効。
`--no-cache`または`cache = false`設定で無効化できる。

次の種類はキャッシュ対象外とし、`CommandInfo.cacheable=False`のままにする。

- 書き込み型formatter: ヒット時にファイルの書き換えが省かれ、ファイルの状態と結果が一致しなくなるため
- tester: 対象ファイル以外のソース・設定・環境に依存し、依存解析かプロジェクト全体のhashを要するため
- 依存型linter（`mypy`・`ruff-check`・`pylint`等）: import先や型情報に依存し、対象ファイル単独のhashでは整合性を保てないため
- 外部参照linter（`shellcheck`・`actionlint`）: `source`文やreusable workflowなどの外部参照を含みうるため
- 階層型設定を参照するlinter（`ec`・`markdownlint`・`typos`）: 階層型の設定解決を静的に列挙しきれないため

対象のツールでも、追加引数に`--config`・`--ignore-path`を含む実行は外部の設定を参照しうるため、キャッシュしない（`pyfltr/command/cache_policy.py`の`is_cacheable`）。

## grepの適応的出力

`pyfltr.grep_.adaptive`は全マッチを受け取り、text・json・jsonl・MCPごとの実際の直列化長を測って結果表現を選ぶ。
結果部分の既定予算は10,000文字とし、header・warning・summary・guidanceは予算へ含めない。
ファイル名や拡張子には依存せず、ファイル単位の件数表示へ切り替えたときの削減量が大きい順に高密度ファイルを縮約する。
予算内の低密度ファイルはマッチ本文を維持し、全ファイルを件数だけへ縮約する前に混在形式を選ぶ。
混在形式でも収まらない場合は、全ファイルの件数表示、各ファイルからラウンドロビンで代表マッチを選ぶ形式の順に縮約する。

CLIのエージェント検出環境とMCPでは自動縮約を既定値として有効にする。
通常のCLI表示と、明示された件数・プレビュー・集計指定は従来の意味を維持する。
JSONLは選択した`output_mode`をheaderへ確定してから出力する必要があるため、grepに限り全検索結果をバッファリングする。
`replace --from-grep`は対象集合の完全性を必要とするため、`output_mode`が`full`以外のJSONLを拒否する。

## CLIとMCPの設計判断

### サブコマンドとargparse

subparsersを`required=True`で必須化し、引数なし実行時のフォールバック挙動は持たない。
サブコマンド別の既定値は`apply_subcommand_defaults()`で手動注入する。
`set_defaults()`を避けたのは、共通親パーサーを継承したサブパーサーに対して
他サブパーサーのdefaultが書き換わる既知挙動を回避するため。

サブコマンド一覧と用途は[CLIコマンド](../guide/usage.md)を参照。

### `--from-run`

`--only-failed`の参照対象runをアーカイブの前方一致・`latest`エイリアスで明示指定する。

- `--from-run <RUN_ID>`は`--only-failed`との併用のみを受け付け、単独指定はargparseエラーで拒否する
- `<RUN_ID>`の解決は`pyfltr/state/runs.py`の`resolve_run_id()`を再利用する
- 指定`<RUN_ID>`が存在しない場合は`source="only-failed"`の警告を出力してrc=0で早期終了する
- 値および`--only-failed`フラグは`retry_command`へ伝播させない

`--from-run`値は`retry_command`へ伝播させない方針を採用する。
生成する`retry_command`は「対象のツール＋失敗ファイル」に固定されているため、
アーカイブ参照フラグを引き継ぐと再実行時に古いrunを暗黙参照し続けるリスクがある。

`--from-run`を`--only-failed`なしで単独利用可能にする案も却下した。
`--from-run`単独では`diagnostic`参照は行われず意味を持たない。

### `--commands`と有効化の関係

`--commands`で指定されたコマンドは、起点configで有効化されていないものはパイプラインから除外される。
モノレポでは`subproject_aware=True`ツールに限りサブプロジェクトいずれかで有効化されていれば実行対象に含める
（`is_command_enabled_anywhere`）。
除外自体は仕様どおりだが、指定したコマンドが暗黙に除外される挙動を利用者が誤解しないよう配慮する。
`args.commands`明示指定時のみ差集合を計算する。
`warnings_.emit_warning(source="commands", ...)`で警告発行する。
`--commands`未指定時（暗黙全展開）はnoiseとなるため警告しない。

エイリアス名で指定した場合は、展開結果に有効化済みコマンドが1件以上あれば警告しない。
エイリアスは該当するものを実行する意味で使い、言語構成によって一部のみ有効となるのが正常な状態のためである。
例えば推奨ガイド（`docs/guide/recommended-nonpython.md`）は監査ツールの定期実行に`--commands=audit`を案内している。
JavaScriptのみのプロジェクトでは`uv-audit`等が未有効であり、未有効のコマンドを警告すると案内どおりの操作が必ず警告を伴う。
展開結果が全て未有効の場合は実行対象が空になるため警告を残す。
個別コマンド名の指定はエイリアスとの併記の有無を問わず警告対象とする。

### MCPサーバー {#mcp-server}

`pyfltr mcp`サブコマンドが提供するMCP（Model Context Protocol）サーバーの設計判断。
利用者向けの起動方法・MCPツール一覧・MCPクライアント設定例は[CLIコマンド](../guide/usage.md)を参照。

#### 提供ツール構成

読み取り系ツール（`list_runs`・`show_run`・`show_run_diagnostics`・`show_run_output`）・
実行系1ツール（`run`）を公開する。
grep/replace系ツール（`grep`・`replace`・`replace_undo`・`replace_history`）と
情報/設定系2ツール（`command_info`・`config`）を加え、公開ツールは計11件となる。
実行系は`run`の`mode`で`ci`/`run`/`fast`を選択し、同一の入力・出力モデルで扱う。

ツール名は対応するCLIサブコマンド名と一致させる。
利用者とエージェントが同じ操作を2つの名前で覚える状態を避けるため、
実行系ツールはCLIの`run`サブコマンドと同じ`run`とし、CLI側の互換用別名`run-for-agent`をツール名へ持ち込まない。
区切り文字だけはCLIのハイフン形式と異なりアンダースコア形式（`list_runs`/`show_run`等）とする。
ハイフンはPythonの`@mcp.tool()`名として非推奨のため。

#### 応答スキーマの方針

CLIとMCPのアーカイブは同じ形式で保存する。
`ArchiveStore`は起動時の引数列とツールごとのコマンド列・再試行コマンドを保存しない。
古いアーカイブも読み取り時に`argv`・`commandline`・`retry_command`を除く。
実行直後の再試行案内は保存済みの情報を使わないため、この変更の対象外である。

`meta.json`の`verification_input`には、指定対象や再利用時に照合する設定だけを保存する。
`ty`の起動経路と許容設定は静的チェックの実行単位へ、pytestの実行対象と起動時の設定は`tool.json`の
`pytest_executions`へ記録する。
どちらも渡された任意の引数を保存しない。
起動確認は静的チェックの`outcome`、pytestではプロセスの開始・終了の観測に基づく。
`show_run_diagnostics`は保存済みの既知のメタデータと診断を返す。

`show_run_output`は`output.log`をそのまま返す。
大きな出力は`show_run_output`の行範囲と`show_run_diagnostics`の指摘範囲（`offset`・`limit`）で分割取得する。
範囲を省略した呼び出しは全文・全件を返し、既定の切り詰めは設けない。

#### MCPライブラリ

`mcp.server.mcpserver.MCPServer`を採用する。
高レベルDSLで記述量が最小、型ヒントからinputSchemaとoutputSchemaを自動生成可能、
stdioトランスポート起動が`mcp.run(transport="stdio")`の一行で済む点が決め手となった。
低レベルAPI（`mcp.server.lowlevel`）の利点が必要となる動的capability交渉は不要。

#### stdio隔離

stdioトランスポートはstdin/stdoutをJSON-RPCフレームに専有するため、
どの実装であれstdoutへの書き込みはプロトコル破壊を引き起こす。
3層で隔離を実施する。

1. 起動直後にroot loggerの出力先をstderrへ強制する
2. `run`ツール内では`run_pipeline`に`force_text_on_stderr=True`を渡し、
   人間向けtext整形loggerをstderrへ向ける。
   `jsonl_warnings_reach_consumer=False`で構造化出力を無効化する
3. TUIの起動（`subprocess.run("clear")`やTextual UI）はargs構築時に遮断する

logger初期化は全formatで共通の処理に集約されているため、`force_text_on_stderr`の1フラグだけで
MCP実行の`stdin/stdout`専有を守れる。
