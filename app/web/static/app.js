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
  activeConfig: null,
  configMode: "form",
  configDirty: false,
  pendingSubmit: null,
  pendingWriter: null,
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
  const data = await resp.json();
  if (!resp.ok && data.ok === undefined) throw new Error(data.error || `HTTP ${resp.status}`);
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
async function loadWorkflow(autoSelectPlot = true) {
  try {
    const wf = await apiGet(
      `/api/workflow?run=${encodeURIComponent(state.targetRun)}&since=${encodeURIComponent(state.runnerOffset)}`
    );
    state.workflow = wf;
    state.targetRun = wf.target_run;
    state.prevValidRun = wf.prev_valid_run !== undefined ? wf.prev_valid_run : null;
    state.nextValidRun = wf.next_valid_run !== undefined ? wf.next_valid_run : null;
    $("run-input").value = String(wf.target_run);
    updateRunStepButtons();
    updateModeBadge(wf);
    renderWorkflowSteps();
    renderPlotSelect(autoSelectPlot);
    syncRunner(wf.runner);
  } catch (err) {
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

function updateModeBadge(wf) {
  const badge = $("detected-mode-badge");
  badge.textContent = wf.mode_label || "不明";
  badge.title = wf.reason || wf.error || "";
  if (!wf.valid) {
    badge.className = "mode-badge mode-invalid";
  } else if (wf.mode === "mode_switch") {
    badge.className = "mode-badge mode-switch";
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
          }, `run ${s.label} を開く`)
        );
      }
      box.appendChild(el("div", { className: "invalid-run-desc" }, "この run をカバーする filename_run 候補:"));
      box.appendChild(list);
    }
    container.appendChild(box);
    return;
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

    // 1. Submitter (full-width command button at top of step)
    const subBtn = el("button", {
      className: "btn btn-submitter cmd-btn run-btn",
      disabled: state.isRunning ? "disabled" : null,
      title: `python3 script/Submitter.py ${state.targetRun} ${step.submitter_key}`,
      onClick: () => openSubmitterModal(state.targetRun, step.submitter_key),
    }, step.submitter_command);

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
          head.appendChild(el("span", { className: "tag", title: `${item.map_key} filename_run` }, `run ${item.filename_run}`));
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
            onClick: () => runWorkflowScript(sc.script_id, sc.run_arg),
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
        writerStack.appendChild(
          el("button", {
            className: "btn btn-writer cmd-btn run-btn",
            "data-locked": !w.map_found ? "1" : "0",
            disabled: state.isRunning || !w.map_found ? "disabled" : null,
            title: w.command,
            onClick: () => openWriterModal(w.run_number, w.param_type, w.detector),
          }, w.command)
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
async function runWorkflowScript(scriptId, runArg) {
  try {
    const res = await apiPost("/api/workflow/run-script", {
      script_id: scriptId,
      run_arg: Number(runArg),
    });
    setStatus(res.message || "実行中...");
    if (res.runner) syncRunner(res.runner);
    startPolling();
  } catch (err) {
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
    logBtn.className = "btn log-running";
    setStatus(`実行中: ${info.label}`);
  } else if (info.exit_code === 0) {
    logBtn.textContent = "Log (OK)";
    logBtn.className = "btn log-ok";
  } else if (info.exit_code !== null && info.exit_code !== undefined) {
    logBtn.textContent = `Log (ERR:${info.exit_code})`;
    logBtn.className = "btn log-err";
  } else {
    logBtn.textContent = "Log";
    logBtn.className = "btn btn-dark";
  }

  if (info.log_file) {
    $("log-file-path").textContent = info.log_file;
  }
  if (info.truncated) {
    const out = $("log-output");
    out.textContent = info.log_chunk || "";
    out.scrollTop = out.scrollHeight;
  } else if (info.log_chunk) {
    const out = $("log-output");
    out.textContent += info.log_chunk;
    out.scrollTop = out.scrollHeight;
  }
  if (typeof info.next_offset === "number") {
    state.runnerOffset = info.next_offset;
  }

  if (running) {
    startPolling();
  } else if (info.finished_seq > state.runnerFinishedSeq) {
    state.runnerFinishedSeq = info.finished_seq;
    setStatus(`完了 (exit=${info.exit_code}, ${info.elapsed_sec}s)`);
    loadWorkflow(true);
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
// Fit Range Config Modal
// ------------------------------------------------------------------
function setConfigDirty(dirty) {
  state.configDirty = Boolean(dirty);
  $("cfg-dirty-badge").classList.toggle("hidden", !state.configDirty);
}

function setConfigMode(mode) {
  state.configMode = mode;
  const isForm = mode === "form";
  $("cfg-mode-form").classList.toggle("active-tab", isForm);
  $("cfg-mode-raw").classList.toggle("active-tab", !isForm);
  $("cfg-form-area").classList.toggle("hidden", !isForm);
  $("cfg-raw-area").classList.toggle("hidden", isForm);
}

function showConfigFeedback(msg, ok) {
  const box = $("cfg-feedback");
  box.textContent = msg;
  box.className = `cfg-feedback ${ok ? "ok" : "err"}`;
  box.classList.remove("hidden");
}

function closeConfigPanel() {
  $("config-panel").classList.add("hidden");
  $("workflow-list").classList.remove("hidden");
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
    setConfigMode("form");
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
      el("div", { className: "modal-header", style: "margin-bottom:6px" },
        el("h4", { style: "margin:0" }, "MIP Landau Fit Range"),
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
      el("div", { className: "modal-header", style: "margin-bottom:6px" },
        el("h4", { style: "margin:0" }, `Fit Range [${structured.hist_lo}, ${structured.hist_hi}] ns`),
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
async function openSubmitterModal(runNo, key) {
  setStatus(`dry-run 確認中: Submitter ${runNo} ${key}...`);
  try {
    const dry = await apiPost("/api/submitter/dry-run", { run_number: Number(runNo), key });
    state.pendingSubmit = { run_number: Number(runNo), key };
    $("submit-cmd-input").value = dry.launch_command || `python3 script/Submitter.py ${runNo} ${key}`;
    const st = $("submit-dry-status");
    st.textContent = `dry-run 結果 (exit=${dry.exit_code}):`;
    st.style.color = dry.ok ? "#166534" : "#b91c1c";
    $("submit-dry-output").textContent = dry.output || "(no output)";
    $("submit-dialog").showModal();
  } catch (err) {
    setStatus(`dry-run 失敗: ${err.message}`);
  }
}

// ------------------------------------------------------------------
// param_writer Confirm Modal
// ------------------------------------------------------------------
async function openWriterModal(runNo, paramType, detector) {
  setStatus(`書き込み差分を確認中: ${runNo} ${paramType} ${detector}...`);
  try {
    const pv = await apiPost("/api/param-writer/preview", {
      run_number: Number(runNo),
      param_type: paramType,
      detector,
    });
    state.pendingWriter = { run_number: Number(runNo), param_type: paramType, detector };
    $("writer-cmd-input").value = pv.command;

    const srcInfo = (pv.source_files || []).map((f) => `${f.exists ? "✓" : "✗"} ${f.name}`).join(" / ");
    $("writer-summary").textContent =
      `入力: ${srcInfo || "-"}  |  対象: ${pv.target_file || "-"}  |  置換行数: ${pv.n_replaced}`;

    const warnBox = $("writer-warnings");
    const warns = [...(pv.warnings || [])];
    if (pv.error) warns.unshift(pv.error);
    warnBox.textContent = warns.join("\n");
    warnBox.classList.toggle("hidden", warns.length === 0);

    $("writer-diff-output").textContent =
      (pv.diff_lines && pv.diff_lines.length > 0)
        ? pv.diff_lines.join("\n")
        : (pv.error || "(差分プレビューなし)");

    $("writer-confirm-btn").disabled = !pv.can_execute;
    $("writer-dialog").showModal();
  } catch (err) {
    setStatus(`param_writer プレビュー失敗: ${err.message}`);
  }
}

// ------------------------------------------------------------------
// Jobs Modal
// ------------------------------------------------------------------
async function loadJobsModal() {
  try {
    const data = await apiGet("/api/jobs");
    const jErr = data.jobs.error || "";
    $("jobs-err").textContent = jErr;
    $("jobs-err").classList.toggle("hidden", !jErr);
    const jBody = $("jobs-tbody");
    jBody.innerHTML = "";
    for (const j of data.jobs.jobs || []) {
      const cls = j.overall === "DONE" ? "stat-done" : j.overall === "ERROR" ? "stat-err" : "stat-run";
      jBody.appendChild(el("tr", {}, el("td", {}, j.name), el("td", { className: cls }, j.overall), el("td", {}, j.mtime), el("td", {}, j.summary)));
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
  const goToRun = (runNo) => {
    const parsed = parseInt(String(runNo).trim(), 10);
    if (Number.isNaN(parsed) || parsed < 0) {
      setStatus("有効な整数で run 番号を入力してください");
      return;
    }
    state.targetRun = parsed;
    state.currentPlotPath = "";
    closeConfigPanel();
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
    $("log-output").textContent = "";
    state.runnerOffset = 0;
    await apiPost("/api/runner/clear");
  });

  // Jobs Modal
  $("jobs-btn").addEventListener("click", () => { loadJobsModal(); $("jobs-dialog").showModal(); });
  $("jobs-refresh-btn").addEventListener("click", loadJobsModal);
  $("jobs-close-btn").addEventListener("click", () => $("jobs-dialog").close());

  // Config Panel (in left pane)
  $("cfg-close-btn").addEventListener("click", closeConfigPanel);
  $("cfg-mode-form").addEventListener("click", () => setConfigMode("form"));
  $("cfg-mode-raw").addEventListener("click", () => setConfigMode("raw"));
  $("cfg-raw-area").addEventListener("input", () => setConfigDirty(true));
  $("cfg-save-btn").addEventListener("click", saveConfig);
  $("cfg-reload-btn").addEventListener("click", () => state.activeConfig && openConfigModal(state.activeConfig.rel_path, false));
  $("cfg-reset-btn").addEventListener("click", () => state.activeConfig && openConfigModal(state.activeConfig.rel_path, true));

  // Submitter Modal
  $("submit-close-btn").addEventListener("click", () => $("submit-dialog").close());
  $("submit-cancel-btn").addEventListener("click", () => $("submit-dialog").close());
  $("submit-confirm-btn").addEventListener("click", async () => {
    $("submit-dialog").close();
    if (!state.pendingSubmit) return;
    try {
      const res = await apiPost("/api/submitter/launch", state.pendingSubmit);
      setStatus(res.message || "Submitter を起動しました");
      if (res.runner) syncRunner(res.runner);
      startPolling();
    } catch (err) {
      setStatus(`Submitter 起動失敗: ${err.message}`);
    }
  });

  // param_writer Modal
  $("writer-close-btn").addEventListener("click", () => $("writer-dialog").close());
  $("writer-cancel-btn").addEventListener("click", () => $("writer-dialog").close());
  $("writer-confirm-btn").addEventListener("click", async () => {
    $("writer-dialog").close();
    if (!state.pendingWriter) return;
    try {
      const res = await apiPost("/api/param-writer/run", state.pendingWriter);
      setStatus(res.message || "param_writer を実行中...");
      if (res.runner) syncRunner(res.runner);
      startPolling();
    } catch (err) {
      setStatus(`param_writer 起動失敗: ${err.message}`);
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  wireEvents();
  loadWorkflow(true);
});
