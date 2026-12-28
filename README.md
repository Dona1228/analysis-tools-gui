# analysis-tools Counter Calibration GUI

Counter 系（**RF / T0 / TOF / TAG**）キャリブレーション手順（`ver 2.0` フロー）を順番に実行するための、**Python 標準ライブラリのみ（`127.0.0.1` 限定バインド）の軽量ローカル Web UI** です。

設計判断・アーキテクチャ・API 仕様・拡張方針は [DESIGN.md](DESIGN.md) を参照してください。

## セットアップ

前提: `~/analysis-tools` の `./install.sh` が完了しており、Python 3.10 以上が利用できること（追加パッケージ不要・標準ライブラリのみで動作）。

親リポジトリ `analysis-tools` の `.gitignore` で `/gui` が除外されているため、独立したリポジトリとしてそのまま `~/analysis-tools/gui` に配置するのがおすすめです（別ディレクトリ名で clone しても `.cache/` は実ディレクトリ配下に作られます）：

```bash
cd ~/analysis-tools
git clone <repository-url> gui
```

## 起動とアクセス方法

> [!WARNING]
> **KEKCC 規約上の注意**: アクセスサーバー（`sshcc*.kek.jp` 等）ではポートフォワーディングが許可されていません。アクセスサーバー上での起動や、アクセスサーバーを経由した SSH / VS Code ポートフォワーディングは行わず、KEKCC 規約で許可された接続先（ワークサーバーへの直接接続等）でのみ利用してください。

`./launch.sh` は **ユーザー UID に基づくポート（`18000 + UID % 10000`）** を自動選択し、使用中なら空きポートへ自動フォールバックします（複数人が同じワークサーバー上で同時起動しても衝突しにくい構成）。また、起動ごとに **192-bit のワンタイム認証トークン**を生成してターミナルに `Auth URL`（`http://127.0.0.1:<PORT>/?token=...`）を表示します。

### 方法 A: 通常の SSH ターミナルを使う場合

1. ワークサーバー上で GUI を起動し、表示された **ポート番号 `<PORT>`** と **`Auth URL`** を確認する：
   ```bash
   cd ~/analysis-tools/gui
   ./launch.sh
   ```
   （同じユーザーなら毎回同じポートになるため、2 回目以降は `ssh -L` を先に張っても構いません。）
2. **手元 PC** のターミナルから、ポート転送付きでワークサーバーへ接続する：
   ```bash
   ssh -L <PORT>:127.0.0.1:<PORT> <work-server-host>
   ```
3. **手元 PC** のブラウザで、ターミナルに表示された **`Auth URL`（`http://127.0.0.1:<PORT>/?token=...`）** を開く（初回認証後は `HttpOnly; SameSite=Strict` の Cookie で認証が維持され、URL バーから `?token=...` は自動で取り除かれます）。

### 方法 B: VS Code Remote-SSH を使う場合

1. VS Code でワークサーバーへ接続し、ターミナル上で GUI を起動する：
   ```bash
   cd ~/analysis-tools/gui
   ./launch.sh
   ```
2. 自動転送されるポート `<PORT>` を確認し、**手元 PC** のブラウザでターミナルに表示された **`Auth URL`（`http://127.0.0.1:<PORT>/?token=...`）** を開く。

> 特定のポートに固定したい場合は `GUI_PORT=8766 ./launch.sh` のように指定できます（明示指定時は自動フォールバックしません）。  
> `Auth URL` のトークンは他人に共有しないでください（同じワークサーバー上の別ユーザーからの誤接続・不正アクセスを `403` で拒否します）。  
> サーバーは `127.0.0.1` のみにバインドし、フォアグラウンド実行のみで Ctrl-C で終了します。

## 対応フロー（Counter 系 ver 2.0・自動判定）

モード切り替えのタブは置かず、入力した run 番号と `calib-run-map/{RF,TOF}.toml` の `filename_run` から実行すべき解析を自動判定します：

