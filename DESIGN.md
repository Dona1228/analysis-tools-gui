# analysis-tools Counter Calibration GUI — 設計書（試作 v0.1）

本書は `~/analysis-tools/gui/` に実装した Counter 系（RF / T0 / TOF / TAG）キャリブレーション支援 GUI の設計判断・構成・仕様・拡張指針をまとめたものです。

---

## 1. 目的と設計判断（ADR）

### 目的
- `~/analysis-tools` の Counter 系キャリブレーション手順（`ver 2.0` フロー表）を、Run 番号入力から **Submitter → スクリプト実行 → PDF 確認 → フィット範囲編集 → param_writer** の順に迷わず実行できる GUI を提供する。
- `analysis-tools` 本体のスクリプト・TOML 形式・共有 `param/` の規約を変更せず、`gui/` 配下のみで完結させる。

### 技術選定の経緯
| 案 | 評価 | 結果 |
|---|---|---|
| PySide6 + Qt Quick（X11 転送） | ソフトウェア描画のフルフレーム転送が SSH 越しに非常に重く、`libxcb-cursor0` も必要 | 不採用（整理済み） |
| PySide6.QtWidgets（X11 転送） | Qt Quick より改善したが、SSH X11 の往復遅延・画像転送負荷が残り実用未満 | 不採用（整理済み） |
| **ローカル Web UI（`127.0.0.1` + `ssh -L` / VS Code 転送）** | UI 描画・スクロール・PDF 閲覧（ブラウザ標準ビューア）が手元 PC で完結し圧倒的に軽快。Python 標準ライブラリのみで追加依存・CDN ゼロ | **採用** |

### 原則（Single Source of Truth）
- `calib-run-map/*.toml` のパースは独自実装せず、`script/module/calib_run_map.py` をそのまま import する。
- `param_writer` の実行は `COUNTER_WRITER_ALLOWLIST` で許可された `(param_type, detector)` のみに限定する。
- 共有 `param/` の書き換え（`param_writer`）・解析スクリプト実行・バッチ投入（`Submitter.py`）は事前コマンド確認モーダルを挟む（モーダル表示自体は副作用ゼロで、承認後にのみコマンドを直接実行する）。

---

## 2. KEKCC セキュリティ・運用規約への準拠

`/group/had/sks/Users/AIforKEKCC.md` を踏まえ、以下のガードをコードレベルで実装している。

1. **ループバック限定バインド＋UID ベース自動ポート**: `validate_loopback_host()` で `127.0.0.1` / `localhost` 以外（`0.0.0.0` 等）を拒否し、ソケットは常に `127.0.0.1` にバインドする。`--port` / `GUI_PORT` 未指定時は `18000 + (os.getuid() % 10000)` を基本ポートとして、使用中なら空きポートへ自動フォールバックする。
2. **起動時ワンタイムトークン認証**: `secrets.token_urlsafe(24)`（192 bit）をプロセス内部で生成し（CLI 引数・ログファイルには出力しない）、標準出力の `Auth URL`（`?token=...`）初回アクセス時に定数時間比較（`hmac.compare_digest`）で検証して、ポートスコープの `HttpOnly; SameSite=Strict` Cookie（`counter_gui_auth_<port>`）を発行して `/` へ `302` リダイレクトする。未認証リクエストはすべて `403` で拒否し、同一ワークサーバー上の他ユーザーからの誤接続・アクセスを防止する。
3. **フォアグラウンド実行のみ**: デーモン化・自動再起動・定期バッチ投入は行わず、`Ctrl-C` で終了する。
4. **Host / Origin チェック**: `Host` および `POST` の `Origin` ヘッダーのホスト名が `127.0.0.1` / `localhost` / `::1` 以外なら `403` で拒否する（DNS rebinding・CSRF 対策、IPv6 ループバックアクセス対応）。
5. **パス閉じ込め（Path Confinement）**: `/api/artifact` は `output/pdf` と `output/txt` 配下、`/static/*` は `app/web/static/` 配下に `.resolve()` + `is_relative_to()` で厳格に制限する。
6. **実行許可リスト（Allowlist）**:
   - スクリプト実行は `WORKFLOW_SCRIPTS_BY_ID` に定義されたもののみ。
   - Submitter 起動は `COUNTER_SUBMITTER_OPTIONS` に定義されたキーのみ。
   - `param_writer` 実行は `COUNTER_WRITER_ALLOWLIST` に定義された `(param_type, detector)` のみ。
