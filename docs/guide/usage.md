# CLIコマンド

pyfltrのサブコマンド・主要オプション・出力形式・コーディングエージェント連携を扱うリファレンス。
導入手順は[はじめに](getting-started.md)を参照。

## サブコマンド

pyfltrはサブコマンドで動作モードを指定する。

```shell
pyfltr <subcommand> [files and/or directories ...]
```

### サブコマンド: ci

```shell
pyfltr ci [files and/or directories ...]
```

全チェック実行。
CI環境やコミット前の検証に適する。

終了コード:

- 0: Formattersによるファイル変更が無く、かつLinters/Testersでのエラーも無い場合
- 1: 上記以外の場合

### サブコマンド: run

`run`や`run-for-agent`の位置引数にテストファイルを直接指定し、pytestの設定の`addopts`にある`-m`だけですべてのテストが除外されたと確認できた場合は、pytestをスキップとして記録する。
ディレクトリだけを指定した場合や、コマンドライン引数や環境変数でマーカー指定を上書きした場合には、この扱いを適用しない。
この場合は除外の理由を表示し、他の失敗がなければ終了コードは0になるが、テストに合格したわけではない。
除外されたテストを実行するには、`addopts`の`-m`を変更してやり直す。
未収集や収集エラーはスキップに置き換えない。

```shell
pyfltr run [files and/or directories ...]
```

全チェック実行。
Formattersによるファイル変更があってもLinters/Testersでのエラー無しなら終了コードは0になる。
ローカルでの全チェック実行に適する。

### サブコマンド: fast

```shell
pyfltr fast [files and/or directories ...]
```

pre-commitフックなどで実行しても作業に支障が出にくい高速なコマンドだけを実行する軽量チェック。
mypy / pylint / pytestなど起動やファイルあたりの処理に時間がかかるコマンドは除外される。
Formattersによるファイル変更があっても終了コードは0になる。

有効化しているツールのうち`{command}-fast = true`のものが対象で、内訳は以下。

- Formatters: `prettier` `ruff-format` `uv-sort` `shfmt` `taplo` `cargo-fmt` `dotnet-format`
- Linters（言語非依存）: `ec` `shellcheck` `typos` `actionlint` `pinact` `yamllint` `hadolint` `colloquial-check`
- Linters（言語・記法別）: `ruff-check` `ty` `arid` `markdownlint` `textlint` `markdown-structure` `comment-check` `biome` `oxlint` `cargo-clippy`
- その他: `pre-commit`・`prek`（`.pre-commit-config.yaml`のフックを統合実行）

含まれるコマンドは各コマンドの`{command}-fast`設定で制御できる（[設定](configuration.md)を参照）。

### サブコマンド: run-for-agent

```shell
pyfltr run-for-agent [files and/or directories ...]
```

`run`と同じ動作で出力形式の既定値を`jsonl`に切り替え、`--quiet`を既定値として有効にしたサブコマンド。
互換維持のために残しており、通常は`run`を使う。
`AI_AGENT` / `CODEX_CI` / `CLAUDECODE` / `CURSOR_AGENT`のいずれかが設定された環境では
`run`も同じ既定値になるため、両者は等価に振る舞う。
これらの環境変数が無い環境で明示的にJSON Lines出力と静音モードを得たい場合に指定する。
`PYFLTR_OUTPUT_FORMAT=text`で`text`へ戻すことができ、`--no-quiet`で静音モードを解除できる。

