# Counter Calibration GUI

`analysis-tools` の Counter 系（**RF / T0 / TOF / TAG**）キャリブレーション（`ver 2.0` フロー）を、ブラウザ上で上から順番に進められる Web GUI です。

- **Run 番号を入れるだけ**で、その Run で実行すべき手順（モード切り替え / 100 run毎 / 10 run毎）を自動表示
- **Submitter・スクリプト・`param_writer`** を、実行前にコマンドを確認しながらクリックだけで実行
- **PDF を横で見ながら**フィット範囲を編集・保存（自動バックアップ付き）
- **バッチジョブ（`tmux` / `runmanager` / `bjobs`）の進捗やログ**を同じ画面から確認
- 追加パッケージのインストール不要（Python 標準機能のみで動作）

---

## 1. セットアップ（初回のみ）

`analysis-tools`（事前に `./install.sh` 実行済みのもの）の中に、`gui` という名前で clone します。

```bash
cd ~/analysis-tools   # 自分の analysis-tools がある場所へ移動
git clone https://github.com/Dona1228/analysis-tools-gui.git gui
```

※ `analysis-tools` 側の `.gitignore` で `/gui` は除外されているため、そのまま clone して構いません。

---

## 2. 起動とブラウザでの開き方

> [!WARNING]
> **アクセスサーバー（`sshcc*.kek.jp` 等）では使わないでください**  
> KEKCC の規約により、アクセスサーバーでのポート転送は禁止されています。アクセスサーバー上での起動やアクセスサーバー経由の接続は行わず、**ワークサーバーへ直接接続**して利用してください。

まず、ワークサーバー上で GUI を起動します：

```bash
cd ~/analysis-tools/gui
./launch.sh
```

起動すると、ターミナルに **`Auth URL`（`http://127.0.0.1:18xxx/?token=...`）** と接続案内が表示されます。あとは普段の接続方法に合わせてブラウザで開きます。

### パターン A: VS Code（Remote-SSH）を使っている場合

ターミナルに表示された **`Auth URL`** を、そのまま手元 PC のブラウザで開きます（ターミナル上の URL を `Ctrl` + クリック / `Cmd` + クリックでも開けます）。

### パターン B: 通常のターミナル（SSH）を使っている場合

1. **手元 PC** で新しいターミナルをもう 1 つ開き、`./launch.sh` の出力に表示された **`ssh -L ...` のコマンド**をコピーして実行します（`<work-server-host>` の部分は普段接続しているワークサーバー名に置き換えてください）：
   ```bash
   # 実行例（ポート番号は ./launch.sh の画面に表示されたものをそのまま使います）
   ssh -L 18xxx:127.0.0.1:18xxx <work-server-host>
   ```
2. ログインできたら、**手元 PC** のブラウザで `./launch.sh` の画面に表示された **`Auth URL`（`http://127.0.0.1:18xxx/?token=...`）** を開きます。

### 終了するとき
- `./launch.sh` を動かしているターミナルで **`Ctrl-C`** を押すと終了します（GUI を終了しても、投入済みのバッチジョブは止まりません）。
- 表示される `Auth URL`（`?token=...`）は本人確認を兼ねているため、他の人に URL を共有しないでください。

---

## 3. 使い方（キャリブレーションの進め方）

### Step 1: Run 番号を入力する

画面上部の `Run:` に番号を入力して `適用`（または `Enter`）を押します。  
`calib-run-map`（`RF.toml` / `TOF.toml`）をもとに解析内容が自動判定され、**その Run で必要なステップだけ**が画面左側に表示されます。

- `◀` / `▶` ボタン（または入力欄で `↓` / `↑` キー）で、前後のキャリブレーション対象 Run に移動できます。

| 自動判定されるモード | 対象となる Run（`calib-run-map` の `filename_run`） | 表示されるステップ |
|---|---|---|
| **モード切り替え** | `RF.toml`（`FILLING` / `HDPRM`）に登録されている Run | ① → ② → ③ → ④ → ⑤ |
| **変則パターン（要確認）** | 上記以外で `RF.toml`（`HDPHC`）に登録されている Run | ① を除いた該当ステップ（確認メッセージを表示） |
| **100 runに1回** | 上記以外で `TOF.toml`（`HDPHC`）に登録されている Run | ③ → ④ → ⑤ |
| **10 runに1回** | 上記以外で `TOF.toml`（`HDPRM`）に登録されている Run | ③ |

<details>
<summary>各ステップ（①〜⑤）で実行する内容の一覧（クリックで展開）</summary>

| ステップ | 対象 | Submitter | スクリプト | フィット範囲の設定ファイル | `param_writer` |
|:---:|---|---|---|---|---|
| **①** | RF | `Counter_hodo` | `rf_01_rf_param.py` | `RF/rf_fit_conf.txt` | `HDPRM RF`, `USER RF` |
| **①** | TOF raw | `Counter_hodo` | `tof_01_tdc_param.py`, `tof_02_adc_param.py` | `TOF/tof_mip_fit_range.txt` | `HDPRM TOF_raw` |
| **①** | T0 | `Counter_hodo` | `t0_01_update_param.py` | `T0/t0_fit_conf.txt` | `HDPRM T0` |
| **①** | TAG | `Counter_hodo` | `tag_pl_01_hdprm_tdc.py`, `tag_sf_01_hdprm_tdc.py` | — | `HDPRM TAG_PL`, `HDPRM TAG_SF` |
| **②** | RF PHC | `RF_phc` | `rf_02_rf_phc_param.py` | `RF/RF_PHC_param.txt` | `HDPHC RF_PHC` |
| **③** | TOF ttof-stof | `TOF_hyps_2run` | `tof_03_ttof_stof_param.py` | `TOF/tof_stof_fit_range.txt` | `HDPRM TOF_col` |
| **④** | TOF PHC | `TOF_phc` | `tof_04_phc_param.py` | — | `HDPHC TOF_PHC` |
| **⑤** | TOF ttof-cstof | `TOF_hyps_2run` | `tof_05_ttof_cstof_param.py` | `TOF/tof_cstof_fit_range.txt` | `HDPHC TOF_PHC_col` |