7. **`/tmp` 非使用・権限保護**: 実行ログ（`<gui_dir>/.cache/logs/`）と `TMPDIR`（`<gui_dir>/.cache/tmp/`）は実 GUI ディレクトリ配下の `.cache/` に置き（`chmod 700`、`.gitignore` 済み）、`/tmp` は使用しない。
8. **アクセスサーバーでのポート転送禁止**: KEKCC 規約によりアクセスサーバー（`sshcc*.kek.jp` 等）ではポートフォワーディングが許可されていない。アクセスサーバー上での起動やアクセスサーバー経由のポート転送は行わず、規約で許可された接続先（ワークサーバーへの直接接続等）でのみ利用する。

---

## 3. アーキテクチャとモジュール責務

```mermaid
flowchart LR
    Browser["手元ブラウザ (PDF標準ビューア)"]
    Tunnel["VS Code Remote-SSH / ssh -L"]
    Server["app/web/server.py (127.0.0.1:8765)"]
    MapSvc["CalibMapService"]
    CfgSvc["ConfigService"]
    PwSvc["ParamWriterService"]
    JobSvc["JobMonitorService"]
    SubSvc["SubmitterJobService"]
    RunSvc["WebRunnerService"]
    Repo["analysis-tools (script/, calib-run-map/, param-maker/config/, output/, param/)"]

    Browser <--> Tunnel <--> Server
    Server --> MapSvc --> Repo
    Server --> CfgSvc --> Repo
    Server --> PwSvc --> Repo
    Server --> JobSvc --> Repo
    Server --> SubSvc --> Repo
    Server --> RunSvc --> Repo
```

### モジュール一覧
| パス | 責務 |
|---|---|
| `launch.sh` | Python 3（`GUI_PYTHON` / `python3`）の配置ディレクトリを `PATH` 先頭に追加し、Web UI（`127.0.0.1`、未指定時は UID ベース自動ポート＋フォールバック、`GUI_PORT` 指定時は固定）を起動。`TMPDIR` を `<gui_dir>/.cache/tmp`（`chmod 700`）に設定 |
| `app/paths.py` | リポジトリ内パスの一元管理（`RepoPaths`、`gui_root` による実 GUI ディレクトリ解決）と `script/` import 補助 |
| `app/workflow_registry.py` | Counter 系 `ver 2.0` 手順（モード・ステップ①〜⑤・スクリプト・PDF パターン・Config・writer）の宣言的定義 |
| `app/services/calib_map_service.py` | `calib_run_map.py` ラッパー、モード自動判定、前後有効 run 算出、ステップ評価・PDF 探索 |
| `app/services/config_service.py` | 全 6 種フィット範囲設定のパース・バリデーション・コメント保持シリアライズ・バックアップ付き原子書き込み |
| `app/services/param_writer_service.py` | `param_writer.py` の許可リスト検証とコマンド構築 |
| `app/services/job_monitor_service.py` | `tmux list-sessions`・`runmanager/stat/*.json`（`fcntl.LOCK_SH` 共有ロック付き）・`bjobs -w` の読み取り専用監視と「実行中のジョブ」集約（`session`/`batch` 単位での GUI ジョブ紐付け、6 時間超の放置非 Submitter JSON 除外） |
| `app/services/submitter_job_service.py` | Submitter 専用の並行プロセス管理（`start_new_session` + `os.killpg` 停止、`stdin=DEVNULL`、`GIT_TERMINAL_PROMPT=0`）・`conf.sh` 初期化フェーズ追跡・重複 `(run, key)` 起動ガード・個別ログ永続化（`gui/.cache/logs/submitter_*.log`） |
| `app/services/web_runner_service.py` | 単一子プロセスの実行管理（`start_new_session` + `os.killpg` 停止による `root.exe` 孤児化防止、`stdin=DEVNULL`、`GIT_TERMINAL_PROMPT=0`）・単調増加オフセットの増分ログバッファ・`gui/.cache/logs/gui_YYYYmmdd.log` への自動永続化 |
| `app/web/server.py` | ループバック限定 `ThreadingHTTPServer`、UID ベース自動ポート＋フォールバック、起動時トークン認証（`HttpOnly; SameSite=Strict` Cookie）、REST JSON API / 静的・成果物配信 |
| `app/web/static/{index.html,styles.css,app.js}` | 外部依存ゼロのフロントエンド UI |

