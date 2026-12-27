"use strict";

const state = {
  targetRun: 7000,
  prevValidRun: null,
  nextValidRun: null,
  workflow: null,
  currentPlotPath: "",
  plotRev: 0,
  imgZoom: 100,
  imgFit: true,
  pdfExpanded: false,
  isRunning: false,
  runnerOffset: 0,
  runnerFinishedSeq: 0,
  runnerPollTimer: null,
  submitterRunningCount: 0,
  activeSubmitterKeys: new Set(),
  submitterPollTimer: null,
  knownSubmitterStatuses: new Map(),
  viewingSubmitterJobId: "",
  activeConfig: null,
  configMode: "form",
  configDirty: false,
  pendingSubmit: null,
  pendingScript: null,
  pendingWriter: null,
  activeTmuxRuns: new Set(),
  workflowReqSeq: 0,
  preRunPlotMtimes: null,
  lastRunItemId: "",
};

const RF_PHC_COLS = [
  "mode", "bunch_interval", "de_lo", "de_hi", "nslice",
  "de_hist_max", "rf_ny", "rf_period", "rf_ylo", "rf_yhi",
];

function $(id) { return document.getElementById(id); }

function setStatus(msg) { $("status-msg").textContent = msg; }

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "className") node.className = v;
    else if (k === "title") node.title = v;
    else if (k.startsWith("on") && typeof v === "function") {
      node.addEventListener(k.slice(2).toLowerCase(), v);
    } else if (v !== null && v !== undefined) {
      node.setAttribute(k, String(v));
    }
  }
  for (const child of children) {
    if (child === null || child === undefined) continue;
    node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return node;
}

async function apiGet(url) {
  const resp = await fetch(url, { cache: "no-store" });
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
  return data;
}

async function apiPost(url, payload = {}) {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  let data = {};
  try {
    data = await resp.json();
  } catch (_e) {
    data = {};
  }
  if (!resp.ok || data.ok === false) {
    const err = new Error(data.error || data.message || `HTTP ${resp.status}`);
    err.status = resp.status;
    err.payload = data;
    throw err;
  }
  return data;
}

async function copyText(text) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      setStatus("コピーしました");
      return;
    }
  } catch (_e) { /* fallback */ }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.left = "-9999px";
  document.body.appendChild(ta);
  ta.select();
  document.execCommand("copy");
  document.body.removeChild(ta);
  setStatus("コピーしました");
}

// ------------------------------------------------------------------
// Workflow Loading & Rendering
// ------------------------------------------------------------------
async function loadWorkflow(autoSelectPlot = true, opts = {}) {
  const reqSeq = ++state.workflowReqSeq;
  try {
    const wf = await apiGet(
      `/api/workflow?run=${encodeURIComponent(state.targetRun)}&since=${encodeURIComponent(state.runnerOffset)}`
    );
    if (reqSeq !== state.workflowReqSeq) return;
    state.workflow = wf;
    state.targetRun = wf.target_run;
    state.prevValidRun = wf.prev_valid_run !== undefined ? wf.prev_valid_run : null;
    state.nextValidRun = wf.next_valid_run !== undefined ? wf.next_valid_run : null;
    $("run-input").value = String(wf.target_run);
    updateRunStepButtons();
    updateModeBadge(wf);
    syncSubmitterSummary(wf.submitter_summary);
    renderWorkflowSteps();

    if (opts.preferUpdatedPlot && state.preRunPlotMtimes) {
      const updated = (wf.all_plots || []).filter((p) => {
        const prevMtime = state.preRunPlotMtimes.get(p.path);
        return prevMtime === undefined || prevMtime !== (p.mtime || "");
      });
      state.preRunPlotMtimes = null;
      if (updated.length > 0) {
        state.currentPlotPath = updated[0].path;
      } else if (state.lastRunItemId) {
        for (const step of wf.steps || []) {
          const item = (step.items || []).find((it) => it.item_id === state.lastRunItemId);
          if (item && item.plots && item.plots.length > 0) {
            state.currentPlotPath = item.plots[0].path;
            break;
          }
        }
      }
      state.lastRunItemId = "";
    }

    renderPlotSelect(autoSelectPlot);
    syncRunner(wf.runner);
  } catch (err) {
    if (reqSeq !== state.workflowReqSeq) return;
    setStatus(`Error: ${err.message}`);
  }
}

function updateRunStepButtons() {
  const prevBtn = $("prev-run-btn");
  const nextBtn = $("next-run-btn");
  prevBtn.disabled = state.prevValidRun === null;
  nextBtn.disabled = state.nextValidRun === null;
  prevBtn.title = state.prevValidRun !== null
    ? `前の有効な run: ${state.prevValidRun}`
    : "前の有効な run はありません";
  nextBtn.title = state.nextValidRun !== null
    ? `次の有効な run: ${state.nextValidRun}`
    : "次の有効な run はありません";
}

const MODE_LABELS = {
  mode_switch: "モード切り替え",
  every_10_runs: "10 runに1回",
  every_100_runs: "100 runに1回",
};

function normalizeModeText(text) {
  return String(text || "")
    .replace(/モード切り替えの時/g, "モード切り替え")
    .replace(/100runに1回param/g, "100 runに1回")
    .replace(/10runに1回param/g, "10 runに1回");
}

function updateModeBadge(wf) {
  const badge = $("detected-mode-badge");
  badge.textContent = (wf.valid && MODE_LABELS[wf.mode]) || normalizeModeText(wf.mode_label) || "不明";
  badge.title = wf.reason || wf.error || "";
  if (!wf.valid) {
    badge.className = "mode-badge mode-invalid";
  } else if (wf.mode === "mode_switch") {
    badge.className = "mode-badge mode-switch";
  } else if (wf.mode === "rf_phc_update") {
    badge.className = "mode-badge mode-rfphc";
  } else if (wf.mode === "every_100_runs") {
    badge.className = "mode-badge mode-100";
  } else {
    badge.className = "mode-badge mode-10";
  }
}

