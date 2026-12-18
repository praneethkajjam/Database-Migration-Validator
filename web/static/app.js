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
    authUser: null,
    authRequired: false,
    csrfToken: "",
    pendingAuthEmail: "",
    activeAuthView: null,
    resetToken: "",
    adminTab: "overview",
    adminUsersPage: 1,
    adminUsersTotalPages: 1,
    adminMigPage: 1,
    adminMigTotalPages: 1,
    adminActPage: 1,
    adminActTotalPages: 1,
    adminFilterTimer: null,
    userTab: "overview",
    userMigPage: 1,
    userMigTotalPages: 1,
    userActPage: 1,
    userActTotalPages: 1,
    userSelectedMigId: "",
    userFilterTimer: null,
  };

  function getCookieValue(name) {
    const prefix = `${name}=`;
    const parts = document.cookie ? document.cookie.split(";") : [];
    for (const part of parts) {
      const trimmed = part.trim();
      if (trimmed.startsWith(prefix)) {
        return decodeURIComponent(trimmed.slice(prefix.length));
      }
    }
    return "";
  }

  function getCsrfToken() {
    return state.csrfToken || getCookieValue("dbm_csrf") || "";
  }

  const nativeFetch = window.fetch.bind(window);
  async function fetch(url, options = {}) {
    const opts = { credentials: "same-origin", ...options };
    const method = String(opts.method || "GET").toUpperCase();
    if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
      const headers = new Headers(opts.headers || {});
      const tok = getCsrfToken();
      if (tok && !headers.has("X-CSRF-Token")) {
        headers.set("X-CSRF-Token", tok);
      }
      opts.headers = headers;
    }
    return nativeFetch(url, opts);
  }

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

    // Auth & Profile elements
    authNavLoggedOut: document.getElementById("auth-nav-logged-out"),
    authNavLoggedIn: document.getElementById("auth-nav-logged-in"),
    btnNavLogin: document.getElementById("btn-nav-login"),
    btnNavRegister: document.getElementById("btn-nav-register"),
    btnUserMenu: document.getElementById("btn-user-menu"),
    navUserDisplayName: document.getElementById("nav-user-display-name"),
    userMenuDropdown: document.getElementById("user-menu-dropdown"),
    btnNavProfile: document.getElementById("btn-nav-profile"),
    btnNavUserDashboard: document.getElementById("btn-nav-user-dashboard"),
    btnNavAdmin: document.getElementById("btn-nav-admin"),
    btnNavLogout: document.getElementById("btn-nav-logout"),
    userView: document.getElementById("user-view"),
    userSidebarEmail: document.getElementById("user-sidebar-email"),
    userRoleBadge: document.getElementById("user-role-badge"),
    userNavOverview: document.getElementById("user-nav-overview"),
    userNavProfile: document.getElementById("user-nav-profile"),
    userNavMigrations: document.getElementById("user-nav-migrations"),
    userNavValidation: document.getElementById("user-nav-validation"),
    userNavActivity: document.getElementById("user-nav-activity"),
    btnUserRefresh: document.getElementById("btn-user-refresh"),
    btnUserBack: document.getElementById("btn-user-back"),
    userLoading: document.getElementById("user-loading"),
    userAlert: document.getElementById("user-alert"),
    userPanelOverview: document.getElementById("user-panel-overview"),
    userPanelProfile: document.getElementById("user-panel-profile"),
    userPanelMigrations: document.getElementById("user-panel-migrations"),
    userPanelValidation: document.getElementById("user-panel-validation"),
    userPanelActivity: document.getElementById("user-panel-activity"),
    userStatTotalMigrations: document.getElementById("user-stat-total-migrations"),
    userStatSuccessMigrations: document.getElementById("user-stat-success-migrations"),
    userStatFailedMigrations: document.getElementById("user-stat-failed-migrations"),
    userStatTablesProcessed: document.getElementById("user-stat-tables-processed"),
    btnUserGotoMigrations: document.getElementById("btn-user-goto-migrations"),
    btnUserGotoActivity: document.getElementById("btn-user-goto-activity"),
    userRecentMigsEmpty: document.getElementById("user-recent-migs-empty"),
    userRecentMigsTbody: document.getElementById("user-recent-migs-tbody"),
    userRecentActEmpty: document.getElementById("user-recent-act-empty"),
    userRecentActTbody: document.getElementById("user-recent-act-tbody"),
    btnUserOpenSecurity: document.getElementById("btn-user-open-security"),
    userProfName: document.getElementById("user-prof-name"),
    userProfEmail: document.getElementById("user-prof-email"),
    userProfRole: document.getElementById("user-prof-role"),
    userProfStatus: document.getElementById("user-prof-status"),
    userProfCreated: document.getElementById("user-prof-created"),
    userDashProfileFeedback: document.getElementById("user-dash-profile-feedback"),
    formUserDashProfile: document.getElementById("form-user-dash-profile"),
    userDashDisplayName: document.getElementById("user-dash-display-name"),
    userMigSearch: document.getElementById("user-mig-search"),
    userMigStatus: document.getElementById("user-mig-status"),
    userMigSort: document.getElementById("user-mig-sort"),
    btnUserMigReset: document.getElementById("btn-user-mig-reset"),
    userMigEmpty: document.getElementById("user-mig-empty"),
    userMigTbody: document.getElementById("user-mig-tbody"),
    btnUserMigPrev: document.getElementById("btn-user-mig-prev"),
    userMigPageInfo: document.getElementById("user-mig-page-info"),
    btnUserMigNext: document.getElementById("btn-user-mig-next"),
    userValMigSelect: document.getElementById("user-val-mig-select"),
    btnUserValLoad: document.getElementById("btn-user-val-load"),
    userValEmpty: document.getElementById("user-val-empty"),
    userValContent: document.getElementById("user-val-content"),
    userValOverall: document.getElementById("user-val-overall"),
    userValCorrect: document.getElementById("user-val-correct"),
    userValPartial: document.getElementById("user-val-partial"),
    userValFailed: document.getElementById("user-val-failed"),
    userValPct: document.getElementById("user-val-pct"),
    userValTablesEmpty: document.getElementById("user-val-tables-empty"),
    userValTbody: document.getElementById("user-val-tbody"),
    userActSearch: document.getElementById("user-act-search"),
    userActCategory: document.getElementById("user-act-category"),
    userActStatus: document.getElementById("user-act-status"),
    userActFrom: document.getElementById("user-act-from"),
    userActTo: document.getElementById("user-act-to"),
    btnUserActReset: document.getElementById("btn-user-act-reset"),
    userActEmpty: document.getElementById("user-act-empty"),
    userActTbody: document.getElementById("user-act-tbody"),
    btnUserActPrev: document.getElementById("btn-user-act-prev"),
    userActPageInfo: document.getElementById("user-act-page-info"),
    btnUserActNext: document.getElementById("btn-user-act-next"),
    adminView: document.getElementById("admin-view"),
    adminRoleBadge: document.getElementById("admin-role-badge"),
    adminSidebarUser: document.getElementById("admin-sidebar-user"),
    adminNavOverview: document.getElementById("admin-nav-overview"),
    adminNavUsers: document.getElementById("admin-nav-users"),
    adminNavMigrations: document.getElementById("admin-nav-migrations"),
    adminNavActivity: document.getElementById("admin-nav-activity"),
    adminNavAdmins: document.getElementById("admin-nav-admins"),
    btnAdminRefresh: document.getElementById("btn-admin-refresh"),
    btnAdminBack: document.getElementById("btn-admin-back"),
    adminLoading: document.getElementById("admin-loading"),
    adminAlert: document.getElementById("admin-alert"),
    adminPanelOverview: document.getElementById("admin-panel-overview"),
    adminPanelUsers: document.getElementById("admin-panel-users"),
    adminPanelMigrations: document.getElementById("admin-panel-migrations"),
    adminPanelActivity: document.getElementById("admin-panel-activity"),
    adminPanelAdmins: document.getElementById("admin-panel-admins"),
    adminStatTotalUsers: document.getElementById("admin-stat-total-users"),
    adminStatActiveUsers: document.getElementById("admin-stat-active-users"),
    adminStatTotalMigrations: document.getElementById("admin-stat-total-migrations"),
    adminStatSuccessMigrations: document.getElementById("admin-stat-success-migrations"),
    adminStatPartialMigrations: document.getElementById("admin-stat-partial-migrations"),
    adminStatFailedMigrations: document.getElementById("admin-stat-failed-migrations"),
    adminStatTotalValidations: document.getElementById("admin-stat-total-validations"),
    btnOverviewViewAllAct: document.getElementById("btn-overview-view-all-act"),
    adminRecentEmpty: document.getElementById("admin-recent-empty"),
    adminRecentTbody: document.getElementById("admin-recent-tbody"),
    adminUserSearch: document.getElementById("admin-user-search"),
    adminUserRoleFilter: document.getElementById("admin-user-role-filter"),
    adminUserStatusFilter: document.getElementById("admin-user-status-filter"),
    btnAdminUsersReset: document.getElementById("btn-admin-users-reset"),
    adminUsersEmpty: document.getElementById("admin-users-empty"),
    adminUsersTbody: document.getElementById("admin-users-tbody"),
    btnAdminUsersPrev: document.getElementById("btn-admin-users-prev"),
    adminUsersPageInfo: document.getElementById("admin-users-page-info"),
    btnAdminUsersNext: document.getElementById("btn-admin-users-next"),
    adminMigSearch: document.getElementById("admin-mig-search"),
    adminMigStatus: document.getElementById("admin-mig-status"),
    adminMigSrcType: document.getElementById("admin-mig-src-type"),
    adminMigTgtType: document.getElementById("admin-mig-tgt-type"),
    adminMigFrom: document.getElementById("admin-mig-from"),
    adminMigTo: document.getElementById("admin-mig-to"),
    btnAdminMigReset: document.getElementById("btn-admin-mig-reset"),
    adminMigEmpty: document.getElementById("admin-mig-empty"),
    adminMigTbody: document.getElementById("admin-mig-tbody"),
    btnAdminMigPrev: document.getElementById("btn-admin-mig-prev"),
    adminMigPageInfo: document.getElementById("admin-mig-page-info"),
    btnAdminMigNext: document.getElementById("btn-admin-mig-next"),
    adminActSearch: document.getElementById("admin-act-search"),
    adminActUserId: document.getElementById("admin-act-user-id"),
    adminActType: document.getElementById("admin-act-type"),
    adminActStatus: document.getElementById("admin-act-status"),
    adminActFrom: document.getElementById("admin-act-from"),
    adminActTo: document.getElementById("admin-act-to"),
    btnAdminActReset: document.getElementById("btn-admin-act-reset"),
    adminActEmpty: document.getElementById("admin-act-empty"),
    adminActTbody: document.getElementById("admin-act-tbody"),
    btnAdminActPrev: document.getElementById("btn-admin-act-prev"),
    adminActPageInfo: document.getElementById("admin-act-page-info"),
    btnAdminActNext: document.getElementById("btn-admin-act-next"),
    adminAdminsFeedback: document.getElementById("admin-admins-feedback"),
    adminAppointUserSelect: document.getElementById("admin-appoint-user-select"),
    btnAdminAppoint: document.getElementById("btn-admin-appoint"),
    adminAdminsEmpty: document.getElementById("admin-admins-empty"),
    adminAdminsTbody: document.getElementById("admin-admins-tbody"),
    adminDetailModal: document.getElementById("admin-detail-modal"),
    adminDetailTitle: document.getElementById("admin-detail-title"),
    adminDetailBody: document.getElementById("admin-detail-body"),
    btnAdminDetailClose: document.getElementById("btn-admin-detail-close"),
    authModeGateAlert: document.getElementById("auth-mode-gate-alert"),
    btnGateLogin: document.getElementById("btn-gate-login"),
    btnGateRegister: document.getElementById("btn-gate-register"),
    btnGateDemo: document.getElementById("btn-gate-demo"),
    authViewsShell: document.getElementById("auth-views-shell"),
    viewLogin: document.getElementById("view-login"),
    viewRegister: document.getElementById("view-register"),
    viewCheckEmail: document.getElementById("view-check-email"),
    viewVerifyResult: document.getElementById("view-verify-result"),
    viewForgotPassword: document.getElementById("view-forgot-password"),
    viewResetPassword: document.getElementById("view-reset-password"),
    viewProfile: document.getElementById("view-profile"),
    formLogin: document.getElementById("form-login"),
    loginEmail: document.getElementById("login-email"),
    loginPassword: document.getElementById("login-password"),
    loginFeedback: document.getElementById("login-feedback"),
    btnLoginResend: document.getElementById("btn-login-resend"),
    btnGotoForgot: document.getElementById("btn-goto-forgot"),
    btnGotoRegister: document.getElementById("btn-goto-register"),
    formRegister: document.getElementById("form-register"),
    registerEmail: document.getElementById("register-email"),
    registerDisplayName: document.getElementById("register-display-name"),
    registerPassword: document.getElementById("register-password"),
    registerPwStrength: document.getElementById("register-pw-strength"),
    registerFeedback: document.getElementById("register-feedback"),
    btnGotoLoginFromReg: document.getElementById("btn-goto-login-from-reg"),
    checkEmailMessage: document.getElementById("check-email-message"),
    checkEmailFeedback: document.getElementById("check-email-feedback"),
    btnCheckResend: document.getElementById("btn-check-resend"),
    btnCheckBackLogin: document.getElementById("btn-check-back-login"),
    verifyResultFeedback: document.getElementById("verify-result-feedback"),
    btnVerifyGotoLogin: document.getElementById("btn-verify-goto-login"),
    btnVerifyGotoHome: document.getElementById("btn-verify-goto-home"),
    formForgot: document.getElementById("form-forgot"),
    forgotEmail: document.getElementById("forgot-email"),
    forgotFeedback: document.getElementById("forgot-feedback"),
    btnGotoLoginFromForgot: document.getElementById("btn-goto-login-from-forgot"),
    formResetPassword: document.getElementById("form-reset-password"),
    resetNewPassword: document.getElementById("reset-new-password"),
    resetConfirmPassword: document.getElementById("reset-confirm-password"),
    resetPwStrength: document.getElementById("reset-pw-strength"),
    resetFeedback: document.getElementById("reset-feedback"),
    btnGotoLoginFromReset: document.getElementById("btn-goto-login-from-reset"),
    profileAccountSummary: document.getElementById("profile-account-summary"),
    btnProfileBack: document.getElementById("btn-profile-back"),
    formProfileName: document.getElementById("form-profile-name"),
    profileDisplayName: document.getElementById("profile-display-name"),
    profileNameFeedback: document.getElementById("profile-name-feedback"),
    profileCurrentEmail: document.getElementById("profile-current-email"),
    formProfileEmail: document.getElementById("form-profile-email"),
    profileNewEmail: document.getElementById("profile-new-email"),
    profileEmailCurrentPw: document.getElementById("profile-email-current-pw"),
    profileEmailFeedback: document.getElementById("profile-email-feedback"),
    formProfilePassword: document.getElementById("form-profile-password"),
    profileCurrentPassword: document.getElementById("profile-current-password"),
    profileNewPassword: document.getElementById("profile-new-password"),
    profilePwStrength: document.getElementById("profile-pw-strength"),
    profilePwFeedback: document.getElementById("profile-pw-feedback"),
    btnLogoutAllDevices: document.getElementById("btn-logout-all-devices"),
    btnOpenDeleteAccount: document.getElementById("btn-open-delete-account"),
    deleteAccountModal: document.getElementById("delete-account-modal"),
    formDeleteAccount: document.getElementById("form-delete-account"),
    deleteCurrentPassword: document.getElementById("delete-current-password"),
    deleteConfirmWord: document.getElementById("delete-confirm-word"),
    deleteModalFeedback: document.getElementById("delete-modal-feedback"),
    btnDeleteCancel: document.getElementById("btn-delete-cancel"),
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
    const isLanding = !state.mode && !state.activeAuthView;
    const isDemo = state.mode === "demo";
    if (els.linkChangeMode) {
      els.linkChangeMode.classList.toggle("hidden", isLanding);
    }
    if (els.demoModeBadge) {
      els.demoModeBadge.classList.toggle("hidden", !isDemo);
    }
    if (els.activeModePill) {
      els.activeModePill.classList.toggle("hidden", isLanding || isDemo || Boolean(state.activeAuthView));
    }
    if (els.demoSizeBar) {
      els.demoSizeBar.classList.toggle("hidden", !isDemo);
    }
    if (els.btnTryDemo) {
      els.btnTryDemo.textContent = isDemo ? "Exit demo" : "Try demo";
      els.btnTryDemo.classList.toggle("is-exit", isDemo);
    }
    updateAuthNav();
  }

  function switchToLanding(event) {
    if (event) event.preventDefault();
    stopPolling();
    setBusy(false);
    showGlobalAlert("");
    state.mode = null;
    state.activeAuthView = null;
    updateHeaderState();
    updateMode1TabsVisibility();
    syncServerMode("landing");
    if (els.authViewsShell) els.authViewsShell.classList.add("hidden");
    if (els.userView) els.userView.classList.add("hidden");
    if (els.adminView) els.adminView.classList.add("hidden");
    if (els.authModeGateAlert) els.authModeGateAlert.classList.add("hidden");
    els.workspaceView.classList.add("hidden");
    els.landingView.classList.remove("hidden");
  }

  function enterMode(mode) {
    if ((mode === "mode1" || mode === "mode2") && state.authRequired && !state.authUser) {
      if (els.authModeGateAlert) {
        els.authModeGateAlert.classList.remove("hidden");
        els.authModeGateAlert.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
      return;
    }
    if (els.authModeGateAlert) els.authModeGateAlert.classList.add("hidden");
    if (els.authViewsShell) els.authViewsShell.classList.add("hidden");
    if (els.userView) els.userView.classList.add("hidden");
    if (els.adminView) els.adminView.classList.add("hidden");
    state.activeAuthView = null;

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
    initAuthControls();
    initUserDashboardControls();
    initAdminControls();
    await refreshAuthState();
    updateHeaderState();
    await handleInitialAuthRoute();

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

  function updateAuthNav() {
    const loggedIn = Boolean(state.authUser);
    const isAdminOrOwner =
      loggedIn && (state.authUser.role === "ADMIN" || state.authUser.role === "OWNER");
    if (els.authNavLoggedOut) {
      els.authNavLoggedOut.classList.toggle("hidden", loggedIn);
    }
    if (els.authNavLoggedIn) {
      els.authNavLoggedIn.classList.toggle("hidden", !loggedIn);
    }
    if (els.btnNavAdmin) {
      els.btnNavAdmin.classList.toggle("hidden", !isAdminOrOwner);
    }
    if (loggedIn && els.navUserDisplayName) {
      els.navUserDisplayName.textContent = state.authUser.display_name || "Account";
    }
    if (!loggedIn && els.userMenuDropdown) {
      els.userMenuDropdown.classList.add("hidden");
      if (els.btnUserMenu) els.btnUserMenu.setAttribute("aria-expanded", "false");
    }
  }

  function setAuthFeedback(el, message, isSuccess = false) {
    if (!el) return;
    el.classList.remove("hidden", "is-error", "is-success");
    if (!message) {
      el.classList.add("hidden");
      el.textContent = "";
      return;
    }
    el.textContent = message;
    el.classList.add(isSuccess ? "is-success" : "is-error");
  }

  function showAuthView(viewName) {
    stopPolling();
    setBusy(false);
    state.mode = null;
    state.activeAuthView = viewName;
    if (els.authModeGateAlert) els.authModeGateAlert.classList.add("hidden");
    if (els.userView) els.userView.classList.add("hidden");
    if (els.adminView) els.adminView.classList.add("hidden");
    els.landingView.classList.add("hidden");
    els.workspaceView.classList.add("hidden");
    if (els.authViewsShell) els.authViewsShell.classList.remove("hidden");
    if (els.userMenuDropdown) {
      els.userMenuDropdown.classList.add("hidden");
      if (els.btnUserMenu) els.btnUserMenu.setAttribute("aria-expanded", "false");
    }

    const viewMap = {
      login: els.viewLogin,
      register: els.viewRegister,
      "check-email": els.viewCheckEmail,
      "verify-result": els.viewVerifyResult,
      "forgot-password": els.viewForgotPassword,
      "reset-password": els.viewResetPassword,
      profile: els.viewProfile,
    };
    Object.entries(viewMap).forEach(([key, sec]) => {
      if (sec) sec.classList.toggle("hidden", key !== viewName);
    });
    if (viewName === "profile") {
      populateProfileView();
    }
    updateHeaderState();
  }

  function populateProfileView() {
    if (!state.authUser) {
      showAuthView("login");
      return;
    }
    if (els.profileDisplayName) {
      els.profileDisplayName.value = state.authUser.display_name || "";
    }
    if (els.profileCurrentEmail) {
      els.profileCurrentEmail.textContent = state.authUser.email || "";
    }
    if (els.profileAccountSummary) {
      els.profileAccountSummary.textContent = `Signed in as ${state.authUser.display_name} (${state.authUser.email}) — Role: ${state.authUser.role || "USER"}`;
    }
    setAuthFeedback(els.profileNameFeedback, "");
    setAuthFeedback(els.profileEmailFeedback, "");
    setAuthFeedback(els.profilePwFeedback, "");
  }

  function updatePasswordStrengthHint(password, hintEl) {
    if (!hintEl) return;
    hintEl.classList.remove("strength-good", "strength-warn");
    if (!password) {
      hintEl.textContent = "Use 10–128 characters with a mix of letters, numbers, or symbols.";
      return;
    }
    if (password.length < 10) {
      hintEl.textContent = `Too short (${password.length}/10 characters minimum).`;
      hintEl.classList.add("strength-warn");
      return;
    }
    const classes = [
      /[a-z]/.test(password),
      /[A-Z]/.test(password),
      /[0-9]/.test(password),
      /[^A-Za-z0-9]/.test(password),
    ].filter(Boolean).length;
    if (password.length >= 14 && classes >= 3) {
      hintEl.textContent = "Strength: Strong";
      hintEl.classList.add("strength-good");
    } else if (classes >= 2) {
      hintEl.textContent = "Strength: Good";
      hintEl.classList.add("strength-good");
    } else {
      hintEl.textContent = "Strength: Fair — adding numbers or symbols makes it stronger.";
      hintEl.classList.add("strength-warn");
    }
  }

  async function refreshAuthState() {
    try {
      const res = await fetch("/api/auth/me");
      if (!res.ok) return;
      const data = await res.json();
      state.authUser = data.authenticated ? data.user : null;
      state.authRequired = Boolean(data.auth_required);
      if (data.csrf_token) {
        state.csrfToken = data.csrf_token;
      }
      updateAuthNav();
    } catch (_err) {
      // Non-fatal on initial load
    }
  }

  async function verifyEmailFlow(endpoint, token) {
    showAuthView("verify-result");
    setAuthFeedback(els.verifyResultFeedback, "Checking verification link...", true);
    try {
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setAuthFeedback(els.verifyResultFeedback, data.detail || "Verification failed.", false);
        return;
      }
      setAuthFeedback(els.verifyResultFeedback, data.message || "Email confirmed.", true);
      await refreshAuthState();
    } catch (_err) {
      setAuthFeedback(els.verifyResultFeedback, "Unable to reach the server. Please try again.", false);
    }
  }

  async function handleInitialAuthRoute() {
    const hash = window.location.hash || "";
    const path = window.location.pathname || "/";
    let route = "";
    let token = "";

    if (hash.startsWith("#")) {
      const [hashPath, hashQs] = hash.slice(1).split("?", 2);
      route = (hashPath || "").replace(/^\/+/, "");
      token = new URLSearchParams(hashQs || "").get("token") || "";
    }
    if (!route && path !== "/") {
      route = path.replace(/^\/+/, "").split("/")[0];
      token = new URLSearchParams(window.location.search || "").get("token") || "";
    }

    if (route === "verify-email" && token) {
      await verifyEmailFlow("/api/auth/verify-email", token);
    } else if (route === "confirm-email-change" && token) {
      await verifyEmailFlow("/api/profile/confirm-email-change", token);
    } else if (route === "reset-password") {
      state.resetToken = token;
      setAuthFeedback(els.resetFeedback, "");
      showAuthView("reset-password");
    } else if (route === "login") {
      showAuthView("login");
    } else if (route === "register") {
      showAuthView("register");
    } else if (route === "forgot-password") {
      showAuthView("forgot-password");
    } else if (route === "profile") {
      if (state.authUser) {
        showAuthView("profile");
      } else {
        showAuthView("login");
      }
    } else if (route === "dashboard") {
      if (state.authUser) {
        await showUserDashboard("overview");
      } else {
        showAuthView("login");
      }
    } else if (route === "admin") {
      if (state.authUser && (state.authUser.role === "ADMIN" || state.authUser.role === "OWNER")) {
        await showAdminDashboard("overview");
      } else if (state.authUser) {
        switchToLanding();
        showGlobalAlert("Administrator privileges are required to view the Admin Dashboard.");
      } else {
        showAuthView("login");
      }
    } else if (route === "mode1") {
      enterMode("mode1");
    } else if (route === "mode2") {
      enterMode("mode2");
    }
  }

  async function resendVerification(email, feedbackEl) {
    if (!email) {
      setAuthFeedback(feedbackEl, "Please enter your email address first.", false);
      return;
    }
    try {
      const res = await fetch("/api/auth/resend-verification", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email }),
      });
      const data = await res.json().catch(() => ({}));
      setAuthFeedback(
        feedbackEl,
        data.message || data.detail || "Unable to resend verification email.",
        res.ok
      );
    } catch (_err) {
      setAuthFeedback(feedbackEl, "Could not resend verification email. Please try again.", false);
    }
  }

  function initAuthControls() {
    window.addEventListener("hashchange", () => {
      handleInitialAuthRoute();
    });

    document.querySelectorAll(".btn-pw-toggle").forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetId = btn.getAttribute("data-pw-target");
        const input = targetId ? document.getElementById(targetId) : null;
        if (!input) return;
        const show = input.type === "password";
        input.type = show ? "text" : "password";
        btn.textContent = show ? "Hide" : "Show";
        btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
      });
    });

    if (els.registerPassword) {
      els.registerPassword.addEventListener("input", () =>
        updatePasswordStrengthHint(els.registerPassword.value, els.registerPwStrength)
      );
    }
    if (els.resetNewPassword) {
      els.resetNewPassword.addEventListener("input", () =>
        updatePasswordStrengthHint(els.resetNewPassword.value, els.resetPwStrength)
      );
    }
    if (els.profileNewPassword) {
      els.profileNewPassword.addEventListener("input", () =>
        updatePasswordStrengthHint(els.profileNewPassword.value, els.profilePwStrength)
      );
    }

    if (els.btnNavLogin) els.btnNavLogin.addEventListener("click", () => showAuthView("login"));
    if (els.btnNavRegister) els.btnNavRegister.addEventListener("click", () => showAuthView("register"));
    if (els.btnGateLogin) els.btnGateLogin.addEventListener("click", () => showAuthView("login"));
    if (els.btnGateRegister) els.btnGateRegister.addEventListener("click", () => showAuthView("register"));
    if (els.btnGateDemo) els.btnGateDemo.addEventListener("click", () => runDemo(false));

    if (els.btnUserMenu && els.userMenuDropdown) {
      els.btnUserMenu.addEventListener("click", (e) => {
        e.stopPropagation();
        const isHidden = els.userMenuDropdown.classList.toggle("hidden");
        els.btnUserMenu.setAttribute("aria-expanded", String(!isHidden));
      });
      document.addEventListener("click", (e) => {
        if (
          !els.userMenuDropdown.classList.contains("hidden") &&
          !els.authNavLoggedIn.contains(e.target)
        ) {
          els.userMenuDropdown.classList.add("hidden");
          els.btnUserMenu.setAttribute("aria-expanded", "false");
        }
      });
      document.addEventListener("keydown", (e) => {
        if (e.key === "Escape" && !els.userMenuDropdown.classList.contains("hidden")) {
          els.userMenuDropdown.classList.add("hidden");
          els.btnUserMenu.setAttribute("aria-expanded", "false");
          els.btnUserMenu.focus();
        }
      });
    }

    if (els.btnNavProfile) els.btnNavProfile.addEventListener("click", () => showAuthView("profile"));
    if (els.btnNavUserDashboard) {
      els.btnNavUserDashboard.addEventListener("click", () => showUserDashboard("overview"));
    }
    if (els.btnNavAdmin) els.btnNavAdmin.addEventListener("click", () => showAdminDashboard("overview"));
    if (els.btnProfileBack) els.btnProfileBack.addEventListener("click", switchToLanding);
    if (els.btnGotoForgot) els.btnGotoForgot.addEventListener("click", () => showAuthView("forgot-password"));
    if (els.btnGotoRegister) els.btnGotoRegister.addEventListener("click", () => showAuthView("register"));
    if (els.btnGotoLoginFromReg) els.btnGotoLoginFromReg.addEventListener("click", () => showAuthView("login"));
    if (els.btnCheckBackLogin) els.btnCheckBackLogin.addEventListener("click", () => showAuthView("login"));
    if (els.btnVerifyGotoLogin) els.btnVerifyGotoLogin.addEventListener("click", () => showAuthView("login"));
    if (els.btnVerifyGotoHome) els.btnVerifyGotoHome.addEventListener("click", switchToLanding);
    if (els.btnGotoLoginFromForgot) els.btnGotoLoginFromForgot.addEventListener("click", () => showAuthView("login"));
    if (els.btnGotoLoginFromReset) els.btnGotoLoginFromReset.addEventListener("click", () => showAuthView("login"));

    if (els.btnNavLogout) {
      els.btnNavLogout.addEventListener("click", async () => {
        try {
          const res = await fetch("/api/auth/logout", { method: "POST" });
          const data = await res.json().catch(() => ({}));
          if (data.csrf_token) state.csrfToken = data.csrf_token;
        } finally {
          state.authUser = null;
          updateAuthNav();
          switchToLanding();
        }
      });
    }

    if (els.formLogin) {
      els.formLogin.addEventListener("submit", async (e) => {
        e.preventDefault();
        setAuthFeedback(els.loginFeedback, "");
        if (els.btnLoginResend) els.btnLoginResend.classList.add("hidden");
        const email = (els.loginEmail.value || "").trim();
        const password = els.loginPassword.value || "";
        state.pendingAuthEmail = email;
        try {
          const res = await fetch("/api/auth/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email, password }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            setAuthFeedback(els.loginFeedback, data.detail || "Unable to log in.", false);
            if (data.can_resend && els.btnLoginResend) {
              els.btnLoginResend.classList.remove("hidden");
            }
            return;
          }
          state.authUser = data.user || null;
          if (data.csrf_token) state.csrfToken = data.csrf_token;
          els.loginPassword.value = "";
          updateAuthNav();
          switchToLanding();
        } catch (_err) {
          setAuthFeedback(els.loginFeedback, "Unable to log in right now. Please try again.", false);
        }
      });
    }

    if (els.btnLoginResend) {
      els.btnLoginResend.addEventListener("click", () =>
        resendVerification((els.loginEmail.value || state.pendingAuthEmail || "").trim(), els.loginFeedback)
      );
    }

    if (els.formRegister) {
      els.formRegister.addEventListener("submit", async (e) => {
        e.preventDefault();
        setAuthFeedback(els.registerFeedback, "");
        const email = (els.registerEmail.value || "").trim();
        const display_name = (els.registerDisplayName.value || "").trim();
        const password = els.registerPassword.value || "";
        try {
          const res = await fetch("/api/auth/register", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email, display_name, password }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            setAuthFeedback(els.registerFeedback, data.detail || "Registration failed.", false);
            return;
          }
          state.pendingAuthEmail = email;
          els.registerPassword.value = "";
          if (els.checkEmailMessage) {
            els.checkEmailMessage.textContent =
              data.message || "If this email can be registered, you will receive a verification message shortly.";
          }
          setAuthFeedback(els.checkEmailFeedback, "");
          showAuthView("check-email");
        } catch (_err) {
          setAuthFeedback(els.registerFeedback, "Unable to register right now. Please try again.", false);
        }
      });
    }

    if (els.btnCheckResend) {
      els.btnCheckResend.addEventListener("click", () =>
        resendVerification(state.pendingAuthEmail, els.checkEmailFeedback)
      );
    }

    if (els.formForgot) {
      els.formForgot.addEventListener("submit", async (e) => {
        e.preventDefault();
        setAuthFeedback(els.forgotFeedback, "");
        const email = (els.forgotEmail.value || "").trim();
        try {
          const res = await fetch("/api/auth/forgot-password", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email }),
          });
          const data = await res.json().catch(() => ({}));
          setAuthFeedback(
            els.forgotFeedback,
            data.message || data.detail || "Unable to send reset link.",
            res.ok
          );
        } catch (_err) {
          setAuthFeedback(els.forgotFeedback, "Unable to send reset email right now.", false);
        }
      });
    }

    if (els.formResetPassword) {
      els.formResetPassword.addEventListener("submit", async (e) => {
        e.preventDefault();
        setAuthFeedback(els.resetFeedback, "");
        const new_password = els.resetNewPassword.value || "";
        const confirm = els.resetConfirmPassword.value || "";
        if (new_password !== confirm) {
          setAuthFeedback(els.resetFeedback, "Passwords do not match.", false);
          return;
        }
        try {
          const res = await fetch("/api/auth/reset-password", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ token: state.resetToken, new_password }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            setAuthFeedback(els.resetFeedback, data.detail || "Unable to reset password.", false);
            return;
          }
          els.resetNewPassword.value = "";
          els.resetConfirmPassword.value = "";
          state.resetToken = "";
          setAuthFeedback(els.resetFeedback, data.message || "Password reset complete.", true);
        } catch (_err) {
          setAuthFeedback(els.resetFeedback, "Unable to reset password right now.", false);
        }
      });
    }

    if (els.formProfileName) {
      els.formProfileName.addEventListener("submit", async (e) => {
        e.preventDefault();
        setAuthFeedback(els.profileNameFeedback, "");
        try {
          const res = await fetch("/api/profile", {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ display_name: (els.profileDisplayName.value || "").trim() }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            setAuthFeedback(els.profileNameFeedback, data.detail || "Could not update display name.", false);
            return;
          }
          state.authUser = data.user || state.authUser;
          updateAuthNav();
          populateProfileView();
          setAuthFeedback(els.profileNameFeedback, "Display name updated.", true);
        } catch (_err) {
          setAuthFeedback(els.profileNameFeedback, "Unable to update display name.", false);
        }
      });
    }

    if (els.formProfileEmail) {
      els.formProfileEmail.addEventListener("submit", async (e) => {
        e.preventDefault();
        setAuthFeedback(els.profileEmailFeedback, "");
        try {
          const res = await fetch("/api/profile/change-email", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              new_email: (els.profileNewEmail.value || "").trim(),
              current_password: els.profileEmailCurrentPw.value || "",
            }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            setAuthFeedback(els.profileEmailFeedback, data.detail || "Could not request email change.", false);
            return;
          }
          els.profileEmailCurrentPw.value = "";
          els.profileNewEmail.value = "";
          setAuthFeedback(els.profileEmailFeedback, data.message || "Confirmation link sent.", true);
        } catch (_err) {
          setAuthFeedback(els.profileEmailFeedback, "Unable to request email change.", false);
        }
      });
    }

    if (els.formProfilePassword) {
      els.formProfilePassword.addEventListener("submit", async (e) => {
        e.preventDefault();
        setAuthFeedback(els.profilePwFeedback, "");
        try {
          const res = await fetch("/api/profile/change-password", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              current_password: els.profileCurrentPassword.value || "",
              new_password: els.profileNewPassword.value || "",
            }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            setAuthFeedback(els.profilePwFeedback, data.detail || "Could not change password.", false);
            return;
          }
          els.profileCurrentPassword.value = "";
          els.profileNewPassword.value = "";
          updatePasswordStrengthHint("", els.profilePwStrength);
          setAuthFeedback(els.profilePwFeedback, data.message || "Password updated.", true);
        } catch (_err) {
          setAuthFeedback(els.profilePwFeedback, "Unable to change password.", false);
        }
      });
    }

    if (els.btnLogoutAllDevices) {
      els.btnLogoutAllDevices.addEventListener("click", async () => {
        try {
          const res = await fetch("/api/auth/logout-all", { method: "POST" });
          const data = await res.json().catch(() => ({}));
          if (data.csrf_token) state.csrfToken = data.csrf_token;
        } finally {
          state.authUser = null;
          updateAuthNav();
          showAuthView("login");
        }
      });
    }

    if (els.btnOpenDeleteAccount && els.deleteAccountModal) {
      els.btnOpenDeleteAccount.addEventListener("click", () => {
        setAuthFeedback(els.deleteModalFeedback, "");
        if (els.deleteCurrentPassword) els.deleteCurrentPassword.value = "";
        if (els.deleteConfirmWord) els.deleteConfirmWord.value = "";
        els.deleteAccountModal.classList.remove("hidden");
      });
    }
    if (els.btnDeleteCancel && els.deleteAccountModal) {
      els.btnDeleteCancel.addEventListener("click", () => {
        els.deleteAccountModal.classList.add("hidden");
      });
    }
    if (els.formDeleteAccount) {
      els.formDeleteAccount.addEventListener("submit", async (e) => {
        e.preventDefault();
        setAuthFeedback(els.deleteModalFeedback, "");
        try {
          const res = await fetch("/api/profile", {
            method: "DELETE",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              current_password: els.deleteCurrentPassword.value || "",
              confirm_text: (els.deleteConfirmWord.value || "").trim(),
            }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            setAuthFeedback(els.deleteModalFeedback, data.detail || "Could not delete account.", false);
            return;
          }
          if (data.csrf_token) state.csrfToken = data.csrf_token;
          state.authUser = null;
          els.deleteAccountModal.classList.add("hidden");
          updateAuthNav();
          switchToLanding();
        } catch (_err) {
          setAuthFeedback(els.deleteModalFeedback, "Unable to delete account right now.", false);
        }
      });
    }
  }

  // ---------------------------------------------------------------------------
  // Phase 6: Admin Dashboard UI (ADMIN / OWNER only)
  // ---------------------------------------------------------------------------

  function isCurrentUserOwner() {
    return Boolean(state.authUser && state.authUser.role === "OWNER");
  }

  function isCurrentUserAdminOrOwner() {
    return Boolean(
      state.authUser && (state.authUser.role === "ADMIN" || state.authUser.role === "OWNER")
    );
  }

  function setAdminLoading(loading) {
    if (els.adminLoading) {
      els.adminLoading.classList.toggle("hidden", !loading);
    }
  }

  function setAdminAlert(msg) {
    if (!els.adminAlert) return;
    if (!msg) {
      els.adminAlert.classList.add("hidden");
      els.adminAlert.textContent = "";
      return;
    }
    els.adminAlert.textContent = msg;
    els.adminAlert.classList.remove("hidden");
  }

  function renderAdminStatusBadge(statusRaw) {
    const status = String(statusRaw || "").toUpperCase();
    let cls = "badge-partial";
    if (["SUCCESS", "PASSED", "ACTIVE", "VERIFIED"].includes(status)) {
      cls = "badge-correct";
    } else if (["FAILED", "INACTIVE", "DISABLED"].includes(status)) {
      cls = "badge-failed";
    }
    return `<span class="status-pill ${cls}">${escapeHtml(status)}</span>`;
  }

  function formatIsoShort(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString();
    } catch (_e) {
      return String(iso);
    }
  }

  function formatDurationMs(ms) {
    if (ms === null || ms === undefined) return "—";
    if (ms < 1000) return `${ms} ms`;
    return `${(ms / 1000).toFixed(2)} s`;
  }

  function openAdminDetailModal(title, kvPairs, jsonPayload = null) {
    if (!els.adminDetailModal || !els.adminDetailBody) return;
    if (els.adminDetailTitle) els.adminDetailTitle.textContent = title;
    const gridHtml = (kvPairs || [])
      .map(
        ([label, val]) => `
        <div class="admin-kv-item">
          <div class="admin-kv-label">${escapeHtml(label)}</div>
          <div class="admin-kv-val">${escapeHtml(val === null || val === undefined || val === "" ? "—" : String(val))}</div>
        </div>`
      )
      .join("");
    const preHtml = jsonPayload
      ? `<pre class="admin-pre">${escapeHtml(JSON.stringify(jsonPayload, null, 2))}</pre>`
      : "";
    els.adminDetailBody.innerHTML = `<div class="admin-kv-grid">${gridHtml}</div>${preHtml}`;
    els.adminDetailModal.classList.remove("hidden");
  }

  async function showAdminDashboard(tab = "overview") {
    if (!isCurrentUserAdminOrOwner()) {
      showGlobalAlert("Administrator privileges required.");
      return;
    }
    stopPolling();
    setBusy(false);
    state.mode = null;
    state.activeAuthView = "admin";
    if (els.authModeGateAlert) els.authModeGateAlert.classList.add("hidden");
    if (els.authViewsShell) els.authViewsShell.classList.add("hidden");
    if (els.userView) els.userView.classList.add("hidden");
    els.landingView.classList.add("hidden");
    els.workspaceView.classList.add("hidden");
    if (els.userMenuDropdown) {
      els.userMenuDropdown.classList.add("hidden");
      if (els.btnUserMenu) els.btnUserMenu.setAttribute("aria-expanded", "false");
    }
    if (els.adminView) els.adminView.classList.remove("hidden");
    if (els.adminRoleBadge) els.adminRoleBadge.textContent = state.authUser.role || "ADMIN";
    if (els.adminSidebarUser) els.adminSidebarUser.textContent = state.authUser.email || "";
    if (els.adminNavAdmins) {
      els.adminNavAdmins.classList.toggle("hidden", !isCurrentUserOwner());
    }
    updateHeaderState();
    await switchAdminTab(tab);
  }

  async function switchAdminTab(tabName) {
    let targetTab = tabName || "overview";
    if (targetTab === "admins" && !isCurrentUserOwner()) {
      targetTab = "overview";
    }
    state.adminTab = targetTab;
    setAdminAlert("");

    const navButtons = [
      els.adminNavOverview,
      els.adminNavUsers,
      els.adminNavMigrations,
      els.adminNavActivity,
      els.adminNavAdmins,
    ].filter(Boolean);
    navButtons.forEach((btn) => {
      const isMatch = btn.getAttribute("data-admin-tab") === targetTab;
      btn.classList.toggle("active", isMatch);
      if (isMatch) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    });

    const panelMap = {
      overview: els.adminPanelOverview,
      users: els.adminPanelUsers,
      migrations: els.adminPanelMigrations,
      activity: els.adminPanelActivity,
      admins: els.adminPanelAdmins,
    };
    Object.entries(panelMap).forEach(([key, sec]) => {
      if (sec) sec.classList.toggle("hidden", key !== targetTab);
    });

    if (targetTab === "overview") await loadAdminOverview();
    else if (targetTab === "users") await loadAdminUsers();
    else if (targetTab === "migrations") await loadAdminMigrations();
    else if (targetTab === "activity") await loadAdminActivities();
    else if (targetTab === "admins") await loadOwnerAdmins();
  }

  async function loadAdminOverview() {
    setAdminLoading(true);
    setAdminAlert("");
    try {
      const res = await fetch("/api/admin/overview?recent_limit=10");
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed to load admin overview.");
      if (els.adminStatTotalUsers) els.adminStatTotalUsers.textContent = String(data.total_users ?? 0);
      if (els.adminStatActiveUsers) els.adminStatActiveUsers.textContent = String(data.active_users ?? 0);
      if (els.adminStatTotalMigrations) els.adminStatTotalMigrations.textContent = String(data.total_migrations ?? 0);
      if (els.adminStatSuccessMigrations) els.adminStatSuccessMigrations.textContent = String(data.successful_migrations ?? 0);
      if (els.adminStatPartialMigrations) els.adminStatPartialMigrations.textContent = String(data.partial_migrations ?? 0);
      if (els.adminStatFailedMigrations) els.adminStatFailedMigrations.textContent = String(data.failed_migrations ?? 0);
      if (els.adminStatTotalValidations) els.adminStatTotalValidations.textContent = String(data.total_validations ?? 0);

      const recent = data.recent_activities || [];
      if (els.adminRecentEmpty) els.adminRecentEmpty.classList.toggle("hidden", recent.length > 0);
      if (els.adminRecentTbody) {
        els.adminRecentTbody.innerHTML = "";
        recent.forEach((item) => {
          const dialects = [item.source_db_type, item.target_db_type].filter(Boolean).join(" → ") || "—";
          const userLabel = item.user_display_name || item.user_email || item.user_id || "System";
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td>${escapeHtml(formatIsoShort(item.created_at))}</td>
            <td>${escapeHtml(userLabel)}</td>
            <td><strong>${escapeHtml(item.event_type)}</strong><br/><span class="muted-small">${escapeHtml(item.action_description)}</span></td>
            <td>${escapeHtml(dialects)}</td>
            <td>${renderAdminStatusBadge(item.status)}</td>
            <td class="num">${escapeHtml(formatDurationMs(item.duration_ms))}</td>
          `;
          els.adminRecentTbody.appendChild(tr);
        });
      }
    } catch (err) {
      setAdminAlert(err.message);
    } finally {
      setAdminLoading(false);
    }
  }

  async function loadAdminUsers() {
    setAdminLoading(true);
    setAdminAlert("");
    try {
      const qs = new URLSearchParams();
      qs.set("page", String(state.adminUsersPage));
      qs.set("page_size", "20");
      if (els.adminUserSearch && els.adminUserSearch.value.trim()) {
        qs.set("search", els.adminUserSearch.value.trim());
      }
      if (els.adminUserRoleFilter && els.adminUserRoleFilter.value) {
        qs.set("role", els.adminUserRoleFilter.value);
      }
      if (els.adminUserStatusFilter && els.adminUserStatusFilter.value) {
        qs.set("status", els.adminUserStatusFilter.value);
      }
      const res = await fetch(`/api/admin/users?${qs.toString()}`);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed to load users.");

      const users = data.users || [];
      state.adminUsersTotalPages = data.total_pages || 1;
      if (els.adminUsersEmpty) els.adminUsersEmpty.classList.toggle("hidden", users.length > 0);
      if (els.adminUsersPageInfo) {
        els.adminUsersPageInfo.textContent = `Page ${data.page || 1} of ${state.adminUsersTotalPages} (${data.total ?? users.length} total)`;
      }
      if (els.btnAdminUsersPrev) els.btnAdminUsersPrev.disabled = (data.page || 1) <= 1;
      if (els.btnAdminUsersNext) els.btnAdminUsersNext.disabled = (data.page || 1) >= state.adminUsersTotalPages;

      if (els.adminUsersTbody) {
        els.adminUsersTbody.innerHTML = "";
        users.forEach((u) => {
          const statusLabel = !u.is_active ? "INACTIVE" : (u.email_verified ? "ACTIVE" : "UNVERIFIED");
          const canToggle =
            state.authUser &&
            u.id !== state.authUser.id &&
            u.role !== "OWNER" &&
            (u.role !== "ADMIN" || isCurrentUserOwner());
          const toggleText = u.is_active ? "Deactivate" : "Activate";
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td><strong>${escapeHtml(u.display_name)}</strong></td>
            <td>${escapeHtml(u.email)}</td>
            <td>${escapeHtml(formatIsoShort(u.created_at))}</td>
            <td><span class="provenance-badge provenance-sub">${escapeHtml(u.role)}</span></td>
            <td>${renderAdminStatusBadge(statusLabel)}</td>
            <td>${escapeHtml(formatIsoShort(u.last_login_at))}</td>
            <td class="num">${escapeHtml(String(u.migration_count ?? 0))}</td>
            <td class="admin-actions-cell">
              <button type="button" class="btn btn-xs btn-outline btn-user-view" data-id="${escapeHtml(u.id)}">View</button>
              <button type="button" class="btn btn-xs btn-outline btn-user-act" data-id="${escapeHtml(u.id)}">Activity</button>
              ${
                canToggle
                  ? `<button type="button" class="btn btn-xs ${u.is_active ? "btn-danger-outline" : "btn-outline"} btn-user-toggle" data-id="${escapeHtml(u.id)}" data-next="${!u.is_active}">${toggleText}</button>`
                  : ""
              }
            </td>
          `;
          els.adminUsersTbody.appendChild(tr);
        });

        els.adminUsersTbody.querySelectorAll(".btn-user-view").forEach((btn) => {
          btn.addEventListener("click", () => inspectAdminUser(btn.getAttribute("data-id")));
        });
        els.adminUsersTbody.querySelectorAll(".btn-user-act").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const uid = btn.getAttribute("data-id") || "";
            if (els.adminActUserId) els.adminActUserId.value = uid;
            state.adminActPage = 1;
            await switchAdminTab("activity");
          });
        });
        els.adminUsersTbody.querySelectorAll(".btn-user-toggle").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const uid = btn.getAttribute("data-id");
            const nextActive = btn.getAttribute("data-next") === "true";
            await toggleAdminUserStatus(uid, nextActive);
          });
        });
      }
    } catch (err) {
      setAdminAlert(err.message);
    } finally {
      setAdminLoading(false);
    }
  }

  async function inspectAdminUser(userId) {
    setAdminLoading(true);
    try {
      const res = await fetch(`/api/admin/users/${encodeURIComponent(userId)}`);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Unable to fetch user details.");
      const u = data.user;
      openAdminDetailModal("User Details", [
        ["Display Name", u.display_name],
        ["Email", u.email],
        ["Role", u.role],
        ["Account Status", u.is_active ? "Active" : "Inactive"],
        ["Email Verified", u.email_verified ? "Verified" : "Unverified"],
        ["Registered", formatIsoShort(u.created_at)],
        ["Last Login", formatIsoShort(u.last_login_at)],
        ["Total Migrations", u.migration_count ?? 0],
      ]);
    } catch (err) {
      setAdminAlert(err.message);
    } finally {
      setAdminLoading(false);
    }
  }

  async function toggleAdminUserStatus(userId, nextActive) {
    const confirmed = await showConfirmModal(
      nextActive ? "Activate User Account?" : "Deactivate User Account?",
      nextActive
        ? "This restores the user's ability to sign in."
        : "This disables login and revokes all active sessions for this user.",
      nextActive ? "Activate" : "Deactivate"
    );
    if (confirmed !== "ok") return;
    setAdminLoading(true);
    try {
      const res = await fetch(`/api/admin/users/${encodeURIComponent(userId)}/status`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_active: nextActive }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Unable to update user status.");
      await loadAdminUsers();
    } catch (err) {
      setAdminAlert(err.message);
    } finally {
      setAdminLoading(false);
    }
  }

  async function loadAdminMigrations() {
    setAdminLoading(true);
    setAdminAlert("");
    try {
      const qs = new URLSearchParams();
      qs.set("page", String(state.adminMigPage));
      qs.set("page_size", "20");
      if (els.adminMigSearch && els.adminMigSearch.value.trim()) qs.set("search", els.adminMigSearch.value.trim());
      if (els.adminMigStatus && els.adminMigStatus.value) qs.set("status", els.adminMigStatus.value);
      if (els.adminMigSrcType && els.adminMigSrcType.value) qs.set("source_db_type", els.adminMigSrcType.value);
      if (els.adminMigTgtType && els.adminMigTgtType.value) qs.set("target_db_type", els.adminMigTgtType.value);
      if (els.adminMigFrom && els.adminMigFrom.value) qs.set("date_from", els.adminMigFrom.value);
      if (els.adminMigTo && els.adminMigTo.value) qs.set("date_to", els.adminMigTo.value);

      const res = await fetch(`/api/admin/migrations?${qs.toString()}`);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed to load migration monitoring data.");

      const items = data.items || [];
      state.adminMigTotalPages = data.total_pages || 1;
      if (els.adminMigEmpty) els.adminMigEmpty.classList.toggle("hidden", items.length > 0);
      if (els.adminMigPageInfo) {
        els.adminMigPageInfo.textContent = `Page ${data.page || 1} of ${state.adminMigTotalPages} (${data.total ?? items.length} total)`;
      }
      if (els.btnAdminMigPrev) els.btnAdminMigPrev.disabled = (data.page || 1) <= 1;
      if (els.btnAdminMigNext) els.btnAdminMigNext.disabled = (data.page || 1) >= state.adminMigTotalPages;

      if (els.adminMigTbody) {
        els.adminMigTbody.innerHTML = "";
        items.forEach((m) => {
          const vs = m.validation_summary;
          const valText = vs
            ? `${vs.correct_tables ?? 0}/${vs.total_tables ?? 0} ok (${vs.success_pct ?? 0}%)`
            : "—";
          const userLabel = m.user_display_name || m.user_email || m.user_id || "Anonymous";
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td>${escapeHtml(formatIsoShort(m.created_at))}</td>
            <td>${escapeHtml(userLabel)}</td>
            <td>${escapeHtml(m.source_db_type || "—")} → ${escapeHtml(m.target_db_type || "—")}</td>
            <td>${renderAdminStatusBadge(m.status)}</td>
            <td class="num">${escapeHtml(m.tables_processed ?? "—")}</td>
            <td class="num">${escapeHtml(m.rows_processed ?? "—")}</td>
            <td class="num">${escapeHtml(formatDurationMs(m.duration_ms))}</td>
            <td>${escapeHtml(valText)}</td>
            <td><button type="button" class="btn btn-xs btn-outline btn-mig-inspect" data-id="${escapeHtml(m.id)}">Inspect</button></td>
          `;
          els.adminMigTbody.appendChild(tr);
        });
        els.adminMigTbody.querySelectorAll(".btn-mig-inspect").forEach((btn) => {
          btn.addEventListener("click", () => inspectAdminMigration(btn.getAttribute("data-id")));
        });
      }
    } catch (err) {
      setAdminAlert(err.message);
    } finally {
      setAdminLoading(false);
    }
  }

  async function inspectAdminMigration(migId) {
    setAdminLoading(true);
    try {
      const res = await fetch(`/api/admin/migrations/${encodeURIComponent(migId)}`);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Unable to fetch migration detail.");
      const m = data.migration;
      openAdminDetailModal(
        "Migration Run Details (Sanitized)",
        [
          ["User", m.user_email || m.user_display_name || m.user_id || "Anonymous"],
          ["Dialects", `${m.source_db_type || "—"} → ${m.target_db_type || "—"}`],
          ["Status", m.status],
          ["Tables Processed", m.tables_processed],
          ["Rows Processed", m.rows_processed],
          ["Duration", formatDurationMs(m.duration_ms)],
          ["Started", formatIsoShort(m.started_at || m.created_at)],
          ["Error Summary", m.error_summary || "None"],
        ],
        { validation_summary: m.validation_summary, details: m.details }
      );
    } catch (err) {
      setAdminAlert(err.message);
    } finally {
      setAdminLoading(false);
    }
  }

  async function loadAdminActivities() {
    setAdminLoading(true);
    setAdminAlert("");
    try {
      const qs = new URLSearchParams();
      qs.set("page", String(state.adminActPage));
      qs.set("page_size", "20");
      if (els.adminActSearch && els.adminActSearch.value.trim()) qs.set("search", els.adminActSearch.value.trim());
      if (els.adminActUserId && els.adminActUserId.value.trim()) qs.set("user_id", els.adminActUserId.value.trim());
      if (els.adminActType && els.adminActType.value) qs.set("event_type", els.adminActType.value);
      if (els.adminActStatus && els.adminActStatus.value) qs.set("status", els.adminActStatus.value);
      if (els.adminActFrom && els.adminActFrom.value) qs.set("date_from", els.adminActFrom.value);
      if (els.adminActTo && els.adminActTo.value) qs.set("date_to", els.adminActTo.value);

      const res = await fetch(`/api/admin/activity?${qs.toString()}`);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed to load activity logs.");

      const items = data.items || [];
      state.adminActTotalPages = data.total_pages || 1;
      if (els.adminActEmpty) els.adminActEmpty.classList.toggle("hidden", items.length > 0);
      if (els.adminActPageInfo) {
        els.adminActPageInfo.textContent = `Page ${data.page || 1} of ${state.adminActTotalPages} (${data.total ?? items.length} total)`;
      }
      if (els.btnAdminActPrev) els.btnAdminActPrev.disabled = (data.page || 1) <= 1;
      if (els.btnAdminActNext) els.btnAdminActNext.disabled = (data.page || 1) >= state.adminActTotalPages;

      if (els.adminActTbody) {
        els.adminActTbody.innerHTML = "";
        items.forEach((a) => {
          const dialects = [a.source_db_type, a.target_db_type].filter(Boolean).join(" → ") || "—";
          const userLabel = a.user_display_name || a.user_email || a.user_id || "System";
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td>${escapeHtml(formatIsoShort(a.created_at))}</td>
            <td>${escapeHtml(userLabel)}</td>
            <td><code>${escapeHtml(a.event_type)}</code></td>
            <td>${escapeHtml(a.action_description)}</td>
            <td>${escapeHtml(dialects)}</td>
            <td>${renderAdminStatusBadge(a.status)}</td>
            <td class="num">${escapeHtml(formatDurationMs(a.duration_ms))}</td>
            <td><button type="button" class="btn btn-xs btn-outline btn-act-inspect" data-id="${escapeHtml(a.id)}">Inspect</button></td>
          `;
          els.adminActTbody.appendChild(tr);
        });
        els.adminActTbody.querySelectorAll(".btn-act-inspect").forEach((btn) => {
          btn.addEventListener("click", () => inspectAdminActivity(btn.getAttribute("data-id")));
        });
      }
    } catch (err) {
      setAdminAlert(err.message);
    } finally {
      setAdminLoading(false);
    }
  }

  async function inspectAdminActivity(activityId) {
    setAdminLoading(true);
    try {
      const res = await fetch(`/api/admin/activity/${encodeURIComponent(activityId)}`);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Unable to fetch activity detail.");
      const a = data.activity;
      openAdminDetailModal(
        "Activity Record Details",
        [
          ["Activity ID", a.id],
          ["User", a.user_email || a.user_display_name || a.user_id || "System"],
          ["Event Type", a.event_type],
          ["Status", a.status],
          ["Description", a.action_description],
          ["Dialects", [a.source_db_type, a.target_db_type].filter(Boolean).join(" → ") || "—"],
          ["Duration", formatDurationMs(a.duration_ms)],
          ["Error Summary", a.error_summary || "None"],
        ],
        { validation_summary: a.validation_summary, details: a.details }
      );
    } catch (err) {
      setAdminAlert(err.message);
    } finally {
      setAdminLoading(false);
    }
  }

  async function loadOwnerAdmins() {
    if (!isCurrentUserOwner()) return;
    setAdminLoading(true);
    setAdminAlert("");
    setAuthFeedback(els.adminAdminsFeedback, "");
    try {
      const [adminsRes, usersRes] = await Promise.all([
        fetch("/api/owner/admins"),
        fetch("/api/admin/users?role=USER&status=active&page_size=100"),
      ]);
      const adminsData = await adminsRes.json().catch(() => ({}));
      if (!adminsRes.ok) throw new Error(adminsData.detail || "Failed to load administrators.");
      const usersData = await usersRes.json().catch(() => ({}));

      const admins = adminsData.admins || [];
      if (els.adminAdminsEmpty) els.adminAdminsEmpty.classList.toggle("hidden", admins.length > 0);
      if (els.adminAdminsTbody) {
        els.adminAdminsTbody.innerHTML = "";
        admins.forEach((a) => {
          const isOwner = a.role === "OWNER";
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td><strong>${escapeHtml(a.display_name)}</strong></td>
            <td>${escapeHtml(a.email)}</td>
            <td><span class="provenance-badge ${isOwner ? "provenance-created" : "provenance-sub"}">${escapeHtml(a.role)}</span></td>
            <td>${renderAdminStatusBadge(a.is_active ? "ACTIVE" : "INACTIVE")}</td>
            <td>
              ${
                isOwner
                  ? '<span class="muted-small">Designated Owner</span>'
                  : `<button type="button" class="btn btn-xs btn-danger-outline btn-remove-admin" data-id="${escapeHtml(a.id)}" data-email="${escapeHtml(a.email)}">Remove Admin</button>`
              }
            </td>
          `;
          els.adminAdminsTbody.appendChild(tr);
        });
        els.adminAdminsTbody.querySelectorAll(".btn-remove-admin").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const uid = btn.getAttribute("data-id");
            const email = btn.getAttribute("data-email");
            const c = await showConfirmModal(
              "Remove Administrator Privileges?",
              `Revert ${email} from ADMIN back to USER?`,
              "Remove Admin"
            );
            if (c !== "ok") return;
            const res = await fetch(`/api/owner/admins/${encodeURIComponent(uid)}`, { method: "DELETE" });
            const d = await res.json().catch(() => ({}));
            if (!res.ok) {
              setAuthFeedback(els.adminAdminsFeedback, d.detail || "Could not remove admin.", false);
              return;
            }
            setAuthFeedback(els.adminAdminsFeedback, `Removed ADMIN role from ${email}.`, true);
            await loadOwnerAdmins();
          });
        });
      }

      if (els.adminAppointUserSelect) {
        els.adminAppointUserSelect.innerHTML = '<option value="">Select verified user...</option>';
        (usersData.users || [])
          .filter((u) => u.email_verified && u.role === "USER")
          .forEach((u) => {
            const opt = document.createElement("option");
            opt.value = u.id;
            opt.textContent = `${u.display_name} (${u.email})`;
            els.adminAppointUserSelect.appendChild(opt);
          });
      }
    } catch (err) {
      setAdminAlert(err.message);
    } finally {
      setAdminLoading(false);
    }
  }

  function scheduleAdminFilter(fn) {
    if (state.adminFilterTimer) clearTimeout(state.adminFilterTimer);
    state.adminFilterTimer = setTimeout(fn, 220);
  }

  function initAdminControls() {
    [
      els.adminNavOverview,
      els.adminNavUsers,
      els.adminNavMigrations,
      els.adminNavActivity,
      els.adminNavAdmins,
    ]
      .filter(Boolean)
      .forEach((btn) => {
        btn.addEventListener("click", () => switchAdminTab(btn.getAttribute("data-admin-tab")));
      });

    if (els.btnAdminBack) els.btnAdminBack.addEventListener("click", switchToLanding);
    if (els.btnAdminRefresh) els.btnAdminRefresh.addEventListener("click", () => switchAdminTab(state.adminTab));
    if (els.btnOverviewViewAllAct) els.btnOverviewViewAllAct.addEventListener("click", () => switchAdminTab("activity"));
    if (els.btnAdminDetailClose && els.adminDetailModal) {
      els.btnAdminDetailClose.addEventListener("click", () => els.adminDetailModal.classList.add("hidden"));
    }

    // Users filters & pagination
    if (els.adminUserSearch) {
      els.adminUserSearch.addEventListener("input", () => {
        state.adminUsersPage = 1;
        scheduleAdminFilter(loadAdminUsers);
      });
    }
    [els.adminUserRoleFilter, els.adminUserStatusFilter].filter(Boolean).forEach((el) => {
      el.addEventListener("change", () => {
        state.adminUsersPage = 1;
        loadAdminUsers();
      });
    });
    if (els.btnAdminUsersReset) {
      els.btnAdminUsersReset.addEventListener("click", () => {
        if (els.adminUserSearch) els.adminUserSearch.value = "";
        if (els.adminUserRoleFilter) els.adminUserRoleFilter.value = "";
        if (els.adminUserStatusFilter) els.adminUserStatusFilter.value = "";
        state.adminUsersPage = 1;
        loadAdminUsers();
      });
    }
    if (els.btnAdminUsersPrev) {
      els.btnAdminUsersPrev.addEventListener("click", () => {
        if (state.adminUsersPage > 1) {
          state.adminUsersPage -= 1;
          loadAdminUsers();
        }
      });
    }
    if (els.btnAdminUsersNext) {
      els.btnAdminUsersNext.addEventListener("click", () => {
        if (state.adminUsersPage < state.adminUsersTotalPages) {
          state.adminUsersPage += 1;
          loadAdminUsers();
        }
      });
    }

    // Migrations filters & pagination
    if (els.adminMigSearch) {
      els.adminMigSearch.addEventListener("input", () => {
        state.adminMigPage = 1;
        scheduleAdminFilter(loadAdminMigrations);
      });
    }
    [els.adminMigStatus, els.adminMigSrcType, els.adminMigTgtType, els.adminMigFrom, els.adminMigTo]
      .filter(Boolean)
      .forEach((el) => {
        el.addEventListener("change", () => {
          state.adminMigPage = 1;
          loadAdminMigrations();
        });
      });
    if (els.btnAdminMigReset) {
      els.btnAdminMigReset.addEventListener("click", () => {
        if (els.adminMigSearch) els.adminMigSearch.value = "";
        if (els.adminMigStatus) els.adminMigStatus.value = "";
        if (els.adminMigSrcType) els.adminMigSrcType.value = "";
        if (els.adminMigTgtType) els.adminMigTgtType.value = "";
        if (els.adminMigFrom) els.adminMigFrom.value = "";
        if (els.adminMigTo) els.adminMigTo.value = "";
        state.adminMigPage = 1;
        loadAdminMigrations();
      });
    }
    if (els.btnAdminMigPrev) {
      els.btnAdminMigPrev.addEventListener("click", () => {
        if (state.adminMigPage > 1) {
          state.adminMigPage -= 1;
          loadAdminMigrations();
        }
      });
    }
    if (els.btnAdminMigNext) {
      els.btnAdminMigNext.addEventListener("click", () => {
        if (state.adminMigPage < state.adminMigTotalPages) {
          state.adminMigPage += 1;
          loadAdminMigrations();
        }
      });
    }

    // Activity filters & pagination
    if (els.adminActSearch) {
      els.adminActSearch.addEventListener("input", () => {
        state.adminActPage = 1;
        scheduleAdminFilter(loadAdminActivities);
      });
    }
    if (els.adminActUserId) {
      els.adminActUserId.addEventListener("input", () => {
        state.adminActPage = 1;
        scheduleAdminFilter(loadAdminActivities);
      });
    }
    [els.adminActType, els.adminActStatus, els.adminActFrom, els.adminActTo]
      .filter(Boolean)
      .forEach((el) => {
        el.addEventListener("change", () => {
          state.adminActPage = 1;
          loadAdminActivities();
        });
      });
    if (els.btnAdminActReset) {
      els.btnAdminActReset.addEventListener("click", () => {
        if (els.adminActSearch) els.adminActSearch.value = "";
        if (els.adminActUserId) els.adminActUserId.value = "";
        if (els.adminActType) els.adminActType.value = "";
        if (els.adminActStatus) els.adminActStatus.value = "";
        if (els.adminActFrom) els.adminActFrom.value = "";
        if (els.adminActTo) els.adminActTo.value = "";
        state.adminActPage = 1;
        loadAdminActivities();
      });
    }
    if (els.btnAdminActPrev) {
      els.btnAdminActPrev.addEventListener("click", () => {
        if (state.adminActPage > 1) {
          state.adminActPage -= 1;
          loadAdminActivities();
        }
      });
    }
    if (els.btnAdminActNext) {
      els.btnAdminActNext.addEventListener("click", () => {
        if (state.adminActPage < state.adminActTotalPages) {
          state.adminActPage += 1;
          loadAdminActivities();
        }
      });
    }

    // OWNER Appoint Admin
    if (els.btnAdminAppoint) {
      els.btnAdminAppoint.addEventListener("click", async () => {
        const uid = els.adminAppointUserSelect ? els.adminAppointUserSelect.value : "";
        if (!uid) {
          setAuthFeedback(els.adminAdminsFeedback, "Select a verified user first.", false);
          return;
        }
        const res = await fetch(`/api/owner/admins/${encodeURIComponent(uid)}`, { method: "POST" });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          setAuthFeedback(els.adminAdminsFeedback, data.detail || "Could not appoint administrator.", false);
          return;
        }
        setAuthFeedback(els.adminAdminsFeedback, `Appointed ${data.user.email} as ADMIN.`, true);
        await loadOwnerAdmins();
      });
    }
  }

  // ---------------------------------------------------------------------------
  // Phase 7: User Dashboard UI (Authenticated Users — Personal Data Only)
  // ---------------------------------------------------------------------------

  function setUserLoading(loading) {
    if (els.userLoading) {
      els.userLoading.classList.toggle("hidden", !loading);
    }
  }

  function setUserAlert(msg) {
    if (!els.userAlert) return;
    if (!msg) {
      els.userAlert.classList.add("hidden");
      els.userAlert.textContent = "";
      return;
    }
    els.userAlert.textContent = msg;
    els.userAlert.classList.remove("hidden");
  }

  function renderMigrationStatusLabel(statusRaw) {
    const s = String(statusRaw || "").toUpperCase();
    const map = {
      SUCCESS: "Completed",
      PARTIAL: "Partial",
      FAILED: "Failed",
      RUNNING: "Running",
      INTERRUPTED: "Interrupted",
    };
    const cls =
      s === "SUCCESS"
        ? "badge-correct"
        : s === "FAILED"
        ? "badge-failed"
        : "badge-partial";
    return `<span class="status-pill ${cls}">${escapeHtml(map[s] || s)}</span>`;
  }

  async function showUserDashboard(tab = "overview") {
    if (!state.authUser) {
      showAuthView("login");
      return;
    }
    stopPolling();
    setBusy(false);
    state.mode = null;
    state.activeAuthView = "dashboard";
    if (els.authModeGateAlert) els.authModeGateAlert.classList.add("hidden");
    if (els.authViewsShell) els.authViewsShell.classList.add("hidden");
    if (els.adminView) els.adminView.classList.add("hidden");
    els.landingView.classList.add("hidden");
    els.workspaceView.classList.add("hidden");
    if (els.userMenuDropdown) {
      els.userMenuDropdown.classList.add("hidden");
      if (els.btnUserMenu) els.btnUserMenu.setAttribute("aria-expanded", "false");
    }
    if (els.userView) els.userView.classList.remove("hidden");
    if (els.userSidebarEmail) els.userSidebarEmail.textContent = state.authUser.email || "";
    if (els.userRoleBadge) els.userRoleBadge.textContent = state.authUser.role || "USER";
    updateHeaderState();
    await switchUserTab(tab);
  }

  async function switchUserTab(tabName) {
    const targetTab = tabName || "overview";
    state.userTab = targetTab;
    setUserAlert("");

    const navButtons = [
      els.userNavOverview,
      els.userNavProfile,
      els.userNavMigrations,
      els.userNavValidation,
      els.userNavActivity,
    ].filter(Boolean);
    navButtons.forEach((btn) => {
      const isMatch = btn.getAttribute("data-user-tab") === targetTab;
      btn.classList.toggle("active", isMatch);
      if (isMatch) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });

    const panelMap = {
      overview: els.userPanelOverview,
      profile: els.userPanelProfile,
      migrations: els.userPanelMigrations,
      validation: els.userPanelValidation,
      activity: els.userPanelActivity,
    };
    Object.entries(panelMap).forEach(([key, sec]) => {
      if (sec) sec.classList.toggle("hidden", key !== targetTab);
    });

    if (targetTab === "overview") await loadUserOverview();
    else if (targetTab === "profile") await loadUserProfile();
    else if (targetTab === "migrations") await loadUserMigrations();
    else if (targetTab === "validation") await loadUserValidationTab(state.userSelectedMigId);
    else if (targetTab === "activity") await loadUserActivities();
  }

  async function loadUserOverview() {
    setUserLoading(true);
    setUserAlert("");
    try {
      const res = await fetch("/api/user/dashboard");
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed to load dashboard overview.");
      const s = data.summary || {};
      if (els.userStatTotalMigrations) els.userStatTotalMigrations.textContent = String(s.total_migrations ?? 0);
      if (els.userStatSuccessMigrations) els.userStatSuccessMigrations.textContent = String(s.successful_migrations ?? 0);
      if (els.userStatFailedMigrations) els.userStatFailedMigrations.textContent = String(s.failed_migrations ?? 0);
      if (els.userStatTablesProcessed) els.userStatTablesProcessed.textContent = String(s.total_tables_processed ?? 0);

      const recentMigs = data.recent_migrations || [];
      if (els.userRecentMigsEmpty) els.userRecentMigsEmpty.classList.toggle("hidden", recentMigs.length > 0);
      if (els.userRecentMigsTbody) {
        els.userRecentMigsTbody.innerHTML = "";
        recentMigs.forEach((m) => {
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td>${escapeHtml(m.source_db_type)} → ${escapeHtml(m.target_db_type)}</td>
            <td>${escapeHtml(formatIsoShort(m.started_at))}</td>
            <td>${renderMigrationStatusLabel(m.status)}</td>
            <td class="num">${escapeHtml(String(m.total_tables ?? 0))}</td>
            <td class="num">${escapeHtml(formatDurationMs(m.duration_ms))}</td>
            <td><button type="button" class="btn btn-xs btn-outline btn-user-mig-val" data-id="${escapeHtml(m.id)}">Validation</button></td>
          `;
          els.userRecentMigsTbody.appendChild(tr);
        });
        els.userRecentMigsTbody.querySelectorAll(".btn-user-mig-val").forEach((btn) => {
          btn.addEventListener("click", async () => {
            state.userSelectedMigId = btn.getAttribute("data-id") || "";
            await switchUserTab("validation");
          });
        });
      }

      const recentActs = data.recent_activities || [];
      if (els.userRecentActEmpty) els.userRecentActEmpty.classList.toggle("hidden", recentActs.length > 0);
      if (els.userRecentActTbody) {
        els.userRecentActTbody.innerHTML = "";
        recentActs.forEach((a) => {
          const dialects = [a.source_db_type, a.target_db_type].filter(Boolean).join(" → ") || "—";
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td>${escapeHtml(formatIsoShort(a.created_at))}</td>
            <td><code>${escapeHtml(a.event_type)}</code><br/><span class="muted-small">${escapeHtml(a.action_description)}</span></td>
            <td>${escapeHtml(dialects)}</td>
            <td>${renderAdminStatusBadge(a.status)}</td>
            <td class="num">${escapeHtml(formatDurationMs(a.duration_ms))}</td>
          `;
          els.userRecentActTbody.appendChild(tr);
        });
      }
    } catch (err) {
      setUserAlert(err.message);
    } finally {
      setUserLoading(false);
    }
  }

  async function loadUserProfile() {
    setUserLoading(true);
    setUserAlert("");
    setAuthFeedback(els.userDashProfileFeedback, "");
    try {
      const res = await fetch("/api/user/profile");
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed to load profile.");
      const p = data.profile || {};
      if (els.userProfName) els.userProfName.textContent = p.display_name || "—";
      if (els.userProfEmail) els.userProfEmail.textContent = p.email || "—";
      if (els.userProfRole) els.userProfRole.textContent = p.role || "USER";
      if (els.userProfStatus) els.userProfStatus.textContent = p.is_active ? "Active" : "Inactive";
      if (els.userProfCreated) els.userProfCreated.textContent = formatIsoShort(p.created_at);
      if (els.userDashDisplayName) els.userDashDisplayName.value = p.display_name || "";
    } catch (err) {
      setUserAlert(err.message);
    } finally {
      setUserLoading(false);
    }
  }

  async function loadUserMigrations() {
    setUserLoading(true);
    setUserAlert("");
    try {
      const qs = new URLSearchParams();
      qs.set("page", String(state.userMigPage));
      qs.set("page_size", "20");
      if (els.userMigSearch && els.userMigSearch.value.trim()) qs.set("search", els.userMigSearch.value.trim());
      if (els.userMigStatus && els.userMigStatus.value) qs.set("status", els.userMigStatus.value);
      if (els.userMigSort && els.userMigSort.value) qs.set("sort", els.userMigSort.value);

      const res = await fetch(`/api/user/migrations?${qs.toString()}`);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed to load migration history.");

      const rows = data.migrations || [];
      state.userMigTotalPages = data.total_pages || 1;
      if (els.userMigEmpty) els.userMigEmpty.classList.toggle("hidden", rows.length > 0);
      if (els.userMigPageInfo) {
        els.userMigPageInfo.textContent = `Page ${data.page || 1} of ${state.userMigTotalPages} (${data.total ?? rows.length} total)`;
      }
      if (els.btnUserMigPrev) els.btnUserMigPrev.disabled = (data.page || 1) <= 1;
      if (els.btnUserMigNext) els.btnUserMigNext.disabled = (data.page || 1) >= state.userMigTotalPages;

      if (els.userMigTbody) {
        els.userMigTbody.innerHTML = "";
        rows.forEach((m) => {
          const shortId = String(m.id || "").slice(0, 8);
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td title="${escapeHtml(m.id)}"><code>${escapeHtml(shortId)}</code></td>
            <td>${escapeHtml(m.source_db_type)} → ${escapeHtml(m.target_db_type)}</td>
            <td>${escapeHtml(formatIsoShort(m.started_at))}</td>
            <td>${renderMigrationStatusLabel(m.status)}</td>
            <td class="num">${escapeHtml(formatDurationMs(m.duration_ms))}</td>
            <td class="num">${escapeHtml(String(m.total_tables ?? 0))}</td>
            <td class="num">${escapeHtml(String(m.rows_processed ?? 0))}</td>
            <td>${renderAdminStatusBadge(m.validation_status || m.status)}</td>
            <td><button type="button" class="btn btn-xs btn-outline btn-user-mig-inspect" data-id="${escapeHtml(m.id)}">Details</button></td>
          `;
          els.userMigTbody.appendChild(tr);
        });
        els.userMigTbody.querySelectorAll(".btn-user-mig-inspect").forEach((btn) => {
          btn.addEventListener("click", async () => {
            state.userSelectedMigId = btn.getAttribute("data-id") || "";
            await switchUserTab("validation");
          });
        });
      }
    } catch (err) {
      setUserAlert(err.message);
    } finally {
      setUserLoading(false);
    }
  }

  async function loadUserValidationTab(preselectId = "") {
    setUserLoading(true);
    setUserAlert("");
    try {
      const listRes = await fetch("/api/user/migrations?page=1&page_size=50&sort=desc");
      const listData = await listRes.json().catch(() => ({}));
      if (!listRes.ok) throw new Error(listData.detail || "Unable to load migrations.");

      const migrations = listData.migrations || [];
      if (els.userValMigSelect) {
        els.userValMigSelect.innerHTML = '<option value="">Select a migration run...</option>';
        migrations.forEach((m) => {
          const opt = document.createElement("option");
          opt.value = m.id;
          opt.textContent = `${m.source_db_type} → ${m.target_db_type} (${m.status}) — ${formatIsoShort(m.started_at)}`;
          els.userValMigSelect.appendChild(opt);
        });
        const chosen = preselectId || (migrations[0] ? migrations[0].id : "");
        els.userValMigSelect.value = chosen;
        state.userSelectedMigId = chosen;
      }

      if (!state.userSelectedMigId) {
        if (els.userValEmpty) els.userValEmpty.classList.remove("hidden");
        if (els.userValContent) els.userValContent.classList.add("hidden");
        return;
      }

      const valRes = await fetch(`/api/user/migrations/${encodeURIComponent(state.userSelectedMigId)}/validation`);
      const valData = await valRes.json().catch(() => ({}));
      if (!valRes.ok) throw new Error(valData.detail || "Failed to load validation details.");

      const v = valData.validation || {};
      if (els.userValEmpty) els.userValEmpty.classList.add("hidden");
      if (els.userValContent) els.userValContent.classList.remove("hidden");
      if (els.userValOverall) els.userValOverall.textContent = String(v.overall_status || "—");
      if (els.userValCorrect) els.userValCorrect.textContent = String(v.correct_tables ?? 0);
      if (els.userValPartial) els.userValPartial.textContent = String(v.partial_tables ?? 0);
      if (els.userValFailed) els.userValFailed.textContent = String(v.failed_tables ?? 0);
      if (els.userValPct) els.userValPct.textContent = `${v.success_pct ?? 0}%`;

      const tables = v.tables || [];
      if (els.userValTablesEmpty) els.userValTablesEmpty.classList.toggle("hidden", tables.length > 0);
      if (els.userValTbody) {
        els.userValTbody.innerHTML = "";
        tables.forEach((t) => {
          const schemaNote = [t.schema_status, t.type_compatibility].filter(Boolean).join(" · ") || "—";
          const errNote = [t.mismatch_summary, t.error_summary].filter(Boolean).join(" — ") || "None";
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td><strong>${escapeHtml(t.table_name)}</strong></td>
            <td>${renderAdminStatusBadge(t.status)}</td>
            <td class="num">${escapeHtml(t.source_rows ?? "—")}</td>
            <td class="num">${escapeHtml(t.target_rows ?? "—")}</td>
            <td>${escapeHtml(schemaNote)}</td>
            <td>${escapeHtml(errNote)}</td>
          `;
          els.userValTbody.appendChild(tr);
        });
      }
    } catch (err) {
      setUserAlert(err.message);
    } finally {
      setUserLoading(false);
    }
  }

  async function loadUserActivities() {
    setUserLoading(true);
    setUserAlert("");
    try {
      const qs = new URLSearchParams();
      qs.set("page", String(state.userActPage));
      qs.set("page_size", "20");
      if (els.userActCategory && els.userActCategory.value) qs.set("category", els.userActCategory.value);
      if (els.userActSearch && els.userActSearch.value.trim()) qs.set("search", els.userActSearch.value.trim());
      if (els.userActStatus && els.userActStatus.value) qs.set("status", els.userActStatus.value);
      if (els.userActFrom && els.userActFrom.value) qs.set("date_from", els.userActFrom.value);
      if (els.userActTo && els.userActTo.value) qs.set("date_to", els.userActTo.value);

      const res = await fetch(`/api/user/activity?${qs.toString()}`);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed to load database operations.");

      const items = data.items || [];
      state.userActTotalPages = data.total_pages || 1;
      if (els.userActEmpty) els.userActEmpty.classList.toggle("hidden", items.length > 0);
      if (els.userActPageInfo) {
        els.userActPageInfo.textContent = `Page ${data.page || 1} of ${state.userActTotalPages} (${data.total ?? items.length} total)`;
      }
      if (els.btnUserActPrev) els.btnUserActPrev.disabled = (data.page || 1) <= 1;
      if (els.btnUserActNext) els.btnUserActNext.disabled = (data.page || 1) >= state.userActTotalPages;

      if (els.userActTbody) {
        els.userActTbody.innerHTML = "";
        items.forEach((a) => {
          const dialects = [a.source_db_type, a.target_db_type].filter(Boolean).join(" → ") || "—";
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td>${escapeHtml(formatIsoShort(a.created_at))}</td>
            <td><code>${escapeHtml(a.event_type)}</code></td>
            <td>${escapeHtml(a.action_description)}</td>
            <td>${escapeHtml(dialects)}</td>
            <td>${renderAdminStatusBadge(a.status)}</td>
            <td class="num">${escapeHtml(formatDurationMs(a.duration_ms))}</td>
            <td>${escapeHtml(a.error_summary || "—")}</td>
          `;
          els.userActTbody.appendChild(tr);
        });
      }
    } catch (err) {
      setUserAlert(err.message);
    } finally {
      setUserLoading(false);
    }
  }

  function scheduleUserFilter(fn) {
    if (state.userFilterTimer) clearTimeout(state.userFilterTimer);
    state.userFilterTimer = setTimeout(fn, 220);
  }

  function initUserDashboardControls() {
    [
      els.userNavOverview,
      els.userNavProfile,
      els.userNavMigrations,
      els.userNavValidation,
      els.userNavActivity,
    ]
      .filter(Boolean)
      .forEach((btn) => {
        btn.addEventListener("click", () => switchUserTab(btn.getAttribute("data-user-tab")));
      });

    if (els.btnUserBack) els.btnUserBack.addEventListener("click", switchToLanding);
    if (els.btnUserRefresh) els.btnUserRefresh.addEventListener("click", () => switchUserTab(state.userTab));
    if (els.btnUserGotoMigrations) els.btnUserGotoMigrations.addEventListener("click", () => switchUserTab("migrations"));
    if (els.btnUserGotoActivity) els.btnUserGotoActivity.addEventListener("click", () => switchUserTab("activity"));
    if (els.btnUserOpenSecurity) els.btnUserOpenSecurity.addEventListener("click", () => showAuthView("profile"));

    if (els.formUserDashProfile) {
      els.formUserDashProfile.addEventListener("submit", async (e) => {
        e.preventDefault();
        setAuthFeedback(els.userDashProfileFeedback, "");
        try {
          const res = await fetch("/api/user/profile", {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              display_name: (els.userDashDisplayName.value || "").trim(),
            }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            setAuthFeedback(els.userDashProfileFeedback, data.detail || "Could not update profile.", false);
            return;
          }
          if (data.profile) {
            state.authUser = { ...state.authUser, ...data.profile };
          }
          updateAuthNav();
          await loadUserProfile();
          setAuthFeedback(els.userDashProfileFeedback, data.message || "Profile updated.", true);
        } catch (_err) {
          setAuthFeedback(els.userDashProfileFeedback, "Unable to update profile right now.", false);
        }
      });
    }

    // Migrations filters & pagination
    if (els.userMigSearch) {
      els.userMigSearch.addEventListener("input", () => {
        state.userMigPage = 1;
        scheduleUserFilter(loadUserMigrations);
      });
    }
    [els.userMigStatus, els.userMigSort].filter(Boolean).forEach((el) => {
      el.addEventListener("change", () => {
        state.userMigPage = 1;
        loadUserMigrations();
      });
    });
    if (els.btnUserMigReset) {
      els.btnUserMigReset.addEventListener("click", () => {
        if (els.userMigSearch) els.userMigSearch.value = "";
        if (els.userMigStatus) els.userMigStatus.value = "";
        if (els.userMigSort) els.userMigSort.value = "desc";
        state.userMigPage = 1;
        loadUserMigrations();
      });
    }
    if (els.btnUserMigPrev) {
      els.btnUserMigPrev.addEventListener("click", () => {
        if (state.userMigPage > 1) {
          state.userMigPage -= 1;
          loadUserMigrations();
        }
      });
    }
    if (els.btnUserMigNext) {
      els.btnUserMigNext.addEventListener("click", () => {
        if (state.userMigPage < state.userMigTotalPages) {
          state.userMigPage += 1;
          loadUserMigrations();
        }
      });
    }

    if (els.btnUserValLoad) {
      els.btnUserValLoad.addEventListener("click", () => {
        const chosen = els.userValMigSelect ? els.userValMigSelect.value : "";
        loadUserValidationTab(chosen);
      });
    }
    if (els.userValMigSelect) {
      els.userValMigSelect.addEventListener("change", () => {
        loadUserValidationTab(els.userValMigSelect.value);
      });
    }

    // Activity filters & pagination
    if (els.userActSearch) {
      els.userActSearch.addEventListener("input", () => {
        state.userActPage = 1;
        scheduleUserFilter(loadUserActivities);
      });
    }
    [els.userActCategory, els.userActStatus, els.userActFrom, els.userActTo]
      .filter(Boolean)
      .forEach((el) => {
        el.addEventListener("change", () => {
          state.userActPage = 1;
          loadUserActivities();
        });
      });
    if (els.btnUserActReset) {
      els.btnUserActReset.addEventListener("click", () => {
        if (els.userActSearch) els.userActSearch.value = "";
        if (els.userActCategory) els.userActCategory.value = "database";
        if (els.userActStatus) els.userActStatus.value = "";
        if (els.userActFrom) els.userActFrom.value = "";
        if (els.userActTo) els.userActTo.value = "";
        state.userActPage = 1;
        loadUserActivities();
      });
    }
    if (els.btnUserActPrev) {
      els.btnUserActPrev.addEventListener("click", () => {
        if (state.userActPage > 1) {
          state.userActPage -= 1;
          loadUserActivities();
        }
      });
    }
    if (els.btnUserActNext) {
      els.btnUserActNext.addEventListener("click", () => {
        if (state.userActPage < state.userActTotalPages) {
          state.userActPage += 1;
          loadUserActivities();
        }
      });
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