---

## 4. Counter ワークフロー仕様（ver 2.0）とモード自動判定

### モード自動判定ルール（タブ分割なし）
ユーザー入力の `run` 番号に対し、以下の優先順で判定する：

1. `RF.toml`（`FILLING` / `HDPRM`）の `filename_run` に含まれる → **`mode_switch`（モード切り替え）**：① → ② → ③ → ④ → ⑤
2. 上記以外で `RF.toml`（`HDPHC`）の `filename_run` に含まれる → **`rf_phc_update`（変則パターン（要確認））**：Step ① を除外し、解析内容確認のアラートを表示（`TOF.HDPHC` にも一致すれば ②〜⑤、`TOF.HDPRM` のみなら ②〜③、それ以外は ②）
3. 上記以外で `TOF.toml`（`HDPHC`）の `filename_run` に含まれる → **`every_100_runs`（100 runに1回）**：③ → ④ → ⑤
4. 上記以外で `TOF.toml`（`HDPRM`）の `filename_run` に含まれる → **`every_10_runs`（10 runに1回）**：③
5. いずれにも含まれない → **無効な run 番号**として警告表示（対象 run をカバーする `filename_run` があれば候補ボタンを提示）

`all_valid_runs = sorted(rf_hdprm_runs | rf_hdphc_runs | tof_hdphc_runs | tof_hdprm_runs)` から `prev_valid_run` / `next_valid_run` を算出し、上部バーの `◀` / `▶` ボタン（および入力欄の `↓` / `↑` キー）で有効な run 番号間を直接移動できる。

### ステップ対応表
| 順 | Submitter | 項目 | スクリプト（引数） | 主な PDF 探索パターン | フィット範囲 Config | `param_writer` |
|---|---|---|---|---|---|---|
| ① | `Counter_hodo` | RF | `rf_01_rf_param.py` (`filename_run`) | `rf_full_runNNNNN.*` | `RF/rf_fit_conf.txt` | `HDPRM RF`, `USER RF` |
| ① | `Counter_hodo` | TOF raw | `tof_01_tdc_param.py`, `tof_02_adc_param.py` (`filename_run`) | `tof_ud_calib_*_runNNNNN.*`, `make_TOF_ADC_param_NNNNN.*` | `TOF/tof_mip_fit_range.txt` | `HDPRM TOF_raw` |
| ① | `Counter_hodo` | T0 | `t0_01_update_param.py` (`filename_run`) | `update_T0_param_NNNNN.*` | `T0/t0_fit_conf.txt` | `HDPRM T0` |
| ① | `Counter_hodo` | TAG | `tag_pl_01_hdprm_tdc.py`, `tag_sf_01_hdprm_tdc.py` (`target_run`) | `runNNNNN_TAG_PL_HDPRM_TDC.*`, `runNNNNN_TAG_SF_HDPRM_TDC.*` | — | `HDPRM TAG_PL`, `HDPRM TAG_SF` |
| ② | `RF_phc` | RF PHC | `rf_02_rf_phc_param.py` (`filename_run`) | `rf_phc_runNNNNN.*`（`*_p*.png` も対象） | `RF/RF_PHC_param.txt` | `HDPHC RF_PHC` |
| ③ | `TOF_hyps_2run` | TOF ttof-stof | `tof_03_ttof_stof_param.py` (`filename_run`) | `tof_fit_stof_runNNNNN.*`（旧 `tof_abs_fit_stof_*` 互換） | `TOF/tof_stof_fit_range.txt` | `HDPRM TOF_col` |
| ④ | `TOF_phc` | TOF PHC | `tof_04_phc_param.py` (`target_run`) | `update_PHC_TOF_NNNNN.*` | — | `HDPHC TOF_PHC` |
| ⑤ | `TOF_hyps_2run` | TOF ttof-cstof | `tof_05_ttof_cstof_param.py` (`target_run`) | `tof_fit_cstof_runNNNNN.*`（旧 `tof_abs_fit_cstof_*` 互換） | `TOF/tof_cstof_fit_range.txt` | `HDPHC TOF_PHC_col` |