function renderWorkflowSteps() {
  const container = $("workflow-list");
  container.innerHTML = "";
  const wf = state.workflow;
  if (!wf) return;

  if (!wf.valid) {
    const box = el("div", { className: "invalid-run-box" },
      el("div", { className: "invalid-run-title" }, `無効な run 番号: ${wf.target_run}`),
      el("div", { className: "invalid-run-desc" }, wf.error || "該当する filename_run が見つかりません。")
    );
    if (wf.suggestions && wf.suggestions.length > 0) {
      const list = el("div", { className: "suggestion-list" });
      for (const s of wf.suggestions) {
        list.appendChild(
          el("button", {
            className: "suggestion-btn",
            onClick: () => {
              state.targetRun = Number(s.run);
              state.currentPlotPath = "";
              loadWorkflow(true);
            },
          }, `run ${normalizeModeText(s.label)} を開く`)
        );
      }
      box.appendChild(el("div", { className: "invalid-run-desc" }, "この run をカバーする filename_run 候補:"));
      box.appendChild(list);
    }
    container.appendChild(box);
    return;
  }

  for (const warn of wf.warnings || []) {
    container.appendChild(el("div", { className: "workflow-alert" }, `⚠ ${warn}`));
  }

  for (const step of wf.steps || []) {
    const card = el("div", { className: "step-card" });

    // Step header: Circle number + title
    card.appendChild(
      el("div", { className: "step-header" },
        el("span", { className: "step-circle" }, step.order_label),
        el("span", { className: "step-title" }, step.title)
      )
    );

    // 1. Submitter (full-width command button at top of step, runs independently)
    const subKey = `${state.targetRun}:${step.submitter_key}`;
    const subActive = state.activeSubmitterKeys.has(subKey);
    const subBtn = el("button", {
      className: `btn btn-submitter cmd-btn submitter-btn${subActive ? " submitter-btn-active" : ""}`,
      "data-subkey": subKey,
      "data-base-label": step.submitter_command,
      disabled: subActive ? "disabled" : null,
      title: `python3 script/Submitter.py ${state.targetRun} ${step.submitter_key}`,
      onClick: () => openSubmitterModal(state.targetRun, step.submitter_key),
    }, subActive ? `${step.submitter_command} (実行中)` : step.submitter_command);

    card.appendChild(
      el("div", { className: "step-submitter-wrap" },
        el("span", { className: "step-section-label" }, "1. Submitter"),
        subBtn
      )
    );

    const itemsWrap = el("div", { className: "step-items" });

    for (const item of step.items || []) {
      const row = el("div", { className: "item-row" });

      if (step.items.length > 1 || !item.map_found || item.filename_run !== state.targetRun) {
        const head = el("div", { className: "item-head" },
          el("span", { className: "item-label" }, item.label)
        );
        if (!item.map_found) {
          head.appendChild(el("span", { className: "tag tag-err", title: item.map_error }, "MAP未登録"));
        } else if (item.filename_run !== state.targetRun) {
          head.appendChild(
            el(
              "span",
              { className: item.run_mismatch ? "tag tag-warn" : "tag", title: `${item.map_key} filename_run` },
              item.run_mismatch ? `⚠ run ${item.filename_run} の param` : `run ${item.filename_run}`
            )
          );
        }
        row.appendChild(head);
      }

      // 2. Script command button(s), stacked vertically
      const scriptStack = el("div", { className: "cmd-stack" });
      for (const sc of item.scripts || []) {
        const cmdLabel = sc.command || `./${sc.label} ${sc.run_arg}`;
        scriptStack.appendChild(
          el("button", {
            className: "btn btn-script cmd-btn run-btn",
            disabled: state.isRunning ? "disabled" : null,
            title: `python3 ${sc.script_rel} ${sc.run_arg}`,
            onClick: () => openScriptModal(sc, item.item_id),
          }, cmdLabel)
        );
      }
      row.appendChild(el("span", { className: "step-section-label" }, "2. スクリプト実行"));
      row.appendChild(scriptStack);

      // 3. PDF & Fit Range row
      const pdfRow = el("div", { className: "pdf-row" });
      if (item.plots && item.plots.length > 0) {
        for (const plot of item.plots) {
          const isSel = plot.path === state.currentPlotPath;
          pdfRow.appendChild(
            el("button", {
              className: `btn btn-pdf${isSel ? " selected" : ""}`,
              "data-path": plot.path,
              title: plot.path,
              onClick: () => openPlot(plot.path),
            }, `PDF: ${plot.name}`)
          );
        }
      } else {
        pdfRow.appendChild(el("span", { className: "no-pdf" }, "PDFなし"));
      }
      if (item.config_rel_path) {
        pdfRow.appendChild(
          el("button", {
            className: "btn btn-cfg",
            title: `param-maker/config/${item.config_rel_path}`,
            onClick: () => openConfigModal(item.config_rel_path),
          }, "フィット範囲")
        );
      }
      row.appendChild(el("span", { className: "step-section-label" }, item.config_rel_path ? "3. PDF確認 / フィット範囲" : "3. PDF確認"));
      row.appendChild(pdfRow);

      // 4. param_writer command button(s), stacked vertically
      const writerStack = el("div", { className: "cmd-stack" });
      for (const w of item.writers || []) {
        const label = w.run_mismatch ? `⚠ ${w.command}` : w.command;
        writerStack.appendChild(
          el("button", {
            className: "btn btn-writer cmd-btn run-btn",
            "data-locked": !w.map_found ? "1" : "0",
            disabled: state.isRunning || !w.map_found ? "disabled" : null,
            title: w.run_mismatch
              ? `注意: 入力 run ${state.targetRun} と異なる run ${w.run_number} の param を書き換えます`
              : w.command,
            onClick: () => openWriterModal(w),
          }, label)
        );
      }
      row.appendChild(el("span", { className: "step-section-label" }, "4. param_writer"));
      row.appendChild(writerStack);

      itemsWrap.appendChild(row);
    }

    card.appendChild(itemsWrap);
    container.appendChild(card);
  }
}

