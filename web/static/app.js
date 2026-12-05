(() => {
  "use strict";

  const DEMO_STEPS = ["creating", "migrating", "validating", "done"];

  const state = {
    mode: null, // null (landing) | "demo" | "mode1" | "mode2"
    defaultPorts: {
      mysql: 3306,
      postgres: 5432,
      mssql: 1433,
      oracle: 1521,
    },
    availableTables: [],
    latestPayload: null,
    donutChart: null,
    barChart: null,
    pollTimer: null,
    busy: false,
  };

  const els = {
    landingView: document.getElementById("landing-view"),
    workspaceView: document.getElementById("workspace-view"),
    appShell: document.getElementById("app-shell"),
    sidebar: document.getElementById("sidebar"),
    activeModePill: document.getElementById("active-mode-pill"),
    linkChangeMode: document.getElementById("link-change-mode"),

    btnStartDemo: document.getElementById("btn-start-demo"),
    btnEnterMode1: document.getElementById("btn-enter-mode-1"),
    btnEnterMode2: document.getElementById("btn-enter-mode-2"),
    btnResetDemo: document.getElementById("btn-reset-demo"),
    btnResetDemoTop: document.getElementById("btn-reset-demo-top"),

    mainHeading: document.getElementById("main-heading"),
    mainSubtitle: document.getElementById("main-subtitle"),
    mode2Notice: document.getElementById("mode2-notice"),

    sourceDbType: document.getElementById("source-db-type"),
    sourceSqliteFields: document.getElementById("source-sqlite-fields"),
    sourceNetworkFields: document.getElementById("source-network-fields"),
    sourceSqlitePath: document.getElementById("source-sqlite-path"),
    sourceHost: document.getElementById("source-host"),
    sourcePort: document.getElementById("source-port"),
    sourceUser: document.getElementById("source-user"),
    sourcePassword: document.getElementById("source-password"),
    sourceDatabase: document.getElementById("source-database"),
    sourceDatabaseLabel: document.getElementById("source-database-label"),
    sourceConnStatus: document.getElementById("source-conn-status"),

    targetDbType: document.getElementById("target-db-type"),
    targetSqliteFields: document.getElementById("target-sqlite-fields"),
    targetNetworkFields: document.getElementById("target-network-fields"),
    targetSqlitePath: document.getElementById("target-sqlite-path"),
    targetHost: document.getElementById("target-host"),
    targetPort: document.getElementById("target-port"),
    targetUser: document.getElementById("target-user"),
    targetPassword: document.getElementById("target-password"),
    targetDatabase: document.getElementById("target-database"),
    targetDatabaseLabel: document.getElementById("target-database-label"),
    targetConnStatus: document.getElementById("target-conn-status"),

    btnTestSource: document.getElementById("btn-test-source"),
    btnTestTarget: document.getElementById("btn-test-target"),
    btnSelectAll: document.getElementById("btn-select-all"),
    btnClearTables: document.getElementById("btn-clear-tables"),
    tablesChecklist: document.getElementById("tables-checklist"),
    selectedTablesCount: document.getElementById("selected-tables-count"),
    batchSize: document.getElementById("batch-size"),

    btnRunMigration: document.getElementById("btn-run-migration"),
    btnRunValidation: document.getElementById("btn-run-validation"),
    btnRetryFailed: document.getElementById("btn-retry-failed"),

    progressPanel: document.getElementById("progress-panel"),
    demoStepper: document.getElementById("demo-stepper"),
    progressTitle: document.getElementById("progress-title"),
    progressTablePill: document.getElementById("progress-table-pill"),
    progressCounter: document.getElementById("progress-counter"),
    progressFill: document.getElementById("progress-fill"),
    progressMessage: document.getElementById("progress-message"),

    globalAlert: document.getElementById("global-alert"),
    emptyState: document.getElementById("empty-state"),
    dashboardContent: document.getElementById("dashboard-content"),
    btnDownloadCsvTop: document.getElementById("btn-download-csv-top"),

    metricTotal: document.getElementById("metric-total"),
    metricCorrect: document.getElementById("metric-correct"),
    metricPartial: document.getElementById("metric-partial"),
    metricFailed: document.getElementById("metric-failed"),
    metricSuccessPct: document.getElementById("metric-success-pct"),

    statusFilters: document.getElementById("status-filters"),
    tableSearch: document.getElementById("table-search"),
    resultsTbody: document.getElementById("results-tbody"),
    diagnosticsSection: document.getElementById("diagnostics-section"),
    diagnosticsList: document.getElementById("diagnostics-list"),
  };

  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function showGlobalAlert(msg) {
    if (!msg) {
      els.globalAlert.classList.add("hidden");
      els.globalAlert.textContent = "";
      return;
    }
    els.globalAlert.textContent = msg;
    els.globalAlert.classList.remove("hidden");
  }

  function setBusy(isBusy) {
    state.busy = isBusy;
    const controls = [
      els.btnStartDemo,
      els.btnResetDemo,
      els.btnResetDemoTop,
      els.btnRunMigration,
      els.btnRunValidation,
      els.btnRetryFailed,
      els.btnTestSource,
      els.btnTestTarget,
    ];
    controls.forEach((btn) => {
      if (btn) btn.disabled = isBusy;
    });
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function switchToLanding(event) {
    if (event) event.preventDefault();
    stopPolling();
    setBusy(false);
    showGlobalAlert("");
    state.mode = null;
    els.workspaceView.classList.add("hidden");
    els.landingView.classList.remove("hidden");
  }

  function enterMode(mode) {
    stopPolling();
    showGlobalAlert("");
    state.mode = mode;

    els.landingView.classList.add("hidden");
    els.workspaceView.classList.remove("hidden");
    els.mode2Notice.classList.add("hidden");
    els.progressPanel.classList.add("hidden");

    if (mode === "demo") {
      els.activeModePill.textContent = "Demo Mode";
      els.appShell.classList.add("demo-layout");
      els.sidebar.classList.add("hidden");
      els.btnResetDemo.classList.remove("hidden");
      els.btnResetDemoTop.classList.remove("hidden");
      els.demoStepper.classList.remove("hidden");
      els.mainHeading.textContent = "Interactive SQLite Demo";
      els.mainSubtitle.textContent =
        "Runs locally inside demo_data/ with sample tables, foreign keys, NULLs, partial transfer, and an intentional failure.";
      els.emptyState.classList.add("hidden");
    } else if (mode === "mode1") {
      els.activeModePill.textContent = "Mode 1: Own Database";
      els.appShell.classList.remove("demo-layout");
      els.sidebar.classList.remove("hidden");
      els.btnResetDemo.classList.add("hidden");
      els.btnResetDemoTop.classList.add("hidden");
      els.demoStepper.classList.add("hidden");
      els.mainHeading.textContent = "Generic Database Migration Validator";
      els.mainSubtitle.textContent =
        "Connect your source and target databases, select tables, migrate, and verify integrity.";
      if (
        !state.latestPayload ||
        !state.latestPayload.has_results ||
        state.latestPayload.is_demo
      ) {
        els.emptyState.classList.remove("hidden");
        els.dashboardContent.classList.add("hidden");
        els.btnDownloadCsvTop.classList.add("hidden");
      } else {
        renderDashboard(state.latestPayload);
      }
    } else if (mode === "mode2") {
      els.activeModePill.textContent = "Mode 2: Sample Server DB";
      els.appShell.classList.add("demo-layout");
      els.sidebar.classList.add("hidden");
      els.btnResetDemo.classList.add("hidden");
      els.btnResetDemoTop.classList.add("hidden");
      els.demoStepper.classList.add("hidden");
      els.mainHeading.textContent = "Create Sample Database on Your Server";
      els.mainSubtitle.textContent =
        "Provision a new sample database on your own database server and run end-to-end validation.";
      els.emptyState.classList.add("hidden");
      els.dashboardContent.classList.add("hidden");
      els.mode2Notice.classList.remove("hidden");
    }
  }

  function updateDemoStepper(currentStep, isError = false) {
    const stepItems = els.demoStepper.querySelectorAll(".step-item");
    const activeIdx = DEMO_STEPS.indexOf(currentStep);

    stepItems.forEach((item) => {
      const stepName = item.getAttribute("data-step");
      const idx = DEMO_STEPS.indexOf(stepName);
      item.classList.remove("active", "done", "error");

      if (isError && idx === Math.max(activeIdx, 0)) {
        item.classList.add("error");
      } else if (currentStep === "done" || (activeIdx >= 0 && idx < activeIdx)) {
        item.classList.add("done");
      } else if (idx === activeIdx) {
        item.classList.add("active");
      }
    });
  }

  function toggleDialectFields(prefix) {
    const dbType = (prefix === "source" ? els.sourceDbType : els.targetDbType).value;
    const sqliteBox = prefix === "source" ? els.sourceSqliteFields : els.targetSqliteFields;
    const netBox = prefix === "source" ? els.sourceNetworkFields : els.targetNetworkFields;
    const portInput = prefix === "source" ? els.sourcePort : els.targetPort;
    const dbLabel = prefix === "source" ? els.sourceDatabaseLabel : els.targetDatabaseLabel;

    if (dbType === "sqlite") {
      sqliteBox.classList.remove("hidden");
      netBox.classList.add("hidden");
    } else {
      sqliteBox.classList.add("hidden");
      netBox.classList.remove("hidden");
      dbLabel.textContent = dbType === "oracle" ? "Service name" : "Database name";
      const defaultPort = state.defaultPorts[dbType];
      const currentPort = portInput.value.trim();
      const knownDefaultPorts = Object.values(state.defaultPorts).map(String);
      if (!currentPort || knownDefaultPorts.includes(currentPort)) {
        portInput.value = defaultPort ? String(defaultPort) : "";
      }
    }
    const statusBox = prefix === "source" ? els.sourceConnStatus : els.targetConnStatus;
    if (statusBox) {
      statusBox.classList.add("hidden");
    }
    if (prefix === "source") {
      renderTablesChecklist([]);
    }
  }

  function readConnectionConfig(prefix) {
    const isSource = prefix === "source";
    const dbType = (isSource ? els.sourceDbType : els.targetDbType).value;
    if (dbType === "sqlite") {
      return {
        role: prefix,
        db_type: "sqlite",
        database: (isSource ? els.sourceSqlitePath : els.targetSqlitePath).value.trim(),
      };
    }
    const portVal = (isSource ? els.sourcePort : els.targetPort).value.trim();
    return {
      role: prefix,
      db_type: dbType,
      host: (isSource ? els.sourceHost : els.targetHost).value.trim() || "localhost",
      port: /^\d+$/.test(portVal) ? Number(portVal) : null,
      user: (isSource ? els.sourceUser : els.targetUser).value,
      password: (isSource ? els.sourcePassword : els.targetPassword).value,
      database: (isSource ? els.sourceDatabase : els.targetDatabase).value.trim(),
    };
  }

  function applyConnectionDefaults(prefix, cfg) {
    if (!cfg) return;
    const isSource = prefix === "source";
    const dbSelect = isSource ? els.sourceDbType : els.targetDbType;
    if (cfg.db_type) {
      dbSelect.value = cfg.db_type;
    }
    if (cfg.db_type === "sqlite") {
      (isSource ? els.sourceSqlitePath : els.targetSqlitePath).value =
        cfg.database || (isSource ? "./sample_source.db" : "./sample_target.db");
    } else {
      (isSource ? els.sourceHost : els.targetHost).value = cfg.host || "localhost";
      (isSource ? els.sourcePort : els.targetPort).value =
        cfg.port !== null && cfg.port !== undefined ? String(cfg.port) : "";
      (isSource ? els.sourceUser : els.targetUser).value = cfg.user || "";
      (isSource ? els.sourcePassword : els.targetPassword).value = cfg.password || "";
      (isSource ? els.sourceDatabase : els.targetDatabase).value = cfg.database || "";
    }
    toggleDialectFields(prefix);
  }

  function renderTablesChecklist(tables) {
    state.availableTables = Array.isArray(tables) ? tables : [];
    els.tablesChecklist.innerHTML = "";
    if (!state.availableTables.length) {
      els.tablesChecklist.innerHTML =
        '<p class="muted-small">Test source connection to load tables.</p>';
      updateSelectedCount();
      return;
    }
    state.availableTables.forEach((tbl) => {
      const label = document.createElement("label");
      label.className = "table-check-item";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.value = tbl;
      cb.checked = true;
      cb.addEventListener("change", updateSelectedCount);
      const span = document.createElement("span");
      span.textContent = tbl;
      label.appendChild(cb);
      label.appendChild(span);
      els.tablesChecklist.appendChild(label);
    });
    updateSelectedCount();
  }

  function getSelectedTables() {
    const checkboxes = els.tablesChecklist.querySelectorAll('input[type="checkbox"]');
    if (!checkboxes.length) return null;
    const selected = Array.from(checkboxes)
      .filter((cb) => cb.checked)
      .map((cb) => cb.value);
    return selected.length ? selected : null;
  }

  function updateSelectedCount() {
    const checkboxes = els.tablesChecklist.querySelectorAll('input[type="checkbox"]');
    const checked = Array.from(checkboxes).filter((cb) => cb.checked).length;
    els.selectedTablesCount.textContent = `${checked}/${checkboxes.length}`;
  }

  function showConnectionStatus(prefix, ok, message) {
    const box = prefix === "source" ? els.sourceConnStatus : els.targetConnStatus;
    box.textContent = `${prefix === "source" ? "Source" : "Target"}: ${message}`;
    box.classList.remove("hidden", "ok", "err");
    box.classList.add(ok ? "ok" : "err");
  }

  async function testSingleConnection(prefix) {
    const cfg = readConnectionConfig(prefix);
    const res = await fetch("/api/test-connection", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(cfg),
    });
    const data = await res.json();
    showConnectionStatus(prefix, Boolean(data.ok), data.message || "Unknown response");
    if (prefix === "source" && data.ok && Array.isArray(data.tables)) {
      renderTablesChecklist(data.tables);
    }
    return data;
  }

  function updateProgressUI(job) {
    els.progressPanel.classList.remove("hidden");
    const done = job.tables_done ?? 0;
    const total = job.total_tables ?? 0;
    const pct = job.percent ?? 0;

    if (job.is_demo) {
      els.demoStepper.classList.remove("hidden");
      const step = job.status === "completed" ? "done" : job.demo_step || "creating";
      updateDemoStepper(step, job.status === "failed");
    }

    els.progressTitle.textContent =
      job.status === "completed"
        ? "Done — Migration & Validation Complete"
        : job.status === "failed"
        ? "Migration Failed"
        : job.status === "validating"
        ? "Validating Target Tables..."
        : job.demo_step === "creating"
        ? "Creating Sample Data..."
        : "Migrating Tables...";

    els.progressTablePill.textContent = job.current_table ? job.current_table : "";
    els.progressCounter.textContent =
      total > 0 ? `${done} / ${total} (${pct}%)` : `${pct}%`;
    els.progressFill.style.width = `${pct}%`;
    els.progressFill.classList.remove("done", "error");
    if (job.status === "completed") {
      els.progressFill.classList.add("done");
    } else if (job.status === "failed") {
      els.progressFill.classList.add("error");
    }
    els.progressMessage.textContent = job.message || "";
  }

  async function pollJob(jobId) {
    stopPolling();
    const check = async () => {
      try {
        const res = await fetch(`/api/migrate/${encodeURIComponent(jobId)}`);
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        const job = await res.json();
        updateProgressUI(job);
        if (job.status === "completed" || job.status === "failed") {
          stopPolling();
          setBusy(false);
          if (job.status === "failed" && job.error) {
            showGlobalAlert(job.error);
          }
          await fetchLatestResults();
        }
      } catch (err) {
        stopPolling();
        setBusy(false);
        showGlobalAlert(`Progress polling error: ${err.message}`);
      }
    };
    await check();
    if (state.busy) {
      state.pollTimer = setInterval(check, 400);
    }
  }

  async function runDemo(reset = false) {
    enterMode("demo");
    showGlobalAlert("");
    setBusy(true);
    els.dashboardContent.classList.add("hidden");
    updateProgressUI({
      is_demo: true,
      demo_step: "creating",
      status: "running",
      tables_done: 0,
      total_tables: 0,
      current_table: "",
      percent: 5,
      message: reset ? "Resetting demo_data/ and creating fresh sample data..." : "Creating sample data in demo_data/...",
    });

    try {
      const endpoint = reset ? "/api/demo/reset" : "/api/demo/start";
      const res = await fetch(endpoint, { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      await pollJob(data.job_id);
    } catch (err) {
      setBusy(false);
      showGlobalAlert(`Could not start demo: ${err.message}`);
    }
  }

  async function startMigrationJob(retryOnly) {
    showGlobalAlert("");
    const selectedTables = getSelectedTables();
    if (!retryOnly && state.availableTables.length > 0 && !selectedTables) {
      showGlobalAlert("Please select at least one table to migrate.");
      return;
    }
    setBusy(true);
    const payload = {
      source: readConnectionConfig("source"),
      target: readConnectionConfig("target"),
      selected_tables: selectedTables,
      batch_size: Number(els.batchSize.value) || 1000,
    };

    try {
      const endpoint = retryOnly ? "/api/retry-failed" : "/api/migrate";
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      updateProgressUI({
        status: "running",
        tables_done: 0,
        total_tables: 0,
        current_table: "",
        percent: 0,
        message: retryOnly ? "Retrying failed tables..." : "Starting migration...",
      });
      await pollJob(data.job_id);
    } catch (err) {
      setBusy(false);
      showGlobalAlert(`Could not start migration: ${err.message}`);
    }
  }

  async function runValidation() {
    showGlobalAlert("");
    const selectedTables = getSelectedTables();
    if (state.availableTables.length > 0 && !selectedTables) {
      showGlobalAlert("Please select at least one table to validate.");
      return;
    }
    setBusy(true);
    els.progressPanel.classList.remove("hidden");
    els.demoStepper.classList.add("hidden");
    els.progressTitle.textContent = "Running Post-Migration Validation...";
    els.progressTablePill.textContent = "";
    els.progressCounter.textContent = "";
    els.progressFill.style.width = "60%";
    els.progressFill.classList.remove("done", "error");
    els.progressMessage.textContent = "Comparing row counts, schemas, aggregates, and sample rows...";

    try {
      const res = await fetch("/api/validate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source: readConnectionConfig("source"),
          target: readConnectionConfig("target"),
          selected_tables: getSelectedTables(),
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      els.progressTitle.textContent = "Validation Complete";
      els.progressFill.style.width = "100%";
      els.progressFill.classList.add("done");
      els.progressMessage.textContent = "Validation results updated.";
      renderDashboard(data);
    } catch (err) {
      els.progressFill.classList.add("error");
      showGlobalAlert(`Validation error: ${err.message}`);
    } finally {
      setBusy(false);
    }
  }

  async function fetchLatestResults() {
    try {
      const res = await fetch("/api/results");
      if (!res.ok) return;
      const data = await res.json();
      renderDashboard(data);
    } catch (err) {
      showGlobalAlert(`Failed loading results: ${err.message}`);
    }
  }

  function renderDashboard(payload) {
    state.latestPayload = payload;
    if (state.mode === null || state.mode === "mode2") {
      return;
    }

    if (!payload || !payload.has_results) {
      if (state.mode === "mode1") {
        els.emptyState.classList.remove("hidden");
      }
      els.dashboardContent.classList.add("hidden");
      els.btnDownloadCsvTop.classList.add("hidden");
      return;
    }

    els.emptyState.classList.add("hidden");
    els.dashboardContent.classList.remove("hidden");
    els.btnDownloadCsvTop.classList.remove("hidden");

    const s = payload.summary;
    els.metricTotal.textContent = s.total_tables;
    els.metricCorrect.textContent = s.transferred_correctly;
    els.metricPartial.textContent = s.partially_transferred;
    els.metricFailed.textContent = s.failed;
    els.metricSuccessPct.textContent = `${s.success_pct}%`;

    renderCharts(payload);
    renderResultsTable();
    renderDiagnostics(payload.results || []);
  }

  function renderCharts(payload) {
    const s = payload.summary;
    const rows = payload.results || [];

    if (typeof Chart === "undefined") {
      return;
    }

    const donutCtx = document.getElementById("donut-chart").getContext("2d");
    if (state.donutChart) state.donutChart.destroy();
    state.donutChart = new Chart(donutCtx, {
      type: "doughnut",
      data: {
        labels: ["Correct", "Partial", "Failed"],
        datasets: [
          {
            data: [s.transferred_correctly, s.partially_transferred, s.failed],
            backgroundColor: ["#28a745", "#ffc107", "#dc3545"],
            borderWidth: 2,
            borderColor: "#ffffff",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: "58%",
        plugins: {
          legend: {
            position: "bottom",
          },
        },
      },
    });

    const barCtx = document.getElementById("bar-chart").getContext("2d");
    if (state.barChart) state.barChart.destroy();
    state.barChart = new Chart(barCtx, {
      type: "bar",
      data: {
        labels: rows.map((r) => r.table_name),
        datasets: [
          {
            label: "Source Rows",
            data: rows.map((r) => r.source_rows),
            backgroundColor: "rgba(37, 99, 235, 0.85)",
            borderRadius: 4,
          },
          {
            label: "Target Rows",
            data: rows.map((r) => r.target_rows),
            backgroundColor: "rgba(16, 185, 129, 0.85)",
            borderRadius: 4,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: {
            position: "bottom",
          },
        },
        scales: {
          x: {
            title: { display: true, text: "Table" },
          },
          y: {
            beginAtZero: true,
            title: { display: true, text: "Row Count" },
          },
        },
      },
    });
  }

  function renderResultsTable() {
    if (!state.latestPayload) return;
    const rows = state.latestPayload.results || [];
    const activeCategories = new Set(
      Array.from(els.statusFilters.querySelectorAll('input[type="checkbox"]:checked')).map(
        (cb) => cb.value
      )
    );
    const query = els.tableSearch.value.trim().toLowerCase();

    const filtered = rows.filter((r) => {
      if (!activeCategories.has(r.status_category)) return false;
      if (query && !r.table_name.toLowerCase().includes(query)) return false;
      return true;
    });

    els.resultsTbody.innerHTML = "";
    if (!filtered.length) {
      els.resultsTbody.innerHTML =
        '<tr><td colspan="8" class="muted-small" style="text-align:center;padding:18px;">No tables match the current filter.</td></tr>';
      return;
    }

    filtered.forEach((r) => {
      const tr = document.createElement("tr");
      const durationText =
        r.duration_seconds !== null && r.duration_seconds !== undefined
          ? Number(r.duration_seconds).toFixed(4)
          : "—";
      const demoNoteHtml = r.demo_note
        ? `<div class="demo-note-badge">${escapeHtml(r.demo_note)}</div>`
        : "";
      tr.innerHTML = `
        <td><strong>${escapeHtml(r.table_name)}</strong></td>
        <td><span class="status-pill ${escapeHtml(r.status_category)}">${escapeHtml(r.status)}</span></td>
        <td class="num">${escapeHtml(r.source_rows)}</td>
        <td class="num">${escapeHtml(r.target_rows)}</td>
        <td class="num">${escapeHtml(r.source_col_count)}/${escapeHtml(r.target_col_count)}</td>
        <td class="num">${escapeHtml(r.sample_mismatches)}/${escapeHtml(r.sample_checked)}</td>
        <td class="num">${escapeHtml(durationText)}</td>
        <td class="error-cell">
          ${escapeHtml(r.error_notes || "")}
          ${demoNoteHtml}
        </td>
      `;
      els.resultsTbody.appendChild(tr);
    });
  }

  function renderDiagnostics(rows) {
    const problems = rows.filter((r) => r.status_category !== "correct");
    els.diagnosticsList.innerHTML = "";
    if (!problems.length) {
      els.diagnosticsSection.classList.add("hidden");
      return;
    }

    els.diagnosticsSection.classList.remove("hidden");
    problems.forEach((r) => {
      const details = document.createElement("details");
      details.className = "diag-item";
      details.open = true;

      const summary = document.createElement("summary");
      summary.textContent = `${r.status} — ${r.table_name}`;
      details.appendChild(summary);

      const body = document.createElement("div");
      body.className = "diag-body";

      if (r.demo_note) {
        const noteDiv = document.createElement("div");
        noteDiv.className = "demo-note-badge";
        noteDiv.textContent = r.demo_note;
        body.appendChild(noteDiv);
      }

      if (r.error_message) {
        const errDiv = document.createElement("div");
        errDiv.className = "diag-error";
        errDiv.textContent = r.error_message;
        body.appendChild(errDiv);
      }

      if (Array.isArray(r.column_diffs) && r.column_diffs.length) {
        const table = document.createElement("table");
        table.className = "diff-table";
        table.innerHTML = `
          <thead>
            <tr>
              <th>Column</th>
              <th>In Source</th>
              <th>In Target</th>
              <th>Source Type</th>
              <th>Target Type</th>
              <th>Nulls (Src / Tgt)</th>
              <th>Agg Match</th>
              <th>Details</th>
            </tr>
          </thead>
          <tbody>
            ${r.column_diffs
              .map(
                (d) => `
              <tr>
                <td>${escapeHtml(d.column_name)}</td>
                <td>${d.in_source ? "Yes" : "No"}</td>
                <td>${d.in_target ? "Yes" : "No"}</td>
                <td>${escapeHtml(d.source_type)}</td>
                <td>${escapeHtml(d.target_type)}</td>
                <td>${d.null_count_source ?? "—"} / ${d.null_count_target ?? "—"}</td>
                <td>${d.aggregate_match ? "OK" : "Mismatch"}</td>
                <td>${escapeHtml(d.details)}</td>
              </tr>
            `
              )
              .join("")}
          </tbody>
        `;
        body.appendChild(table);
      }

      details.appendChild(body);
      els.diagnosticsList.appendChild(details);
    });
  }

  async function init() {
    try {
      const res = await fetch("/api/defaults");
      if (res.ok) {
        const defaults = await res.json();
        if (defaults.default_ports) {
          state.defaultPorts = defaults.default_ports;
        }
        const dbs = defaults.supported_databases || ["sqlite", "mysql", "postgres", "mssql", "oracle"];
        [els.sourceDbType, els.targetDbType].forEach((sel) => {
          sel.innerHTML = "";
          dbs.forEach((db) => {
            const opt = document.createElement("option");
            opt.value = db;
            opt.textContent = db;
            sel.appendChild(opt);
          });
        });

        applyConnectionDefaults("source", defaults.source);
        applyConnectionDefaults("target", defaults.target);
        if (defaults.batch_size) {
          els.batchSize.value = defaults.batch_size;
        }
        if (Array.isArray(defaults.available_tables) && defaults.available_tables.length) {
          renderTablesChecklist(defaults.available_tables);
        }
      }
    } catch (err) {
      showGlobalAlert(`Could not load defaults: ${err.message}`);
    }

    els.btnStartDemo.addEventListener("click", () => runDemo(false));
    els.btnResetDemo.addEventListener("click", () => runDemo(true));
    els.btnResetDemoTop.addEventListener("click", () => runDemo(true));
    els.btnEnterMode1.addEventListener("click", () => enterMode("mode1"));
    els.btnEnterMode2.addEventListener("click", () => enterMode("mode2"));
    els.linkChangeMode.addEventListener("click", switchToLanding);

    els.sourceDbType.addEventListener("change", () => toggleDialectFields("source"));
    els.targetDbType.addEventListener("change", () => toggleDialectFields("target"));

    els.btnTestSource.addEventListener("click", async () => {
      showGlobalAlert("");
      await testSingleConnection("source");
    });

    els.btnTestTarget.addEventListener("click", async () => {
      showGlobalAlert("");
      await testSingleConnection("target");
    });

    els.btnSelectAll.addEventListener("click", () => {
      els.tablesChecklist.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
        cb.checked = true;
      });
      updateSelectedCount();
    });

    els.btnClearTables.addEventListener("click", () => {
      els.tablesChecklist.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
        cb.checked = false;
      });
      updateSelectedCount();
    });

    els.btnRunMigration.addEventListener("click", () => startMigrationJob(false));
    els.btnRetryFailed.addEventListener("click", () => startMigrationJob(true));
    els.btnRunValidation.addEventListener("click", runValidation);

    els.statusFilters.addEventListener("change", renderResultsTable);
    els.tableSearch.addEventListener("input", renderResultsTable);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