> **PDF 探索の補足**: README の表記とマクロ実装の差異に対応済み（例: RF は `.pdf` の `rf_full_runNNNNN.pdf`、TOF ③/⑤ は `tof_fit_stof_runNNNNN.pdf` / `tof_fit_cstof_runNNNNN.pdf`）。さらに `filename_run`・`input_first` に加え、`return_production_run(input_first, input_last)[:2]` 側の `output/pdf/runNNNNN/` も探索する。`USER RF` の書き込み対象 run 番号は `USER.toml` の `filename_run` から解決し、`RF.HDPRM` の `filename_run` と異なる場合は第 4 引数 `input_run` を渡す。

---

## 5. HTTP API 一覧

| Method | Path | 概要 | 備考 |
|---|---|---|---|
| `GET` | `/` | Web UI 本体（`index.html`） | — |
| `GET` | `/static/<rel>` | CSS / JS 配信 | `app/web/static/` 内限定 |
| `GET` | `/api/workflow?run=<int>[&mode=<id>][&since=<offset>]` | 自動判定結果・ステップ・検出 PDF・`prev/next_valid_run`・runner 増分状態・`submitter_summary` | `mode` 省略時は自動判定、`since` でログ重複を防止 |
| `GET` | `/api/config?rel_path=<path>` | 設定ファイル（なければ template）の読み込み | 許可された 6 種のみ |
| `GET` | `/api/config/template?rel_path=<path>` | テンプレート読み込み | リセット用 |
| `GET` | `/api/jobs` | `実行中のジョブ`（`tmux` / `runmanager/stat` / `bjobs` 集約）・LSF サマリ・`runmanager/stat/*.json`・`tmux` セッション一覧 | オンデマンド取得（表示中は 5 秒ポーリング） |
| `GET` | `/api/submitter/jobs` | 実行中ジョブ一覧・GUI Submitter 一覧・サマリ | `bjobs` 非呼び出し（実行中ジョブがある間は 5 秒間隔で軽量ポーリング） |
| `GET` | `/api/submitter/log?job_id=<id>` | 指定 Submitter ジョブのメタデータとログ全文 | 未知 ID は 404 |
| `GET` | `/api/runner/status?since=<offset>` | 実行状態と増分ログチャンク | 実行中のみ 500ms ポーリング |
| `GET` | `/api/artifact?path=<abs>` | PDF / PNG / TXT をインライン配信 | `output/pdf`, `output/txt` 内限定 |
| `POST` | `/api/config/convert` | `Form` ⇄ `Raw` 相互変換と構文・値バリデーション | 副作用ゼロ |
| `POST` | `/api/config/save` | バリデーション＋バックアップ＋原子保存 | `mode: "structured" \| "raw"` |
| `POST` | `/api/workflow/run-script` | ワークフロースクリプト実行 | `WORKFLOW_SCRIPTS_BY_ID` 限定・`since` 対応・出力先ディレクトリ不在時は自動 `mkdir` せず `400` 警告（`tag_*` 除く） |
| `POST` | `/api/submitter/launch` | `Submitter.py` を `SubmitterJobService` で並行実行 | ユーザー承認後・重複 `(run, key)` / `conf.sh`・`param_writer` 並行競合は `409` |
| `POST` | `/api/submitter/stop` | 指定 Submitter 監視プロセスグループへ `SIGTERM`（3秒後 `SIGKILL`） | `tmux` / LSF ジョブは継続 |
| `POST` | `/api/param-writer/run` | `param_writer.py` 実行 | 許可リスト限定・確認モーダル必須・第 4 引数 `input_run` / `since` 対応・`conf.sh` 初期化中は `409` |
| `POST` | `/api/runner/stop` | 実行中プロセスグループへ `SIGTERM`（3秒後 `SIGKILL`） | 子 `root.exe` 孤児化を防止 |
| `POST` | `/api/runner/clear` | メモリ内ログバッファをクリア（単調増加 `next_offset` を返却） | ログファイルは保持・ポーリング競合防止 |