// ------------------------------------------------------------------
// Large PDF / PNG Viewer
// ------------------------------------------------------------------
function renderPlotSelect(autoSelect = false) {
  const plots = (state.workflow && state.workflow.all_plots) || [];
  const sel = $("plot-select");
  sel.innerHTML = "";
  for (const p of plots) {
    sel.appendChild(el("option", { value: p.path }, p.name));
  }
  const paths = plots.map((p) => p.path);
  if (state.currentPlotPath && paths.includes(state.currentPlotPath)) {
    sel.value = state.currentPlotPath;
    if (autoSelect) openPlot(state.currentPlotPath);
  } else if (paths.length > 0 && autoSelect) {
    openPlot(paths[0]);
  } else if (paths.length === 0) {
    state.currentPlotPath = "";
    $("plot-empty").classList.remove("hidden");
    $("pdf-frame").classList.add("hidden");
    $("img-scroll").classList.add("hidden");
    $("img-zoom-controls").classList.add("hidden");
    $("plot-open-link").classList.add("hidden");
  }
}

function openPlot(pathStr) {
  if (!pathStr) return;
  state.currentPlotPath = pathStr;
  state.plotRev += 1;
  $("plot-select").value = pathStr;
  document.querySelectorAll(".btn-pdf").forEach((btn) => {
    btn.classList.toggle("selected", btn.dataset.path === pathStr);
  });

  const url = `/api/artifact?path=${encodeURIComponent(pathStr)}&v=${state.plotRev}`;
  const isPdf = pathStr.toLowerCase().endsWith(".pdf");

  $("plot-empty").classList.add("hidden");
  $("plot-open-link").href = url;
  $("plot-open-link").classList.remove("hidden");

  if (isPdf) {
    $("img-scroll").classList.add("hidden");
    $("img-zoom-controls").classList.add("hidden");
    const frame = $("pdf-frame");
    frame.src = url;
    frame.classList.remove("hidden");
  } else {
    $("pdf-frame").classList.add("hidden");
    $("img-zoom-controls").classList.remove("hidden");
    $("img-preview").src = url;
    $("img-scroll").classList.remove("hidden");
    applyImageZoom();
  }
}

function applyImageZoom() {
  const img = $("img-preview");
  if (state.imgFit) {
    img.classList.add("fit");
    img.style.width = "";
    $("zoom-label").textContent = "Fit";
  } else {
    img.classList.remove("fit");
    img.style.width = `${state.imgZoom}%`;
    $("zoom-label").textContent = `${state.imgZoom}%`;
  }
}

// ------------------------------------------------------------------
// Runner & On-Demand Log Modal
// ------------------------------------------------------------------
async function runWorkflowScript(scriptId, runArg, itemId = "") {
  try {
    state.preRunPlotMtimes = new Map(
      ((state.workflow && state.workflow.all_plots) || []).map((p) => [p.path, p.mtime || ""])
    );
    state.lastRunItemId = itemId || "";
    const res = await apiPost("/api/workflow/run-script", {
      script_id: scriptId,
      run_arg: Number(runArg),
      since: state.runnerOffset,
    });
    setStatus(res.message || "実行中...");
    if (res.runner) syncRunner(res.runner);
    startPolling();
  } catch (err) {
    state.preRunPlotMtimes = null;
    state.lastRunItemId = "";
    if (err.payload && err.payload.runner) syncRunner(err.payload.runner);
    setStatus(`実行失敗: ${err.message}`);
  }
}

function syncRunner(info) {
  if (!info) return;
  const running = Boolean(info.running);
  state.isRunning = running;

  $("top-stop-btn").classList.toggle("hidden", !running);
  $("log-stop-btn").classList.toggle("hidden", !running);
  document.querySelectorAll(".run-btn").forEach((b) => {
    b.disabled = running || b.dataset.locked === "1";
  });

  const logBtn = $("log-toggle-btn");
  if (running) {
    logBtn.textContent = "Log ● 実行中";
    logBtn.className = "btn btn-subtle log-running";
    setStatus(`実行中: ${info.label}`);
  } else if (info.exit_code === 0) {
    logBtn.textContent = "Log (OK)";
    logBtn.className = "btn btn-subtle log-ok";
  } else if (info.exit_code !== null && info.exit_code !== undefined) {
    logBtn.textContent = `Log (ERR:${info.exit_code})`;
    logBtn.className = "btn btn-subtle log-err";
  } else {
    logBtn.textContent = "Log";
    logBtn.className = "btn btn-subtle";
  }

  if (info.log_file) {
    $("log-file-path").textContent = info.log_file;
  }
  const offset = typeof info.next_offset === "number" ? info.next_offset : null;
  if (offset === null || offset >= state.runnerOffset) {
    if (info.truncated) {
      const out = $("log-output");
      out.textContent = info.log_chunk || "";
      out.scrollTop = out.scrollHeight;
    } else if (info.log_chunk) {
      const out = $("log-output");
      out.textContent += info.log_chunk;
      out.scrollTop = out.scrollHeight;
    }
    if (offset !== null) {
      state.runnerOffset = offset;
    }
  }

  if (running) {
    startPolling();
  } else if (info.finished_seq > state.runnerFinishedSeq) {
    state.runnerFinishedSeq = info.finished_seq;
    setStatus(`完了 (exit=${info.exit_code}, ${info.elapsed_sec}s)`);
    loadWorkflow(true, { preferUpdatedPlot: true });
  }
}

