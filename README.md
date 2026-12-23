# analysis-tools Counter Calibration GUI

Counter 系（**RF / T0 / TOF / TAG**）キャリブレーション手順（`ver 2.0` フロー）を順番に実行するための、**Python 標準ライブラリのみ（`127.0.0.1` 限定バインド）の軽量ローカル Web UI** です。

設計判断・アーキテクチャ・API 仕様・拡張方針は [DESIGN.md](DESIGN.md) を参照してください。

## セットアップ

親リポジトリ `analysis-tools` の `.gitignore` で `/gui` が除外されているため、独立したリポジトリとしてそのまま `~/analysis-tools/gui` に配置できます：

```bash
cd ~/analysis-tools
git clone <repository-url> gui
```

## 起動とアクセス方法

> [!WARNING]
> **KEKCC 規約上の注意**: アクセスサーバー（`sshcc*.kek.jp` 等）ではポートフォワーディングが許可されていません。アクセスサーバー上での起動や、アクセスサーバーを経由した SSH / VS Code ポートフォワーディングは行わず、KEKCC 規約で許可された接続先（ワークサーバーへの直接接続等）でのみ利用してください。

```bash
cd ~/analysis-tools/gui
./launch.sh
```

- **VS Code Remote-SSH**: 自動転送されるポート `8765` を開き、ブラウザで `http://127.0.0.1:8765/`
- **通常の SSH ターミナル**: 手元 PC で `~/.ssh/config` のエイリアス（例: `kekcc_work`）を使って転送してから `http://127.0.0.1:8765/`
  ```bash
  ssh -N -L 8765:127.0.0.1:8765 <ssh-host-alias>
  ```

> サーバーは `127.0.0.1` のみにバインドし、フォアグラウンド実行のみで Ctrl-C で終了します。

## 対応フロー（Counter 系 ver 2.0・自動判定）

モード切り替えのタブは置かず、入力した run 番号と `calib-run-map/{RF,TOF}.toml` の `filename_run` から実行すべき解析を自動判定します：

1. **`RF.toml` の `filename_run` に含まれる** → **モード切り替えの時**（① → ② → ③ → ④ → ⑤）
2. 上記以外で **`TOF.toml`（`HDPHC`）の `filename_run` に含まれる** → **100runに1回param**（③ → ④ → ⑤）
3. 上記以外で **`TOF.toml`（`HDPRM`）の `filename_run` に含まれる** → **10runに1回param**（③）
4. **いずれにも含まれない** → **無効な run 番号**として警告を表示（カバーする `filename_run` があれば候補ボタンを表示）

上部バーの **`◀` / `▶`** ボタン（または入力欄での `↓` / `↑` キー）で、前後の有効な run 番号へ直接移動できます。

各ステップで実行コマンドを記載したボタンを上から順に配置しています：
1. **Submitter**: 実行コマンドを確認モーダルで表示してから起動（通常スクリプトとは分離してバックグラウンドで並行実行でき、同一 `(run, key)` の重複起動はガード）
2. **スクリプト実行**: `rf_01`, `tof_01`, `tof_02`, `t0_01`, `tag_pl_01`, `tag_sf_01`, `rf_02`, `tof_03`, `tof_04`, `tof_05`
3. **PDF 確認**: 右側の大型プレビュー領域に即表示（`PDF最大化` で全幅表示、PNG ズーム対応）
4. **フィット範囲変更**: `RF/rf_fit_conf.txt`, `RF/RF_PHC_param.txt`, `T0/t0_fit_conf.txt`, `TOF/tof_mip_fit_range.txt`, `TOF/tof_stof_fit_range.txt`, `TOF/tof_cstof_fit_range.txt` を**左ペイン内**で Form/Raw 編集（右の PDF を拡大・閲覧しながら編集可能。保存前にバリデーションと `param-maker/config/backup/` バックアップ）
5. **param_writer 実行**: 実行コマンドを確認モーダルで表示してから直接実行

## ログ

- Console Log は普段非表示で、上部 **`Log`** ボタンをクリックすると開きます。
- 実行ログは自動で `gui/.cache/logs/gui_YYYYmmdd.log` に保存されます。
- **`Jobs`** ボタンから**実行中のジョブ**（`tmux` Submitter セッション・`runmanager/stat/*.json`・`bjobs` LSF 状態を集約。GUI を一度終了して再起動した後も継続して表示）および各履歴を確認できます。GUI 起動中の Submitter は個別ログ表示・監視停止もでき、実行中ジョブがある場合は `Jobs (N 実行中)` と表示されます。
- Submitter の個別ログは `gui/.cache/logs/submitter_*.log` に保存されます。

## テスト・検証

```bash
cd ~/analysis-tools/gui
python3 -m compileall app tests
pytest -v
python3 -m app.web.server --check-only
```