---

## 6. UI / UX 設計

- **デザインシステム**: **Microsoft Fluent 2（`webLightTheme`、外部依存・CDN ゼロ）** のデザイントークンを採用し、`Card`・`TabList`・`MessageBar`・`Dialog`・`DataGrid` の構成で統一。
- **スリム 1 行ヘッダー（48px）**: `Run:`（`◀` / テキスト入力 / `▶` / `適用`）、自動判定の解析内容表示（装飾なしプレーンテキスト）、`更新`、`Jobs`（実行中ジョブがある場合は件数バッジ表示。GUI 再起動後も `tmux` 等から継続検出）、`Log`（実行状態バッジ付き）、実行中のみ `停止`。
- **2 カラム構成（左 430px / 右 残り全幅）**:
  - 左ペイン（通常時）: ステップカード（`.step-card` は `flex: 0 0 auto; overflow: visible;` で下部切れを防止）。変則パターン時は最上部に警告アラートを表示。各ステップ内に `1. Submitter` → `2. スクリプト実行` → `3. PDF確認 / フィット範囲` → `4. param_writer` を縦配置し、実行コマンドをそのままボタン表記にする（Submitter・スクリプト・`param_writer` は Fluent 2 Brand ティントの統一デザインで、いずれも実行前に確認モーダルを表示）。
  - 左ペイン（編集時）: `フィット範囲` クリックで手順リストと入れ替わり、**右側の PDF を拡大・スクロールしたまま編集可能**。`Form` ⇄ `Raw` 切替時は `/api/config/convert` で相互同期・検証し、未保存のまま離脱・Run 変更・再読込・Template 適用する場合は確認ダイアログ（および `beforeunload`）を表示する。
  - 右ペイン: ブラウザ標準 PDF ビューア（`<iframe src="/api/artifact?...">`）を全高で配置。`PDF最大化` で画面幅 100% 表示が可能。スクリプト完了時は新規作成または `mtime` 更新された PDF へ自動切替する。
- **オンデマンドモーダル**: Console Log・Jobs（`実行中のジョブ` / LSF サマリ / `runmanager/stat` / `tmux`）・Submitter ログ・Submitter 確認（同一 run の稼働中 `tmux` 警告付き）・スクリプト確認・`param_writer` 確認（異 run 書き換え警告付き）はクリック時のみ `<dialog>` で表示し、通常作業時の画面領域を圧迫しない。

---

## 7. 設定ファイル編集・保存仕様