function startPolling() {
  if (state.runnerPollTimer !== null) return;
  state.runnerPollTimer = setInterval(async () => {
    try {
      const info = await apiGet(`/api/runner/status?since=${state.runnerOffset}`);
      syncRunner(info);
      if (!info.running) {
        clearInterval(state.runnerPollTimer);
        state.runnerPollTimer = null;
      }
    } catch (_e) { /* retry */ }
  }, 500);
}

// ------------------------------------------------------------------
// Concurrent Submitter Job Management
// ------------------------------------------------------------------
function updateSubmitterButtons() {
  document.querySelectorAll(".submitter-btn").forEach((btn) => {
    const active = state.activeSubmitterKeys.has(btn.dataset.subkey || "");
    btn.disabled = active;
    btn.classList.toggle("submitter-btn-active", active);
    const base = btn.dataset.baseLabel || btn.textContent;
    btn.textContent = active ? `${base} (実行中)` : base;
  });
}

function syncSubmitterSummary(summary) {
  if (!summary) return;
  const count = Number(summary.running || 0);
  state.submitterRunningCount = count;
  state.activeSubmitterKeys = new Set(summary.active_keys || []);
  state.activeTmuxRuns = new Set((summary.active_tmux_runs || []).map((n) => Number(n)));

  const jobsBtn = $("jobs-btn");
  if (count > 0) {
    jobsBtn.textContent = `Jobs (${count} 実行中)`;
    jobsBtn.className = "btn btn-subtle jobs-running";
  } else {
    jobsBtn.textContent = "Jobs";
    jobsBtn.className = "btn btn-subtle";
  }

  updateSubmitterButtons();
  ensureSubmitterPolling();
}

function recordSubmitterTransitions(jobs) {
  for (const j of jobs || []) {
    const prev = state.knownSubmitterStatuses.get(j.job_id);
    if (prev === "RUNNING" && j.status !== "RUNNING") {
      setStatus(`Submitter 完了: run ${j.run_number} ${j.key} (${j.status})`);
    }
    state.knownSubmitterStatuses.set(j.job_id, j.status);
  }
}

function ensureSubmitterPolling() {
  const shouldPoll =
    state.submitterRunningCount > 0 ||
    $("jobs-dialog").open ||
    ($("submitter-log-dialog").open && Boolean(state.viewingSubmitterJobId));
  if (shouldPoll && state.submitterPollTimer === null) {
    state.submitterPollTimer = setInterval(pollSubmitterStatus, 5000);
  } else if (!shouldPoll && state.submitterPollTimer !== null) {
    clearInterval(state.submitterPollTimer);
    state.submitterPollTimer = null;
  }
}

async function pollSubmitterStatus() {
  try {
    if ($("jobs-dialog").open) {
      await loadJobsModal();
    } else if (state.submitterRunningCount > 0) {
      const data = await apiGet("/api/submitter/jobs");
      recordSubmitterTransitions(data.jobs);
      syncSubmitterSummary(data.summary);
    }
    if ($("submitter-log-dialog").open && state.viewingSubmitterJobId) {
      await refreshSubmitterLog(state.viewingSubmitterJobId, false);
    }
  } catch (_e) { /* retry */ }
}

function renderActiveJobsTable(activeJobs, lsf) {
  const badge = $("lsf-summary-badge");
  if (lsf && lsf.available) {
    if (lsf.error) {
      badge.textContent = `LSF (bjobs): error`;
      badge.title = lsf.error;
    } else if (lsf.total > 0) {
      const parts = Object.entries(lsf.counts || {}).map(([k, v]) => `${k} ${v}`);
      badge.textContent = `LSF (bjobs): ${parts.join(" / ")}`;
      badge.title = "";
    } else {
      badge.textContent = "LSF (bjobs): なし";
      badge.title = "";
    }
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }

  const tbody = $("active-jobs-tbody");
  tbody.innerHTML = "";
  if (!activeJobs || activeJobs.length === 0) {
    tbody.appendChild(
      el("tr", {}, el("td", { colSpan: "6", className: "empty-cell" }, "現在実行中のジョブはありません"))
    );
    return;
  }
  for (const j of activeJobs) {
    const cls =
      j.status === "SUCCESS" || j.status === "DONE" ? "stat-done" :
      j.status === "ERROR" || j.status === "FAILED" || j.status === "UNCONFIRMED" ? "stat-err" :
      j.status === "STOPPED" || j.status === "TERMINATED" ? "stat-stopped" : "stat-run";

    const cell = el("div", { className: "session-cell" });
    if (j.session && j.session !== "-") {
      cell.appendChild(el("span", { className: "session-name" }, j.session));
    }
    if (j.gui_job_id) {
      const actions = el("div", { className: "job-actions" },
        el("button", {
          className: "btn btn-sm",
          onClick: () => openSubmitterLog(j.gui_job_id),
        }, "ログ"),
        el("button", {
          className: "btn btn-sm btn-danger",
          onClick: () => stopSubmitterJob(j.gui_job_id, j.run_number, j.name),
        }, "監視停止")
      );
      cell.appendChild(actions);
    } else if (!j.session || j.session === "-") {
      cell.appendChild(el("span", { className: "session-name" }, "-"));
    }

    const runText = (j.run_number !== null && j.run_number !== undefined) ? String(j.run_number) : "-";
    tbody.appendChild(
      el("tr", {},
        el("td", {}, runText),
        el("td", {}, j.name || "-"),
        el("td", {}, el("span", { className: `status-badge ${cls}` }, j.status || "-")),
        el("td", { title: j.summary || "" }, j.summary || "-"),
        el("td", {}, j.updated_at || j.started_at || "-"),
        el("td", {}, cell)
      )
    );
  }
}

async function openSubmitterLog(jobId) {
  state.viewingSubmitterJobId = jobId;
  await refreshSubmitterLog(jobId, true);
  if (!$("submitter-log-dialog").open) {
    $("submitter-log-dialog").showModal();
  }
  ensureSubmitterPolling();
}