1. **`RF.toml`（`FILLING` / `HDPRM`）の `filename_run` に含まれる** → **モード切り替え**（① → ② → ③ → ④ → ⑤）
2. 上記以外で **`RF.toml`（`HDPHC`）の `filename_run` に含まれる** → **変則パターン（要確認）**（Step ① を除外し、警告アラートを表示して ②〜⑤ 等を表示）
3. 上記以外で **`TOF.toml`（`HDPHC`）の `filename_run` に含まれる** → **100 runに1回**（③ → ④ → ⑤）
4. 上記以外で **`TOF.toml`（`HDPRM`）の `filename_run` に含まれる** → **10 runに1回**（③）
5. **いずれにも含まれない** → **無効な run 番号**として警告を表示（カバーする `filename_run` があれば候補ボタンを表示）

上部バーの **`◀` / `▶`** ボタン（または入力欄での `↓` / `↑` キー）で、前後の有効な run 番号へ直接移動できます。

各ステップで実行コマンドを記載したボタンを上から順に配置しています：
1. **Submitter**: 実行コマンドを確認モーダルで表示してから起動（通常スクリプトとは分離してバックグラウンドで並行実行。同一 `(run, key)` の重複起動はガードし、同一 run の `tmux` セッションが稼働中なら確認モーダルで警告、`param/` 初期化・`param_writer` との並行競合も防止）
2. **スクリプト実行**: `rf_01`, `tof_01`, `tof_02`, `t0_01`, `tag_pl_01`, `tag_sf_01`, `rf_02`, `tof_03`, `tof_04`, `tof_05`（実行コマンドを確認モーダルで表示してから起動。`output/{pdf,txt}/runNNNNN` が未作成の場合は共有 `output/` へ自動作成せず実行前に警告を表示）
3. **PDF 確認**: 右側の大型プレビュー領域に即表示（`PDF最大化` で全幅表示、PNG ズーム対応。スクリプト完了時は新規・更新された PDF へ自動切替）
4. **フィット範囲変更**: `RF/rf_fit_conf.txt`, `RF/RF_PHC_param.txt`, `T0/t0_fit_conf.txt`, `TOF/tof_mip_fit_range.txt`, `TOF/tof_stof_fit_range.txt`, `TOF/tof_cstof_fit_range.txt` を**左ペイン内**で Form/Raw 編集（右の PDF を拡大・閲覧しながら編集可能。`Form` ⇄ `Raw` 切替時に相互同期・検証、未保存時の離脱確認、保存前のバリデーションと `param-maker/config/backup/` バックアップに対応）
5. **param_writer 実行**: 実行コマンドを確認モーダルで表示してから直接実行（表示中 run と異なる `filename_run` を書き換える場合は確認モーダルで警告を表示）

## ログ・ジョブ管理

- Console Log は普段非表示で、上部 **`Log`** ボタンをクリックすると開きます。
- 実行ログは自動で `gui/.cache/logs/gui_YYYYmmdd.log` に保存されます。
- **`Jobs`** ボタンから**実行中のジョブ**（`tmux` Submitter セッション・`runmanager/stat/*.json`・`bjobs` LSF 状態を集約。GUI を一度終了して再起動した後も継続して表示）および各履歴を確認できます。GUI 起動中の Submitter は個別ログ表示・監視停止もでき、実行中ジョブがある場合は `Jobs (N 実行中)` と表示されます。
- Submitter の個別ログは `gui/.cache/logs/submitter_*.log` に保存されます。

## ファイル変更の範囲

GUI 自身が直接ファイルを作成・編集するのは以下のみです：

- **フィット範囲の「保存」ボタン**: `param-maker/config/<対象>.txt`（git 管理外）。内容が変更される場合は事前に `param-maker/config/backup/` へバックアップを作成します。
- **ログ・一時ディレクトリ**: `gui/.cache/logs/` および `gui/.cache/tmp/`（いずれも `.gitignore` 済み）。

run 切り替え、PDF 閲覧、`Jobs` 表示、および **Submitter / スクリプト / `param_writer` の確認モーダル表示・キャンセル**自体は副作用ゼロで、承認後にのみ各コマンドを実行します。

## テスト・検証

```bash
cd ~/analysis-tools/gui
python3 -m compileall app tests
pytest -v
python3 -m app.web.server --check-only
```