出力形式の詳細は[jsonl形式の使い方](#jsonl)を参照。

### サブコマンド: config {#config}

```shell
pyfltr config <action> [options]
```

設定ファイルをCLIから操作する（pnpm/npm config互換の体系）。
`--global`なしはカレントディレクトリの`pyproject.toml`、`--global`付きはグローバル設定ファイル
（`~/.config/pyfltr/config.toml`など）が対象となる。

#### config get

```shell
pyfltr config get <key> [--global]
```

指定キーの現在値を1行出力する。
ファイルに書かれていなければデフォルト値を返す。
未知のキーはエラー終了（終了コード1）。

```shell
pyfltr config get archive-max-age-days
pyfltr config get archive-max-age-days --global
```

#### config set

```shell
pyfltr config set <key> <value> [--global]
```

指定キーに値を書き込む。
値の文字列はキーのデフォルト値の型に応じて変換される。

- `bool`: `true` / `false` / `1` / `0`
- `int`: 整数表記
- `str`: そのまま文字列として設定する
- `list[str]`: カンマ区切りで分割してリスト化する（例: `"foo,bar"` → `["foo", "bar"]`）
- `dict`: CLI非対応（エラー終了）

```shell
pyfltr config set archive-max-age-days 30 --global
pyfltr config set preset latest
```

`--global`指定時、グローバル設定ファイルが存在しなければディレクトリを含めて自動作成する。
プロジェクト側（`--global`なし）で`pyproject.toml`が存在しない場合はエラー終了する。
未知のキーはエラー終了（終了コード1）。

`set`時の警告条件:

- archive/cache系のキー（`archive` / `archive-max-runs`等）をプロジェクト側にsetした場合:
  グローバル設定で集約するよう促す警告を出力する。
- archive/cache以外のキーをグローバル側にsetした場合:
  通常はプロジェクト側が優先されるため、グローバル側に設定しても上書きされる旨の警告を出力する。

#### config delete

```shell
pyfltr config delete <key> [--global]
```

設定ファイルから指定キーを削除する。
該当キーがなければ正常終了（何もしない）。
対象ファイルが存在しない場合は「削除対象がありません」と表示して正常終了する。
未知のキーはエラー終了（終了コード1）。

#### config list

```shell
pyfltr config list [--global] [--all] [--output-format text|json|jsonl]
```

設定ファイルに書かれているキーと値の一覧を表示する。
`--all`未指定時は明示された値のみを挿入順で表示する。
`--all`指定時はデフォルト値のままのキーも含めて全件をキー昇順で表示し、既定値か明示値かを区別する。

`--all`未指定時の出力形式は次の通り。

- `text`（既定）: `key = value`形式の行出力
- `json`: `{"values": {...}}`の単発出力
- `jsonl`: 1件1行の`{"key": ..., "value": ...}`ストリーム

`--all`指定時は各出力形式に既定値か明示値かの区別を追加する。

- `text`: 既定値の行末に`(default)`を付加する（明示値には何も付かない）
- `json`: `{"values": {key: {"value": ..., "default": bool}, ...}}`の二段構造
- `jsonl`: `{"key": ..., "value": ..., "default": bool}`の1行1レコード

設定項目の一覧とデフォルト値を確認したい場合は、`pyfltr config list --all`で全件を確認できる。
設定項目名の詳細は[設定項目一覧](configuration.md#config-keys)を参照。

### サブコマンド: list-runs {#list-runs}

```shell
pyfltr list-runs [--limit N] [--output-format text|json|jsonl]
```

実行アーカイブに保存されたrun一覧を新しい順で表示する。

- 既定は直近20件（`--limit`で変更可能）
- `text`: 固定幅テーブル。
  列は`RUN_ID` / `STARTED_AT` / `FINISHED_AT` / `STATUS` / `EXIT` / `REASON` /
  `FILES` / `COMMANDS` / `CWD`（実行起点の作業ディレクトリ）
- `json`: `{"runs":[{...}, ...]}`の単発出力
- `jsonl`: 1件1行ストリーム（`kind: "run"`）

アーカイブ未作成の環境では`(no runs)`を出力し、終了コードは0。

CLIとMCPでは、実行履歴と置換履歴の日時を、pyfltrが動くホストのローカル時刻で表示する。
末尾の`+09:00`はUTCより9時間進んでいることを示す。
過去にUTCで保存した日時も表示時に換算し、元の記録は書き換えない。

CLIとMCPの実行履歴は、次の状態を表示する。

- `running`: 実行枠の待機も含め、実行の所有を確認できる。
- `completed`: 結果が確定した。
  合否は終了コードで判断する。
- `interrupted`: 割り込み、またはMCPサーバーに届いた取消による中断を確認した。
  中断理由と終了を確認した時刻を表示する。
  終了コードは表示しない。
- `unknown`: 強制停止などで終了の記録が残らなかった、実行の所有を確認できなかった、
  または終了状態を記録しないpyfltrで作った履歴である。
  実行が続いている可能性があり、このrunの結果は再利用できない。
  起動元の端末やMCPクライアントで実行が止まったことを確認する。
  結果が必要なら失敗分だけではなく全体を再実行する。

クライアントだけが応答を待つのをやめても、取り消しがサーバーへ届かなければ実行は続く。

### サブコマンド: show-run {#show-run}

修正段（fixステージ）も実行したツールは、その後の通常のチェック（通常段）とは別に、修正段の所要時間を表示する。
JSON・JSONLとMCPの `show_run` では `fix_stage` が修正段の記録に当たる。
古い実行の記録や修正段を実行しなかったツールにはこの項目がない。
修正段を実行したツールで、通常段がスキップされたり結果をキャッシュから戻したりした場合、通常段の時刻は記録されず、所要時間は未計測となる。
textでは概要に`elapsed=not measured`、`--commands`の詳細に`elapsed: not measured`と表示する。
JSON・JSONLとMCPの`show_run`では`elapsed`が`null`となる。

```shell
pyfltr show-run <run_id> [--commands NAME[,NAME...]] [--output | --execution-details] [--output-format text|json|jsonl]
```

指定runの詳細を表示する。

- `<run_id>`: ULID完全一致のほか、先頭一意な前方一致と`latest`エイリアスを受け付ける。
  `latest`は作業ディレクトリによらず、このPCで最後に行われたrunを指す。
  前方一致で複数該当した場合は曖昧エラー（終了コード1）
- 既定: `meta`（`run_id`・`started_at`・`finished_at`・`status`・`exit_code`・
  `interruption_reason`・`files`・`commands`・`cwd`）を表示する。
  続けて、経過時間の要約（`timing`）とツール別サマリ（`status` / `diagnostics` / `elapsed`）を表示する
- `timing`は短い検証が長く終わらない理由を、他の検証の終了を待った時間とツール本体の処理時間に分けて調べるための要約である。
  `run_elapsed`はrun全体の経過秒数、`slot_waits`は[検証の実行枠](../development/architecture.md#execution-slot)を取得するまで待った区間
  （最初の取得の`initial`と、他の検証へ譲った後の取り直しの`reacquire`）、`slot_wait_total`は待機の合計秒数を表す。
  ツール別サマリの`elapsed`は保存された結果の処理秒数を示す。
  `started_at`と`finished_at`は時刻を記録した場合だけ表示する。
  同じrunの整形が終わった秒を過ぎてからテスターを起動した開始境界は、テスターのサマリの`launch_boundary_at`が持つ。
  更新時刻が秒単位のファイルでも、更新時刻（秒+0.999999999）がこの値より前なら、成功した試験がそのファイルの内容を対象にしたと判定できる。
  プロセスを起動していない結果と、その値を記録しない実行の履歴には項目が無い
  実行中や強制終了したrunの未確定の値は`null`（textでは`unfinished`）となり、
  待機区間を記録しない実行の履歴は`measured`が偽（textでは`not measured`）となって0秒と区別される
- `--commands NAME[,NAME...]`: 指定ツールの`tool.json`と`diagnostics.jsonl`全件を表示。
  カンマ区切りで複数指定可（入力順で並ぶ）
- `--commands NAME --output`: 指定ツールの生出力（`output.log`）全文を表示（単一指定のみ）
- `--execution-details`: [静的チェックの実績](#static-check-details)を表示する。
  対象ツールは`--commands`で限定できる。
  JSONまたはJSONLを使用し、`--output`とは併用しない
- `--output-format`: `text`は行形式`key: value`、`json`は単発dictとして表示する。
  `jsonl`は`kind`ごとの1行1レコードとして表示し、`kind`は`meta`・`timing`・`command`・`diagnostic`・`output`・`static_check_execution`の
  いずれかとなる

存在しないrunの指定と、通常の診断・生出力で存在しないツールを指定した場合は終了コード1となる。

通常段の結果を保存すると、同じツールの修正段の中間結果を上書きする。
textlintの修正段が全対象を省き、通常段もキャッシュから復元した場合は、中間結果だけが残る。
このときの時刻と`elapsed`は、pyfltrが修正段を省いた処理のもので、通常段でtextlintを動かした時間ではない。

以前の記録を含め、通常の照会に起動時の引数列、ツールのコマンド列、再試行コマンドは表示しない。
新しい記録には、結果を再利用してよいかを判断するために比べる項目だけを保存する。
ツールの生出力・診断本文と、実行直後の再試行案内は従来どおりである。

- 概要の`verification_input`: 実行モード、起点から見た指定パス（省略時は空）、ツールの選択・有効化・無効化、
  常時追加試験の有無、変更ファイルや失敗分に限定したか、追加指定を認識できたかを確認できる。
  pytest以外への実行時の追加引数が指定されていれば`non_pytest_tool_options_supplied`は真になる。
  空の指定や実行対象外のツールへの指定も数える。
  以前の記録で項目がない場合は指定の有無を判定できない。
  `pytest_options`はpyfltrに渡したpytestの専用領域・ワーカー数・最大失敗数を示し、実際に使った証拠ではない
- `--commands=pytest`の`pytest_executions`: 実際の起動ごとに、起点から見た対象、実行ディレクトリ、成否・時刻と、
  コマンド、`PYTEST_ADDOPTS`、pytestの設定ファイルから確認できた`options`を取得できる。
  ファイルを引数で渡さない設定、対象を選別する追加指定、設定を確認できない場合や失敗では`file_scope_confirmed`が真にならない。
  この項目だけでは、個別のテストケースを収集したことや、専用領域に必要なファイルが生成されたことは確認できない
- `--execution-details`の`ty`: `units[].settings.ty`の`standard_invocation`と`options_known`は、
  組み込みの`uv run --frozen ty check`で起動したかと、探索先を含む追加設定を確認できたかを示す。
  実行結果と対象は`outcome`、`file_scope_confirmed`、`file_arguments`で確認する。
  実行ファイルや対象を更新した後もこの結果を使えるかを判断するには、別途、更新時刻などの確認が必要である

### 静的チェックの予定と実績 {#static-check-details}

実行前に、普段のコマンドに `--plan` を足すと、型チェックやlintに割り当てるファイルと設定をJSONで取得できる。

```shell
pyfltr run --plan --commands=ruff-check,mypy src/
pyfltr run --commands=ruff-check,mypy src/ --output-format=jsonl
pyfltr show-run <run_id> --execution-details --output-format=json
```

同じ実行モード・パス・ツール・設定上書きで得た結果を比べる。
予定は取得時点のファイル選択を表す。
ツールの起動、導入、実行履歴への保存は行わない。
自動修正によるファイルの変化や、後続ツールを実行する前の中断は予測しない。
テスト、整形だけの段、書式差分だけの確認は含めない。
`ruff-format`に付随する`check`と、`taplo check`によるTOMLの検証は対象となる。
予定はJSONを標準出力へ送る。
1行で取得するには `--output-format=jsonl`、
ファイルに保存するには `--output-file` を指定する。

実績は保存時のファイルと設定を返す。
単一ツールでも、サブプロジェクトや実行段ごとに別の単位で得られる。
フック統合の再実行や失敗後の追加lintも、実績では別の単位として扱う。
ファイルのパスは実行起点を基準とし、起点外では絶対パスとなる。
一時ファイルに差し替えて渡した場合も元のファイルを示す。
`selected_files`はpyfltrが選んだファイル、`file_arguments`は位置引数に追加したファイルである。
`pass-filenames = false`では、pyfltrが選んだファイルがあっても後者は空になる。
`file_scope_confirmed`は起動した静的チェックへ位置引数として対象を渡し、チェックが正常に終わったことを表す。
ツール内でファイルを除外したかどうかは分からない。
`prek`と`pre-commit`では個別フックの到達を確認できないため、偽となる。

`cached`・`not_started`・`interrupted`などの結果は、新たに完了したチェックではない。
ツールの実績が `units: null` なら旧run・中断などによる記録なし、空配列なら記録あり・実行単位なしを示す。
`no_targets`は対象ファイルを選んだ結果が空であることを示す。
設定に一致しない開示値があれば相違を判別できる。
`settings.redacted`が空でなければ、開示部分が一致しても設定全体の一致は確認できない。
任意の引数や実行ファイル指定は伏せ、環境変数や外部ツールが読む設定ファイルの内容は保存しない。
既存の実行履歴が削除されると実績も参照できなくなる。

### サブコマンド: grep {#grep}

```shell
pyfltr grep <pattern> [paths...]
```

正規表現でファイルを横断検索する。
pyfltr設定の`exclude`/`extend-exclude`/`respect-gitignore`を尊重するため、
`node_modules`や`build`配下のノイズが混入しない。
コーディングエージェント環境では、多数の一致を持つファイルだけを件数表示へ縮約し、低密度ファイルの本文を維持する。

例:

```shell
pyfltr grep "TODO" src/
pyfltr grep -i "deprecated" .
pyfltr grep -F "exact_string" --output-format=jsonl docs/
```

詳細は[検索と置換](grep-replace.md)を参照。

### サブコマンド: replace {#replace}

```shell
pyfltr replace <pattern> <replacement> [paths...]
```

正規表現で横断置換する。
書き込みが既定動作で、`--dry-run`で試行できる。
実行アーカイブとは別に置換履歴を保存し、`--undo`で取り消せる。

例:

```shell
# 試行（書き込みなし）
pyfltr replace --dry-run "old_name" "new_name" src/
# 実書き込み（履歴に保存される）
pyfltr replace "old_name" "new_name" src/
# 直前のreplaceを取り消す
pyfltr replace --undo <replace_id>
```

詳細は[検索と置換](grep-replace.md)を参照。

### サブコマンド: mcp {#mcp}

```shell
pyfltr mcp
```

stdioトランスポートでMCPサーバーを起動する。
追加オプションはなく、起動後はstdin/stdoutをJSON-RPCフレームが専有する。
MCPクライアントがstdinを閉じた時点でサーバーが終了する。

提供するMCPツール（11件）:

| ツール名 | 対応CLI | 説明 |
| --- | --- | --- |
| `list_runs` | `pyfltr list-runs` | run一覧を新しい順で返す。`limit`で件数制御（既定20件） |
| `show_run` | `pyfltr show-run <run_id>` | 指定runのmeta、経過時間の要約（`timing`）、ツール別サマリを返す。前方一致・`latest`エイリアス（作業ディレクトリによらず最新のrun）可 |
| `show_run_diagnostics` | `pyfltr show-run <run_id> --commands=<name>` | 指定runのコマンドmeta情報とdiagnostics全件を返す（複数指定可）。生の起動引数を含めず、pytestの実行実績がある場合は構造化した対象を返す。`offset`・`limit`で指摘の範囲を指定して分割取得できる |
| `show_run_output` | `pyfltr show-run <run_id> --commands=<name> --output` | 指定runのoutput.log全文を返す（複数指定可）。`offset`・`limit`で行範囲を指定して分割取得できる |
| `run` | `pyfltr run` / `fast` / `ci` | lint/format/testを実行しrun_id・失敗ツール名・retry_commands・警告（対処を含む）・次の操作の案内等を返す。`mode`で実行モードを選ぶ |
| `grep` | `pyfltr grep` | ファイル横断の正規表現検索（pyfltr exclude/.gitignore尊重） |
| `replace` | `pyfltr replace` | 横断置換。`dry_run`の既定値は`True`（CLI既定の`False`と異なりLLM暴発防止） |
| `replace_undo` | `pyfltr replace --undo` | 過去のreplaceを取り消す |
| `replace_history` | `pyfltr replace --list-history` / `--show-history <ID>` | replace履歴を一覧または単体で返す |
| `command_info` | `pyfltr command-info <command>` | ツール起動方式の解決結果を返す。`check=True`は副作用を伴う |
| `config` | `pyfltr config <action>` | 設定ファイルを操作する（get / set / delete / list） |

修正段の所要時間を調べるには `show_run` を使う。
未計測の値と中間結果の読み方は[show-run](#show-run)を参照する。
`show_run_diagnostics` は診断とその結果のメタ情報を返す。

各ツールの引数の意味と選択肢は、MCPクライアントが取得するツール定義（引数スキーマ）に含まれる。
読み取りだけを行うツールには`readOnlyHint`、ファイルを書き換えうる`run`・`replace`・`replace_undo`・`config`には`destructiveHint`の注釈を付けており、クライアントはこれを承認の判断に使える。

コーディングエージェント側へのMCPサーバー登録例（JSON形式で設定ファイルに記載する場合）:

```json
{
  "mcpServers": {
    "pyfltr": {
      "command": "uvx",
      "args": ["--from", "pyfltr2", "pyfltr", "mcp"]
    }
  }
}
```

エージェント常駐起動では、独立venvで動くuvxの方がプロジェクトの`pyproject.toml`解釈やcwd依存の影響を受けない。

Claude Codeから登録する場合は`claude mcp add`コマンドを利用できる:

```shell
claude mcp add pyfltr -- uvx --from pyfltr2 pyfltr mcp
```

`pyfltr mcp`でMCPサーバーを起動すると、コーディングエージェントがCLIで可能な操作を
原則としてMCPツールから呼び出せる。
端末表示・出力先の制御と`--no-archive`はMCPへ露出せず、ツール固有の引数を任意の文字列で
上書きする`--{tool}-args`も露出しない。
CLIの直接呼び出しとは異なりJSONLをstdoutへ出力せず、
MCPクライアントは結果を構造化データとして1件の応答で受け取れる。
`run`は実行中、コマンドが1件終わるごとにMCPの進捗通知（`notifications/progress`）を送る。
通知は完了数（`progress`）・全体のコマンド数（`total`）・終えたコマンド名と状態（`message`、例: `ruff-check: succeeded`）を持つ。
スキップとキャッシュ命中も1件として数え、中断されずに終えた実行では最後の通知の完了数が全体数に一致する。
クライアントが進捗の受け取り（`progressToken`）を指定しない要求には送らず、応答の内容は指定の有無で変わらない。
ただし`pyfltr mcp`起動後は同一プロセスのstdin/stdoutがJSON-RPCに専有されるため、
他のコマンドと組み合わせた場合に出力が混在する点に注意する
（詳細は[トラブルシューティング](troubleshooting.md)を参照）。

`run`の主要パラメーターとCLI相当オプションは次のとおり。

| MCPパラメーター | CLI相当 |
| --- | --- |
| `mode` | サブコマンドの`run` / `fast` / `ci` |
| `work_dir` | `--work-dir` |
| `commands` | `--commands` |
| `no_fix` | `--no-fix` |
| `no_always_targets` | `--no-always-targets` |
| `pytest_impact_timeout` | `--pytest-impact-timeout` |
| `only_failed` | `--only-failed` |
| `changed_since` | `--changed-since` |
| `shuffle` | `--shuffle` |
| `exit_zero_even_if_formatted` | `--exit-zero-even-if-formatted` |

`run`の応答は次の順に読む。

1. `completion`を読む。
   `completed`なら、指定した全対象へ到達し、全コマンドが対象を評価し終えている。
   `incomplete`は一部のコマンドまたは対象が未完了、`not_reached`はどのコマンドも対象を評価しなかったことを示す
2. `completed`以外の場合は、`incomplete_commands`・`missing_targets`・`fully_excluded_files`・
   `skipped_reason`・`warnings`から未完了の理由を確認し、指定したパスやコマンドを直して再実行する
3. `failed`が空でなければ、`show_run_diagnostics`で診断を取得して修正する。
   `retry_commands`と`only_failed`で失敗したコマンドだけを再実行できる

`exit_code`は診断・formatterによる書き換え・ツール失敗の有無を表し、対象へ到達したかは表さない。
診断を検出して`exit_code`が1になった実行でも、チェックが対象を評価し終えていれば`completion`は`completed`となる。
一部の対象が不在でも他の対象のチェックが成功すれば`exit_code`は0となるが、`completion`は`incomplete`となる。

### サブコマンド: command-info {#command-info}

```shell
pyfltr command-info <tool> [--output-format text|json|jsonl] [--check]
```

対象ツールの起動方式（runner種別・実行ファイルパス・最終コマンドライン）の解決結果を副作用無しで表示する。
`pyproject.toml`の`{command}-runner`設定や`python-runner` / `js-runner` / `bin-runner`の影響を
実環境で確認する場合に使う。

出力はセクション見出し（`## 実行コマンド` / `## ランナー解決` / `## mise診断` / `## uv診断` / `## 設定` / `## 環境変数`）
で関連項目をまとめる。
情報が無いセクションは省略される。

mise設定（プロジェクトmise.tomlまたはグローバル設定）に`rust`記述がある場合の出力例:

```console
$ pyfltr command-info cargo-fmt
# cargo-fmt

## 実行コマンド

commandline: mise exec -- cargo fmt
executable: mise
executable_resolved: /home/user/.local/bin/mise

## ランナー解決

runner: bin-runner (default)
effective_runner: mise
mise_tool_spec_omitted: True

## mise診断

mise_active_tool_key: rust
mise_active_tools.status: ok
mise_active_tools.active_keys: rust

## 設定

enabled: True
configured_args: fmt
version: latest
```

tool specを省略した`mise exec -- cargo fmt`形になり、mise設定の解決済み内容（バージョン固定・components等）が反映される。
mise設定に`rust`記述が無い場合は`mise exec rust@latest -- cargo fmt`形になる。

応答フィールドの接頭辞は値の出所を表す。
`configured_`で始まるものは既定値・グローバル設定・プロジェクト設定を統合した
パス・引数系の実効設定値である。
`check_`で始まるものは`--check`指定時のみ実行して得られる値である。
接頭辞を持たない設定由来フィールドは`enabled`・`severity`・`hints`・`version`である。
このほかの接頭辞を持たないフィールドは解決状態または環境情報を表す。
`version`は`{command}-version`設定値であり、実際にインストールされているバージョンではない。
実行時のバージョンは`--check`指定時かつ事前確認に成功した場合の`check_installed_version`が返す。
この値は解決済みコマンドラインへ`--version`を渡した結果である。
`cargo-fmt`などのサブコマンド型ツールでは基底ツールのバージョンとなる。

`{command}-fix-args`が定義されているコマンド（textlint・markdownlintなど）では、
`commandline (fix step):`と`commandline (check step):`を併記する。
fix段とcheck段の二度実行が異なる引数を必要とするためである。

```console
$ pyfltr command-info textlint
# textlint

## 実行コマンド

commandline (fix step): pnpm --config.enableGlobalVirtualStore=false --package textlint --package ... dlx textlint --fix
commandline (check step): pnpm --config.enableGlobalVirtualStore=false --package textlint --package ... dlx textlint --format json
...
```

textlintの場合、fix段では`@textlint/fixer-formatter`が`compact`をサポートしない。
このためユーザーが指定した`--format`ペアを除去した形が表示される。
check段では`textlint-json`設定（既定`true`）により出力フォーマット指定`--format=json`が注入される。

主要なオプション。

- `--output-format=text|json|jsonl`: 出力形式を切り替える（既定`text`）。
  未指定時は環境変数`PYFLTR_OUTPUT_FORMAT`を、`AI_AGENT` / `CODEX_CI` / `CLAUDECODE` / `CURSOR_AGENT`の
  いずれかが設定されていれば`jsonl`を採用する
- `--check`: 実行時と同じ事前チェックを行う。
  mise経由のツールは`mise exec --version`で可用性を確認し、パッケージマネージャーは最低バージョンを確認する。
  事前確認に成功した場合は解決済みコマンドラインへ`--version`を渡し、実行時のバージョンを`check_installed_version`として返す。
  取得できなかった場合は`null`を返す。
  `--check`未指定時と事前確認失敗時はそのフィールドを出力しない。
 （`mise install` / `mise trust` / `--version`の起動が発生する場合があるため、既定の動作では行わない）

未知のコマンド名や`{command}-runner = "mise"`を未登録ツールに指定した場合などは終了コード1で失敗する。

### サブコマンド: generate-shell-completion

```shell
pyfltr generate-shell-completion bash
pyfltr generate-shell-completion powershell
```

シェル補完スクリプトを標準出力に出力する。
引数にシェル種別（`bash`または`powershell`）を指定する。

bashでの設定例:

```shell
eval "$(pyfltr generate-shell-completion bash)"
```

PowerShellでの設定例:

```powershell
pyfltr generate-shell-completion powershell | Out-String | Invoke-Expression
```

永続化する場合はプロファイルに上記を追記。

### `[files and/or directories ...]`

対象を指定しなかった場合は、カレントディレクトリ(`.`)を指定した場合と同じ扱いとなる。

指定したファイルやディレクトリの配下のうち、各コマンドのtargetsパターンに一致するファイルのみ処理される。
一例を以下に示す。

- Python系ツール: `*.py`
- textlint / markdownlint: `*.md`
- pytest: `*_test.py`

### 外部パス指定時の挙動 {#external-paths}

起点cwd（`--work-dir`適用後の作業ディレクトリ）配下にない絶対パスを「外部パス」と呼ぶ。
`exclude`・`extend-exclude`・`{command}-exclude`のパターンは、外部ファイルの直接指定ではファイル名だけに適用する。
外部ディレクトリの指定では、そのディレクトリ名と配下の相対パスに適用する。
指定引数より上のディレクトリ名は除外の判定に含めないため、`.cache`配下の外部パスも指定できる。
指定した名前や配下の`.venv`・`*.min.js`などに一致する除外は適用される。
起点cwd配下のパスと、`..`を含む相対パスには、従来どおり起点cwdからの相対パスにパターンを適用する。

ツールの性質に応じて以下の3分類で扱う。

- `--config`系の明示注入: `markdownlint` ・ `textlint` ・ `bandit`
- 外部パス除外＋警告: `markdownlint`・`textlint`・`pre-commit`・`prek`・`uv-audit`・
  `pnpm-audit`・`npm-audit`・`yarn-audit`・`pytest`・`vitest`・`cargo-test`・
  `dotnet-test`・`gitleaks`・`semgrep`
- 既定（素通し）: 上記以外。
  各ツールの設定探索仕様に委ねる

注入対象では起点cwd直下の設定ファイル（`.textlintrc.yaml` ・ `.markdownlint-cli2.yaml` 等）を明示注入する。
`markdownlint`・`textlint`には`--config <絶対パス>`、`bandit`には`--configfile <絶対パス>`形式で注入する。
起点cwd直下に設定ファイルが見つからないときは注入をスキップし、ツールの既定動作で処理する。
利用者が `{command}-args` ・ `{command}-extend-args` ・ CLI `--{command}-args` のいずれかで
対応する設定引数（`--config`、`bandit`では`--configfile`）を指定している場合は注入をスキップする。

除外対象では対象ファイル展開後の最終リストから外部パスのみを除いて内部パスは対象として実行し、
除外時は1ファイルにつき1件の警告を発行する。
`markdownlint` ・ `textlint` は`--config`注入対象でありながら除外対象でもある。
外部パスを直接渡すと `textlint` ・ `markdownlint-cli2` の対象探索エラーが未整形のまま出力されるためである。

既定の動作では除外対象ツールへ外部パスを渡すと対象から除外し、1ファイルにつき1件の警告を発行する。
`--allow-external-paths`を指定するとこの分類を上書きし、外部パスを対象へ保持して除外警告を発行しない。

`markdownlint` ・ `textlint` では、起点cwd直下から解決した設定ファイルを
`--config <絶対パス>`形式で明示注入する。
フラグ指定時も設定探索の基準は外部ファイルの配置先へ移らず、起点cwdの設定を外部ファイルへ適用する。

外部のMarkdownファイルだけをチェックする場合は、対象外のtesterや監査ツールへ外部パスを渡さないよう
`--commands`で実行ツールを限定する。

```shell
pyfltr run --allow-external-paths --commands=textlint,markdownlint ~/.claude/plans/example.md
```

### 事前チェック領域からの除外 {#exclude-fence-under}

`--exclude-fence-under=<H2見出し>`オプションを指定すると、Markdownファイル内で指定H2見出し配下の
フェンス内側行をtextlint・markdownlintのチェック対象から除外する。
フィードバック原文の転記領域などlint違反が原文由来で不可避な区間のチェック除外を想定する。
改行数は保存されるため診断出力の行番号は元ファイル基準となる。
行内文字数は保存されず、フェンス内側行は空行化する（markdownlint MD013 line-lengthなど
長さ由来ルールの発火を防ぐため）。
改行なしEOF最終行は短い空白へ置換する。
`[tool.pyfltr]`側でも`exclude-fence-under = ["## 背景"]`形式で指定できる。

### `fast` / `run` / `ci`の動作の違いと自動修正（fixステージ）

各サブコマンドの主な違いを以下に示す（軽い順）。

| 項目 | `fast` | `run` | `ci` |
| --- | --- | --- | --- |
| 対象コマンド | `{command}-fast = true`のツールのみ | 有効な全ツール | 有効な全ツール |
| fixステージ（自動修正） | 有効 | 有効 | 無効 |
| Formatterによる変更時の終了コード | `0`（成功扱い） | `0`（成功扱い） | `1`（失敗扱い） |
| Linters / Testersのエラー時の終了コード | `1` | `1` | `1` |
| 既定の出力形式 | `text`（注） | `text`（注） | `text`（注） |
| `--quiet`既定 | 無効（注） | 無効（注） | 無効（注） |
| 主な用途 | pre-commitフック等 | ローカルで全チェック | CI・コミット前 |

（注）`AI_AGENT` / `CODEX_CI` / `CLAUDECODE` / `CURSOR_AGENT`のいずれかが設定された環境では、
`fast` / `run` / `ci`の既定の出力形式は`jsonl`、`--quiet`既定は有効となる。

`ci`で「Formatterによる変更時の終了コード」を`0`（成功扱い）へ変更する場合は
`--exit-zero-even-if-formatted`を指定する（`UI`節のオプション一覧を参照）。

`fast` / `run` サブコマンドは、formatter段の前にfixステージを内蔵する。

fixステージでは`{command}-fix-args`が定義された有効なlinterを`--fix`付きで順次実行する。
対象ツールは`ruff-check` / `textlint` / `markdownlint` / `eslint` / `biome` / `cargo-clippy`など。
`ruff check --fix` → `ruff format` → `ruff check`のような2段階処理をpyfltrのパイプライン全体で実現する位置づけ。
`ruff-check` / `eslint` / `markdownlint` / `markdown-structure`では、fixステージで残った違反が整形で解消すれば成功となる。
ただし、`--fail-fast`の指定時は整形へ進まないため失敗となる。
pyfltrが違反を読み取れない出力形式（`ruff-check-json = false`でのruffの既定の形式など）でも、fixステージの失敗を残す。
その他のツールは違反の残りと修正処理の失敗を区別できないため、fixステージの失敗を最終結果に残す。

カスタムコマンドでも`pyproject.toml`の`[tool.pyfltr.custom-commands.<name>]`に`fix-args = [...]`を定義すれば
fixステージの対象になる。

#### fixステージの抑止（`--no-fix`）

`--no-fix`（MCPでは`no_fix`）を指定するとfixステージを実行しない。
診断内容の確認だけを目的に実行する場合など、自動修正で診断が消えると困るときに使う。

```shell
pyfltr run --no-fix --commands=ruff-check [files and/or directories ...]
```

抑止の対象はfixステージ（`{command}-fix-args`を持つlinter）だけである。
formatterは通常ステージで対象ファイルを書き込むため、`--no-fix`を指定しても整形は行われる。
特に`ruff-format-by-check`が既定値として有効なため、`ruff-format`は`--no-fix`の指定時も
`ruff check --fix --unsafe-fixes`を先に実行し、未使用importの削除など整形以外の修正まで及ぶ。

対象ファイルの書き換えを避けたい場合は、`--no-fix`に加えて`--commands`で対象をlinterへ限定する。

## 特定のツールのみ実行 {#single-tool}

```shell
pyfltr ci --commands=ruff-check,markdownlint [files and/or directories ...]
```

カンマ区切りで実行するツールだけ指定する。
全サブコマンドで使用可能。
`--commands`は複数回指定も可能で、カンマ区切りと併用できる。
例えば`--commands=mypy --commands=pyright,ruff-check`は`--commands=mypy,pyright,ruff-check`と同じになる。

以下のエイリアスも使用可能。
(例: `--commands=format`)

- `format`: `prettier` `ruff-format` `uv-sort` `shfmt` `taplo` `cargo-fmt` `dotnet-format` `prek` `pre-commit`。
- `lint`: `ec` `shellcheck` `typos` `actionlint` `pinact` `glab-ci-lint` `yamllint` `hadolint` `gitleaks`。
    `semgrep` `bandit` `test-copies` `pylint` `mypy` `ruff-check` `pyright` `ty` `arid` `markdownlint`。
    `textlint` `designmd` `lychee` `colloquial-check` `markdown-structure` `comment-check` `tsc` `eslint` `biome` `oxlint` `cargo-clippy`。
    `cargo-check` `cargo-deny` `dotnet-build` `sqlfluff` `uv-audit` `pnpm-audit` `npm-audit` `yarn-audit`。
- `test`: `pytest` `vitest` `cargo-test` `dotnet-test`。
- `audit`: `uv-audit` `pnpm-audit` `npm-audit` `yarn-audit`。
- `fast`: per-commandの`{cmd}-fast`フラグがtrueのコマンド。

※ `pyproject.toml`の`[tool.pyfltr]`で無効になっているコマンドは無視される。

一時的に有効・無効を切り替えたい場合は`--enable`・`--disable`を使う。

```shell
# 通常無効化しているsemgrepを1回だけ実行する
pyfltr run --enable=semgrep --commands=semgrep

# 通常有効なmypyを1回だけ抑止する
pyfltr run --disable=mypy
```

`--enable`・`--disable`は`--commands`と同じくカンマ区切り・複数回指定を併用できる。
同一コマンドを両方に指定した場合は`--enable`が優先される。
永続的に有効・無効を切り替える場合は`pyfltr config set`を使う。

`--commands`で指定したコマンドのうち、`pyproject.toml`側で有効化されていないため実行されないものがある場合は
警告レコード（`source: "commands"`）が出力される。
`--enable`または`pyproject.toml`の`[tool.pyfltr]`で指定したコマンドを`true`に設定すると実行される。

エイリアス名（`format`・`lint`・`test`・`audit`・`fast`）で指定した場合は、
展開結果に有効化済みのコマンドが1件以上あれば未有効化コマンドの警告を出力しない。
エイリアスは該当するものを実行する意味で使うため、一部のみ有効な構成を正常とみなす。
展開結果が全て未有効化の場合は実行対象が空になるため警告を出力する。
コマンド名を個別に指定した場合は、エイリアスとの併記の有無にかかわらず従来どおり警告を出力する。

特定のツール1件だけを実行したいときは`--commands=<tool>`オプションを使う。

```shell
pyfltr run --commands=textlint docs/
pyfltr run --commands=mypy src/
```

サブコマンドは`run`を利用する。
`pyfltr textlint docs/`のようにツール名をそのままサブコマンドへ書くことはできない
（誤入力を検知した場合は実行例付きのエラーメッセージが表示される）。

JSONL出力に含まれる`command.retry_command`も同じ`--commands=<tool>`書式で生成される。
失敗ツールだけを再実行したい場合は、該当`command`レコードの`retry_command`をそのまま貼り付けて実行できる。

## UI

ターミナル上で実行すると、TextualベースのTUIが自動的に有効になる。
`AI_AGENT` / `CODEX_CI` / `CLAUDECODE` / `CURSOR_AGENT` のいずれかに空でない値がある場合は、
出力形式にかかわらずTUIを自動起動しない。
この場合は `--ui` を指定しても、pyfltrが実行前に端末を消去する処理は省く。

- Summaryタブ: 各コマンドのステータス・エラー数・経過時間をリアルタイム表示
- Errorsタブ: エラー発生時のみ出現し、全コマンドのエラー箇所を`ファイル:行番号`形式で一覧表示
- 各コマンドタブ: コマンドの出力をリアルタイム表示

Errorsタブのエラー一覧は`ファイル:行番号: [コマンド名] メッセージ`形式で、
VSCodeのターミナルからクリックして該当箇所にジャンプできる。

- `--ui`: エージェント実行や非対話端末など、自動起動しない環境でもUIを有効にする
- `--no-ui`: UIを無効化し、出力を直接ターミナルに表示（エラー一覧の後にサマリーを表示）
- `--stream`: 非TUIモード時に各コマンドの完了時点で即時出力する（既定は全コマンド完了後にまとめて出力）
- `--no-exclude`: exclude/extend-excludeパターンによるファイル除外を無効化する
- `--no-gitignore`: `.gitignore`によるファイル除外を無効化する
- `--allow-external-paths`: 起点ディレクトリ外の絶対パスをチェック対象へ含める。
  既定の設定では`markdownlint`・`textlint`・`prek`・`pre-commit`・`pytest`・`vitest`・`cargo-test`・
  `dotnet-test`・`gitleaks`・`semgrep`・各種`*-audit`が起点外パスを除外して警告を発行する。
  本オプション指定時は分類にかかわらず対象へ含める。
  `markdownlint`・`textlint`の設定ファイル（`.markdownlint-cli2.yaml`・`.textlintrc.yaml`等）は
  起点ディレクトリ直下から解決して`--config`で明示的に渡すため、起点外ファイルでも
  プロジェクトの設定が適用される。
  起点外パスを扱えないツールへ渡した場合の結果は利用者の責任とする
- `--no-archive`: 実行アーカイブ（ユーザーキャッシュ配下への全実行の保存）を無効化する
- `--no-cache`: [ファイルhashキャッシュ](#file-hash-cache)を無効化する
- `--no-always-targets`: `pytest-always-targets`に一致するテストをpytestの対象へ常時追加する処理を、その実行に限り無効化する（[設定](configuration.md#pytest-always-targets)）
- `--pytest-impact-timeout=SECONDS`: pytestの変更影響選択でテストを選ぶ処理の時間上限を秒で指定する。
  `0`で上限なし（[設定](configuration.md#pytest-impact-selection)）
- `--fail-fast`: 1ツールでもエラーが発生した時点で残りのジョブを打ち切る
  （起動済みサブプロセスには`terminate()`を送り、未開始ジョブは`skipped`として扱われる）
- `--slot-priority`: [取得できる実行枠](#execution-slot)で通常の待機より先に検証を始める
- `--slot-short`: [短い検証のために枠を残す設定](#execution-slot)で、この検証を短い要求として扱う
- `--short-static=COMMANDS`: 短い静的チェックだけを[共有枠の外で実行する](#execution-slot)
- `--changed-since <REF>`: gitの任意のref（ブランチ・タグ・コミットハッシュ・`HEAD`など）からの変更ファイルのみを対象とする。
  `git diff --name-only <REF>`で取得したコミット差分・追跡済みファイルの作業ツリー差分・ステージ済み差分の和集合と
  展開済みファイル一覧の交差が対象となり、未追跡の新規ファイルは対象外。
  gitが不在またはrefが存在しない場合は警告を出力して全体実行へフォールバックする。
  `--only-failed`と併用した場合は`--changed-since`フィルタを先に適用してから`--only-failed`フィルタを適用する
- `--only-failed`: 同じ作業ディレクトリ（`--work-dir`指定時はその場所）で結果が確定した直前runの実行アーカイブから
  失敗ツール・失敗ファイルを抽出し、ツール別にその組み合わせだけを再実行する。
  別の作業ディレクトリで行われたrunは、より新しくても参照しない。
  直前runが無い・失敗ツールが無い・指定`targets`との交差が空の場合は
  メッセージを出力して`rc=0`で成功終了する。
  診断ファイルが取得できないツール（pytest等の`pass-filenames=False`系）は
  既定ファイル展開にフォールバックして全体再実行する。
  `--no-archive`とは独立に働く（参照するのは過去runのアーカイブ）
- `--from-run <RUN_ID>`: `--only-failed`の参照対象runを明示指定する（前方一致・`latest`対応）。
  未指定時と`latest`では、同じ作業ディレクトリで結果が確定した直前runを選ぶ。
  別の作業ディレクトリのrunを参照する場合はrun_idで指定する。
  `--only-failed`との併用が前提で、単独指定はargparseエラーで拒否する。
  指定した`<RUN_ID>`が存在しないか、結果が確定していない場合は警告を出力して`rc=0`で早期終了する
- `--shuffle`: チェック対象ファイルの並び順をシャッフルする（既定は自然順ソート）。
  ファイル順に依存して結果が変わるチェックを洗い出す用途で使う。
  乱数シードを指定する手段は無く、シャッフル後の順序を再現する手段も無い。
  fixステージでは再現性を優先して指定時も自然順ソートとなる。
  `--ci`と併用した場合は`--ci`側の設定が優先され、シャッフルは行われない
- `--exit-zero-even-if-formatted`: formatterが対象ファイルを書き換えただけでは終了コードを`1`にせず、`0`を返す。
  ツールがエラーで終了した場合と、ツールの解決に失敗した場合は、コマンドの種別を問わず`1`となる。
  `run` / `fast`はサブコマンドの既定値として常に有効なため、
  明示指定が意味を持つのは`ci`サブコマンドとなる
- `--ci`: CI環境向け。
  ファイル順のシャッフルとUIを無効化する
- `-j N` / `--jobs N`: linters/testersの最大並列数を指定（既定: 8、`pyproject.toml`でも設定可能）。
  モノレポ検出時は同一ツールのサブプロジェクト実行を同時に開始する件数の算出にも使われる
- `--verbose`: デバッグレベルのログを出力する
- `--keep-ui`: TUI終了後にTextual画面を保持する（ログ確認用）
- `--work-dir DIR`: pyfltrの作業ディレクトリを指定する（既定はカレントディレクトリ）。
  指定したディレクトリが設定探索・サブプロジェクト検出・起点外判定の基準となる。
  相対パスで渡した対象は`DIR`ではなく、コマンドを起動したディレクトリを基準に解決される。
  MCPの`run`ツールの`work_dir`はこの点が異なり、相対パスを`work_dir`基準で解決する

TUI実行中にCtrl+Cを1秒以内に2回続けて押すと協調中断モードへ移行する。
実行中のサブプロセスを終了させ、完了済みツールの結果と中断された残りツール一覧をsummaryへ反映したうえで
終了コード130（`128 + SIGINT`）を返す。
中断時はwarnings欄に次の形式の1行が追加される。

```text
[pyfltr] Ctrl+C により中断しました。中断されたツール: <ツール名の一覧>
```

協調中断モードでさらにCtrl+Cを2回続けて押すと、後始末を待たず強制終了（終了コード130）となる。

その他のオプションは `pyfltr --help` を参照。

## 出力形式

`--output-format`で出力形式を切り替えられる。

| 値 | 用途 | 動作 |
| --- | --- | --- |
| `text` | 既定。人間向け・従来互換 | stdoutに進捗・詳細・summaryをまとめて表示 |
| `jsonl` | LLMエージェント向け | stdoutにJSON Lines形式で診断・ツール結果・全体集計を出力。text整形はstderrのWARN以上に抑止 |
| `sarif` | CIツール連携向け | stdoutにSARIF 2.1.0形式のJSONを1件出力。text整形はstderrのINFO |
| `github-annotations` | GitHub Actions向け | `text`と同じレイアウトをstdoutに出力し、エラー箇所のみGAワークフローコマンド記法で補強 |
| `code-quality` | GitLab CI向け | stdoutにCode Climate JSON issue形式の配列を1件出力。text整形はstderrのINFO |

`jsonl`はツール完了順にストリーミング出力し、最後にwarning/summary行を追加する。
`sarif`と`code-quality`は全結果集約後に1回だけ出力する。
いずれも`--output-file`未指定時はstdoutを占有し、text整形出力はstderrへ振り分けられる
（`jsonl`のみWARN以上に抑止）。
`github-annotations`はstdoutをtext整形が占有するため、stdout占有は起きない。

`--output-file`を指定した場合は、構造化データはファイルへ、stdoutには常に`text`整形出力が並行して出る。
`jsonl`はファイル出力時もストリーミング（ツール完了順）で出力する。

`formatted`はformatterがファイルを書き換えたことを示す。
既定の`ci`では書き換えだけでも終了コードが1になるため、変更を確認して再実行する。
`run`や`ci --exit-zero-even-if-formatted`では書き換えだけなら成功する。

### jsonl形式の使い方 {#jsonl}

```shell
pyfltr run --output-format=jsonl
```

`--output-format=jsonl`かつ`--output-file`未指定時、stdoutにはJSONLのみを書き、
text整形出力（進捗・詳細・summary）はstderrのWARN以上に抑止される。
TUIや`--stream`、`--ui`も暗黙に無効化される。
JSONLの`warning`レコードとして配送された実行時警告はstderrへ重複出力されない。

`--output-file=path`を指定するとJSONLはファイルへ出力され、stdoutには従来どおりの`text`出力が並行して出力される
（ローカル実行時も開発者が進捗を把握できる）。

環境変数`PYFLTR_OUTPUT_FORMAT`でも出力形式の既定値を指定できる
（値はサブコマンドが受理する出力形式のいずれか）。
CLIオプション`--output-format`が指定されている場合は環境変数より優先される。
エージェント起動スクリプトなどに`PYFLTR_OUTPUT_FORMAT=jsonl`を設定しておけば、
毎回オプションを明示しなくても`ci`など任意のサブコマンドでJSONL出力に切り替えられる。

環境変数`AI_AGENT` / `CODEX_CI` / `CLAUDECODE` / `CURSOR_AGENT`のいずれかが設定されていれば、
`--output-format`未指定時の既定値が`jsonl`になる。
コーディングエージェント環境下での自動切り替え用とする。
静音モードが無効なときだけ、JSONLヘッダーの`format_source`に検出した変数名（例: `env.CODEX_CI`）が記録される。

`PYFLTR_OUTPUT_FORMAT`を明示すれば、エージェント検出環境下でもtext等へ変更できる
（例: `PYFLTR_OUTPUT_FORMAT=text pyfltr run`）。

#### 静音モード（`--quiet`・`--no-quiet`）

`--quiet`指定時は次を抑止し、エージェントの繰り返し実行時のノイズ削減を目的とする。

- 成功時commandレコード
    - `status`が`succeeded`・`formatted`・`skipped`のいずれか
    - 診断が0件・切り詰め無し・runner_fallback未発火・遅いテスト一覧が空
    - 上記全条件を満たす場合、そのcommandレコードを出力しない
- headerレコードを`run_id`・`commands`・`files`の3つのフィールドのみへ縮約する
- pre-commit・prek経由でformatter修正が発生したときのstderrガイダンスも抑止する

`AI_AGENT` / `CODEX_CI` / `CLAUDECODE` / `CURSOR_AGENT`のいずれかが設定された環境では
`run`・`ci`・`fast`で既定値として有効になり、`--no-quiet`で無効化できる。
これらの環境変数が無い環境での既定値は無効。
summaryレコード・warningレコード・diagnosticレコード・`status:"running"`のheartbeatイベントは
`--quiet`の影響を受けず常に出力する。

#### heartbeat出力

JSONL出力中に実行中のコマンドが存在し、一定時間レコードが出力されない場合、
pyfltrは`kind:"command"`かつ`status:"running"`のheartbeatレコードを出力する。
`command`は実行中のツール名、`elapsed`はそのツールの経過秒数を示す。
複数のツールが実行中の場合は各ツールのレコードを出力する。
ツールが完了すると、同じ`command`を持つ最終レコードが後続し、確定した`status`と結果を示す。
`text`・`sarif`・`code-quality`出力およびTUI使用時はheartbeatレコードを出力しない。

### コーディングエージェント連携

コーディングエージェントから`pyfltr`を呼び出す方法は2種類ある。
MCPを利用できる環境ではMCP経由で呼び出し、シェルコマンドしか使えない環境では直接呼び出しを使う。
どちらの方法でも、指定したチェックが対象へ到達して完了したかを同じ判定で返す。
MCPの提供ツールとパラメーターは[サブコマンド: mcp](#mcp)を参照。

#### 直接呼び出し

MCPを利用できず、エージェントがシェルコマンドを実行できる環境では、`pyfltr run`を直接呼ぶ。
以下の手順は環境によらずJSON Linesを得るため`--output-format=jsonl`を明示する。
直接呼び出しでは、呼び出し元がシェル実行のタイムアウトとstdout・stderrからの出力取得を扱う必要がある。

コーディングエージェントが`pyfltr run`を直接呼び出す基本的な流れ:

1. 全体実行でsummaryを確認する

    ```shell
    pyfltr run --output-format=jsonl
    ```

    末尾のsummary行（`"kind":"summary"`）の`completion`を最初に読む。
    値の意味はMCPの`run`の応答と同じで、静音モードで成功したcommand行が省略されてもsummary行だけで判定できる。
    `completion`が`completed`以外の場合は、summary行の`incomplete_commands`・`missing_targets`・
    `fully_excluded_files`と`"kind":"warning"`行から未完了の理由を確認する。
    `commands_summary.needs_action`配下の`failed` / `resolution_failed`がいずれも0であれば対応を要する指摘は無く、
    `commands_summary.no_issues`配下の内訳は確認不要。
    `applied_fixes`が非空でも`summary.guidance`に注記が出るが、formatter/fix-stageによる書き換えのみで
    再実行は不要なため、そのまま完了してよい。

2. 失敗したツール/ファイルだけ再実行する

    ```shell
    # 失敗ツールを --commands で限定する
    pyfltr run --output-format=jsonl --commands=mypy path/to/file.py

    # または直前runの失敗ツール・失敗ファイルをまとめて再実行
    pyfltr run --output-format=jsonl --only-failed
    ```

    `--commands`で特定ツールに限定することで出力量を抑えつつ、
    `diagnostic`行から修正対象のファイル・行番号・メッセージを取得する。
    `command.retry_command`フィールドには、そのツールだけを失敗ファイルに限定した再実行コマンドが既に生成されているため、
    そのまま貼り付けて実行できる。
    `--only-failed`は同じ作業ディレクトリで行われた直前runのアーカイブから失敗ツール・失敗ファイルを自動抽出して再実行する。
    直前runが無い・失敗ツールが無い・対象との交差が空の場合は終了コード0で成功終了する。

## 同時に起動した検証の待機 {#execution-slot}

同じホスト・同じOSアカウントで複数のpyfltrを起動すると、ツールを実行する区間は同時に2つまで進み、3つ目以降は空きを待つ。
ツールを実行する区間の数を管理する単位を実行枠と呼び、ツールを実行している間はその実行が実行枠の1つを所有する。
別のworktree・リポジトリ・MCPサーバー・コミットフックから起動した実行も同じ実行枠を共有する。
実行枠が全て埋まっているときに起動した実行は、対象ファイルの展開などを済ませてから空きを待ち、待機の開始時に`execution-slot`の警告を出力する。
既定の設定で優先を指定しない検証どうしは受付順に進む。
各実行は全ツールを終えるまで実行枠を保持し続ける（途中で譲らない）。
待機が10秒を超えると、待機中であること、保持者、待機中の実行数、完了したツール数を30秒ごとに出力し、取得したときに再開を出力する。
保持者はPID・作業ディレクトリ・取得時刻で示す。
保持者が実行枠へ付けた名前（label）の全文は、警告と待機の表示が示すロックディレクトリ内の保持者記録で確認できる（保持者が実行枠を解放すると記録は除去される）。
残り時間の見込みは、保持者と先に並んだ実行の残り処理時間を観測できないため示さない。
待機時間はツールのタイムアウトに含まない。

優先指定を扱う実装どうしでは、空いた枠を取得できる検証のうち、明示して優先した検証が通常の待機より先に進む。
CLIの `pyfltr run` や `pyfltr fast` では `--slot-priority`、MCPの `run` では `slot_priority: true` を指定する。
優先同士と通常同士はそれぞれ受付順で、優先待ちがいなくなれば通常の待機が先頭から進む。
優先の指定は待機中の順序だけを変え、実行中の検証を中断しない。
優先指定を扱わないpyfltrと実行枠を共有する場合も枠数と排他は変わらないが、優先順は保証しない。
枠を1つだけ扱う実装が先に待っていても、2枠目が空いていれば、複数の枠を扱う実装が使える。

長い検証だけで全枠を埋めないようにするには、実行枠を共有する全ての起動元で環境変数 `PYFLTR_RESERVE_SHORT_SLOT=1` を設定する。
総枠が2のときに限り、通常の検証の同時実行は1件までとなり、もう1枠を短い検証が使える。
短い検証は通常の検証が待機していなければ両方の枠を使え、通常の検証が待ち始めても実行中の検証は中断されない。
通常の検証だけを実行する場合は、既定より並列度が下がる。

対象と実効設定を確認して短時間に終わると分かった検証だけ、CLIでは `--slot-short`、MCPの `run` では `slot_short: true`、Python APIでは `hold(short=True)` を指定する。
分類を省略した検証は通常として扱う。
優先指定で変わるのはその検証が取れる枠の中での順序だけで、短い検証には分類しない。
総枠が1の場合や設定値が `1` でない場合は、分類にかかわらず従来どおり待機する。
同じキャッシュを共有する旧版や設定が無効なプロセスが混在しても同じ枠ロックを使うが、短い検証のために1枠を残せるのは、全ての起動元が対応版で同じ設定を有効にしている場合に限る。

少数ファイルに対する短い静的チェックはCLIで次のように指定すると、共有枠の空きを待たずに進む。

```sh
pyfltr run --enable=comment-check --commands=comment-check --short-static=comment-check src/example.py
```

`--short-static`にはその構成で短時間に終わると確かめたツール名をカンマ区切りで渡す。
共有枠を使う検証を短いと明示する `--slot-short` とは異なる。
この指定でツールの有効化・選択は変わらない。
明示した対象が作業ディレクトリ内の通常ファイル8件以下で、実行する静的ツールが指定の一覧に収まり、12種以下の場合にだけ空きを待たずに進む。
短い前段と`pytest`を同時に指定したときは前段が完了した後に`pytest`が共有枠を待つ。
組み込みでは `ruff-format`、`ruff-check`、`ty`、`arid`、`typos`、`comment-check`、`colloquial-check`、`textlint`、`markdownlint`を指定できる。
組み込み・カスタムのどちらも、実効設定で短時間に終わり、ファイル名を引数に受け取り、チェックの対象が広がらないことを呼び出し側が確認してから指定する。
pyfltrは明示ファイルとツールの種類を判定するが、ツール自身が追加で読むファイルまでは制限しない。
前段の並列数はその実行の設定と2の小さい方とする。
条件外のツール、`extend-args`による引数追加、CLIでのツール引数の上書き、優先指定との併用、ディレクトリ・範囲指定では実行全体が共有枠を使う。

- 待機をやめる場合は実行を中断する（端末ではCtrl+C、MCPでは要求の取り消し）。
  中断した実行はツールを実行せず、成功の結果を返さない
- 検証コマンドから起動した子のpyfltr（pytestから起動するpyfltrなど）は、親の実行が所有する実行枠を引き継いで待たずに実行する
- 対象ファイルが1件も無いツールだけの実行（文書だけのコミットなど）は、実行枠を待たずにスキップの結果を返す
- `PYFLTR_CACHE_DIR`で保存先を変えた実行どうしは待ち合わせない
- 2つの実行が同時に動くと資源が不足するホストでは、環境変数`PYFLTR_EXECUTION_SLOTS`に`1`を指定すると、ツールを実行する区間が1つずつ順に進む。
  指定できる値は`1`と`2`で、それ以外の値はエラーになる（未設定と空白だけの値は`2`として扱う）

実行枠が進まず作業を続けられない場合（保持者の検証が終わらないなど）は、待機中の実行を中断し、
`PYFLTR_CACHE_DIR`に別の保存先を指定して起動し直せば、実行枠を待たずに実行できる。
同時に動く検証の数を抑える仕組みを迂回するため、資源の不足で検証が失敗する場合があり、障害時に限って使う。
別の保存先では実行アーカイブとファイルhashキャッシュも分かれるため、`--only-failed`などは同じ保存先の実行だけを参照する。

pyfltr以外の検証を同じ実行枠へ参加させる場合は、Python APIの`pyfltr.command.execution_slot.hold`を使う。

```python
import subprocess

import pyfltr.command.execution_slot

with pyfltr.command.execution_slot.hold(label="my-check"):
    subprocess.run(["my-check", "--all"], check=True)
```

`hold(priority=True)` と指定すると、この検証が取得できる枠では通常の待機より優先する。
省略時は `False`（通常）。

`with`の内側が実行枠を所有する区間になり、呼び出し元が区間を終えるまで保持する。
内側で起動した子プロセスは、区間を抜ける前に終了・回収する。
区間を抜けると待機中の実行がツールを実行し始めるためである。

## pre-commit・prekとの統合 {#precommit-integration}

Gitのコミット時はpre-commitまたはprekのフックから`pyfltr fast`を実行できる。
`pyfltr run`からも同じ設定に登録した`check-yaml`などのフックをまとめて実行できる。

### コミット時にpyfltrを実行する

pre-commit・prekのどちらを使う場合も、`.pre-commit-config.yaml`の`repo: local`にpyfltrを登録する。
pyfltrはリモートフック用の`.pre-commit-hooks.yaml`を同梱していない。

```yaml
repos:
  - repo: local
    hooks:
      - id: pyfltr-fast
        name: pyfltr fast
        language: system
        entry: uvx --from pyfltr2 pyfltr fast
        require_serial: true
        types: [file]
```

dev依存に`pyfltr`を固定する運用では`entry: uv run --frozen pyfltr fast`に置き換えることもできる。

コミット時に自動実行するにはリポジトリのルートで使う実行系のフックを有効にする。

- prek: `prek --config=.pre-commit-config.yaml install`
- pre-commit: `pre-commit install`

実行系を`uvx`で使う場合は、上のコマンドの先頭に`uvx`を付ける。

### pyfltrからフックを実行する {#precommit-execution}

`[tool.pyfltr]`で`prek = true`または`pre-commit = true`のどちらか一方を設定する。
プリセットなどでもう一方が有効な場合は、その設定を`false`にする。
両方を有効にすると同じフックを二重に実行するため、pyfltrは警告を出す。
起動引数は使う実行系ごとの設定を参照: [pre-commit](configuration-tools.md#pre-commit)・[prek](configuration-tools.md#prek)。

pyfltrの既定の起動引数では`--files`で対象ファイルを渡す。
各フックが受け取るファイルは`types`・`types_or`・`files`・`exclude`で絞られる。
`always_run: true`のフックは条件に合うファイルがなくても動く。
`pass_filenames: false`のフックには個別ファイルを渡さないため、`gitleaks`などはリポジトリ全体を走査する。
対象が0件ならpre-commit・prekを起動しない。
未ステージの変更は退避・復元しない。

コミット時にフックからpyfltrを呼ぶ場合、pyfltrはpre-commit・prekを呼び直さない。
逆にpyfltrからフックを呼ぶ場合は、自動検出または手動指定で除外したフックからpyfltrを呼び直さない。
間接的にpyfltrを呼び出すフックなど、自動検出されないフックのIDは手動で指定する。
実行系に応じて`pre-commit-skip`・`prek-skip`に設定するか、環境変数`SKIP`で渡す。
自動検出を無効にする場合の設定はpre-commitでは`pre-commit-auto-skip = false`、prekでは`prek-auto-skip = false`。

`fast`が`{command}-fast = true`のツールに絞ることと、呼び出しの繰り返しを防ぐためのスキップは別である。
実行されないツールの調べ方は[統合時の自動スキップの確認方法](troubleshooting.md#pre-commitprek)を参照。
双方向の起動順と停止条件は[pre-commit・prek統合の設計](../development/architecture.md#precommit-recursion)を参照。

### 共通の注意点

- `pyfltr fast` はfixステージを内蔵する。
  pre-commitフックから`{command}-fix-args`定義済みlinter
 （`cargo-clippy` / `ruff-check` / `textlint`等）の自動修正が実行されるため、別フックを並べる必要は無い
- formatter（`ruff-format` / `prettier` / `cargo-fmt` / `dotnet-format`等）は通常実行で常時書き込みモードで動作するため、
  fixステージでは扱わない
- `pass-filenames = False`のツール（`cargo-*` / `dotnet-*` / `tsc`等）はcrate / solution全体を対象とするため、
  コミット時に未変更ファイルまで書き換わる可能性がある。
  cargo系・dotnet系は`serial_group`で自動直列化されるので、利用者が`--jobs=1`などを指定する必要は無い

## ファイルhashキャッシュ {#file-hash-cache}

textlintは設定やファイルの内容に加え、導入済みの規則やプリセットと、それらが使う規則の版が同じ場合にだけ結果を再利用する。
再利用できるのは、プロジェクトの `node_modules/.bin` にあるtextlintを直接起動し、設定と使う版を確かめられた場合に限る。
設定ファイルで `textlint-args` と `textlint-extend-args` をこの順につなげた結果が、
`--rules-base-directory` と実行先の `node_modules` の合計2要素だけなら、通常段の結果を再利用できる。
たとえば `textlint-args` が空なら、`textlint-extend-args = ["--rules-base-directory", "node_modules"]` と指定する。
同じ指定をCLIの `--textlint-args` で追加した場合は再利用しない。
外部の導入先、その場でパッケージを取得する既定のrunner、JavaScriptの設定など、使う版を確かめられない構成では再利用しない。

同じ入力に対するツール再実行をスキップし、待ち時間と再計算を削減する。
対象はファイル間依存を持たず、設定ファイルを起点cwdのみで解決するキャッシュ対応ツールに限る。
現時点の対象はtextlintのみである。
対象ファイル群・ツール固有設定ファイル群のハッシュとツール固有情報からキャッシュキーを構築する。
ヒット時はツール実行をスキップして前回結果を復元する。
既定は有効であり、`--no-cache`または`cache = false`設定で実行単位に無効化できる。
textlintの修正段では、前回の修正段と通常段の両方で違反が0件と確認でき、内容・設定ファイル・実効コマンドラインが同じファイルを省く。
`--rules-base-directory` を設定ファイルで明示した場合、通常結果を再利用できても、修正段の省略と通常段の確認記録は使わない。
設定や版を確かめられない場合は、通常段と修正段のどちらでもpyfltrのキャッシュを読み書きしない。
修正段の省略にはpyfltrのキャッシュを使い、textlint自身のキャッシュは使わない。
保存期間は`cache-max-age-hours`（既定12時間）で制御する。
設計判断の詳細は[アーキテクチャ概要](../development/architecture.md)を参照。

## モノレポでの動作

起点cwd配下に複数のマーカー（`pyproject.toml`・`Cargo.toml`・`*.csproj`・`*.sln`・`*.slnx`）を検出した場合、
サブプロジェクト単位でツールを分割実行する（モノレポモード）。

- 検出: 起点cwd配下を再帰探索する。
  マーカーを持つディレクトリをサブプロジェクトとして扱う。
  マーカーは固定ファイル名`pyproject.toml`・`Cargo.toml`と、globパターン`*.csproj`・`*.sln`・`*.slnx`とする。
  `[tool.pyfltr]`の有無は問わない。
  `[tool.uv.workspace] members` glob展開は`pyproject.toml`側のみに適用する。
  `.gitignore`を尊重する。
  `.venv`・`node_modules`・`target`・`build`・`dist`・`.git`配下は走査しない。
  ファイル展開の除外（`exclude`・`extend-exclude`）に一致するディレクトリと、`subproject-exclude`で指定したディレクトリの配下も走査しない
- 起点cwd自身がマーカーを持たない場合も、どのサブプロジェクトにも属さない起点cwd内のファイル
  （起点直下の`README.md`など）は起点cwdの設定で起点cwdから実行する。
  起点cwd外として扱うのは起点cwd配下にない絶対パス（[外部パス](#external-paths)）だけである
- `pyproject.toml`を持たないサブプロジェクト（`Cargo.toml`単独・`*.csproj`単独等）は
  `[tool.pyfltr]`の記述先が無いため、最近接祖先の`pyproject.toml`（無ければ起点で解決した設定）を継承する
- Cargo workspace root配下の登録member crateは重複実行防止のため独立サブプロジェクトとして検出しない。
  workspace rootは`[workspace]`テーブルを持つ`Cargo.toml`で判定する。
  `.sln`・`.slnx`所在ディレクトリ配下の登録csprojも同様に検出しない。
  workspace root・solution所在ディレクトリで一括実行する。
  ただし登録member・登録プロジェクトであっても、他のマーカー（`pyproject.toml`・
  登録csproj所在ディレクトリの`Cargo.toml`）を併有するディレクトリは、
  そのディレクトリ固有の設定を尊重するため独立サブプロジェクトとして検出する。
  この場合はworkspace・solution側の一括実行と重複し得る
- `package.json`は汎用ファイルのため単独ではサブプロジェクトとして検出しない
- 適用範囲: プロジェクトローカル設定・モジュール解決・ロックファイルをcwd起点で読むツール
  （`mypy`・`pylint`・`pyright`・`pytest`・`textlint`・`eslint`など）はサブプロジェクト別に起動する。
  `cargo-*`・`dotnet-*`・`ruff-*`も同様に扱う。
  リポジトリ単位のツール（`typos`・`shellcheck`・`shfmt`・`pre-commit`・`prek`・`colloquial-check`・`markdown-structure`・`comment-check`・`test-copies`）は1回だけ起動する
- フォールバック: 検出結果が0件または1件の場合は単一プロジェクトとして従来通り動作する
- 出力スキーマ: モノレポ実行でもJSONL・SARIF・show-run・MCP読み取り系APIの
  公開スキーマは変更しない。
  サブプロジェクト境界をまたぐ実行結果は1件にマージし、人間向け`output`には
  `# subproject: <相対パス>` の区切り行を挿入する
- 個別設定: 各サブプロジェクトの `[tool.pyfltr]` 設定（ツールのON/OFF・除外・targets等）を
  そのディレクトリで個別に解決して尊重する。
  CLIオプション（`--jobs`・`--no-exclude`・`--no-gitignore`・`--human-readable`）は起点と同一に再適用する
- サブプロジェクトの並列実行: 同一ツールのサブプロジェクト実行は、`jobs`をそのツール自身のワーカー数の推定値で割った件数まで同時に開始する。
  報告順はサブプロジェクトの相対パスの昇順で安定し、実行順に依存しない。
  `mypy`は[キャッシュ保存先](configuration.md#mypy-cache)が同じサブプロジェクトどうしだけを1件ずつ実行する
- 設定ファイルの探索起点: `config-files`（設定ファイル不在の警告）と`--config`系の自動注入は
  常に起点cwd直下を基準に判定する。
  `.pre-commit-config.yaml`等をリポジトリルートに置く構成で、
  サブプロジェクト側に同名ファイルが無いことを理由に警告することはない
- ツールON/OFFの両方向: 親（起点）で無効・子で有効なら子でのみ実行し、親で有効・子で無効なら子サブプロジェクトはスキップする。
  起点ディレクトリ自体は1つのサブプロジェクトとして扱い、その設定が有効なら起点自身のファイルは実行する
- 起点cwdでの一括実行はしない: あるツールが起点で有効でも、対象ファイルを持つサブプロジェクトが全て無効化している場合、
  起点cwdで全ファイルをまとめて実行することはない（サブプロジェクト境界をまたいだ誤実行を避ける）
- リポジトリ単位のツール（`typos`・`shellcheck`・`shfmt`・`pre-commit`・`prek`・`colloquial-check`・`markdown-structure`・`comment-check`・`test-copies`）のON/OFFは、
  起点の設定で固定する。
  子の設定では切り替えない

### サブコマンド: verification-sync

`pyfltr ci` と `pyfltr fast` は追跡対象の
`.claude/skills/*/SKILL.md` に記録された形式検証の対象が変わっていないかを確かめる。
`ci`と`fast`で検証記録を確かめるには、frontmatterに次の2キーを用意する。
どちらか片方だけある場合や、パターンに一致する追跡ファイルが1件もない場合は失敗する。
`verified-digest`の初回作成は、末尾にある`verification-sync --update`で行う。

- `verifies`: リポジトリ相対パスまたはglobの配列。
  区切りは `/`、`**` は0個以上のディレクトリ階層に一致
- `verified-digest`: 対象となる追跡ファイルについて、パスの昇順で計算したSHA-256の16進文字列

Pythonで変更ファイルとスキルのパターンを比較する場合は、`pyfltr.verification_sync`の公開関数を使える。
`parse_frontmatter`が返すのはメタデータと本文のバイト列である。
`matches_path`は1つのパスとパターンを比較する。
どちらの関数も`verifies`の値、Gitの追跡状態、現在の`verified-digest`を検証しない。

```python
from pyfltr.verification_sync import matches_path, parse_frontmatter

metadata, _ = parse_frontmatter(skill.read_bytes())
patterns = metadata.get("verifies", [])
if not isinstance(patterns, list) or not all(isinstance(pattern, str) for pattern in patterns):
    raise ValueError("verifiesにはパターンの配列を指定する")
matched = [path for path in changed_paths if any(matches_path(path, pattern) for pattern in patterns)]
```

`skill`には`pathlib.Path`を、`changed_paths`には`/`区切りのリポジトリ相対パスの一覧を渡す。
この例は妥当なパターンの配列を前提とする。
空配列や無効なパターンの拒否、検証記録の有効性の確認は行わない。

要約値の入力は、各ファイルのパス（UTF-8）と内容の順につなぐ。
パスと内容それぞれの前に、バイト長を符号なし8バイトのビッグエンディアンで入れる。
内容のCRLFはLFとして扱う。
CIでは作業ツリー、`fast`ではスキルと対象の両方をGitのステージから読む。

各スキルに従って検証を再実行し、結果を確かめた後にだけ記録を更新する。

```bash
pyfltr verification-sync --update .claude/skills/example/SKILL.md
```

更新コマンドは作業ツリーの内容で計算し、検証自体は実行しない。
初回はスキルと対象ファイルを先に`git add`し、更新コマンドを実行した後でスキルを再びステージする。
検証した変更の一部だけをステージしたときは、記録との不一致で失敗する。
