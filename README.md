# Counter Calibration GUI

`analysis-tools` の Counter 系（**RF / T0 / TOF / TAG**）キャリブレーション（`ver 2.0` フロー）を、ブラウザ上で順番どおり安全に進めるためのローカル Web UI です。

- **Run 番号から自動判定**: `calib-run-map` を参照し、必要な解析モードとステップ（①〜⑤）だけを自動表示
- **確認ダイアログ付き実行**: `Submitter`・解析スクリプト・`param_writer` はすべて実行前にコマンドを確認
- **PDF 閲覧＋フィット範囲編集**: 右に PDF を表示したまま、左で設定ファイルを編集・検証・自動バックアップ保存
- **ジョブ・ログの一元確認**: `tmux` / `runmanager` / `bjobs` の稼働状況と実行ログを上部バーから確認
- **追加インストール不要**: Python 3.10+ 標準ライブラリのみで動作（`127.0.0.1` 限定バインド・外部通信なし）

> 内部アーキテクチャ・セキュリティ設計・HTTP API 仕様は [DESIGN.md](DESIGN.md) を参照してください。

---

## 目次
1. [セットアップ（初回のみ）](#1-セットアップ初回のみ)
2. [起動・ブラウザ接続・終了](#2-起動ブラウザ接続終了)
3. [使い方（キャリブレーション手順）](#3-使い方キャリブレーション手順)
4. [ジョブ監視とログ確認](#4-ジョブ監視とログ確認)
5. [よくある質問・トラブルシューティング](#5-よくある質問トラブルシューティング)
6. [ファイル変更範囲と開発・検証](#6-ファイル変更範囲と開発検証)

---

## 1. セットアップ（初回のみ）

### 前提環境
- `~/analysis-tools` で `./install.sh` が完了していること
- Python 3.10 以上が利用できること（`python3 --version` で確認。別パスを使う場合は起動時に `GUI_PYTHON=/path/to/python3` を指定可能）

### インストール
親リポジトリ `analysis-tools` の `.gitignore` で `/gui` が除外されているため、`~/analysis-tools/gui` にそのまま clone します。

```bash
cd ~/analysis-tools
git clone https://github.com/Dona1228/analysis-tools-gui.git gui
```

> 別ディレクトリ名で clone しても動作します。ログや一時ファイル（`.cache/`）はそのディレクトリ配下に作成されます。

---

## 2. 起動・ブラウザ接続・終了

> [!WARNING]
> **KEKCC 規約上の注意**  
> アクセスサーバー（`sshcc*.kek.jp` 等）ではポートフォワーディングが禁止されています。アクセスサーバー上での起動やアクセスサーバー経由のポート転送は行わず、**ワークサーバーへの直接接続**など KEKCC 規約で許可された経路でのみ利用してください。

### 方法 A: VS Code Remote-SSH を使う場合（推奨）

1. VS Code でワークサーバーに接続し、ターミナルで起動します：
   ```bash
   cd ~/analysis-tools/gui
   ./launch.sh
   ```
2. ターミナルに出力された **`Auth URL`（`http://127.0.0.1:<PORT>/?token=...`）** を手元 PC のブラウザで開きます（ポートは VS Code が自動転送します）。

### 方法 B: 通常の SSH ターミナルを使う場合

1. ワークサーバー上で起動し、表示された **`<PORT>`** と **`Auth URL`** を控えます：
   ```bash
   cd ~/analysis-tools/gui
   ./launch.sh
   ```
2. **手元 PC** の別ターミナルでポート転送を張ります：
   ```bash
   ssh -L <PORT>:127.0.0.1:<PORT> <work-server-host>
   ```
   ※ ポートは UID ごとに固定計算（`18000 + UID % 10000`）されるため、2 回目以降は先に同じ `<PORT>` で `ssh -L` を張って接続しても構いません。
3. **手元 PC** のブラウザで **`Auth URL`（`http://127.0.0.1:<PORT>/?token=...`）** を開きます。

### 終了方法・ポート・認証の仕様
| 項目 | 仕様 |
|---|---|
| **終了方法** | `./launch.sh` を実行しているターミナルで `Ctrl-C`（フォアグラウンド実行のみ。終了しても `tmux` / LSF ジョブは継続します） |
| **ポート番号** | UID ベースの自動割当（使用中なら空きポートへ自動フォールバック）。固定する場合は `GUI_PORT=8766 ./launch.sh`（明示指定時はフォールバックなし） |
| **トークン認証** | 起動ごとにランダムなトークンを生成。初回アクセス時に Cookie（`HttpOnly; SameSite=Strict`）へ保存され、URL バーから `?token=...` は自動で消えます。**`Auth URL` は他人に共有しないでください** |

---

## 3. 使い方（キャリブレーション手順）

### 画面構成
- **上部バー**:
  - `Run:` 入力欄（`Enter` で適用、`◀` / `▶` ボタンまたは `↓` / `↑` キーで前後の有効 run へ移動）
  - 自動判定された解析モード表示
  - `更新` / `Jobs`（稼働中ジョブ監視） / `Log`（スクリプト出力） / `停止`（スクリプト実行中のみ表示）
- **左ペイン**: 自動判定されたステップカード一覧（`フィット範囲` を押すと設定エディタに切り替わります）
- **右ペイン**: PDF / PNG プレビュー（`PDF最大化` で全幅表示、PNG はズーム・`Fit`・`100%` に対応）

---

### Step 1: Run 番号を入力する

`Run:` に番号を入力して `適用` を押すと、`calib-run-map/{RF,TOF}.toml` の `filename_run` から以下の優先順で解析モードが自動判定されます。

| 優先順 | 判定モード | 条件（`filename_run` 一致） | 表示されるステップ |
|---:|---|---|---|
| 1 | **モード切り替え** | `RF.toml`（`FILLING` / `HDPRM`） | ① → ② → ③ → ④ → ⑤ |
| 2 | **変則パターン（要確認）** | 上記以外で `RF.toml`（`HDPHC`） | ① を除いた該当ステップ（上部に確認アラートを表示） |
| 3 | **100 runに1回** | 上記以外で `TOF.toml`（`HDPHC`） | ③ → ④ → ⑤ |
| 4 | **10 runに1回** | 上記以外で `TOF.toml`（`HDPRM`） | ③ |
| - | **無効な run 番号** | いずれにも含まれない | 警告と、その run をカバーする有効 `filename_run` 候補ボタンを表示 |

#### ステップ ①〜⑤ の内容一覧
| ステップ | 対象 | Submitter | スクリプト | フィット範囲 Config | `param_writer` |
|:---:|---|---|---|---|---|
| **①** | RF | `Counter_hodo` | `rf_01_rf_param.py` | `RF/rf_fit_conf.txt` | `HDPRM RF`, `USER RF` |
| **①** | TOF raw | `Counter_hodo` | `tof_01_tdc_param.py`, `tof_02_adc_param.py` | `TOF/tof_mip_fit_range.txt` | `HDPRM TOF_raw` |
| **①** | T0 | `Counter_hodo` | `t0_01_update_param.py` | `T0/t0_fit_conf.txt` | `HDPRM T0` |
| **①** | TAG | `Counter_hodo` | `tag_pl_01_hdprm_tdc.py`, `tag_sf_01_hdprm_tdc.py` | — | `HDPRM TAG_PL`, `HDPRM TAG_SF` |
| **②** | RF PHC | `RF_phc` | `rf_02_rf_phc_param.py` | `RF/RF_PHC_param.txt` | `HDPHC RF_PHC` |
| **③** | TOF ttof-stof | `TOF_hyps_2run` | `tof_03_ttof_stof_param.py` | `TOF/tof_stof_fit_range.txt` | `HDPRM TOF_col` |
| **④** | TOF PHC | `TOF_phc` | `tof_04_phc_param.py` | — | `HDPHC TOF_PHC` |
| **⑤** | TOF ttof-cstof | `TOF_hyps_2run` | `tof_05_ttof_cstof_param.py` | `TOF/tof_cstof_fit_range.txt` | `HDPHC TOF_PHC_col` |

---

### Step 2: 各ステップのボタンを `1` → `4` の順に実行する

各ステップカード内のボタンは作業順に並んでいます。実行系ボタンはすべて**確認ダイアログでコマンドを確認してから実行**されます。

1. **`1. Submitter`（バッチジョブ投入）**
   - バックグラウンドで並行実行されます（他のスクリプト実行と並行可能）。
   - 同一 `(run, key)` の二重起動は防止され、同じ run の `tmux` セッションが稼働中の場合は確認ダイアログに警告が出ます。
   - `param/` 初期化（`conf.sh`）の実行中は、競合防止のため他の Submitter 起動や `param_writer` が一時ブロックされます。
2. **`2. スクリプト実行`（パラメータ作成・フィット）**
   - Submitter 完了後、各スクリプトを順番に実行します。
   - 完了すると、新規作成・更新された PDF に右ペインのプレビューが自動で切り替わります。
3. **`3. PDF確認 / フィット範囲`（結果確認・再フィット調整）**
   - `PDF: ...` ボタンを押すと右ペインに表示されます。
   - フィット範囲を調整する場合は `フィット範囲` を押すと、右の PDF を見ながら左ペインで設定ファイルを編集できます：
     - `Form`（表・フォーム入力）と `Raw`（テキスト直接編集）を相互変換・構文チェック付きで切り替え可能
     - `保存` 時に値・範囲バリデーションを行い、既存ファイルがある場合は `param-maker/config/backup/` に自動バックアップを作成
     - 保存後、もう一度 `2. スクリプト実行` を走らせて PDF を再確認します
4. **`4. param_writer`（共有 `param/` 更新・Git 反映）**
   - フィット結果に問題がなければ実行します。共有の `param/` ファイルを更新し、`gitpush.py` でコミット・プッシュします。
   - 表示中の run と異なる `filename_run` のパラメータを書き換える場合は、ボタンと確認ダイアログに `⚠` 警告が表示されます。

---

## 4. ジョブ監視とログ確認

上部バー右側のボタンから、いつでも実行状況を確認できます。

| ボタン | 確認・操作できる内容 | ログ保存先 |
|---|---|---|
| **`Jobs`** | ・実行中ジョブ一覧（稼働中は `Jobs (N 実行中)` と表示）<br>・`runmanager/stat/*.json` / `tmux` セッション / LSF `bjobs` サマリ<br>・GUI から起動した Submitter の個別ログ表示と **「監視停止」**（※監視プロセスのみ停止し、`tmux` / LSF ジョブは継続） | `<gui>/.cache/logs/submitter_*.log` |
| **`Log`** | ・解析スクリプト / `param_writer` のリアルタイム出力と終了コード表示<br>・実行中の **`停止`**（子プロセスの `root.exe` 等を含めてプロセスグループごと終了） | `<gui>/.cache/logs/gui_YYYYmmdd.log` |

---

## 5. よくある質問・トラブルシューティング

- **`403 Forbidden（認証が必要です）` と表示される**
  - GUI を再起動すると認証トークンが新しくなります。ターミナルに表示されている最新の **`Auth URL`（`?token=...` 付き）** を開き直してください。
- **「出力先ディレクトリが存在しません」と出てスクリプトを実行できない**
  - 共有の `output/` に空ディレクトリを自動作成しない安全設計のためです。先に該当ステップの `1. Submitter` を完了させて `output/{pdf,txt}/runNNNNN` が生成されてから実行してください。
- **同じワークサーバーで複数人が同時に使っても大丈夫？**
  - **担当 run が分かれていれば問題ありません**（ポートは UID ごとに分離され、認証トークンで他ユーザーからの誤接続も遮断されます）。
  - ただし、**同じ run 番号の同時作業**や **`param_writer` の同時実行**は共有 `output/`・`param/` が競合するため避けてください。
- **ブラウザを閉じたり `./launch.sh` を `Ctrl-C` で止めるとバッチジョブも止まる？**
  - **止まりません。** `tmux` / LSF 上のジョブは継続し、GUI を再起動すれば `Jobs` から再び状況を確認できます。
- **フィット範囲の編集を初期状態や前の状態に戻したい**
  - テンプレートに戻す場合: エディタ下部の `Template` → `保存` を押してください。
  - 過去の保存内容に戻す場合: `param-maker/config/backup/<対象>.bak.<日時>` に自動バックアップが残っています。

---

## 6. ファイル変更範囲と開発・検証

### GUI が直接作成・更新するファイル
- **フィット範囲の `保存` 時のみ**: `param-maker/config/<対象>.txt`（git 管理外。更新前に `param-maker/config/backup/` へバックアップ作成）
- **ログ・一時領域**: `<gui>/.cache/logs/` および `<gui>/.cache/tmp/`（`.gitignore` 済み、`chmod 700`）

※ Run の切り替え、PDF 閲覧、`Jobs` 表示、および確認ダイアログの表示・キャンセル自体は、ファイル変更やジョブ投入を一切行いません（承認後の `Submitter` / スクリプト / `param_writer` がそれぞれの本来の処理を実行します）。

### 開発・テストコマンド
```bash
cd ~/analysis-tools/gui
python3 -m compileall app tests
pytest -v
python3 -m app.web.server --check-only
```