async function refreshSubmitterLog(jobId, scrollBottom = false) {
  try {
    const data = await apiGet(`/api/submitter/log?job_id=${encodeURIComponent(jobId)}`);
    $("submitter-log-title").textContent = `Submitter ログ: run ${data.run_number} ${data.key} (${data.status})`;
    $("submitter-log-path").textContent = data.log_file || "";
    const out = $("submitter-log-output");
    const nearBottom = out.scrollHeight - out.scrollTop - out.clientHeight < 40;
    out.textContent = data.log_text || "";
    if (scrollBottom || nearBottom) {
      out.scrollTop = out.scrollHeight;
    }
  } catch (err) {
    setStatus(`Submitter ログ取得失敗: ${err.message}`);
  }
}

async function stopSubmitterJob(jobId, runNo, key) {
  try {
    const res = await apiPost("/api/submitter/stop", { job_id: jobId });
    setStatus(res.message || `監視停止: run ${runNo} ${key}`);
    if (res.jobs) {
      recordSubmitterTransitions(res.jobs);
    }
    if (res.summary) syncSubmitterSummary(res.summary);
    if ($("jobs-dialog").open) await loadJobsModal();
  } catch (err) {
    setStatus(`Submitter 停止失敗: ${err.message}`);
  }
}

// ------------------------------------------------------------------
// Fit Range Config Modal
// ------------------------------------------------------------------
function setConfigDirty(dirty) {
  state.configDirty = Boolean(dirty);
  $("cfg-dirty-badge").classList.toggle("hidden", !state.configDirty);
}

function applyConfigModeUI(mode) {
  state.configMode = mode;
  const isForm = mode === "form";
  $("cfg-mode-form").classList.toggle("active-tab", isForm);
  $("cfg-mode-raw").classList.toggle("active-tab", !isForm);
  $("cfg-form-area").classList.toggle("hidden", !isForm);
  $("cfg-raw-area").classList.toggle("hidden", isForm);
}

async function setConfigMode(mode) {
  if (mode === state.configMode) return;
  if (!state.activeConfig) {
    applyConfigModeUI(mode);
    return;
  }
  const relPath = state.activeConfig.rel_path;
  try {
    if (mode === "raw") {
      const res = await apiPost("/api/config/convert", {
        rel_path: relPath,
        direction: "to_raw",
        structured: state.activeConfig.structured,
        base_raw_text: state.activeConfig.raw_text,
      });
      $("cfg-raw-area").value = res.raw_text || "";
    } else {
      const res = await apiPost("/api/config/convert", {
        rel_path: relPath,
        direction: "to_form",
        raw_text: $("cfg-raw-area").value,
      });
      state.activeConfig.structured = res.structured;
      state.activeConfig.raw_text = res.raw_text;
      renderConfigForm(res.structured);
    }
    $("cfg-feedback").classList.add("hidden");
    applyConfigModeUI(mode);
  } catch (err) {
    showConfigFeedback(`タブ切替エラー: ${err.message}`, false);
  }
}

function showConfigFeedback(msg, ok) {
  const box = $("cfg-feedback");
  box.textContent = msg;
  box.className = `cfg-feedback ${ok ? "ok" : "err"}`;
  box.classList.remove("hidden");
}

function confirmDiscardConfig() {
  if (state.configDirty && !$("config-panel").classList.contains("hidden")) {
    return window.confirm("未保存の変更があります。破棄しますか？");
  }
  return true;
}

function closeConfigPanel(force = false) {
  if (!force && !confirmDiscardConfig()) return false;
  $("config-panel").classList.add("hidden");
  $("workflow-list").classList.remove("hidden");
  setConfigDirty(false);
  return true;
}

async function openConfigModal(relPath, fromTemplate = false) {
  try {
    const endpoint = fromTemplate ? "/api/config/template" : "/api/config";
    const data = await apiGet(`${endpoint}?rel_path=${encodeURIComponent(relPath)}`);
    state.activeConfig = data;
    $("cfg-title").textContent = relPath;
    $("cfg-title").title = `param-maker/config/${relPath}`;
    $("cfg-raw-area").value = data.raw_text || "";
    const banner = $("cfg-tpl-banner");
    banner.classList.toggle("hidden", !data.using_template);
    if (data.using_template) {
      banner.textContent = `テンプレートを表示中です。保存すると param-maker/config/${relPath} を作成します。`;
    }
    renderConfigForm(data.structured);
    setConfigDirty(fromTemplate);
    $("cfg-feedback").classList.add("hidden");
    applyConfigModeUI("form");
    if (state.pdfExpanded) {
      state.pdfExpanded = false;
      $("main-grid").classList.remove("pdf-expanded");
      $("pdf-expand-btn").textContent = "PDF最大化";
    }
    $("workflow-list").classList.add("hidden");
    $("config-panel").classList.remove("hidden");
  } catch (err) {
    setStatus(`Config 読み込み失敗: ${err.message}`);
  }
}