</details>

---

### Step 2: ステップ内のボタンを `1` → `4` の順に進める

各ステップの枠内には、作業順にボタンが並んでいます。実行ボタンを押すと**確認ダイアログ**が出るので、コマンドを確認してから実行してください。

1. **`1. Submitter`（バッチジョブの投入）**
   - バッチジョブを投入します。裏で実行されるため、進捗は画面上部の **`Jobs`** ボタンからいつでも確認できます。
2. **`2. スクリプト実行`（フィット・パラメータ作成）**
   - ジョブが終わったらスクリプトを順番に実行します。完了すると、画面右側のプレビューが新しくできた PDF に自動で切り替わります。
3. **`3. PDF確認 / フィット範囲`（結果チェック・範囲の微調整）**
   - 右側に表示された PDF を見て、きれいにフィットできているか確認します（`PDF最大化` で大きく表示できます）。
   - フィット範囲を調整したいときは **`フィット範囲`** を押すと、右の PDF を見ながら左側で数値を編集できます（表形式の `Form` とテキスト直接編集の `Raw` を切り替え可能）。
   - `保存` を押すと自動でバックアップが作られた上で保存されます。保存したら、もう一度 **`2. スクリプト実行`** を押して PDF を確認し直します。
4. **`4. param_writer`（`param/` の更新と Git への反映）**
   - フィット結果に問題がなければ実行します。`param/` 内のファイルを書き換え、`gitpush.py` によるコミット・プッシュまで行います。
   - ※ 表示中の Run と異なる Run 番号のパラメータファイルを書き換える場合は、誤操作防止のため確認画面に警告が出ます。

---

## 4. ジョブとログの確認（画面上部のボタン）

- **`Jobs` ボタン（バッチジョブの状況確認）**
  - 現在動いているジョブ（`tmux` / `runmanager` / `bjobs`）をまとめて確認できます。
  - GUI から起動した Submitter のログ表示や「監視停止」（※GUI での待ち受けだけをやめ、バッチジョブ自体はそのまま継続させる操作）も行えます。
- **`Log` ボタン（スクリプトの実行ログ）**
  - スクリプトや `param_writer` の出力をリアルタイムで確認できます。途中で止めたいときは上部の **`停止`** ボタンを押すと強制終了できます。

---

## 5. よくある質問・困ったときは

- **`403 Forbidden（認証が必要です）` と表示される**
  - `./launch.sh` を起動し直すと URL の `?token=...` が毎回新しくなります。ターミナルに表示されている最新の **`Auth URL`** を開き直してください。
- **「出力先ディレクトリが存在しません」と出てスクリプトを実行できない**
  - 先にそのステップの **`1. Submitter`** を実行して完了させてください（Submitter によって `output/` 内のディレクトリが作られてからスクリプトが動く仕組みになっています）。
- **同じワークサーバーで他の人と同時に使っても大丈夫？**
  - **担当する Run 番号が別であれば問題ありません**（ポート番号はユーザーごとに自動で分かれます）。
  - ただし、**同じ Run 番号の同時作業**や **`param_writer` の同時実行**は共有ファイルがぶつかるため避けてください。
- **ブラウザを閉じたり `Ctrl-C` で GUI を止めたら、バッチジョブも止まる？**
  - **止まりません。** ジョブは `tmux` / LSF 上でそのまま動き続け、GUI を起動し直せば `Jobs` から再び状況を確認できます。
- **編集したフィット範囲を元に戻したい**
  - 初期テンプレートに戻す場合：編集画面下の `Template` を押してから `保存` を押してください。
  - 以前の保存状態に戻す場合：`param-maker/config/backup/` に過去のバックアップが自動で残っています。
- **ポート番号を固定したい / 使う Python を指定したい**
  - ポート固定：`GUI_PORT=18500 ./launch.sh`
  - Python 指定：`GUI_PYTHON=/path/to/python3 ./launch.sh`

---

## 6. 補足・開発者向け情報

- **GUI が直接作成・変更するファイル**:
  - フィット範囲を `保存` したときの `param-maker/config/<対象>.txt`（および `param-maker/config/backup/` へのバックアップ）
  - ログ・一時ファイル用の `<gui>/.cache/`（`.gitignore` 済み、本人のみ読み書き可能な `chmod 700`）
  - ※ Run 番号の切り替え・PDF 閲覧・`Jobs` 確認・確認ダイアログのキャンセルだけでは、ファイルの変更やジョブ投入は一切行われません。
- **設計書・API 仕様**: [DESIGN.md](DESIGN.md)
- **動作確認・テスト実行**:
  ```bash
  cd ~/analysis-tools/gui
  python3 -m compileall app tests
  pytest -v
  python3 -m app.web.server --check-only
  ```