| Config（`param-maker/config/` 相対） | 形式 | 主なバリデーション |
|---|---|---|
| `RF/rf_fit_conf.txt` | `mode bunch_interval` 表 + スカラー 6 項目 | mode 名トークン検証・重複不可・空行なし許容・必須 6 項目、`bunch_interval > 0`、`peak_rank >= 1`、`bin_width_counts / tdc_counts_per_ns > 0` |
| `RF/RF_PHC_param.txt` | 10 列モード表（末尾 `root_file`/コメント保持） | mode 名トークン検証・重複不可・列数厳格検証、`de_lo < de_hi`、`rf_ylo < rf_yhi`、`nslice / rf_ny > 0` |
| `T0/t0_fit_conf.txt` | 4 グループ計 19 スカラー | 未知キー拒否・必須 19 項目、Pedestal/MIP 各 Up/Down で `lo < hi`、TDC 範囲は全 0 または Up/Down 両方で `lo < hi`、`tdc_nsigma > 0` |
| `TOF/tof_mip_fit_range.txt` | `seg ud fit_min fit_max` | `0 <= seg <= 47`、`ud ∈ {0,1}`、`(seg, ud)` 重複不可、`0 < fit_min < fit_max` |
| `TOF/tof_stof_fit_range.txt` | `seg flo fhi`（コメントのみ可） | `0 <= seg <= 47`、重複不可、`-5.0 <= flo < fhi <= 25.0`、幅 `>= 0.1` |
| `TOF/tof_cstof_fit_range.txt` | `seg flo fhi`（コメントのみ可） | `0 <= seg <= 47`、重複不可、`-5.0 <= flo < fhi <= 15.0`、幅 `>= 0.1` |

全数値項目で `NaN` / `Inf` を拒否する。保存時は既存ファイルと内容が異なる場合、`param-maker/config/backup/<rel_path>.bak.<YYYYmmdd_HHMMSS>` にバックアップを作成した後、同一ディレクトリ内一時ファイル経由の `os.replace()` で原子的に更新する。

---

## 8. テスト構成と今後の拡張方針

### ユニットテスト（`gui/tests/`）
- `test_calib_map_service.py`: 実 TOML 解決、モード自動判定（`run 7784` 変則パターン警告含む）、`prev/next_valid_run`、`resolve_script_output_dirs`、`evaluate_counter_workflow`（`run 7000` / `run 7361` PDF 検出）
- `test_config_service.py`: 全 6 種 Config のテンプレートフォールバック・保存＋バックアップ・異常値拒否（`NaN`/mode 名/`tof_mip` 0/T0 TDC 範囲/`RF_PHC_param` 列数・末尾保持/`rf_fit_conf` 空行なし）
- `test_job_monitor_service.py`: `runmanager/stat/*.json` 集計（`singlerun.py` 実ステータス対応）・欠損ディレクトリ・GUI 再起動後の実行中ジョブ検出・同一 run の `batch` 単位紐付け・放置 JSON 除外・`bjobs` フォールバック
- `test_submitter_job_service.py`: Submitter 並行実行・完了ステータス・重複 `(run, key)` 起動拒否・`run_number` 範囲検証・`start session:` 抽出と `conf_phase` 解除・監視停止
- `test_web_server.py`: ループバック制限、`Host` / `Origin` 拒否と IPv6 `[::1]` 許可、パストラバーサル拒否、モード自動判定、増分ログと単調増加クリア、`/api/config/convert`、出力先不在時の `run-script` 400 拒否、Submitter ジョブ API、`param_writer` 許可リスト検証・第 4 引数 `input_run`、ログファイル出力、カスタム `gui_dir` 解決、UID ベース自動ポート・フォールバック、起動時トークン／Cookie 認証フロー

### 今後の拡張候補
1. **GUI 終了後も機能する Submitter 完了メール通知**: `Submitter.py --notify` 連携など、GUI プロセスを閉じても完了通知が届く構成での実装。
2. **`stage_from_tape.py` 連携**: 上部バーまたは専用モーダルから `--dry-run` 確認付きでテープ滞在状況チェック・ステージング申請を行う。
3. **SDC / CATCH への展開**: `workflow_registry.py` に検出器ごとのモード判定ルール・ステップ定義・Config スキーマ・`param_writer` allowlist を追加する形で横展開可能。
4. **実行中・完了状態の永続表示**: `output/txt` や `output/pdf` の更新時刻に応じたステップ進捗バッジや、前回の `run` 番号の記憶（`localStorage` 等）。