function renderConfigForm(structured) {
  const area = $("cfg-form-area");
  area.innerHTML = "";
  if (!structured) return;

  if (structured.kind === "rf_fit_conf") {
    const mGroup = el("div", { className: "config-group" }, el("h4", {}, "bunch_interval [ns]"));
    const tbody = el("tbody");
    for (const row of structured.modes) {
      const mIn = el("input", { type: "text", value: row.mode, onInput: (e) => { row.mode = e.target.value; setConfigDirty(true); } });
      const bIn = el("input", { type: "text", value: row.bunch_interval, onInput: (e) => { row.bunch_interval = e.target.value; setConfigDirty(true); } });
      tbody.appendChild(el("tr", {}, el("td", {}, mIn), el("td", {}, bIn)));
    }
    mGroup.appendChild(el("table", { className: "cfg-table" }, el("thead", {}, el("tr", {}, el("th", {}, "mode"), el("th", {}, "bunch_interval"))), tbody));
    area.appendChild(mGroup);

    const sGroup = el("div", { className: "config-group" }, el("h4", {}, "Fit Parameters"));
    const grid = el("div", { className: "form-grid" });
    for (const item of structured.scalars) {
      grid.appendChild(el("label", { title: item.description }, item.key));
      grid.appendChild(el("input", { type: "text", value: item.value, title: item.description, onInput: (e) => { item.value = e.target.value; setConfigDirty(true); } }));
    }
    sGroup.appendChild(grid);
    area.appendChild(sGroup);
    return;
  }

  if (structured.kind === "rf_phc_param") {
    const group = el("div", { className: "config-group" }, el("h4", {}, "RF PHC Table"));
    const headRow = el("tr");
    for (const col of RF_PHC_COLS) headRow.appendChild(el("th", {}, col));
    const tbody = el("tbody");
    for (const row of structured.rows) {
      const tr = el("tr");
      for (const col of RF_PHC_COLS) {
        tr.appendChild(el("td", {}, el("input", { type: "text", value: row[col], onInput: (e) => { row[col] = e.target.value; setConfigDirty(true); } })));
      }
      tbody.appendChild(tr);
    }
    group.appendChild(el("div", { className: "cfg-table-wrap" }, el("table", { className: "cfg-table" }, el("thead", {}, headRow), tbody)));
    area.appendChild(group);
    return;
  }

  if (structured.kind === "t0_fit_conf") {
    for (const g of structured.groups) {
      const group = el("div", { className: "config-group" }, el("h4", {}, g.name));
      const grid = el("div", { className: "form-grid" });
      for (const item of g.items) {
        grid.appendChild(el("label", { title: item.description }, item.key));
        grid.appendChild(el("input", { type: "text", value: item.value, title: item.description, onInput: (e) => { item.value = e.target.value; setConfigDirty(true); } }));
      }
      group.appendChild(grid);
      area.appendChild(group);
    }
    return;
  }

  if (structured.kind === "tof_mip_fit_range") {
    const group = el("div", { className: "config-group" });
    group.appendChild(
      el("div", { className: "config-group-head" },
        el("h4", {}, "MIP Landau Fit Range"),
        el("span", { className: "spacer" }),
        el("button", {
          className: "btn btn-sm",
          onClick: () => {
            structured.rows.push({ seg: 0, ud: 0, fit_min: 700.0, fit_max: 2000.0 });
            renderConfigForm(structured);
            setConfigDirty(true);
          },
        }, "+ 行追加")
      )
    );
    const tbody = el("tbody");
    structured.rows.forEach((row, idx) => {
      const mk = (k) => el("input", { type: "text", value: row[k], onInput: (e) => { row[k] = e.target.value; setConfigDirty(true); } });
      tbody.appendChild(el("tr", {},
        el("td", {}, mk("seg")),
        el("td", {}, mk("ud")),
        el("td", {}, mk("fit_min")),
        el("td", {}, mk("fit_max")),
        el("td", {}, el("button", { className: "btn btn-sm", onClick: () => { structured.rows.splice(idx, 1); renderConfigForm(structured); setConfigDirty(true); } }, "×"))
      ));
    });
    group.appendChild(el("table", { className: "cfg-table" }, el("thead", {}, el("tr", {}, el("th", {}, "seg"), el("th", {}, "ud"), el("th", {}, "fit_min"), el("th", {}, "fit_max"), el("th", {}, ""))), tbody));
    area.appendChild(group);
    return;
  }

  if (structured.kind === "tof_stof_fit_range" || structured.kind === "tof_cstof_fit_range") {
    const group = el("div", { className: "config-group" });
    group.appendChild(
      el("div", { className: "config-group-head" },
        el("h4", {}, `Fit Range [${structured.hist_lo}, ${structured.hist_hi}] ns`),
        el("span", { className: "spacer" }),
        el("button", {
          className: "btn btn-sm",
          onClick: () => {
            structured.rows.push({ seg: 0, flo: -2.0, fhi: 1.0 });
            renderConfigForm(structured);
            setConfigDirty(true);
          },
        }, "+ 行追加")
      )
    );
    const tbody = el("tbody");
    structured.rows.forEach((row, idx) => {
      const mk = (k) => el("input", { type: "text", value: row[k], onInput: (e) => { row[k] = e.target.value; setConfigDirty(true); } });
      tbody.appendChild(el("tr", {},
        el("td", {}, mk("seg")),
        el("td", {}, mk("flo")),
        el("td", {}, mk("fhi")),
        el("td", {}, el("button", { className: "btn btn-sm", onClick: () => { structured.rows.splice(idx, 1); renderConfigForm(structured); setConfigDirty(true); } }, "×"))
      ));
    });
    group.appendChild(el("table", { className: "cfg-table" }, el("thead", {}, el("tr", {}, el("th", {}, "seg"), el("th", {}, "flo [ns]"), el("th", {}, "fhi [ns]"), el("th", {}, ""))), tbody));
    area.appendChild(group);
  }
}

async function saveConfig() {
  if (!state.activeConfig) return;
  const relPath = state.activeConfig.rel_path;
  const payload = state.configMode === "raw"
    ? { rel_path: relPath, mode: "raw", raw_text: $("cfg-raw-area").value }
    : { rel_path: relPath, mode: "structured", structured: state.activeConfig.structured, base_raw_text: state.activeConfig.raw_text };
  try {
    const res = await apiPost("/api/config/save", payload);
    if (!res.ok) {
      showConfigFeedback(res.error || "保存失敗", false);
      return;
    }
    state.activeConfig = res.config;
    $("cfg-raw-area").value = res.config.raw_text || "";
    $("cfg-tpl-banner").classList.add("hidden");
    renderConfigForm(res.config.structured);
    setConfigDirty(false);
    showConfigFeedback(res.message, true);
    setStatus(res.message);
  } catch (err) {
    showConfigFeedback(`保存失敗: ${err.message}`, false);
  }
}

