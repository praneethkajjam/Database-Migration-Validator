(() => {
  "use strict";

  const DEMO_STEPS = ["creating", "migrating", "validating"];
  const MIGRATE_STEPS = ["migrating", "validating", "done"];

  const state = {
    mode: null, // null (landing) | "demo" | "mode1" | "mode2"
    demoSize: "small",
    demoSizes: {
      small: { label: "Small", planned_rows: 3030, subtitle: "finishes in a few seconds" },
      medium: { label: "Medium", planned_rows: 14990, subtitle: "balanced workload" },
      large: { label: "Large", planned_rows: 51175, subtitle: "50,000+ rows stress test" },
    },
    supportedDatabases: ["sqlite", "mysql", "postgres", "mssql", "oracle"],
    defaultPorts: {
      mysql: 3306,
      postgres: 5432,
      mssql: 1433,
      oracle: 1521,
    },
    availableTables: [],
    sourceTestedOk: false,
    targetTestedOk: false,
    latestPayload: null,
    latestTargetPlan: null,
    planDebounceTimer: null,
    mode1Tab: "results",
    historyRuns: [],
    viewingSavedRun: null,
    historyTrendChart: null,
    historyFilterTimer: null,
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
    demoModeBadge: document.getElementById("demo-mode-badge"),
    linkChangeMode: document.getElementById("link-change-mode"),
    btnThemeToggle: document.getElementById("btn-theme-toggle"),
    btnTryDemo: document.getElementById("btn-try-demo"),

    demoSizeBar: document.getElementById("demo-size-bar"),
    demoSizePicker: document.getElementById("demo-size-picker"),
    demoSizePlannedNote: document.getElementById("demo-size-planned-note"),
    btnRerunDemoSize: document.getElementById("btn-rerun-demo-size"),
    btnEnterMode1: document.getElementById("btn-enter-mode-1"),
    btnEnterMode2: document.getElementById("btn-enter-mode-2"),
    btnResetDemo: document.getElementById("btn-reset-demo"),

    mainHeading: document.getElementById("main-heading"),
    mainSubtitle: document.getElementById("main-subtitle"),

    // Mode 2 elements
    mode2Panel: document.getElementById("mode2-panel"),
    mode2DbType: document.getElementById("mode2-db-type"),
    mode2SqliteFields: document.getElementById("mode2-sqlite-fields"),
    mode2NetworkFields: document.getElementById("mode2-network-fields"),
    mode2SqliteDir: document.getElementById("mode2-sqlite-dir"),
    mode2Host: document.getElementById("mode2-host"),
    mode2Port: document.getElementById("mode2-port"),
    mode2User: document.getElementById("mode2-user"),
    mode2Password: document.getElementById("mode2-password"),
    mode2AdminDb: document.getElementById("mode2-admin-db"),
    mode2AdminDbLabel: document.getElementById("mode2-admin-db-label"),
    mode2ServerStatus: document.getElementById("mode2-server-status"),
    btnTestMode2Server: document.getElementById("btn-test-mode2-server"),

    mode2DiffTargetToggle: document.getElementById("mode2-diff-target-toggle"),
    mode2TargetServerBox: document.getElementById("mode2-target-server-box"),
    mode2TgtDbType: document.getElementById("mode2-tgt-db-type"),
    mode2TgtSqliteFields: document.getElementById("mode2-tgt-sqlite-fields"),
    mode2TgtNetworkFields: document.getElementById("mode2-tgt-network-fields"),
    mode2TgtSqliteDir: document.getElementById("mode2-tgt-sqlite-dir"),
    mode2TgtHost: document.getElementById("mode2-tgt-host"),
    mode2TgtPort: document.getElementById("mode2-tgt-port"),
    mode2TgtUser: document.getElementById("mode2-tgt-user"),
    mode2TgtPassword: document.getElementById("mode2-tgt-password"),
    mode2TgtAdminDb: document.getElementById("mode2-tgt-admin-db"),
    mode2TgtAdminDbLabel: document.getElementById("mode2-tgt-admin-db-label"),
    mode2TgtServerStatus: document.getElementById("mode2-tgt-server-status"),
    btnTestMode2TargetServer: document.getElementById("btn-test-mode2-target-server"),

    mode2SourceDbName: document.getElementById("mode2-source-db-name"),
    mode2TargetDbName: document.getElementById("mode2-target-db-name"),
    btnCreateSampleSource: document.getElementById("btn-create-sample-source"),
    btnCreateEmptyTarget: document.getElementById("btn-create-empty-target"),
    mode2CreateStatus: document.getElementById("mode2-create-status"),
    mode2TestDbsPanel: document.getElementById("mode2-test-dbs-panel"),
    mode2TestDbsList: document.getElementById("mode2-test-dbs-list"),
    btnRefreshTestDbs: document.getElementById("btn-refresh-test-dbs"),
    btnCleanupDemos: document.getElementById("btn-cleanup-demos"),
    btnCleanupDemosInline: document.getElementById("btn-cleanup-demos-inline"),

    // Modal
    confirmModal: document.getElementById("confirm-modal"),
    confirmModalTitle: document.getElementById("confirm-modal-title"),
    confirmModalBody: document.getElementById("confirm-modal-body"),
    confirmModalExtra: document.getElementById("confirm-modal-extra"),
    btnConfirmCancel: document.getElementById("btn-confirm-cancel"),
    btnConfirmAlt: document.getElementById("btn-confirm-alt"),
    btnConfirmOk: document.getElementById("btn-confirm-ok"),

    // Mode 1 / Sidebar DB inputs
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
    targetSqliteFolder: document.getElementById("target-sqlite-folder"),
    targetHost: document.getElementById("target-host"),
    targetPort: document.getElementById("target-port"),
    targetUser: document.getElementById("target-user"),
    targetPassword: document.getElementById("target-password"),
    targetDatabase: document.getElementById("target-database"),
    targetDatabaseLabel: document.getElementById("target-database-label"),
    targetDbHelper: document.getElementById("target-db-helper"),
    targetPlanBox: document.getElementById("target-plan-box"),
    sameServerBadge: document.getElementById("same-server-badge"),
    targetPlanPreview: document.getElementById("target-plan-preview"),
    targetPlanNotice: document.getElementById("target-plan-notice"),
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
    migrateStepper: document.getElementById("migrate-stepper"),
    progressTitle: document.getElementById("progress-title"),
    progressTablePill: document.getElementById("progress-table-pill"),
    progressRowsPill: document.getElementById("progress-rows-pill"),
    progressCounter: document.getElementById("progress-counter"),
    progressFill: document.getElementById("progress-fill"),
    progressMessage: document.getElementById("progress-message"),

    globalAlert: document.getElementById("global-alert"),
    emptyState: document.getElementById("empty-state"),
    dashboardContent: document.getElementById("dashboard-content"),
    btnDownloadCsvTop: document.getElementById("btn-download-csv-top"),

    runProvenanceBanner: document.getElementById("run-provenance-banner"),
    demoPerfBar: document.getElementById("demo-perf-bar"),
    perfSizeLabel: document.getElementById("perf-size-label"),
    perfTimeLabel: document.getElementById("perf-time-label"),
    perfRpsLabel: document.getElementById("perf-rps-label"),
    demoBreakCard: document.getElementById("demo-break-card"),
    btnDemoBreak: document.getElementById("btn-demo-break"),
    btnDemoValidate: document.getElementById("btn-demo-validate"),
    demoBreakMessage: document.getElementById("demo-break-message"),
    demoBeforeAfterBar: document.getElementById("demo-before-after-bar"),
    provenanceLabel: document.getElementById("provenance-label"),
    provenanceTargetDb: document.getElementById("provenance-target-db"),
    provenanceSameServer: document.getElementById("provenance-same-server"),
    provenanceCreatedBadge: document.getElementById("provenance-created-badge"),
    provenanceMeta: document.getElementById("provenance-meta"),
    extraTargetTablesCard: document.getElementById("extra-target-tables-card"),
    extraTargetTablesList: document.getElementById("extra-target-tables-list"),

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

    // Check it manually panel
    manualCheckPanel: document.getElementById("manual-check-panel"),

    // Mode 1 History elements
    mode1TabsBar: document.getElementById("mode1-tabs-bar"),
    tabBtnResults: document.getElementById("tab-btn-results"),
    tabBtnHistory: document.getElementById("tab-btn-history"),
    savedRunBanner: document.getElementById("saved-run-banner"),
    savedRunTitle: document.getElementById("saved-run-title"),
    savedRunSub: document.getElementById("saved-run-sub"),
    btnSavedBackHistory: document.getElementById("btn-saved-back-history"),
    btnSavedRerun: document.getElementById("btn-saved-rerun"),
    btnSavedCsv: document.getElementById("btn-saved-csv"),
    btnSavedJson: document.getElementById("btn-saved-json"),
    btnSavedDelete: document.getElementById("btn-saved-delete"),
    historyPanel: document.getElementById("history-panel"),
    btnToggleCompare: document.getElementById("btn-toggle-compare"),
    btnClearHistory: document.getElementById("btn-clear-history"),
    historyFilterType: document.getElementById("history-filter-type"),
    historyFilterDb: document.getElementById("history-filter-db"),
    historyFilterStatus: document.getElementById("history-filter-status"),
    historyFilterFrom: document.getElementById("history-filter-from"),
    historyFilterTo: document.getElementById("history-filter-to"),
    btnHistoryResetFilters: document.getElementById("btn-history-reset-filters"),
    historyCompareCard: document.getElementById("history-compare-card"),
    btnCloseCompare: document.getElementById("btn-close-compare"),
    compareRunA: document.getElementById("compare-run-a"),
    compareRunB: document.getElementById("compare-run-b"),
    btnRunCompare: document.getElementById("btn-run-compare"),
    compareResultsBox: document.getElementById("compare-results-box"),
    compareSummaryPills: document.getElementById("compare-summary-pills"),
    compareDiffTbody: document.getElementById("compare-diff-tbody"),
    historyEmptyState: document.getElementById("history-empty-state"),
    historyTableWrap: document.getElementById("history-table-wrap"),
    historyTbody: document.getElementById("history-tbody"),
    manualSrcDetails: document.getElementById("manual-src-details"),
    manualTgtDetails: document.getElementById("manual-tgt-details"),
    manualSrcInstructions: document.getElementById("manual-src-instructions"),
    manualTgtInstructions: document.getElementById("manual-tgt-instructions"),
    manualSrcSql: document.getElementById("manual-src-sql"),
    manualTgtSql: document.getElementById("manual-tgt-sql"),
    btnCopySrcSql: document.getElementById("btn-copy-src-sql"),
    btnCopyTgtSql: document.getElementById("btn-copy-tgt-sql"),
    btnDownloadVerifySql: document.getElementById("btn-download-verify-sql"),
    btnDownloadSampleSql: document.getElementById("btn-download-sample-sql"),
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

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function populateSelectWithPlaceholder(selectEl, dbs) {
    selectEl.innerHTML = "";
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Select database type";
    selectEl.appendChild(placeholder);

    dbs.forEach((db) => {
      const opt = document.createElement("option");
      opt.value = db;
      opt.textContent = db;
      selectEl.appendChild(opt);
    });
    selectEl.value = "";
  }

  function isConnectionReady(prefix) {
    const isSource = prefix === "source";
    const dbType = (isSource ? els.sourceDbType : els.targetDbType).value;
    if (!dbType) return false;
    if (dbType === "sqlite") {
      if (!isSource) return true; // Target SQLite path is optional (defaults to data/<source>.db)
      return els.sourceSqlitePath.value.trim().length > 0;
    }
    const hostVal = (isSource ? els.sourceHost : els.targetHost).value.trim();
    const portVal = (isSource ? els.sourcePort : els.targetPort).value.trim();
    const userVal = (isSource ? els.sourceUser : els.targetUser).value.trim();
    const dbVal = (isSource ? els.sourceDatabase : els.targetDatabase).value.trim();
    if (!isSource) {
      // Target DB name / service name can be checked via Test Connection
      return hostVal.length > 0 && /^\d+$/.test(portVal) && userVal.length > 0;
    }
    return (
      hostVal.length > 0 &&
      /^\d+$/.test(portVal) &&
      userVal.length > 0 &&
      dbVal.length > 0
    );
  }

  function updateTestButtonState(prefix) {
    const btn = prefix === "source" ? els.btnTestSource : els.btnTestTarget;
    if (!btn) return;
    btn.disabled = state.busy || !isConnectionReady(prefix);
  }

  function updateValidateOnlyButtonState() {
    if (!els.btnRunValidation) return;
    els.btnRunValidation.disabled =
      state.busy || !(state.sourceTestedOk && state.targetTestedOk);
  }

  function isMode2ServerReady(which) {
    const isPrimary = which === "primary";
    const dbType = (isPrimary ? els.mode2DbType : els.mode2TgtDbType).value;
    if (!dbType) return false;
    if (dbType === "sqlite") return true;
    const hostVal = (isPrimary ? els.mode2Host : els.mode2TgtHost).value.trim();
    const portVal = (isPrimary ? els.mode2Port : els.mode2TgtPort).value.trim();
    const userVal = (isPrimary ? els.mode2User : els.mode2TgtUser).value.trim();
    return hostVal.length > 0 && /^\d+$/.test(portVal) && userVal.length > 0;
  }

  function updateMode2Buttons() {
    const primaryReady = isMode2ServerReady("primary");
    const targetReady = els.mode2DiffTargetToggle.checked
      ? isMode2ServerReady("target")
      : primaryReady;
    els.btnTestMode2Server.disabled = state.busy || !primaryReady;
    els.btnTestMode2TargetServer.disabled = state.busy || !isMode2ServerReady("target");
    els.btnCreateSampleSource.disabled = state.busy || !primaryReady;
    els.btnCreateEmptyTarget.disabled = state.busy || !targetReady;
  }

  function updateMigrateActionState() {
    if (!els.btnRunMigration) return;
    const blocked = Boolean(state.latestTargetPlan && state.latestTargetPlan.blocked);
    els.btnRunMigration.disabled = state.busy || blocked;
  }

  function setBusy(isBusy) {
    state.busy = isBusy;
    const controls = [
      els.btnTryDemo,
      els.btnRerunDemoSize,
      els.btnResetDemo,
      els.btnRunMigration,
      els.btnRetryFailed,
    ];
    controls.forEach((btn) => {
      if (btn) btn.disabled = isBusy;
    });
    updateTestButtonState("source");
    updateTestButtonState("target");
    updateValidateOnlyButtonState();
    updateMigrateActionState();
    updateMode2Buttons();
  }

  function resetSidebarForms() {
    state.sourceTestedOk = false;
    state.targetTestedOk = false;
    state.latestTargetPlan = null;
    ["source", "target"].forEach((prefix) => {
      const isSource = prefix === "source";
      (isSource ? els.sourceDbType : els.targetDbType).value = "";
      (isSource ? els.sourceSqlitePath : els.targetSqlitePath).value = "";
      (isSource ? els.sourceHost : els.targetHost).value = "";
      (isSource ? els.sourcePort : els.targetPort).value = "";
      (isSource ? els.sourceUser : els.targetUser).value = "";
      (isSource ? els.sourcePassword : els.targetPassword).value = "";
      (isSource ? els.sourceDatabase : els.targetDatabase).value = "";
      (isSource ? els.sourceSqliteFields : els.targetSqliteFields).classList.add("hidden");
      (isSource ? els.sourceNetworkFields : els.targetNetworkFields).classList.add("hidden");
      (isSource ? els.sourceConnStatus : els.targetConnStatus).classList.add("hidden");
    });
    if (els.targetSqliteFolder) els.targetSqliteFolder.value = "data";
    if (els.targetPlanBox) els.targetPlanBox.classList.add("hidden");
    renderTablesChecklist([]);
    updateTestButtonState("source");
    updateTestButtonState("target");
    updateValidateOnlyButtonState();
    updateMigrateActionState();
  }

  function resetMode2Forms() {
    els.mode2DbType.value = "";
    els.mode2SqliteDir.value = "";
    els.mode2Host.value = "";
    els.mode2Port.value = "";
    els.mode2User.value = "";
    els.mode2Password.value = "";
    els.mode2AdminDb.value = "";
    els.mode2SqliteFields.classList.add("hidden");
    els.mode2NetworkFields.classList.add("hidden");
    els.mode2ServerStatus.classList.add("hidden");

    els.mode2DiffTargetToggle.checked = false;
    els.mode2TargetServerBox.classList.add("hidden");
    els.mode2TgtDbType.value = "";
    els.mode2TgtSqliteDir.value = "";
    els.mode2TgtHost.value = "";
    els.mode2TgtPort.value = "";
    els.mode2TgtUser.value = "";
    els.mode2TgtPassword.value = "";
    els.mode2TgtAdminDb.value = "";
    els.mode2TgtSqliteFields.classList.add("hidden");
    els.mode2TgtNetworkFields.classList.add("hidden");
    els.mode2TgtServerStatus.classList.add("hidden");

    els.mode2CreateStatus.classList.add("hidden");
    updateMode2Buttons();
  }

  function syncServerMode(mode) {
    fetch("/api/mode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: mode || "landing" }),
    }).catch(() => {});
  }

  function updateMode1TabsVisibility() {
    const isMode1 = state.mode === "mode1";
    if (els.mode1TabsBar) els.mode1TabsBar.classList.toggle("hidden", !isMode1);
    if (!isMode1) {
      state.mode1Tab = "results";
      state.viewingSavedRun = null;
      if (els.historyPanel) els.historyPanel.classList.add("hidden");
      if (els.savedRunBanner) els.savedRunBanner.classList.add("hidden");
    }
  }

  function getActiveTheme() {
    return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }

  function applyTheme(theme, persist = false) {
    const next = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", next);
    if (persist) {
      try {
        localStorage.setItem("theme", next);
      } catch (_err) {
        // Ignore storage errors (private mode / blocked storage)
      }
    }
    if (els.btnThemeToggle) {
      const label = next === "dark" ? "Switch to light mode" : "Switch to dark mode";
      els.btnThemeToggle.setAttribute("aria-label", label);
      els.btnThemeToggle.setAttribute("title", label);
      els.btnThemeToggle.setAttribute("aria-pressed", String(next === "dark"));
    }
    if (typeof updateChartsTheme === "function") {
      updateChartsTheme();
    }
  }

  function initThemeControls() {
    applyTheme(getActiveTheme(), false);
    if (els.btnThemeToggle) {
      els.btnThemeToggle.addEventListener("click", () => {
        applyTheme(getActiveTheme() === "dark" ? "light" : "dark", true);
      });
    }
    if (window.matchMedia) {
      const mq = window.matchMedia("(prefers-color-scheme: dark)");
      const onChange = (evt) => {
        let hasSaved = false;
        try {
          const saved = localStorage.getItem("theme");
          hasSaved = saved === "light" || saved === "dark";
        } catch (_err) {
          hasSaved = false;
        }
        if (!hasSaved) {
          applyTheme(evt.matches ? "dark" : "light", false);
        }
      };
      if (typeof mq.addEventListener === "function") {
        mq.addEventListener("change", onChange);
      } else if (typeof mq.addListener === "function") {
        mq.addListener(onChange);
      }
    }
    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(() => {
        requestAnimationFrame(() => {
          document.documentElement.classList.add("theme-ready");
        });
      });
    } else {
      document.documentElement.classList.add("theme-ready");
    }
  }

  function updateHeaderState() {
    const isLanding = !state.mode;
    const isDemo = state.mode === "demo";
    if (els.linkChangeMode) {
      els.linkChangeMode.classList.toggle("hidden", isLanding);
    }
    if (els.demoModeBadge) {
      els.demoModeBadge.classList.toggle("hidden", !isDemo);
    }
    if (els.activeModePill) {
      els.activeModePill.classList.toggle("hidden", isLanding || isDemo);
    }
    if (els.demoSizeBar) {
      els.demoSizeBar.classList.toggle("hidden", !isDemo);
    }
    if (els.btnTryDemo) {
      els.btnTryDemo.textContent = isDemo ? "Exit demo" : "Try demo";
      els.btnTryDemo.classList.toggle("is-exit", isDemo);
    }
  }

  function switchToLanding(event) {
    if (event) event.preventDefault();
    stopPolling();
    setBusy(false);
    showGlobalAlert("");
    state.mode = null;
    updateHeaderState();
    updateMode1TabsVisibility();
    syncServerMode("landing");
    els.workspaceView.classList.add("hidden");
    els.landingView.classList.remove("hidden");
  }

  function enterMode(mode) {
    const prevMode = state.mode;
    stopPolling();
    showGlobalAlert("");
    state.mode = mode;
    syncServerMode(mode);

    els.landingView.classList.add("hidden");
    els.workspaceView.classList.remove("hidden");
    els.mode2Panel.classList.add("hidden");
    els.progressPanel.classList.add("hidden");
    updateHeaderState();
    updateMode1TabsVisibility();

    if (mode === "demo") {
      els.activeModePill.textContent = "Demo mode";
      els.appShell.classList.add("demo-layout");
      els.sidebar.classList.add("hidden");
      els.btnResetDemo.classList.remove("hidden");
      els.btnCleanupDemos.classList.add("hidden");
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
      els.btnCleanupDemos.classList.add("hidden");
      els.demoStepper.classList.add("hidden");
      els.mainHeading.textContent = "Generic Database Migration Validator";
      els.mainSubtitle.textContent =
        "Connect your source and target databases, select tables, migrate, and verify integrity.";
      if (prevMode !== "mode1") {
        resetSidebarForms();
      }
      switchMode1Tab("results");
    } else if (mode === "mode2") {
      els.activeModePill.textContent = "Mode 2: Sample Server DB";
      els.appShell.classList.remove("demo-layout");
      els.sidebar.classList.remove("hidden");
      els.btnResetDemo.classList.add("hidden");
      els.demoStepper.classList.add("hidden");
      els.mainHeading.textContent = "Create Sample Databases on Your Server";
      els.mainSubtitle.textContent =
        "Log into your database server, create both sample source and empty target databases, then run migration and validation.";
      els.mode2Panel.classList.remove("hidden");
      els.emptyState.classList.add("hidden");
      if (prevMode !== "mode2") {
        resetSidebarForms();
      }
      if (
        !state.latestPayload ||
        !state.latestPayload.has_results ||
        state.latestPayload.is_demo
      ) {
        els.dashboardContent.classList.add("hidden");
        els.btnDownloadCsvTop.classList.add("hidden");
      } else {
        renderDashboard(state.latestPayload);
      }
      refreshDemoDatabasesList();
    }
  }

  function updateStepperElements(container, stepOrder, attrName, currentStep, isError = false) {
    const stepItems = container.querySelectorAll(".step-item");
    const activeIdx = stepOrder.indexOf(currentStep);

    stepItems.forEach((item, listIdx) => {
      const stepName = item.getAttribute(attrName);
      const idx = stepOrder.indexOf(stepName);
      const dot = item.querySelector(".step-dot");
      const origNum = dot ? (dot.getAttribute("data-num") || String(listIdx + 1)) : "";
      item.classList.remove("active", "done", "error");

      if (isError && idx === Math.max(activeIdx, 0)) {
        item.classList.add("error");
        if (dot) dot.textContent = origNum;
      } else if (currentStep === "done" || (activeIdx >= 0 && idx < activeIdx)) {
        item.classList.add("done");
        if (dot) dot.textContent = "✓";
      } else if (idx === activeIdx) {
        item.classList.add("active");
        if (dot) dot.textContent = origNum;
      } else if (dot) {
        dot.textContent = origNum;
      }
    });
  }

  function updateDemoStepper(currentStep, isError = false) {
    updateStepperElements(els.demoStepper, DEMO_STEPS, "data-step", currentStep, isError);
  }

  function updateMigrateStepper(currentStep, isError = false) {
    updateStepperElements(els.migrateStepper, MIGRATE_STEPS, "data-mstep", currentStep, isError);
  }

  function toggleDialectFields(prefix) {
    const dbType = (prefix === "source" ? els.sourceDbType : els.targetDbType).value;
    const sqliteBox = prefix === "source" ? els.sourceSqliteFields : els.targetSqliteFields;
    const netBox = prefix === "source" ? els.sourceNetworkFields : els.targetNetworkFields;
    const portInput = prefix === "source" ? els.sourcePort : els.targetPort;
    const dbLabel = prefix === "source" ? els.sourceDatabaseLabel : els.targetDatabaseLabel;

    if (!dbType) {
      sqliteBox.classList.add("hidden");
      netBox.classList.add("hidden");
    } else if (dbType === "sqlite") {
      sqliteBox.classList.remove("hidden");
      netBox.classList.add("hidden");
    } else {
      sqliteBox.classList.add("hidden");
      netBox.classList.remove("hidden");
      if (prefix === "target") {
        dbLabel.textContent = dbType === "oracle" ? "Service name" : "Database name (optional)";
        if (els.targetDbHelper) {
          els.targetDbHelper.textContent =
            dbType === "oracle"
              ? "Cannot create Oracle database automatically. Ask your DBA for a service or schema."
              : "Leave empty to create a database with the same name as the source.";
        }
      } else {
        dbLabel.textContent = dbType === "oracle" ? "Service name" : "Database name";
      }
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
      state.sourceTestedOk = false;
      renderTablesChecklist([]);
    } else {
      state.targetTestedOk = false;
    }
    updateTestButtonState(prefix);
    updateValidateOnlyButtonState();
    scheduleTargetPlanRefresh();
  }

  function readTargetFolder() {
    if (!els.targetSqliteFolder) return "data";
    return els.targetSqliteFolder.value.trim() || "data";
  }

  function readConnectionConfig(prefix) {
    const isSource = prefix === "source";
    const dbType = (isSource ? els.sourceDbType : els.targetDbType).value;
    if (dbType === "sqlite") {
      return {
        role: prefix,
        db_type: "sqlite",
        database: (isSource ? els.sourceSqlitePath : els.targetSqlitePath).value.trim(),
        ...(isSource ? {} : { target_folder: readTargetFolder() }),
      };
    }
    const portVal = (isSource ? els.sourcePort : els.targetPort).value.trim();
    return {
      role: prefix,
      db_type: dbType,
      host: (isSource ? els.sourceHost : els.targetHost).value.trim(),
      port: /^\d+$/.test(portVal) ? Number(portVal) : null,
      user: (isSource ? els.sourceUser : els.targetUser).value,
      password: (isSource ? els.sourcePassword : els.targetPassword).value,
      database: (isSource ? els.sourceDatabase : els.targetDatabase).value.trim(),
      ...(isSource ? {} : { target_folder: readTargetFolder() }),
    };
  }

  function applyConnectionToSidebar(prefix, cfg) {
    if (!cfg || !cfg.db_type) return;
    const isSource = prefix === "source";
    const dbSelect = isSource ? els.sourceDbType : els.targetDbType;
    dbSelect.value = cfg.db_type;
    toggleDialectFields(prefix);

    if (cfg.db_type === "sqlite") {
      (isSource ? els.sourceSqlitePath : els.targetSqlitePath).value = cfg.database || "";
    } else {
      (isSource ? els.sourceHost : els.targetHost).value = cfg.host || "";
      (isSource ? els.sourcePort : els.targetPort).value =
        cfg.port !== null && cfg.port !== undefined ? String(cfg.port) : "";
      (isSource ? els.sourceUser : els.targetUser).value = cfg.user || "";
      (isSource ? els.sourcePassword : els.targetPassword).value = cfg.password || "";
      (isSource ? els.sourceDatabase : els.targetDatabase).value = cfg.database || "";
    }
    updateTestButtonState(prefix);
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

  function renderTargetPlan(plan) {
    state.latestTargetPlan = plan || null;
    if (!els.targetPlanBox) return;
    if (!plan || (!els.sourceDbType.value || !els.targetDbType.value)) {
      els.targetPlanBox.classList.add("hidden");
      updateMigrateActionState();
      return;
    }

    els.targetPlanBox.classList.remove("hidden");

    if (els.sameServerBadge) {
      els.sameServerBadge.classList.remove("hidden", "server-badge-same", "server-badge-diff");
      if (plan.same_server) {
        els.sameServerBadge.textContent = "Same server";
        els.sameServerBadge.classList.add("server-badge-same");
      } else {
        els.sameServerBadge.textContent = "Different servers";
        els.sameServerBadge.classList.add("server-badge-diff");
      }
    }

    if (els.targetPlanPreview) {
      if (plan.preview_text) {
        els.targetPlanPreview.textContent = plan.preview_text;
        els.targetPlanPreview.classList.remove("hidden");
      } else {
        els.targetPlanPreview.classList.add("hidden");
      }
    }

    if (els.targetPlanNotice) {
      let noticeMsg = "";
      let isErr = false;
      if (plan.blocked && plan.block_reason) {
        noticeMsg = plan.block_reason;
        isErr = true;
      } else if (plan.auto_renamed && plan.auto_rename_reason) {
        noticeMsg = plan.auto_rename_reason;
      } else if (plan.sanitized_changed) {
        noticeMsg = `Sanitized database name: '${plan.target_database_name}' (${plan.sanitize_reason || "adjusted for target type"}). You can edit the target name above.`;
      } else if (plan.server_check_error) {
        noticeMsg = `Could not inspect target server yet: ${plan.server_check_error}`;
      }
      if (noticeMsg) {
        els.targetPlanNotice.textContent = noticeMsg;
        els.targetPlanNotice.classList.remove("hidden", "target-notice-warn", "target-notice-err");
        els.targetPlanNotice.classList.add(isErr ? "target-notice-err" : "target-notice-warn");
      } else {
        els.targetPlanNotice.classList.add("hidden");
      }
    }

    updateMigrateActionState();
  }

  async function refreshTargetPlan() {
    if (!els.sourceDbType.value || !els.targetDbType.value) {
      renderTargetPlan(null);
      return null;
    }
    try {
      const res = await fetch("/api/target-plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source: readConnectionConfig("source"),
          target: readConnectionConfig("target"),
          target_folder: readTargetFolder(),
        }),
      });
      if (!res.ok) return null;
      const plan = await res.json();
      renderTargetPlan(plan);
      return plan;
    } catch (_err) {
      return null;
    }
  }

  function scheduleTargetPlanRefresh() {
    if (state.planDebounceTimer) {
      clearTimeout(state.planDebounceTimer);
    }
    state.planDebounceTimer = setTimeout(() => {
      refreshTargetPlan();
    }, 220);
  }

  async function testSingleConnection(prefix) {
    const cfg = readConnectionConfig(prefix);
    const peerPrefix = prefix === "source" ? "target" : "source";
    if (els[peerPrefix === "source" ? "sourceDbType" : "targetDbType"].value) {
      cfg.peer = readConnectionConfig(peerPrefix);
    }
    const res = await fetch("/api/test-connection", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(cfg),
    });
    const data = await res.json();
    const ok = Boolean(data.ok);
    showConnectionStatus(prefix, ok, data.message || "Unknown response");
    if (prefix === "source") {
      state.sourceTestedOk = ok;
      if (ok && Array.isArray(data.tables)) {
        renderTablesChecklist(data.tables);
      }
    } else {
      state.targetTestedOk = ok;
      if (data.target_plan) {
        renderTargetPlan(data.target_plan);
      }
    }
    if (!data.target_plan) {
      await refreshTargetPlan();
    }
    updateValidateOnlyButtonState();
    return data;
  }

  function updateProgressUI(job) {
    els.progressPanel.classList.remove("hidden");
    const done = job.tables_done ?? 0;
    const total = job.total_tables ?? 0;
    const pct = job.percent ?? 0;

    if (job.is_demo) {
      els.demoStepper.classList.remove("hidden");
      els.migrateStepper.classList.add("hidden");
      const step = job.status === "completed" ? "done" : job.demo_step || "creating";
      updateDemoStepper(step, job.status === "failed");
    } else {
      els.demoStepper.classList.add("hidden");
      els.migrateStepper.classList.remove("hidden");
      const mStep =
        job.status === "completed"
          ? "done"
          : job.status === "validating"
          ? "validating"
          : job.migrate_step || "migrating";
      updateMigrateStepper(mStep, job.status === "failed");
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

    els.progressTablePill.textContent = job.current_table ? `Current table: ${job.current_table}` : "";
    if (els.progressRowsPill) {
      if (job.is_demo && job.planned_rows) {
        els.progressRowsPill.textContent = `${Number(job.planned_rows).toLocaleString()} planned rows`;
        els.progressRowsPill.classList.remove("hidden");
      } else {
        els.progressRowsPill.classList.add("hidden");
      }
    }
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
          if (state.mode === "mode2") {
            await refreshDemoDatabasesList();
          }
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

  function selectDemoSize(sizeKey) {
    const key = state.demoSizes[sizeKey] ? sizeKey : "small";
    state.demoSize = key;
    if (els.demoSizePicker) {
      els.demoSizePicker.querySelectorAll(".size-pill").forEach((btn) => {
        btn.classList.toggle("active", btn.getAttribute("data-size") === key);
      });
    }
    if (els.demoSizePlannedNote) {
      const info = state.demoSizes[key];
      els.demoSizePlannedNote.textContent = `${Number(info.planned_rows).toLocaleString()} sample rows will be created across 10 tables (${info.subtitle}).`;
    }
  }

  async function runDemo(reset = false) {
    enterMode("demo");
    showGlobalAlert("");
    setBusy(true);
    els.dashboardContent.classList.add("hidden");
    if (els.demoBreakMessage) {
      els.demoBreakMessage.classList.add("hidden");
      els.demoBreakMessage.innerHTML = "";
    }
    if (els.demoBeforeAfterBar) {
      els.demoBeforeAfterBar.classList.add("hidden");
      els.demoBeforeAfterBar.innerHTML = "";
    }
    if (els.btnDemoValidate) {
      els.btnDemoValidate.classList.add("hidden");
    }
    const sizeInfo = state.demoSizes[state.demoSize] || state.demoSizes.small;
    updateProgressUI({
      is_demo: true,
      demo_step: "creating",
      demo_size: state.demoSize,
      planned_rows: sizeInfo.planned_rows,
      status: "running",
      tables_done: 0,
      total_tables: 0,
      current_table: "",
      percent: 5,
      message: reset
        ? `Resetting demo_data/ and creating ${sizeInfo.planned_rows.toLocaleString()} fresh rows...`
        : `Creating ${sizeInfo.planned_rows.toLocaleString()} sample rows in demo_data/...`,
    });

    try {
      const endpoint = reset ? "/api/demo/reset" : "/api/demo/start";
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ size: state.demoSize }),
      });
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

  async function breakDemoDataFlow() {
    showGlobalAlert("");
    setBusy(true);
    try {
      const res = await fetch("/api/demo/break", { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      if (els.demoBreakMessage) {
        const items = Array.isArray(data.changes)
          ? data.changes.map((c) => `<li>${escapeHtml(c.detail)}</li>`).join("")
          : "";
        els.demoBreakMessage.innerHTML = `<strong>Demo target changed (source untouched):</strong><ul>${items}</ul>`;
        els.demoBreakMessage.classList.remove("hidden");
      }
      if (els.btnDemoValidate) {
        els.btnDemoValidate.classList.remove("hidden");
      }
    } catch (err) {
      showGlobalAlert(`Could not break demo target: ${err.message}`);
    } finally {
      setBusy(false);
    }
  }

  async function validateDemoOnlyFlow() {
    showGlobalAlert("");
    setBusy(true);
    try {
      const res = await fetch("/api/demo/validate", { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      renderDashboard(data);
    } catch (err) {
      showGlobalAlert(`Validation error: ${err.message}`);
    } finally {
      setBusy(false);
    }
  }

  async function resetDemoFlow() {
    const confirmed = await openConfirmModal(
      "Reset demo?",
      "Delete the demo_data/ SQLite files and current results and return to the demo start screen?",
      "Reset demo"
    );
    if (!confirmed) return;

    showGlobalAlert("");
    setBusy(true);
    try {
      const res = await fetch("/api/demo/reset", { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      state.latestPayload = null;
      if (els.demoBreakMessage) {
        els.demoBreakMessage.classList.add("hidden");
        els.demoBreakMessage.innerHTML = "";
      }
      if (els.demoBeforeAfterBar) {
        els.demoBeforeAfterBar.classList.add("hidden");
        els.demoBeforeAfterBar.innerHTML = "";
      }
      if (els.btnDemoValidate) els.btnDemoValidate.classList.add("hidden");
      if (els.demoBreakCard) els.demoBreakCard.classList.add("hidden");
      if (els.demoPerfBar) els.demoPerfBar.classList.add("hidden");
      els.dashboardContent.classList.add("hidden");
      els.progressPanel.classList.add("hidden");
      els.manualCheckPanel.classList.add("hidden");
      els.btnDownloadCsvTop.classList.add("hidden");
      switchToLanding();
    } catch (err) {
      showGlobalAlert(`Could not reset demo: ${err.message}`);
    } finally {
      setBusy(false);
    }
  }

  async function startMigrationJob(retryOnly) {
    showGlobalAlert("");
    if (!isConnectionReady("source") || !isConnectionReady("target")) {
      showGlobalAlert("Please fill in required Source and Target connection details first.");
      return;
    }
    const selectedTables = getSelectedTables();
    if (!retryOnly && state.availableTables.length > 0 && !selectedTables) {
      showGlobalAlert("Please select at least one table to migrate.");
      return;
    }

    let confirmCreate = true;
    let existingTablePolicy = "replace";
    const srcCfg = readConnectionConfig("source");
    const tgtCfg = readConnectionConfig("target");
    const tgtFolder = readTargetFolder();

    if (!retryOnly) {
      const plan = await refreshTargetPlan();
      if (plan && plan.blocked) {
        showGlobalAlert(plan.block_reason || "Source and target cannot be the same database.");
        return;
      }

      if (plan && !plan.exists) {
        const promptMsg = plan.target_name_was_empty
          ? `${plan.preview_text}. Create this target database and start migrating?`
          : `Database "${plan.target_database_name}" does not exist on the target server. Create it?`;
        const createdOk = await openConfirmModal(
          "Create target database?",
          promptMsg,
          "Create database"
        );
        if (!createdOk) return;
        confirmCreate = true;
      } else if (plan && plan.exists) {
        if (plan.target_name_was_empty) {
          const altText = plan.suggested_alternative
            ? ` Suggested alternative name: ${plan.suggested_alternative}.`
            : "";
          const choice = await openConfirmModal(
            "Target database already exists",
            `Target database "${plan.target_database_name}" already exists.${altText}`,
            "Use existing database",
            {
              altLabel: "Enter a different name",
              returnChoice: true,
            }
          );
          if (choice === "cancel") return;
          if (choice === "alt") {
            if (tgtCfg.db_type === "sqlite") {
              if (plan.suggested_alternative) els.targetSqlitePath.value = plan.suggested_alternative;
              els.targetSqlitePath.focus();
            } else {
              if (plan.suggested_alternative) els.targetDatabase.value = plan.suggested_alternative;
              els.targetDatabase.focus();
            }
            await refreshTargetPlan();
            return;
          }
        }

        const existingList = Array.isArray(plan.existing_tables) ? plan.existing_tables : [];
        const existingLower = new Set(existingList.map((t) => t.toLowerCase()));
        const requestedList = selectedTables && selectedTables.length
          ? selectedTables
          : state.availableTables;
        const overlapping = requestedList.length
          ? requestedList.filter((t) => existingLower.has(t.toLowerCase()))
          : existingList;

        if (overlapping.length > 0) {
          const tblChoice = await openConfirmModal(
            "Existing tables in target database",
            `Target database "${plan.target_database_name}" already contains ${overlapping.length} matching table(s). Choose whether to skip or replace them:`,
            "Replace those tables",
            {
              altLabel: "Skip existing tables",
              extraText: `Tables: ${overlapping.join(", ")}`,
              returnChoice: true,
            }
          );
          if (tblChoice === "cancel") return;
          existingTablePolicy = tblChoice === "alt" ? "skip" : "replace";
        }
      }
    }

    setBusy(true);
    state.viewingSavedRun = null;
    const payload = {
      source: srcCfg,
      target: tgtCfg,
      selected_tables: selectedTables,
      batch_size: Number(els.batchSize.value) || 1000,
      target_folder: tgtFolder,
      confirm_create: confirmCreate,
      existing_table_policy: existingTablePolicy,
      app_mode: state.mode === "mode2" ? "mode2" : "mode1",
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
    if (!isConnectionReady("source") || !isConnectionReady("target")) {
      showGlobalAlert("Please fill in required Source and Target connection details first.");
      return;
    }
    const selectedTables = getSelectedTables();
    if (state.availableTables.length > 0 && !selectedTables) {
      showGlobalAlert("Please select at least one table to validate.");
      return;
    }
    setBusy(true);
    els.progressPanel.classList.remove("hidden");
    els.demoStepper.classList.add("hidden");
    els.migrateStepper.classList.add("hidden");
    els.progressTitle.textContent = "Validating Existing Tables (Read-Only)...";
    els.progressTablePill.textContent = "";
    els.progressCounter.textContent = "";
    els.progressFill.style.width = "60%";
    els.progressFill.classList.remove("done", "error");
    els.progressMessage.textContent = "Comparing source and target without making any writes...";

    try {
      const res = await fetch("/api/validate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source: readConnectionConfig("source"),
          target: readConnectionConfig("target"),
          selected_tables: selectedTables,
          app_mode: state.mode === "mode2" ? "mode2" : "mode1",
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      state.viewingSavedRun = null;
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
    if (state.mode === null) {
      return;
    }

    if (!payload || !payload.has_results) {
      if (state.mode === "mode1") {
        els.emptyState.classList.remove("hidden");
      }
      els.dashboardContent.classList.add("hidden");
      els.btnDownloadCsvTop.classList.add("hidden");
      els.manualCheckPanel.classList.add("hidden");
      return;
    }

    els.emptyState.classList.add("hidden");
    els.dashboardContent.classList.remove("hidden");
    els.btnDownloadCsvTop.classList.remove("hidden");

    if (payload.is_demo && state.mode === "demo") {
      els.progressPanel.classList.remove("hidden");
      els.demoStepper.classList.remove("hidden");
      els.migrateStepper.classList.add("hidden");
      updateDemoStepper("done", false);
    }

    if (els.savedRunBanner) {
      if (payload.is_history_view && payload.run_id) {
        const dtStr = payload.generated_at
          ? new Date(payload.generated_at).toLocaleString()
          : "";
        els.savedRunBanner.classList.remove("hidden");
        els.savedRunTitle.textContent = dtStr
          ? `Saved result from ${dtStr}`
          : "Saved result";
        const srcDesc = payload.source
          ? `${payload.source.db_type}:${payload.source.database}`
          : "";
        const tgtDesc = payload.target
          ? `${payload.target.db_type}:${payload.target.database}`
          : "";
        els.savedRunSub.textContent = [
          payload.run_label || "",
          srcDesc && tgtDesc ? `${srcDesc} → ${tgtDesc}` : "",
          payload.duration_seconds !== undefined
            ? `Duration: ${payload.duration_seconds}s`
            : "",
          payload.app_version ? `App v${payload.app_version}` : "",
        ]
          .filter(Boolean)
          .join(" · ");
        if (els.btnSavedCsv) {
          els.btnSavedCsv.href = `/api/history/${encodeURIComponent(payload.run_id)}/report.csv`;
          els.btnSavedCsv.setAttribute("download", `history_${payload.run_id}.csv`);
        }
        if (els.btnSavedJson) {
          els.btnSavedJson.href = `/api/history/${encodeURIComponent(payload.run_id)}/report.json`;
          els.btnSavedJson.setAttribute("download", `history_${payload.run_id}.json`);
        }
      } else {
        els.savedRunBanner.classList.add("hidden");
      }
    }

    if (payload.run_label) {
      els.runProvenanceBanner.classList.remove("hidden");
      els.provenanceLabel.textContent = payload.run_label;
      els.provenanceLabel.classList.toggle(
        "validated-only",
        payload.run_mode === "validated_only"
      );
      if (els.provenanceTargetDb) {
        if (payload.target_database_name) {
          els.provenanceTargetDb.textContent = `Target database: ${payload.target_database_name}`;
          els.provenanceTargetDb.classList.remove("hidden");
        } else {
          els.provenanceTargetDb.classList.add("hidden");
        }
      }
      if (els.provenanceSameServer) {
        els.provenanceSameServer.textContent = `Same server: ${payload.same_server ? "yes" : "no"}`;
        els.provenanceSameServer.classList.remove("hidden");
      }
      if (els.provenanceCreatedBadge) {
        els.provenanceCreatedBadge.classList.toggle("hidden", !payload.created_by_app);
      }
      const tsDisplay = payload.generated_at
        ? new Date(payload.generated_at).toLocaleString()
        : "";
      els.provenanceMeta.textContent = [
        payload.run_id ? `Run ID: ${payload.run_id}` : "",
        tsDisplay ? `Timestamp: ${tsDisplay}` : "",
      ]
        .filter(Boolean)
        .join(" · ");
    } else {
      els.runProvenanceBanner.classList.add("hidden");
    }

    const extraTables = payload.extra_target_tables || [];
    if (extraTables.length) {
      els.extraTargetTablesCard.classList.remove("hidden");
      els.extraTargetTablesList.innerHTML = extraTables
        .map((t) => `<span class="test-db-tbl-chip">${escapeHtml(t)}</span>`)
        .join("");
    } else {
      els.extraTargetTablesCard.classList.add("hidden");
      els.extraTargetTablesList.innerHTML = "";
    }

    const s = payload.summary;
    if (els.demoPerfBar) {
      if (payload.is_demo && payload.demo_metrics) {
        const dm = payload.demo_metrics;
        els.demoPerfBar.classList.remove("hidden");
        els.perfSizeLabel.textContent = `Demo size: ${dm.label || dm.size} (${Number(dm.migrated_rows ?? dm.planned_rows ?? 0).toLocaleString()} rows copied)`;
        els.perfTimeLabel.textContent = `Migration time: ${Number(dm.migration_seconds ?? 0).toFixed(2)}s`;
        els.perfRpsLabel.textContent = `Throughput: ${Number(dm.rows_per_second ?? 0).toLocaleString()} rows/sec`;
      } else {
        els.demoPerfBar.classList.add("hidden");
      }
    }
    if (els.demoBreakCard) {
      const showBreak = Boolean(payload.is_demo && state.mode === "demo");
      els.demoBreakCard.classList.toggle("hidden", !showBreak);
      if (showBreak && els.demoBeforeAfterBar) {
        const cmp = payload.demo_comparison;
        if (cmp && cmp.before && cmp.after) {
          const b = cmp.before;
          const a = cmp.after;
          const fmtDelta = (label, bv, av, suffix = "") => {
            const changed = bv !== av;
            return `<span class="compare-delta-chip ${changed ? "changed" : ""}">${escapeHtml(label)}: ${escapeHtml(bv)}${suffix} → ${escapeHtml(av)}${suffix}</span>`;
          };
          els.demoBeforeAfterBar.innerHTML = [
            "<strong>Before → After Comparison:</strong>",
            fmtDelta("Total", b.total_tables, a.total_tables),
            fmtDelta("Correct", b.transferred_correctly, a.transferred_correctly),
            fmtDelta("Partial", b.partially_transferred, a.partially_transferred),
            fmtDelta("Failed", b.failed, a.failed),
            fmtDelta("Success %", b.success_pct, a.success_pct, "%"),
          ].join(" ");
          els.demoBeforeAfterBar.classList.remove("hidden");
        } else {
          els.demoBeforeAfterBar.classList.add("hidden");
        }
      }
    }
    els.metricTotal.textContent = s.total_tables;
    els.metricCorrect.textContent = s.transferred_correctly;
    els.metricPartial.textContent = s.partially_transferred;
    els.metricFailed.textContent = s.failed;
    els.metricSuccessPct.textContent = `${s.success_pct}%`;

    renderCharts(payload);
    renderResultsTable();
    renderDiagnostics(payload.results || []);
    renderManualCheck(payload.manual_check);
  }

  function renderManualDetailsHtml(info) {
    if (!info) return "";
    const parts = [
      `<div><strong>DB Type:</strong> ${escapeHtml(info.db_type)}</div>`,
      `<div><strong>Database:</strong> <code>${escapeHtml(info.database)}</code></div>`,
    ];
    if (info.resolved_path) {
      parts.push(`<div><strong>File Path:</strong> <code>${escapeHtml(info.resolved_path)}</code></div>`);
    } else if (info.host) {
      const portSuffix = info.port ? `:${info.port}` : "";
      parts.push(`<div><strong>Server:</strong> <code>${escapeHtml(info.host)}${escapeHtml(portSuffix)}</code></div>`);
    }
    return parts.join("");
  }

  function renderManualCheck(manualCheck) {
    if (!manualCheck) {
      els.manualCheckPanel.classList.add("hidden");
      return;
    }
    els.manualCheckPanel.classList.remove("hidden");
    els.manualSrcDetails.innerHTML = renderManualDetailsHtml(manualCheck.source);
    els.manualTgtDetails.innerHTML = renderManualDetailsHtml(manualCheck.target);
    els.manualSrcInstructions.textContent = manualCheck.source_instructions || "";
    els.manualTgtInstructions.textContent = manualCheck.target_instructions || "";
    els.manualSrcSql.textContent = manualCheck.source_sql || "";
    els.manualTgtSql.textContent = manualCheck.target_sql || "";

    const srcDialect = manualCheck.source?.db_type || "sqlite";
    els.btnDownloadSampleSql.href = `/api/sample-data.sql?dialect=${encodeURIComponent(srcDialect)}`;
  }

  async function copySqlBlock(preEl, btnEl) {
    const text = preEl.textContent || "";
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      const prev = btnEl.textContent;
      btnEl.textContent = "Copied!";
      setTimeout(() => {
        btnEl.textContent = prev;
      }, 1500);
    } catch {
      showGlobalAlert("Clipboard permission unavailable; select and copy the SQL text directly.");
    }
  }

  function getThemeChartPalette() {
    const isDark = getActiveTheme() === "dark";
    const styles = getComputedStyle(document.documentElement);
    const readVar = (name, fallback) => styles.getPropertyValue(name).trim() || fallback;
    return {
      isDark,
      surface: readVar("--surface", isDark ? "#111827" : "#ffffff"),
      text: readVar("--text", isDark ? "#f1f5f9" : "#0f172a"),
      textMuted: readVar("--text-muted", isDark ? "#94a3b8" : "#64748b"),
      border: readVar("--border", isDark ? "#334155" : "#e2e8f0"),
      gridColor: isDark ? "rgba(148, 163, 184, 0.16)" : "rgba(15, 23, 42, 0.08)",
      tooltipBg: isDark ? "#020617" : "#0f172a",
      tooltipTitle: "#f8fafc",
      tooltipBody: "#e2e8f0",
      donutColors: isDark ? ["#22c55e", "#f59e0b", "#ef4444"] : ["#28a745", "#ffc107", "#dc3545"],
      sourceBar: isDark ? "rgba(59, 130, 246, 0.88)" : "rgba(37, 99, 235, 0.85)",
      targetBar: isDark ? "rgba(34, 197, 94, 0.88)" : "rgba(16, 185, 129, 0.85)",
      trendLine: isDark ? "#60a5fa" : "#2563eb",
      trendFill: isDark ? "rgba(96, 165, 250, 0.18)" : "rgba(37, 99, 235, 0.14)",
    };
  }

  function applyPluginColors(plugins, pal) {
    if (!plugins) return;
    if (plugins.legend) {
      plugins.legend.labels = { ...(plugins.legend.labels || {}), color: pal.text };
    }
    plugins.tooltip = {
      ...(plugins.tooltip || {}),
      backgroundColor: pal.tooltipBg,
      titleColor: pal.tooltipTitle,
      bodyColor: pal.tooltipBody,
      borderColor: pal.border,
      borderWidth: 1,
    };
  }

  function applyScaleColors(scale, pal) {
    if (!scale) return;
    scale.ticks = { ...(scale.ticks || {}), color: pal.textMuted };
    scale.grid = { ...(scale.grid || {}), color: pal.gridColor };
    if (scale.title) {
      scale.title = { ...scale.title, color: pal.text };
    }
  }

  function updateChartsTheme() {
    if (typeof Chart === "undefined") return;
    const pal = getThemeChartPalette();

    if (state.donutChart) {
      state.donutChart.data.datasets[0].backgroundColor = pal.donutColors;
      state.donutChart.data.datasets[0].borderColor = pal.surface;
      applyPluginColors(state.donutChart.options.plugins, pal);
      state.donutChart.update("none");
    }

    if (state.barChart) {
      state.barChart.data.datasets[0].backgroundColor = pal.sourceBar;
      state.barChart.data.datasets[1].backgroundColor = pal.targetBar;
      applyPluginColors(state.barChart.options.plugins, pal);
      applyScaleColors(state.barChart.options.scales?.x, pal);
      applyScaleColors(state.barChart.options.scales?.y, pal);
      state.barChart.update("none");
    }

    if (state.historyTrendChart) {
      state.historyTrendChart.data.datasets[0].borderColor = pal.trendLine;
      state.historyTrendChart.data.datasets[0].backgroundColor = pal.trendFill;
      applyPluginColors(state.historyTrendChart.options.plugins, pal);
      applyScaleColors(state.historyTrendChart.options.scales?.x, pal);
      applyScaleColors(state.historyTrendChart.options.scales?.y, pal);
      state.historyTrendChart.update("none");
    }
  }

  function renderCharts(payload) {
    const s = payload.summary;
    const rows = payload.results || [];

    if (typeof Chart === "undefined") {
      return;
    }

    const pal = getThemeChartPalette();

    const donutCtx = document.getElementById("donut-chart").getContext("2d");
    if (state.donutChart) state.donutChart.destroy();
    state.donutChart = new Chart(donutCtx, {
      type: "doughnut",
      data: {
        labels: ["Correct", "Partial", "Failed"],
        datasets: [
          {
            data: [s.transferred_correctly, s.partially_transferred, s.failed],
            backgroundColor: pal.donutColors,
            borderWidth: 2,
            borderColor: pal.surface,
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
            labels: { color: pal.text },
          },
          tooltip: {
            backgroundColor: pal.tooltipBg,
            titleColor: pal.tooltipTitle,
            bodyColor: pal.tooltipBody,
            borderColor: pal.border,
            borderWidth: 1,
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
            backgroundColor: pal.sourceBar,
            borderRadius: 4,
          },
          {
            label: "Target Rows",
            data: rows.map((r) => r.target_rows),
            backgroundColor: pal.targetBar,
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
            labels: { color: pal.text },
          },
          tooltip: {
            backgroundColor: pal.tooltipBg,
            titleColor: pal.tooltipTitle,
            bodyColor: pal.tooltipBody,
            borderColor: pal.border,
            borderWidth: 1,
          },
        },
        scales: {
          x: {
            ticks: { color: pal.textMuted },
            grid: { color: pal.gridColor },
            title: { display: true, text: "Table", color: pal.text },
          },
          y: {
            beginAtZero: true,
            ticks: { color: pal.textMuted },
            grid: { color: pal.gridColor },
            title: { display: true, text: "Row Count", color: pal.text },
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
      const diffBadgeHtml = r.diff_summary
        ? `<div class="diff-summary-badge">${escapeHtml(r.diff_summary)}</div>`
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
          ${diffBadgeHtml}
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

  function openConfirmModal(title, message, okLabel = "Confirm", options = {}) {
    return new Promise((resolve) => {
      const { altLabel = "", extraText = "", returnChoice = false } = options || {};
      els.confirmModalTitle.textContent = title;
      els.confirmModalBody.textContent = message;
      els.btnConfirmOk.textContent = okLabel;
      if (els.confirmModalExtra) {
        if (extraText) {
          els.confirmModalExtra.textContent = extraText;
          els.confirmModalExtra.classList.remove("hidden");
        } else {
          els.confirmModalExtra.textContent = "";
          els.confirmModalExtra.classList.add("hidden");
        }
      }
      if (els.btnConfirmAlt) {
        if (altLabel) {
          els.btnConfirmAlt.textContent = altLabel;
          els.btnConfirmAlt.classList.remove("hidden");
        } else {
          els.btnConfirmAlt.classList.add("hidden");
        }
      }
      els.confirmModal.classList.remove("hidden");

      const cleanup = (choice) => {
        els.confirmModal.classList.add("hidden");
        els.btnConfirmOk.removeEventListener("click", onOk);
        els.btnConfirmCancel.removeEventListener("click", onCancel);
        if (els.btnConfirmAlt) els.btnConfirmAlt.removeEventListener("click", onAlt);
        resolve(returnChoice ? choice : choice === "ok");
      };
      const onOk = () => cleanup("ok");
      const onAlt = () => cleanup("alt");
      const onCancel = () => cleanup("cancel");

      els.btnConfirmOk.addEventListener("click", onOk);
      els.btnConfirmCancel.addEventListener("click", onCancel);
      if (els.btnConfirmAlt) els.btnConfirmAlt.addEventListener("click", onAlt);
    });
  }

  function toggleMode2ServerFields(which) {
    const isPrimary = which === "primary";
    const dbType = (isPrimary ? els.mode2DbType : els.mode2TgtDbType).value;
    const sqliteBox = isPrimary ? els.mode2SqliteFields : els.mode2TgtSqliteFields;
    const netBox = isPrimary ? els.mode2NetworkFields : els.mode2TgtNetworkFields;
    const portInput = isPrimary ? els.mode2Port : els.mode2TgtPort;
    const adminLabel = isPrimary ? els.mode2AdminDbLabel : els.mode2TgtAdminDbLabel;
    const statusBox = isPrimary ? els.mode2ServerStatus : els.mode2TgtServerStatus;

    if (!dbType) {
      sqliteBox.classList.add("hidden");
      netBox.classList.add("hidden");
    } else if (dbType === "sqlite") {
      sqliteBox.classList.remove("hidden");
      netBox.classList.add("hidden");
    } else {
      sqliteBox.classList.add("hidden");
      netBox.classList.remove("hidden");
      adminLabel.textContent =
        dbType === "oracle" ? "Service name" : "Admin database (optional)";
      const defaultPort = state.defaultPorts[dbType];
      const currentPort = portInput.value.trim();
      const knownDefaultPorts = Object.values(state.defaultPorts).map(String);
      if (!currentPort || knownDefaultPorts.includes(currentPort)) {
        portInput.value = defaultPort ? String(defaultPort) : "";
      }
    }
    statusBox.classList.add("hidden");
    updateMode2Buttons();
  }

  function readMode2ServerConfig(which) {
    const isPrimary = which === "primary";
    const dbType = (isPrimary ? els.mode2DbType : els.mode2TgtDbType).value;
    if (dbType === "sqlite") {
      return {
        role: "server",
        db_type: "sqlite",
        database: (isPrimary ? els.mode2SqliteDir : els.mode2TgtSqliteDir).value.trim(),
      };
    }
    const portVal = (isPrimary ? els.mode2Port : els.mode2TgtPort).value.trim();
    return {
      role: "server",
      db_type: dbType,
      host: (isPrimary ? els.mode2Host : els.mode2TgtHost).value.trim(),
      port: /^\d+$/.test(portVal) ? Number(portVal) : null,
      user: (isPrimary ? els.mode2User : els.mode2TgtUser).value,
      password: (isPrimary ? els.mode2Password : els.mode2TgtPassword).value,
      database: (isPrimary ? els.mode2AdminDb : els.mode2TgtAdminDb).value.trim(),
    };
  }

  function resolveMode2DbName(dbType, rawName, folderInput) {
    const name = rawName.trim();
    if (dbType !== "sqlite") return name;
    const folder = (folderInput || "").trim();
    if (!folder || name.includes("/") || name.includes("\\")) {
      return name;
    }
    const sep = folder.endsWith("/") || folder.endsWith("\\") ? "" : "/";
    return `${folder}${sep}${name}`;
  }

  function showMode2Box(box, ok, message) {
    box.textContent = message;
    box.classList.remove("hidden", "ok", "err");
    box.classList.add(ok ? "ok" : "err");
  }

  function renderTestDatabasesPanel(databases) {
    els.mode2TestDbsList.innerHTML = "";
    if (!databases || !databases.length) {
      els.mode2TestDbsPanel.classList.add("hidden");
      return;
    }
    els.mode2TestDbsPanel.classList.remove("hidden");

    databases.forEach((db) => {
      const card = document.createElement("div");
      card.className = "test-db-card";
      const roleLabel = db.role === "target" ? "Target" : "Source";
      const tableChips =
        db.tables && db.tables.length
          ? db.tables
              .map(
                (t) =>
                  `<span class="test-db-tbl-chip">${escapeHtml(t.table_name)} (${escapeHtml(
                    t.row_count ?? "?"
                  )})</span>`
              )
              .join("")
          : '<span class="muted-small">0 tables (empty)</span>';

      card.innerHTML = `
        <div class="test-db-card-head">
          <strong>${escapeHtml(db.database)}</strong>
          <span class="mode-pill">${escapeHtml(roleLabel)} · ${escapeHtml(db.db_type)}</span>
        </div>
        <div class="test-db-meta">
          Server: <code>${escapeHtml(db.server)}</code> · ${escapeHtml(db.table_count)} table(s), ${escapeHtml(db.total_rows)} row(s)
        </div>
        <div class="test-db-tables">${tableChips}</div>
      `;
      els.mode2TestDbsList.appendChild(card);
    });
  }

  async function refreshDemoDatabasesList() {
    try {
      const res = await fetch("/api/mode2/demo-databases");
      if (!res.ok) return;
      const data = await res.json();
      const count = data.count || 0;
      const label = count > 0 ? `Clean up demo databases (${count})` : "Clean up demo databases";
      els.btnCleanupDemos.textContent = label;
      els.btnCleanupDemosInline.textContent = label;

      if (count > 0 && state.mode === "mode2") {
        els.btnCleanupDemos.classList.remove("hidden");
        els.btnCleanupDemosInline.classList.remove("hidden");
        renderTestDatabasesPanel(data.databases || []);
      } else {
        els.btnCleanupDemos.classList.add("hidden");
        els.btnCleanupDemosInline.classList.add("hidden");
        els.mode2TestDbsPanel.classList.add("hidden");
      }
    } catch {
      // ignore non-fatal list refresh errors
    }
  }

  async function testMode2ServerConnection(which) {
    const cfg = readMode2ServerConfig(which);
    const statusBox = which === "primary" ? els.mode2ServerStatus : els.mode2TgtServerStatus;
    const res = await fetch("/api/test-connection", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(cfg),
    });
    const data = await res.json();
    showMode2Box(statusBox, Boolean(data.ok), data.message || "Unknown response");
  }

  async function createMode2DatabaseFlow(role) {
    showGlobalAlert("");
    const useDiffTarget = role === "target" && els.mode2DiffTargetToggle.checked;
    const which = useDiffTarget ? "target" : "primary";
    const serverCfg = readMode2ServerConfig(which);
    const folderVal = (which === "primary" ? els.mode2SqliteDir : els.mode2TgtSqliteDir).value;
    const rawName =
      role === "source"
        ? els.mode2SourceDbName.value || "migration_demo_source"
        : els.mode2TargetDbName.value || "migration_demo_target";
    const dbName = resolveMode2DbName(serverCfg.db_type, rawName, folderVal);

    const actionText =
      role === "source"
        ? `Create a NEW sample source database "${dbName}" on ${serverCfg.db_type} and seed it with test tables?`
        : `Create a NEW empty target database "${dbName}" on ${serverCfg.db_type}?`;

    const confirmed = await openConfirmModal(
      role === "source" ? "Create sample source database" : "Create empty target database",
      `${actionText} Existing databases will not be modified.`,
      "Create database"
    );
    if (!confirmed) return;

    await submitCreateMode2Db(role, serverCfg, dbName, false);
  }

  async function submitCreateMode2Db(role, serverCfg, dbName, replaceExisting) {
    setBusy(true);
    try {
      const res = await fetch("/api/mode2/create-sample-db", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          server: serverCfg,
          database_name: dbName,
          role,
          seed_data: role === "source",
          replace_existing: replaceExisting,
        }),
      });
      const data = await res.json();

      if (!data.ok && data.requires_confirmation && !replaceExisting) {
        setBusy(false);
        const replaceConfirmed = await openConfirmModal(
          "Database already exists",
          data.message || `Database "${dbName}" already exists. Replace it?`,
          "Replace database"
        );
        if (replaceConfirmed) {
          await submitCreateMode2Db(role, serverCfg, dbName, true);
        }
        return;
      }

      if (!data.ok) {
        showMode2Box(els.mode2CreateStatus, false, data.message || "Operation failed.");
        return;
      }

      showMode2Box(els.mode2CreateStatus, true, data.message);

      const sidebarCfg = {
        ...data.connection_config,
        password: serverCfg.password || "",
      };
      applyConnectionToSidebar(role, sidebarCfg);
      if (role === "source") {
        state.sourceTestedOk = true;
        if (Array.isArray(data.tables)) {
          renderTablesChecklist(data.tables);
        }
        showConnectionStatus("source", true, `Sample source ready (${data.database})`);
      } else {
        state.targetTestedOk = true;
        showConnectionStatus("target", true, `Empty target ready (${data.database})`);
      }
      updateValidateOnlyButtonState();
      await refreshDemoDatabasesList();
    } catch (err) {
      showMode2Box(els.mode2CreateStatus, false, `Error: ${err.message}`);
    } finally {
      setBusy(false);
    }
  }

  async function cleanupDemoDatabasesFlow() {
    const confirmed = await openConfirmModal(
      "Clean up demo databases",
      "Remove only the demo databases (migration_demo_source / migration_demo_target) created by this app in the current session? Your existing databases will not be touched.",
      "Clean up"
    );
    if (!confirmed) return;

    try {
      const res = await fetch("/api/mode2/cleanup", { method: "POST" });
      const data = await res.json();
      showMode2Box(els.mode2CreateStatus, Boolean(data.ok), data.message || "Cleanup finished.");
      await refreshDemoDatabasesList();
    } catch (err) {
      showMode2Box(els.mode2CreateStatus, false, `Cleanup failed: ${err.message}`);
    }
  }

  async function init() {
    try {
      const res = await fetch("/api/defaults");
      if (res.ok) {
        const defaults = await res.json();
        if (defaults.default_ports) {
          state.defaultPorts = defaults.default_ports;
        }
        if (Array.isArray(defaults.supported_databases) && defaults.supported_databases.length) {
          state.supportedDatabases = defaults.supported_databases;
        }
        if (defaults.batch_size) {
          els.batchSize.value = defaults.batch_size;
        }
        if (Array.isArray(defaults.demo_sizes)) {
          defaults.demo_sizes.forEach((ds) => {
            state.demoSizes[ds.size] = ds;
          });
          selectDemoSize(state.demoSize);
        }
      }
    } catch (err) {
      showGlobalAlert(`Could not load defaults: ${err.message}`);
    }

    [els.sourceDbType, els.targetDbType, els.mode2DbType, els.mode2TgtDbType].forEach((sel) => {
      populateSelectWithPlaceholder(sel, state.supportedDatabases);
    });
    resetSidebarForms();
    resetMode2Forms();
    initThemeControls();
    updateHeaderState();

    if (els.demoSizePicker) {
      els.demoSizePicker.querySelectorAll(".size-pill").forEach((btn) => {
        btn.addEventListener("click", () => selectDemoSize(btn.getAttribute("data-size")));
      });
    }
    if (els.btnRerunDemoSize) {
      els.btnRerunDemoSize.addEventListener("click", () => runDemo(false));
    }
    if (els.btnTryDemo) {
      els.btnTryDemo.addEventListener("click", () => {
        if (state.mode === "demo") {
          switchToLanding();
        } else {
          runDemo(false);
        }
      });
    }
    if (els.btnDemoBreak) {
      els.btnDemoBreak.addEventListener("click", breakDemoDataFlow);
    }
    if (els.btnDemoValidate) {
      els.btnDemoValidate.addEventListener("click", validateDemoOnlyFlow);
    }
    els.btnResetDemo.addEventListener("click", resetDemoFlow);
    els.btnEnterMode1.addEventListener("click", () => enterMode("mode1"));
    els.btnEnterMode2.addEventListener("click", () => enterMode("mode2"));
    els.linkChangeMode.addEventListener("click", switchToLanding);

    els.sourceDbType.addEventListener("change", () => toggleDialectFields("source"));
    els.targetDbType.addEventListener("change", () => toggleDialectFields("target"));

    [
      els.sourceSqlitePath,
      els.sourceHost,
      els.sourcePort,
      els.sourceUser,
      els.sourcePassword,
      els.sourceDatabase,
    ].forEach((input) => {
      input.addEventListener("input", () => {
        state.sourceTestedOk = false;
        updateTestButtonState("source");
        updateValidateOnlyButtonState();
        scheduleTargetPlanRefresh();
      });
    });

    [
      els.targetSqlitePath,
      els.targetSqliteFolder,
      els.targetHost,
      els.targetPort,
      els.targetUser,
      els.targetPassword,
      els.targetDatabase,
    ].filter(Boolean).forEach((input) => {
      input.addEventListener("input", () => {
        state.targetTestedOk = false;
        updateTestButtonState("target");
        updateValidateOnlyButtonState();
        scheduleTargetPlanRefresh();
      });
    });

    els.mode2DbType.addEventListener("change", () => toggleMode2ServerFields("primary"));
    els.mode2TgtDbType.addEventListener("change", () => toggleMode2ServerFields("target"));

    [
      els.mode2SqliteDir,
      els.mode2Host,
      els.mode2Port,
      els.mode2User,
      els.mode2Password,
      els.mode2AdminDb,
      els.mode2TgtSqliteDir,
      els.mode2TgtHost,
      els.mode2TgtPort,
      els.mode2TgtUser,
      els.mode2TgtPassword,
      els.mode2TgtAdminDb,
    ].forEach((input) => {
      input.addEventListener("input", updateMode2Buttons);
    });

    els.mode2DiffTargetToggle.addEventListener("change", () => {
      els.mode2TargetServerBox.classList.toggle("hidden", !els.mode2DiffTargetToggle.checked);
      updateMode2Buttons();
    });

    els.btnTestMode2Server.addEventListener("click", () => testMode2ServerConnection("primary"));
    els.btnTestMode2TargetServer.addEventListener("click", () => testMode2ServerConnection("target"));
    els.btnCreateSampleSource.addEventListener("click", () => createMode2DatabaseFlow("source"));
    els.btnCreateEmptyTarget.addEventListener("click", () => createMode2DatabaseFlow("target"));
    els.btnRefreshTestDbs.addEventListener("click", refreshDemoDatabasesList);
    els.btnCleanupDemos.addEventListener("click", cleanupDemoDatabasesFlow);
    els.btnCleanupDemosInline.addEventListener("click", cleanupDemoDatabasesFlow);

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

    els.btnCopySrcSql.addEventListener("click", () =>
      copySqlBlock(els.manualSrcSql, els.btnCopySrcSql)
    );
    els.btnCopyTgtSql.addEventListener("click", () =>
      copySqlBlock(els.manualTgtSql, els.btnCopyTgtSql)
    );

    // Mode 1 History tab wiring
    if (els.tabBtnResults) {
      els.tabBtnResults.addEventListener("click", () => switchMode1Tab("results"));
    }
    if (els.tabBtnHistory) {
      els.tabBtnHistory.addEventListener("click", () => switchMode1Tab("history"));
    }
    if (els.btnSavedBackHistory) {
      els.btnSavedBackHistory.addEventListener("click", () => {
        state.viewingSavedRun = null;
        switchMode1Tab("history");
      });
    }
    if (els.btnSavedRerun) {
      els.btnSavedRerun.addEventListener("click", () => {
        if (state.viewingSavedRun) {
          rerunFromSavedRun(state.viewingSavedRun);
        }
      });
    }
    if (els.btnSavedDelete) {
      els.btnSavedDelete.addEventListener("click", async () => {
        if (state.viewingSavedRun && state.viewingSavedRun.run_id) {
          const ok = await deleteSavedHistoryRun(state.viewingSavedRun.run_id);
          if (ok) {
            state.viewingSavedRun = null;
            switchMode1Tab("history");
          }
        }
      });
    }
    if (els.btnClearHistory) {
      els.btnClearHistory.addEventListener("click", clearAllHistoryFlow);
    }
    if (els.btnToggleCompare) {
      els.btnToggleCompare.addEventListener("click", () => {
        if (els.historyCompareCard) {
          els.historyCompareCard.classList.toggle("hidden");
          populateCompareSelectors();
        }
      });
    }
    if (els.btnCloseCompare) {
      els.btnCloseCompare.addEventListener("click", () => {
        if (els.historyCompareCard) els.historyCompareCard.classList.add("hidden");
      });
    }
    if (els.compareRunA) {
      els.compareRunA.addEventListener("change", populateCompareRunBOptions);
    }
    if (els.btnRunCompare) {
      els.btnRunCompare.addEventListener("click", runHistoryCompare);
    }
    [
      els.historyFilterType,
      els.historyFilterStatus,
      els.historyFilterFrom,
      els.historyFilterTo,
    ]
      .filter(Boolean)
      .forEach((ctrl) => ctrl.addEventListener("change", loadHistoryRuns));

    if (els.historyFilterDb) {
      els.historyFilterDb.addEventListener("input", () => {
        if (state.historyFilterTimer) clearTimeout(state.historyFilterTimer);
        state.historyFilterTimer = setTimeout(loadHistoryRuns, 200);
      });
    }
    if (els.btnHistoryResetFilters) {
      els.btnHistoryResetFilters.addEventListener("click", () => {
        if (els.historyFilterType) els.historyFilterType.value = "all";
        if (els.historyFilterDb) els.historyFilterDb.value = "";
        if (els.historyFilterStatus) els.historyFilterStatus.value = "";
        if (els.historyFilterFrom) els.historyFilterFrom.value = "";
        if (els.historyFilterTo) els.historyFilterTo.value = "";
        loadHistoryRuns();
      });
    }
  }

  function switchMode1Tab(tab) {
    if (state.mode !== "mode1") {
      updateMode1TabsVisibility();
      return;
    }
    state.mode1Tab = tab;
    if (els.tabBtnResults) {
      els.tabBtnResults.classList.toggle("active", tab === "results");
      els.tabBtnResults.setAttribute("aria-selected", String(tab === "results"));
    }
    if (els.tabBtnHistory) {
      els.tabBtnHistory.classList.toggle("active", tab === "history");
      els.tabBtnHistory.setAttribute("aria-selected", String(tab === "history"));
    }

    if (tab === "history") {
      els.emptyState.classList.add("hidden");
      els.dashboardContent.classList.add("hidden");
      els.progressPanel.classList.add("hidden");
      els.btnDownloadCsvTop.classList.add("hidden");
      if (els.historyPanel) els.historyPanel.classList.remove("hidden");
      loadHistoryRuns();
      return;
    }

    if (els.historyPanel) els.historyPanel.classList.add("hidden");
    const activePayload = state.viewingSavedRun || state.latestPayload;
    if (!activePayload || !activePayload.has_results || activePayload.is_demo) {
      els.emptyState.classList.remove("hidden");
      els.dashboardContent.classList.add("hidden");
      els.btnDownloadCsvTop.classList.add("hidden");
    } else {
      renderDashboard(activePayload);
    }
  }

  async function loadHistoryRuns() {
    if (state.mode !== "mode1") return;
    const params = new URLSearchParams();
    if (els.historyFilterType && els.historyFilterType.value !== "all") {
      params.set("run_type", els.historyFilterType.value);
    }
    if (els.historyFilterDb && els.historyFilterDb.value.trim()) {
      params.set("db", els.historyFilterDb.value.trim());
    }
    if (els.historyFilterStatus && els.historyFilterStatus.value) {
      params.set("status", els.historyFilterStatus.value);
    }
    if (els.historyFilterFrom && els.historyFilterFrom.value) {
      params.set("date_from", els.historyFilterFrom.value);
    }
    if (els.historyFilterTo && els.historyFilterTo.value) {
      params.set("date_to", els.historyFilterTo.value);
    }

    try {
      const qs = params.toString();
      const res = await fetch(`/api/history${qs ? `?${qs}` : ""}`);
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      state.historyRuns = Array.isArray(data.runs) ? data.runs : [];
      renderHistoryTable();
      populateCompareSelectors();
    } catch (err) {
      showGlobalAlert(`Could not load history: ${err.message}`);
    }
  }

  function formatEndpointLabel(ep) {
    if (!ep) return "";
    const dbType = ep.db_type || "";
    const dbName = ep.database || "";
    if (dbType === "sqlite") {
      return `sqlite: ${dbName}`;
    }
    const hostPort = ep.host ? `${ep.host}${ep.port ? `:${ep.port}` : ""}` : "";
    return hostPort ? `${dbType} (${hostPort}) / ${dbName}` : `${dbType}: ${dbName}`;
  }

  function renderHistoryTable() {
    if (!els.historyTbody) return;
    els.historyTbody.innerHTML = "";
    const runs = state.historyRuns || [];

    if (!runs.length) {
      if (els.historyEmptyState) els.historyEmptyState.classList.remove("hidden");
      if (els.historyTableWrap) els.historyTableWrap.classList.add("hidden");
      return;
    }
    if (els.historyEmptyState) els.historyEmptyState.classList.add("hidden");
    if (els.historyTableWrap) els.historyTableWrap.classList.remove("hidden");

    runs.forEach((run) => {
      const tr = document.createElement("tr");
      tr.className = "history-row-clickable";
      const s = run.summary || {};
      const badgeClass =
        run.overall_status === "correct"
          ? "badge-correct"
          : run.overall_status === "partial"
          ? "badge-partial"
          : "badge-failed";
      const statusText =
        run.overall_status === "correct"
          ? "All Correct"
          : run.overall_status === "partial"
          ? "Partial"
          : "Has Failures";
      const dtDisplay = run.ended_at ? new Date(run.ended_at).toLocaleString() : "";

      tr.innerHTML = `
        <td>${escapeHtml(dtDisplay)}</td>
        <td>${escapeHtml(run.run_type)}</td>
        <td>${escapeHtml(formatEndpointLabel(run.source))}</td>
        <td>${escapeHtml(formatEndpointLabel(run.target))}</td>
        <td>
          <span class="badge-correct">${s.transferred_correctly ?? 0}</span> /
          <span class="badge-partial">${s.partially_transferred ?? 0}</span> /
          <span class="badge-failed">${s.failed ?? 0}</span>
        </td>
        <td class="num">${s.success_pct ?? 0}%</td>
        <td><span class="${badgeClass}">${statusText}</span></td>
        <td class="history-actions-cell">
          <button type="button" class="btn btn-xs btn-outline js-hist-open">Open</button>
          <button type="button" class="btn btn-xs btn-outline js-hist-rerun">Re-run</button>
          <a class="btn btn-xs btn-outline" href="/api/history/${encodeURIComponent(run.run_id)}/report.csv" download="history_${escapeHtml(run.run_id)}.csv">CSV</a>
          <a class="btn btn-xs btn-outline" href="/api/history/${encodeURIComponent(run.run_id)}/report.json" download="history_${escapeHtml(run.run_id)}.json">JSON</a>
          <button type="button" class="btn btn-xs btn-danger-outline js-hist-del">Delete</button>
        </td>
      `;

      tr.addEventListener("click", (evt) => {
        if (evt.target.closest("button, a")) return;
        openSavedHistoryRun(run.run_id);
      });
      tr.querySelector(".js-hist-open").addEventListener("click", () =>
        openSavedHistoryRun(run.run_id)
      );
      tr.querySelector(".js-hist-rerun").addEventListener("click", () =>
        rerunFromSavedRun(run)
      );
      tr.querySelector(".js-hist-del").addEventListener("click", async () => {
        const deleted = await deleteSavedHistoryRun(run.run_id);
        if (deleted) loadHistoryRuns();
      });

      els.historyTbody.appendChild(tr);
    });
  }

  async function openSavedHistoryRun(runId) {
    try {
      const res = await fetch(`/api/history/${encodeURIComponent(runId)}`);
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      state.viewingSavedRun = data;
      switchMode1Tab("results");
    } catch (err) {
      showGlobalAlert(`Could not open saved run: ${err.message}`);
    }
  }

  function rerunFromSavedRun(entry) {
    if (!entry) return;
    state.viewingSavedRun = null;
    applyConnectionToSidebar("source", {
      db_type: entry.source?.db_type || "",
      host: entry.source?.host || "",
      port: entry.source?.port ?? null,
      user: "",
      password: "",
      database: entry.source?.database || "",
    });
    applyConnectionToSidebar("target", {
      db_type: entry.target?.db_type || "",
      host: entry.target?.host || "",
      port: entry.target?.port ?? null,
      user: "",
      password: "",
      database: entry.target?.database || "",
    });
    els.sourceUser.value = "";
    els.sourcePassword.value = "";
    els.targetUser.value = "";
    els.targetPassword.value = "";
    state.sourceTestedOk = false;
    state.targetTestedOk = false;
    updateTestButtonState("source");
    updateTestButtonState("target");
    updateValidateOnlyButtonState();
    switchMode1Tab("results");
    refreshTargetPlan();

    const needsCreds =
      (entry.source?.db_type && entry.source.db_type !== "sqlite") ||
      (entry.target?.db_type && entry.target.db_type !== "sqlite");
    showGlobalAlert(
      needsCreds
        ? "Settings loaded from saved run (username and password left empty for security). Enter your username and password, test both connections, then run."
        : "Settings loaded from saved run. Click Test Connection and run when ready."
    );
  }

  async function deleteSavedHistoryRun(runId) {
    const confirmed = await openConfirmModal(
      "Delete saved run?",
      "Remove this saved run from local history?",
      "Delete"
    );
    if (!confirmed) return false;
    try {
      const res = await fetch(`/api/history/${encodeURIComponent(runId)}`, {
        method: "DELETE",
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      return true;
    } catch (err) {
      showGlobalAlert(`Could not delete run: ${err.message}`);
      return false;
    }
  }

  async function clearAllHistoryFlow() {
    const confirmed = await openConfirmModal(
      "Clear all history?",
      "Delete all saved Mode 1 runs from this computer? This cannot be undone.",
      "Clear all history"
    );
    if (!confirmed) return;
    try {
      const res = await fetch("/api/history", { method: "DELETE" });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      state.viewingSavedRun = null;
      if (els.compareResultsBox) els.compareResultsBox.classList.add("hidden");
      loadHistoryRuns();
    } catch (err) {
      showGlobalAlert(`Could not clear history: ${err.message}`);
    }
  }

  function _runLabelOption(run) {
    const dt = run.ended_at ? new Date(run.ended_at).toLocaleString() : "";
    return `${dt} · ${run.run_type} · ${run.source.database} → ${run.target.database} (${run.summary.success_pct}%)`;
  }

  function populateCompareSelectors() {
    if (!els.compareRunA || !els.compareRunB) return;
    const runs = state.historyRuns || [];
    const prevA = els.compareRunA.value;
    els.compareRunA.innerHTML = "";
    runs.forEach((run) => {
      const opt = document.createElement("option");
      opt.value = run.run_id;
      opt.textContent = _runLabelOption(run);
      els.compareRunA.appendChild(opt);
    });
    if (prevA && runs.some((r) => r.run_id === prevA)) {
      els.compareRunA.value = prevA;
    }
    populateCompareRunBOptions();
  }

  function populateCompareRunBOptions() {
    if (!els.compareRunA || !els.compareRunB) return;
    const runs = state.historyRuns || [];
    const runA = runs.find((r) => r.run_id === els.compareRunA.value) || runs[0];
    els.compareRunB.innerHTML = "";
    if (!runA) return;
    const matching = runs.filter(
      (r) =>
        r.run_id !== runA.run_id &&
        r.source.db_type === runA.source.db_type &&
        r.source.database.toLowerCase() === runA.source.database.toLowerCase() &&
        r.target.db_type === runA.target.db_type &&
        r.target.database.toLowerCase() === runA.target.database.toLowerCase()
    );
    matching.forEach((run) => {
      const opt = document.createElement("option");
      opt.value = run.run_id;
      opt.textContent = _runLabelOption(run);
      els.compareRunB.appendChild(opt);
    });
    if (!matching.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "Need another run with same source and target";
      els.compareRunB.appendChild(opt);
    }
    if (els.btnRunCompare) {
      els.btnRunCompare.disabled = matching.length === 0;
    }
  }

  function renderHistoryTrendChart(trendPoints) {
    const canvas = document.getElementById("history-trend-chart");
    if (!canvas || typeof Chart === "undefined") return;
    if (state.historyTrendChart) {
      state.historyTrendChart.destroy();
      state.historyTrendChart = null;
    }
    const pal = getThemeChartPalette();
    const labels = trendPoints.map((pt, idx) => {
      const dt = pt.ended_at ? new Date(pt.ended_at).toLocaleDateString() : "";
      return `#${idx + 1} ${dt}`;
    });
    const values = trendPoints.map((pt) => pt.success_pct);
    state.historyTrendChart = new Chart(canvas.getContext("2d"), {
      type: "line",
      data: {
        labels,
        datasets: [
          {
            label: "Success %",
            data: values,
            borderColor: pal.trendLine,
            backgroundColor: pal.trendFill,
            tension: 0.2,
            fill: true,
            pointRadius: 4,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { labels: { color: pal.text } },
          tooltip: {
            backgroundColor: pal.tooltipBg,
            titleColor: pal.tooltipTitle,
            bodyColor: pal.tooltipBody,
            borderColor: pal.border,
            borderWidth: 1,
          },
        },
        scales: {
          x: {
            ticks: { color: pal.textMuted },
            grid: { color: pal.gridColor },
          },
          y: {
            min: 0,
            max: 100,
            ticks: { color: pal.textMuted },
            grid: { color: pal.gridColor },
          },
        },
      },
    });
  }

  async function runHistoryCompare() {
    if (!els.compareRunA || !els.compareRunB) return;
    const idA = els.compareRunA.value;
    const idB = els.compareRunB.value;
    if (!idA || !idB) return;
    try {
      const res = await fetch(
        `/api/history/compare?a=${encodeURIComponent(idA)}&b=${encodeURIComponent(idB)}`
      );
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      if (els.compareResultsBox) els.compareResultsBox.classList.remove("hidden");
      const s = data.summary || {};
      if (els.compareSummaryPills) {
        els.compareSummaryPills.innerHTML = `
          <span class="provenance-badge provenance-sub">Tables: ${s.total_tables ?? 0}</span>
          <span class="provenance-badge provenance-created">Improved: ${s.improved ?? 0}</span>
          <span class="provenance-badge">Changed: ${s.changed ?? 0}</span>
          <span class="badge-failed">Regressed: ${s.regressed ?? 0}</span>
          <span class="provenance-badge provenance-sub">Unchanged: ${s.unchanged ?? 0}</span>
        `;
      }
      renderHistoryTrendChart(data.trend || []);
      if (els.compareDiffTbody) {
        els.compareDiffTbody.innerHTML = "";
        (data.table_diffs || []).forEach((diff) => {
          const tr = document.createElement("tr");
          const changeClass =
            diff.change === "improved"
              ? "change-improved"
              : diff.change === "regressed"
              ? "change-regressed"
              : diff.change === "changed"
              ? "change-changed"
              : "change-unchanged";
          tr.innerHTML = `
            <td><strong>${escapeHtml(diff.table_name)}</strong></td>
            <td>${escapeHtml(diff.earlier_status)}</td>
            <td>${escapeHtml(diff.later_status)}</td>
            <td><span class="change-pill ${changeClass}">${escapeHtml(diff.change)}</span></td>
          `;
          els.compareDiffTbody.appendChild(tr);
        });
      }
    } catch (err) {
      showGlobalAlert(`Could not compare runs: ${err.message}`);
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