// ------------------------------------------------------------------
// Submitter Confirm Modal
// ------------------------------------------------------------------
function openSubmitterModal(runNo, key) {
  const numRun = Number(runNo);
  state.pendingSubmit = { run_number: numRun, key };
  $("submit-cmd-input").value = `python3 script/Submitter.py ${numRun} ${key}`;
  const warnBox = $("submit-warn");
  if (state.activeTmuxRuns.has(numRun)) {
    warnBox.textContent = `注意: run ${numRun} の tmux セッションが既に稼働中です。二重投入にならないか Jobs 画面で確認してください。`;
    warnBox.classList.remove("hidden");
  } else {
    warnBox.classList.add("hidden");
  }
  $("submit-dialog").showModal();
}

// ------------------------------------------------------------------
// Script Confirm Modal
// ------------------------------------------------------------------
function openScriptModal(sc, itemId = "") {
  state.pendingScript = {
    script_id: sc.script_id,
    run_arg: Number(sc.run_arg),
    item_id: itemId || "",
  };
  $("script-cmd-input").value = `python3 ${sc.script_rel} ${sc.run_arg}`;
  $("script-dialog").showModal();
}

// ------------------------------------------------------------------
// param_writer Confirm Modal
// ------------------------------------------------------------------
function openWriterModal(w) {
  const runNo = Number(w.run_number);
  const inputRun = (w.input_run !== null && w.input_run !== undefined) ? Number(w.input_run) : null;
  state.pendingWriter = {
    run_number: runNo,
    param_type: w.param_type,
    detector: w.detector,
    input_run: inputRun,
  };
  const baseCmd = `python3 script/param_writer.py ${runNo} ${w.param_type} ${w.detector}`;
  $("writer-cmd-input").value = inputRun !== null ? `${baseCmd} ${inputRun}` : baseCmd;
  const mismatchBox = $("writer-mismatch-warn");
  if (w.run_mismatch) {
    mismatchBox.textContent =
      `注意: 表示中の run ${state.targetRun} ではなく、過去の run ${runNo} の共有 param/ ファイルを書き換えます。意図した操作か確認してください。`;
    mismatchBox.classList.remove("hidden");
  } else {
    mismatchBox.classList.add("hidden");
  }
  $("writer-dialog").showModal();
}

// ------------------------------------------------------------------
// Jobs Modal
// ------------------------------------------------------------------
async function loadJobsModal() {
  try {
    const data = await apiGet("/api/jobs");
    if (data.submitter) {
      recordSubmitterTransitions(data.submitter);
    }
    renderActiveJobsTable(data.active_jobs || [], data.lsf);
    if (data.submitter_summary) {
      syncSubmitterSummary(data.submitter_summary);
    }
    const jErr = data.jobs.error || "";
    $("jobs-err").textContent = jErr;
    $("jobs-err").classList.toggle("hidden", !jErr);
    const jBody = $("jobs-tbody");
    jBody.innerHTML = "";
    for (const j of data.jobs.jobs || []) {
      const cls = j.overall === "DONE" ? "stat-done" : j.overall === "ERROR" ? "stat-err" : "stat-run";
      jBody.appendChild(el("tr", {}, el("td", {}, j.name), el("td", {}, el("span", { className: `status-badge ${cls}` }, j.overall)), el("td", {}, j.mtime), el("td", {}, j.summary)));
    }
    const tErr = data.tmux.error || "";
    $("tmux-err").textContent = tErr;
    $("tmux-err").classList.toggle("hidden", !tErr);
    const tBody = $("tmux-tbody");
    tBody.innerHTML = "";
    for (const s of data.tmux.sessions || []) {
      tBody.appendChild(el("tr", {}, el("td", {}, s.name), el("td", {}, s.created), el("td", {}, String(s.windows)), el("td", {}, s.attached ? "yes" : "no")));
    }
  } catch (err) {
    setStatus(`Jobs 読み込み失敗: ${err.message}`);
  }
}

// ------------------------------------------------------------------
// Wiring
// ------------------------------------------------------------------
function wireEvents() {
  window.addEventListener("beforeunload", (e) => {
    if (state.configDirty && !$("config-panel").classList.contains("hidden")) {
      e.preventDefault();
      e.returnValue = "";
    }
  });

  const goToRun = (runNo) => {
    const raw = String(runNo).trim();
    if (!/^\d{1,5}$/.test(raw)) {
      setStatus("有効な整数（1〜99999）で run 番号を入力してください");
      return;
    }
    const parsed = Number(raw);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 99999) {
      setStatus("有効な整数（1〜99999）で run 番号を入力してください");
      return;
    }
    if (!closeConfigPanel()) return;
    state.targetRun = parsed;
    state.currentPlotPath = "";
    loadWorkflow(true);
  };
  const applyRun = () => goToRun($("run-input").value);
  $("apply-run-btn").addEventListener("click", applyRun);
  $("prev-run-btn").addEventListener("click", () => {
    if (state.prevValidRun !== null) goToRun(state.prevValidRun);
  });
  $("next-run-btn").addEventListener("click", () => {
    if (state.nextValidRun !== null) goToRun(state.nextValidRun);
  });
  $("run-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      applyRun();
    } else if (e.key === "ArrowUp" && state.nextValidRun !== null) {
      e.preventDefault();
      goToRun(state.nextValidRun);
    } else if (e.key === "ArrowDown" && state.prevValidRun !== null) {
      e.preventDefault();
      goToRun(state.prevValidRun);
    }
  });
  $("refresh-btn").addEventListener("click", () => loadWorkflow(true));

  // PDF viewer toolbar
  $("plot-select").addEventListener("change", (e) => openPlot(e.target.value));
  $("plot-reload-btn").addEventListener("click", () => state.currentPlotPath && openPlot(state.currentPlotPath));
  $("pdf-expand-btn").addEventListener("click", () => {
    state.pdfExpanded = !state.pdfExpanded;
    $("main-grid").classList.toggle("pdf-expanded", state.pdfExpanded);
    $("pdf-expand-btn").textContent = state.pdfExpanded ? "元に戻す" : "PDF最大化";
  });
  $("zoom-out-btn").addEventListener("click", () => { state.imgFit = false; state.imgZoom = Math.max(25, state.imgZoom - 25); applyImageZoom(); });
  $("zoom-in-btn").addEventListener("click", () => { state.imgFit = false; state.imgZoom = Math.min(400, state.imgZoom + 25); applyImageZoom(); });
  $("zoom-fit-btn").addEventListener("click", () => { state.imgFit = true; applyImageZoom(); });
  $("zoom-reset-btn").addEventListener("click", () => { state.imgFit = false; state.imgZoom = 100; applyImageZoom(); });

  // Stop helper
  const doStop = async () => {
    try {
      const res = await apiPost("/api/runner/stop");
      setStatus(res.message || "停止要求を送信しました");
    } catch (err) {
      setStatus(`停止失敗: ${err.message}`);
    }
  };
  $("top-stop-btn").addEventListener("click", doStop);
  $("log-stop-btn").addEventListener("click", doStop);

  // Log Modal
  $("log-toggle-btn").addEventListener("click", () => {
    if ($("log-dialog").open) $("log-dialog").close();
    else $("log-dialog").showModal();
  });
  $("log-close-btn").addEventListener("click", () => $("log-dialog").close());
  $("log-copy-btn").addEventListener("click", () => copyText($("log-output").textContent));
  $("log-clear-btn").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/runner/clear");
      $("log-output").textContent = "";
      if (typeof res.next_offset === "number") {
        state.runnerOffset = res.next_offset;
      }
    } catch (err) {
      setStatus(`ログクリア失敗: ${err.message}`);
    }
  });

  // Jobs Modal
  $("jobs-btn").addEventListener("click", () => {
    loadJobsModal();
    $("jobs-dialog").showModal();
    ensureSubmitterPolling();
  });
  $("jobs-refresh-btn").addEventListener("click", loadJobsModal);
  $("jobs-close-btn").addEventListener("click", () => $("jobs-dialog").close());
  $("jobs-dialog").addEventListener("close", ensureSubmitterPolling);

  // Submitter Log Modal
  $("submitter-log-refresh-btn").addEventListener("click", () => {
    if (state.viewingSubmitterJobId) refreshSubmitterLog(state.viewingSubmitterJobId, true);
  });
  $("submitter-log-copy-btn").addEventListener("click", () => copyText($("submitter-log-output").textContent));
  $("submitter-log-close-btn").addEventListener("click", () => $("submitter-log-dialog").close());
  $("submitter-log-dialog").addEventListener("close", () => {
    state.viewingSubmitterJobId = "";
    ensureSubmitterPolling();
  });

  // Config Panel (in left pane)
  $("cfg-close-btn").addEventListener("click", () => closeConfigPanel());
  $("cfg-mode-form").addEventListener("click", () => setConfigMode("form"));
  $("cfg-mode-raw").addEventListener("click", () => setConfigMode("raw"));
  $("cfg-raw-area").addEventListener("input", () => setConfigDirty(true));
  $("cfg-save-btn").addEventListener("click", saveConfig);
  $("cfg-reload-btn").addEventListener("click", () => {
    if (state.activeConfig && confirmDiscardConfig()) {
      openConfigModal(state.activeConfig.rel_path, false);
    }
  });
  $("cfg-reset-btn").addEventListener("click", () => {
    if (state.activeConfig && confirmDiscardConfig()) {
      openConfigModal(state.activeConfig.rel_path, true);
    }
  });

  // Submitter Modal
  $("submit-close-btn").addEventListener("click", () => $("submit-dialog").close());
  $("submit-cancel-btn").addEventListener("click", () => $("submit-dialog").close());
  $("submit-confirm-btn").addEventListener("click", async () => {
    $("submit-dialog").close();
    if (!state.pendingSubmit) return;
    try {
      const res = await apiPost("/api/submitter/launch", state.pendingSubmit);
      setStatus(res.message || "Submitter を起動しました");
      if (res.job) {
        state.knownSubmitterStatuses.set(res.job.job_id, res.job.status);
      }
      if (res.submitter_summary) {
        syncSubmitterSummary(res.submitter_summary);
      }
      if ($("jobs-dialog").open) {
        await loadJobsModal();
      }
    } catch (err) {
      if (err.payload && err.payload.submitter_summary) {
        syncSubmitterSummary(err.payload.submitter_summary);
      }
      setStatus(`Submitter 起動失敗: ${err.message}`);
    }
  });

  // Script Modal
  $("script-close-btn").addEventListener("click", () => $("script-dialog").close());
  $("script-cancel-btn").addEventListener("click", () => $("script-dialog").close());
  $("script-confirm-btn").addEventListener("click", async () => {
    $("script-dialog").close();
    if (!state.pendingScript) return;
    const { script_id, run_arg, item_id } = state.pendingScript;
    await runWorkflowScript(script_id, run_arg, item_id);
  });

  // param_writer Modal
  $("writer-close-btn").addEventListener("click", () => $("writer-dialog").close());
  $("writer-cancel-btn").addEventListener("click", () => $("writer-dialog").close());
  $("writer-confirm-btn").addEventListener("click", async () => {
    $("writer-dialog").close();
    if (!state.pendingWriter) return;
    try {
      const res = await apiPost("/api/param-writer/run", {
        ...state.pendingWriter,
        since: state.runnerOffset,
      });
      setStatus(res.message || "param_writer を実行中...");
      if (res.runner) syncRunner(res.runner);
      startPolling();
    } catch (err) {
      if (err.payload && err.payload.runner) syncRunner(err.payload.runner);
      setStatus(`param_writer 起動失敗: ${err.message}`);
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  wireEvents();
  loadWorkflow(true);
});
