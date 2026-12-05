"""Streamlit dashboard for Database Migration & Validation."""

from __future__ import annotations

import json
import logging
import os
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from adapters import get_adapter, get_supported_databases
from adapters.base import ConnectionConfig
from migrate import MigrationEngine, TableMigrationResult
from sample_provisioner import (
    DEFAULT_SAMPLE_DB_NAME,
    DEFAULT_TARGET_DB_NAME,
    DEMO_DIR_NAME,
    DEMO_FAILED_EXPLANATION,
    build_manual_check_info,
    compute_extra_target_tables,
    drop_demo_database,
    generate_sample_data_sql,
    inspect_database_tables,
    normalize_validation_results,
    provision_sample_database,
    reset_demo_directory,
    run_demo_flow,
    run_read_only_validation,
    sanitize_secret,
)
from validate import (
    STATUS_CORRECT,
    STATUS_FAILED,
    STATUS_PARTIAL,
    MigrationValidator,
    TableValidationResult,
)

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)

PLACEHOLDER_DB_TYPE = "Select database type"

DEFAULT_PORTS: dict[str, int] = {
    "mysql": 3306,
    "postgres": 5432,
    "mssql": 1433,
    "oracle": 1521,
}


def _init_session_state() -> None:
    defaults: dict[str, Any] = {
        "app_mode": None,  # None (landing) | "demo" | "mode1" | "mode2"
        "trigger_demo": False,
        "migration_results": [],
        "validation_results": [],
        "extra_target_tables": [],
        "available_tables": [],
        "run_mode": None,  # "migrated_and_validated" | "validated_only"
        "run_id": None,
        "generated_at": None,
        "is_demo": False,
        "last_source_cfg": None,
        "last_target_cfg": None,
        "source_tested_ok": False,
        "target_tested_ok": False,
        "source_test_msg": None,
        "target_test_msg": None,
        "source_tested_snapshot": None,
        "target_tested_snapshot": None,
        "created_demo_databases": [],
        "mode2_status": None,
        "mode2_srv_status": None,
        "mode2_tgt_status": None,
        "pending_mode2_action": None,
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def _clear_results_state() -> None:
    st.session_state.migration_results = []
    st.session_state.validation_results = []
    st.session_state.extra_target_tables = []
    st.session_state.run_mode = None
    st.session_state.run_id = None
    st.session_state.generated_at = None
    st.session_state.is_demo = False


def _reset_connection_fields(prefix: str) -> None:
    st.session_state[f"{prefix}_db_type"] = PLACEHOLDER_DB_TYPE
    st.session_state[f"{prefix}_prev_db_type"] = PLACEHOLDER_DB_TYPE
    st.session_state[f"{prefix}_database_sqlite"] = ""
    st.session_state[f"{prefix}_host"] = ""
    st.session_state[f"{prefix}_port"] = ""
    st.session_state[f"{prefix}_user"] = ""
    st.session_state[f"{prefix}_password"] = ""
    st.session_state[f"{prefix}_database"] = ""


def _reset_mode1_state() -> None:
    _reset_connection_fields("SOURCE")
    _reset_connection_fields("TARGET")
    st.session_state.available_tables = []
    st.session_state.source_tested_ok = False
    st.session_state.target_tested_ok = False
    st.session_state.source_test_msg = None
    st.session_state.target_test_msg = None
    st.session_state.source_tested_snapshot = None
    st.session_state.target_tested_snapshot = None


def _apply_config_to_sidebar(prefix: str, cfg: ConnectionConfig) -> None:
    st.session_state[f"{prefix}_db_type"] = cfg.db_type
    st.session_state[f"{prefix}_prev_db_type"] = cfg.db_type
    if cfg.db_type == "sqlite":
        st.session_state[f"{prefix}_database_sqlite"] = cfg.database
        st.session_state[f"{prefix}_host"] = ""
        st.session_state[f"{prefix}_port"] = ""
        st.session_state[f"{prefix}_user"] = ""
        st.session_state[f"{prefix}_password"] = ""
        st.session_state[f"{prefix}_database"] = ""
    else:
        st.session_state[f"{prefix}_database_sqlite"] = ""
        st.session_state[f"{prefix}_host"] = cfg.host or ""
        st.session_state[f"{prefix}_port"] = str(cfg.port) if cfg.port else str(DEFAULT_PORTS.get(cfg.db_type, ""))
        st.session_state[f"{prefix}_user"] = cfg.user or ""
        st.session_state[f"{prefix}_password"] = cfg.password or ""
        st.session_state[f"{prefix}_database"] = cfg.database or ""


def _connection_snapshot(cfg: ConnectionConfig | None) -> tuple[Any, ...] | None:
    if cfg is None:
        return None
    return (cfg.db_type, cfg.host, cfg.port, cfg.user, cfg.password, cfg.database)


def _is_connection_ready(cfg: ConnectionConfig | None) -> bool:
    if cfg is None or not cfg.db_type:
        return False
    if cfg.db_type == "sqlite":
        return bool((cfg.database or "").strip())
    return (
        bool((cfg.host or "").strip())
        and cfg.port is not None
        and cfg.port > 0
        and bool((cfg.user or "").strip())
        and bool((cfg.database or "").strip())
    )


def _is_server_login_ready(cfg: ConnectionConfig | None) -> bool:
    if cfg is None or not cfg.db_type:
        return False
    if cfg.db_type == "sqlite":
        return True
    return (
        bool((cfg.host or "").strip())
        and cfg.port is not None
        and cfg.port > 0
        and bool((cfg.user or "").strip())
    )


def _build_config(
    db_type: str,
    host: str = "",
    port_str: str = "",
    user: str = "",
    password: str = "",
    database: str = "",
) -> ConnectionConfig:
    dialect = db_type.strip().lower()
    extra: dict[str, Any] = {}
    if dialect == "oracle" and database:
        extra["service_name"] = database
    return ConnectionConfig(
        db_type=dialect,
        host=host.strip(),
        port=int(port_str.strip()) if port_str.strip().isdigit() else None,
        user=user,
        password=password,
        database=database.strip(),
        extra=extra,
    )


def _style_status(val: str) -> str:
    if val == STATUS_CORRECT:
        return "background-color: #d4edda; color: #155724; font-weight: 600;"
    if val == STATUS_PARTIAL:
        return "background-color: #fff3cd; color: #856404; font-weight: 600;"
    if val == STATUS_FAILED:
        return "background-color: #f8d7da; color: #721c24; font-weight: 600;"
    return ""


def _render_landing_page() -> None:
    st.markdown(
        """
        <style>
        .hero-box {
            background: linear-gradient(135deg, #1d4ed8 0%, #2563eb 55%, #3b82f6 100%);
            color: #ffffff;
            border-radius: 14px;
            padding: 28px 26px 20px 26px;
            text-align: center;
            margin-bottom: 14px;
        }
        .hero-box h2 { color: #ffffff; margin: 0 0 8px 0; }
        .hero-box p { color: rgba(255,255,255,0.92); margin: 0; font-size: 0.96rem; }
        </style>
        """,
        unsafe_allow_html=True,
    )

    _, center, _ = st.columns([1, 4, 1])
    with center:
        st.title("Choose your setup")
        st.caption(
            "Migrate schemas and data across SQL dialects via a pluggable adapter architecture, then verify integrity."
        )

        # 1. Hero Card (Mode 3: Demo default)
        with st.container(border=True):
            st.markdown(
                """
                <div class="hero-box">
                    <div style="font-size:0.78rem;font-weight:700;text-transform:uppercase;letter-spacing:0.05em;margin-bottom:6px;">
                        Recommended quick start
                    </div>
                    <h2>Try the demo: no database needed</h2>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if st.button("🚀 Start demo", type="primary", use_container_width=True, key="landing_start_demo"):
                _clear_results_state()
                st.session_state.app_mode = "demo"
                st.session_state.trigger_demo = True
                st.rerun()
            st.markdown(
                "<p style='text-align:center;color:#475569;margin-top:6px;'>"
                "Takes about 30 seconds. Nothing is installed or changed on your computer."
                "</p>",
                unsafe_allow_html=True,
            )

        st.markdown("")

        # 2. Secondary Mode Cards side by side
        col_m1, col_m2 = st.columns(2)
        with col_m1:
            with st.container(border=True):
                st.caption("MODE 1")
                st.subheader("I have my own database")
                st.write(
                    "Connect your existing source and target databases, choose tables, run migration or read-only validation."
                )
                if st.button("Connect own databases", use_container_width=True, key="landing_mode1"):
                    _clear_results_state()
                    _reset_mode1_state()
                    st.session_state.app_mode = "mode1"
                    st.rerun()

        with col_m2:
            with st.container(border=True):
                st.caption("MODE 2")
                st.subheader("I have a database server but no data")
                st.write(
                    "Log into your database server, create sample source & empty target databases, and run end-to-end validation."
                )
                if st.button("Create sample database", use_container_width=True, key="landing_mode2"):
                    _clear_results_state()
                    _reset_mode1_state()
                    st.session_state.app_mode = "mode2"
                    st.rerun()


def _render_top_bar() -> None:
    mode_labels = {
        "demo": "Mode 3: Interactive SQLite Demo",
        "mode1": "Mode 1: Own Database",
        "mode2": "Mode 2: Server Sample Databases",
    }
    mode = st.session_state.app_mode
    col_left, col_mid, col_right = st.columns([5, 2, 2])
    with col_left:
        st.title("🗄️ Generic Database Migration Validator")
        st.caption(mode_labels.get(mode, ""))
    with col_mid:
        if mode == "demo":
            if st.button("🔄 Reset demo", use_container_width=True, key="top_reset_demo"):
                reset_demo_directory(Path(DEMO_DIR_NAME))
                _clear_results_state()
                st.session_state.trigger_demo = True
                st.rerun()
        elif mode == "mode2" and st.session_state.created_demo_databases:
            count = len(st.session_state.created_demo_databases)
            if st.button(
                f"🧹 Clean up demo databases ({count})",
                use_container_width=True,
                key="top_cleanup_demos",
            ):
                st.session_state.pending_mode2_action = {
                    "action": "cleanup",
                    "message": (
                        "Remove only the demo databases (migration_demo_source / "
                        "migration_demo_target) created by this app in the current session? "
                        "Your existing databases will not be touched."
                    ),
                }
                st.rerun()
    with col_right:
        if st.button("← Change mode", use_container_width=True, key="top_change_mode"):
            st.session_state.app_mode = None
            st.session_state.trigger_demo = False
            st.rerun()


def _render_sidebar_connection(prefix: str, title: str) -> ConnectionConfig | None:
    st.sidebar.subheader(title)
    options = [PLACEHOLDER_DB_TYPE] + get_supported_databases()
    if f"{prefix}_db_type" not in st.session_state:
        _reset_connection_fields(prefix)

    db_type = st.sidebar.selectbox(
        f"{title} Type",
        options=options,
        key=f"{prefix}_db_type",
    )

    prev_type = st.session_state.get(f"{prefix}_prev_db_type", PLACEHOLDER_DB_TYPE)
    if db_type != prev_type:
        st.session_state[f"{prefix}_prev_db_type"] = db_type
        st.session_state[f"{prefix}_database_sqlite"] = ""
        st.session_state[f"{prefix}_host"] = ""
        st.session_state[f"{prefix}_user"] = ""
        st.session_state[f"{prefix}_password"] = ""
        st.session_state[f"{prefix}_database"] = ""
        st.session_state[f"{prefix}_port"] = (
            str(DEFAULT_PORTS.get(db_type, ""))
            if db_type not in (PLACEHOLDER_DB_TYPE, "sqlite")
            else ""
        )
        if prefix == "SOURCE":
            st.session_state.source_tested_ok = False
            st.session_state.source_test_msg = None
            st.session_state.available_tables = []
        else:
            st.session_state.target_tested_ok = False
            st.session_state.target_test_msg = None

    cfg: ConnectionConfig | None = None
    if db_type == PLACEHOLDER_DB_TYPE:
        st.sidebar.caption("Choose a database type to enter connection details.")
    elif db_type == "sqlite":
        database = st.sidebar.text_input(
            f"{title} SQLite Path",
            placeholder="Enter SQLite file path",
            key=f"{prefix}_database_sqlite",
        )
        cfg = _build_config("sqlite", database=database)
    else:
        host = st.sidebar.text_input(
            f"{title} Host",
            placeholder="Hostname or IP",
            key=f"{prefix}_host",
        )
        port_str = st.sidebar.text_input(
            f"{title} Port",
            key=f"{prefix}_port",
        )
        user = st.sidebar.text_input(
            f"{title} Username",
            key=f"{prefix}_user",
        )
        password = st.sidebar.text_input(
            f"{title} Password",
            type="password",
            key=f"{prefix}_password",
        )
        db_label = f"{title} Service name" if db_type == "oracle" else f"{title} Database name"
        database = st.sidebar.text_input(
            db_label,
            key=f"{prefix}_database",
        )
        cfg = _build_config(db_type, host, port_str, user, password, database)

    # Invalidate test status if fields changed since last Test Connection
    snap_key = "source_tested_snapshot" if prefix == "SOURCE" else "target_tested_snapshot"
    ok_key = "source_tested_ok" if prefix == "SOURCE" else "target_tested_ok"
    msg_key = "source_test_msg" if prefix == "SOURCE" else "target_test_msg"

    if st.session_state[snap_key] is not None and _connection_snapshot(cfg) != st.session_state[snap_key]:
        st.session_state[ok_key] = False
        st.session_state[msg_key] = None
        if prefix == "SOURCE":
            st.session_state.available_tables = []

    is_ready = _is_connection_ready(cfg)
    if st.sidebar.button(
        f"🔌 Test {title} Connection",
        disabled=not is_ready,
        use_container_width=True,
        key=f"btn_test_{prefix}",
    ):
        assert cfg is not None
        if prefix == "SOURCE" and cfg.db_type == "sqlite" and cfg.database != ":memory:":
            if not Path(cfg.database).exists():
                st.session_state[ok_key] = False
                st.session_state[msg_key] = (False, f"SQLite source file not found: {cfg.database}")
                st.session_state[snap_key] = _connection_snapshot(cfg)
                st.rerun()
        try:
            with get_adapter(cfg) as adapter:
                ok, msg = adapter.test_connection()
                safe_msg = sanitize_secret(msg, cfg.password)
                st.session_state[ok_key] = ok
                st.session_state[msg_key] = (ok, safe_msg)
                st.session_state[snap_key] = _connection_snapshot(cfg)
                if prefix == "SOURCE" and ok:
                    st.session_state.available_tables = adapter.list_tables()
        except Exception as exc:
            safe_err = sanitize_secret(str(exc), cfg.password)
            st.session_state[ok_key] = False
            st.session_state[msg_key] = (False, safe_err)
            st.session_state[snap_key] = _connection_snapshot(cfg)

    status_pair = st.session_state.get(msg_key)
    if status_pair is not None:
        ok, msg = status_pair
        if ok:
            st.sidebar.success(f"{title}: {msg}")
        else:
            st.sidebar.error(f"{title}: {msg}")

    return cfg


def _render_sidebar_and_run_actions() -> None:
    st.sidebar.header("Connections")
    source_cfg = _render_sidebar_connection("SOURCE", "Source DB")
    st.sidebar.divider()
    target_cfg = _render_sidebar_connection("TARGET", "Target DB")
    st.sidebar.divider()

    selected_tables = st.sidebar.multiselect(
        "Select Tables",
        options=st.session_state.available_tables,
        default=st.session_state.available_tables,
    )

    batch_size = st.sidebar.number_input(
        "Batch Size",
        min_value=50,
        max_value=50000,
        value=1000,
        step=100,
    )

    both_ready = _is_connection_ready(source_cfg) and _is_connection_ready(target_cfg)
    both_tested = st.session_state.source_tested_ok and st.session_state.target_tested_ok

    run_migrate_validate = st.sidebar.button(
        "🚀 Migrate and Validate",
        type="primary",
        disabled=not both_ready,
        use_container_width=True,
    )
    st.sidebar.caption("Copies selected tables to target, then automatically validates them.")

    run_validate_only = st.sidebar.button(
        "🔍 Validate only (no changes)",
        disabled=not both_tested,
        use_container_width=True,
    )
    st.sidebar.caption(
        "Use this to check data that was already migrated, by this app or by another tool."
    )

    retry_failed = st.sidebar.button(
        "🔁 Retry Failed",
        disabled=not both_ready,
        use_container_width=True,
    )

    if (run_migrate_validate or retry_failed) and source_cfg and target_cfg:
        if (
            not retry_failed
            and st.session_state.available_tables
            and not selected_tables
        ):
            st.error("Please select at least one table to migrate.")
            return

        step_banner = st.empty()
        progress_bar = st.progress(0, text="Step 1/3: Migrating...")
        step_banner.info("**Migrating** → Validating → Done")

        def _on_progress(done: int, total: int, tbl: str, state: str) -> None:
            pct = int((done / max(total, 1)) * 75) if total > 0 else 0
            progress_bar.progress(pct, text=f"Migrating `{tbl}` ({done}/{total}) — {state}")

        try:
            with get_adapter(source_cfg) as src, get_adapter(target_cfg) as tgt:
                engine = MigrationEngine(src, tgt, batch_size=int(batch_size))
                mig_results = engine.migrate(
                    selected_tables=selected_tables if selected_tables else None,
                    retry_failed_only=retry_failed,
                    progress_callback=_on_progress,
                )

                step_banner.info("Migrating → **Validating** → Done")
                progress_bar.progress(82, text="Step 2/3: Validating migrated tables...")

                validator = MigrationValidator(src, tgt)
                val_tables = (
                    [r.table_name for r in mig_results]
                    if mig_results
                    else (selected_tables if selected_tables else None)
                )
                val_results = normalize_validation_results(validator.validate_all(val_tables))
                extra_tables = compute_extra_target_tables(src, tgt)

            now_iso = datetime.now(timezone.utc).isoformat()
            st.session_state.migration_results = mig_results
            st.session_state.validation_results = val_results
            st.session_state.extra_target_tables = extra_tables
            st.session_state.run_mode = "migrated_and_validated"
            st.session_state.run_id = str(uuid.uuid4())
            st.session_state.generated_at = now_iso
            st.session_state.is_demo = False
            st.session_state.last_source_cfg = source_cfg
            st.session_state.last_target_cfg = target_cfg

            step_banner.success("Migrating → Validating → **Done**")
            progress_bar.progress(100, text="Step 3/3: Done — Migration & validation complete!")
        except Exception as exc:
            safe_err = sanitize_secret(str(exc), source_cfg.password, target_cfg.password)
            st.error(f"Migration failed: {safe_err}")

    elif run_validate_only and source_cfg and target_cfg:
        if st.session_state.available_tables and not selected_tables:
            st.error("Please select at least one table to validate.")
            return
        with st.spinner("Running read-only validation (no writes to source or target)..."):
            try:
                val_results, extra_tables = run_read_only_validation(
                    source_cfg,
                    target_cfg,
                    selected_tables=selected_tables if selected_tables else None,
                )
                now_iso = datetime.now(timezone.utc).isoformat()
                st.session_state.migration_results = []
                st.session_state.validation_results = val_results
                st.session_state.extra_target_tables = extra_tables
                st.session_state.run_mode = "validated_only"
                st.session_state.run_id = str(uuid.uuid4())
                st.session_state.generated_at = now_iso
                st.session_state.is_demo = False
                st.session_state.last_source_cfg = source_cfg
                st.session_state.last_target_cfg = target_cfg
            except Exception as exc:
                safe_err = sanitize_secret(str(exc), source_cfg.password, target_cfg.password)
                st.error(f"Validation failed: {safe_err}")


def _render_mode2_server_login(prefix: str, header_text: str) -> ConnectionConfig | None:
    st.markdown(f"**{header_text}**")
    options = [PLACEHOLDER_DB_TYPE] + get_supported_databases()
    if f"{prefix}_db_type" not in st.session_state:
        st.session_state[f"{prefix}_db_type"] = PLACEHOLDER_DB_TYPE
        st.session_state[f"{prefix}_prev_db_type"] = PLACEHOLDER_DB_TYPE

    col_type, col_rest = st.columns([1, 4])
    with col_type:
        db_type = st.selectbox("Server DB Type", options=options, key=f"{prefix}_db_type")

    prev = st.session_state.get(f"{prefix}_prev_db_type", PLACEHOLDER_DB_TYPE)
    if db_type != prev:
        st.session_state[f"{prefix}_prev_db_type"] = db_type
        st.session_state[f"{prefix}_sqlite_dir"] = ""
        st.session_state[f"{prefix}_host"] = ""
        st.session_state[f"{prefix}_user"] = ""
        st.session_state[f"{prefix}_password"] = ""
        st.session_state[f"{prefix}_admin_db"] = ""
        st.session_state[f"{prefix}_port"] = (
            str(DEFAULT_PORTS.get(db_type, ""))
            if db_type not in (PLACEHOLDER_DB_TYPE, "sqlite")
            else ""
        )
        if prefix == "mode2_srv":
            st.session_state.mode2_srv_status = None
        else:
            st.session_state.mode2_tgt_status = None

    cfg: ConnectionConfig | None = None
    with col_rest:
        if db_type == PLACEHOLDER_DB_TYPE:
            st.caption("Select a database type to log into your server.")
        elif db_type == "sqlite":
            folder = st.text_input(
                "SQLite Folder (optional)",
                placeholder="Current folder (e.g. ./)",
                key=f"{prefix}_sqlite_dir",
            )
            cfg = _build_config("sqlite", database=folder)
        else:
            c1, c2, c3, c4, c5 = st.columns([2, 1, 1.5, 1.5, 2])
            host = c1.text_input("Host", placeholder="Hostname or IP", key=f"{prefix}_host")
            port_str = c2.text_input("Port", key=f"{prefix}_port")
            user = c3.text_input("Username", key=f"{prefix}_user")
            password = c4.text_input("Password", type="password", key=f"{prefix}_password")
            admin_label = "Service name" if db_type == "oracle" else "Admin DB (optional)"
            admin_db = c5.text_input(admin_label, key=f"{prefix}_admin_db")
            cfg = _build_config(db_type, host, port_str, user, password, admin_db)

    status_key = "mode2_srv_status" if prefix == "mode2_srv" else "mode2_tgt_status"
    if st.button(
        f"Test {header_text} Connection",
        disabled=not _is_server_login_ready(cfg),
        key=f"btn_test_{prefix}",
    ):
        assert cfg is not None
        if cfg.db_type == "sqlite":
            st.session_state[status_key] = (
                True,
                "SQLite uses local files directly (no server login needed).",
            )
        else:
            probe_cfg = ConnectionConfig(
                db_type=cfg.db_type,
                host=cfg.host,
                port=cfg.port,
                user=cfg.user,
                password=cfg.password,
                database=cfg.database
                or (
                    "postgres"
                    if cfg.db_type == "postgres"
                    else ("master" if cfg.db_type == "mssql" else "")
                ),
                extra=cfg.extra,
            )
            try:
                with get_adapter(probe_cfg) as adapter:
                    ok, msg = adapter.test_connection()
                st.session_state[status_key] = (ok, sanitize_secret(msg, cfg.password))
            except Exception as exc:
                st.session_state[status_key] = (False, sanitize_secret(str(exc), cfg.password))

    status_pair = st.session_state.get(status_key)
    if status_pair is not None:
        ok, msg = status_pair
        if ok:
            st.success(msg)
        else:
            st.error(msg)
    return cfg


def _execute_mode2_provision(
    role: str,
    server_cfg: ConnectionConfig,
    db_name: str,
    replace_existing: bool,
) -> None:
    seed_flag = role == "source"
    res = provision_sample_database(
        server_cfg=server_cfg,
        new_db_name=db_name,
        replace_existing=replace_existing,
        seed_sample_data=seed_flag,
    )
    if not res.get("ok"):
        if res.get("requires_confirmation") and not replace_existing:
            st.session_state.pending_mode2_action = {
                "action": "replace",
                "role": role,
                "server_cfg": server_cfg,
                "db_name": res.get("database", db_name),
                "message": res.get(
                    "message",
                    f"Database '{db_name}' already exists. Replace it?",
                ),
            }
            return
        st.session_state.mode2_status = (
            False,
            sanitize_secret(str(res.get("message", "Operation failed.")), server_cfg.password),
        )
        return

    seeded_cfg: ConnectionConfig = res["seeded_config"]
    server_label = (
        str(Path(seeded_cfg.database).resolve())
        if seeded_cfg.db_type == "sqlite"
        else f"{seeded_cfg.host}:{seeded_cfg.port or DEFAULT_PORTS.get(seeded_cfg.db_type, '')}"
    )
    record = {
        "role": role,
        "server_cfg": server_cfg,
        "seeded_cfg": seeded_cfg,
        "db_type": seeded_cfg.db_type,
        "server": server_label,
        "database": seeded_cfg.database,
    }
    existing = [
        item
        for item in st.session_state.created_demo_databases
        if not (
            item["db_type"] == record["db_type"]
            and item["server"] == record["server"]
            and item["database"] == record["database"]
        )
    ]
    existing.append(record)
    st.session_state.created_demo_databases = existing
    st.session_state.mode2_status = (True, res["message"])

    if role == "source":
        _apply_config_to_sidebar("SOURCE", seeded_cfg)
        st.session_state.available_tables = res.get("tables", [])
        st.session_state.source_tested_ok = True
        st.session_state.source_tested_snapshot = _connection_snapshot(seeded_cfg)
        st.session_state.source_test_msg = (True, f"Sample source ready ({seeded_cfg.database})")
    else:
        _apply_config_to_sidebar("TARGET", seeded_cfg)
        st.session_state.target_tested_ok = True
        st.session_state.target_tested_snapshot = _connection_snapshot(seeded_cfg)
        st.session_state.target_test_msg = (True, f"Empty target ready ({seeded_cfg.database})")


def _execute_mode2_cleanup() -> None:
    entries = list(st.session_state.created_demo_databases)
    removed: list[str] = []
    errors: list[str] = []
    remaining: list[dict[str, Any]] = []
    for entry in entries:
        ok, msg = drop_demo_database(entry["server_cfg"], entry["database"])
        if ok:
            removed.append(entry["database"])
        else:
            errors.append(f"{entry['database']}: {msg}")
            remaining.append(entry)
    st.session_state.created_demo_databases = remaining
    if not errors:
        st.session_state.mode2_status = (True, f"Cleaned up {len(removed)} demo database(s).")
    else:
        st.session_state.mode2_status = (
            False,
            f"Removed {len(removed)}, failed {len(errors)}: {'; '.join(errors)}",
        )


def _resolve_sqlite_db_name(db_type: str, raw_name: str, folder: str) -> str:
    name = raw_name.strip()
    if db_type != "sqlite":
        return name
    clean_folder = (folder or "").strip()
    if not clean_folder or "/" in name or "\\" in name:
        return name
    return str(Path(clean_folder) / name)


@st.dialog("Confirm Action")
def _show_mode2_confirm_dialog(pending: dict[str, Any]) -> None:
    st.write(pending["message"])
    c1, c2 = st.columns(2)
    if c1.button("Cancel", use_container_width=True):
        st.session_state.pending_mode2_action = None
        st.rerun()
    if c2.button("Confirm", type="primary", use_container_width=True):
        action = pending["action"]
        st.session_state.pending_mode2_action = None
        if action == "create":
            _execute_mode2_provision(
                role=pending["role"],
                server_cfg=pending["server_cfg"],
                db_name=pending["db_name"],
                replace_existing=False,
            )
        elif action == "replace":
            _execute_mode2_provision(
                role=pending["role"],
                server_cfg=pending["server_cfg"],
                db_name=pending["db_name"],
                replace_existing=True,
            )
        elif action == "cleanup":
            _execute_mode2_cleanup()
        st.rerun()


def _render_mode2_panel() -> None:
    if st.session_state.pending_mode2_action is not None:
        _show_mode2_confirm_dialog(st.session_state.pending_mode2_action)

    with st.container(border=True):
        st.subheader("1. Create Sample Source & Empty Target Databases")
        st.caption(
            "Credentials stay in session memory only. Existing databases are never modified without confirmation."
        )

        primary_cfg = _render_mode2_server_login("mode2_srv", "Primary Server")
        diff_target = st.checkbox(
            "Use a different server or database type for the target",
            key="mode2_diff_target",
        )
        target_srv_cfg = (
            _render_mode2_server_login("mode2_tgt", "Target Server")
            if diff_target
            else primary_cfg
        )

        st.divider()
        col_src, col_tgt = st.columns(2)
        with col_src:
            src_db_name = st.text_input(
                "Sample Source Database Name",
                value=DEFAULT_SAMPLE_DB_NAME,
                key="mode2_src_name_input",
            )
            if st.button(
                "Create sample source database",
                type="primary",
                disabled=not _is_server_login_ready(primary_cfg),
                use_container_width=True,
                key="btn_mode2_create_src",
            ):
                assert primary_cfg is not None
                resolved = _resolve_sqlite_db_name(
                    primary_cfg.db_type,
                    src_db_name or DEFAULT_SAMPLE_DB_NAME,
                    st.session_state.get("mode2_srv_sqlite_dir", ""),
                )
                st.session_state.pending_mode2_action = {
                    "action": "create",
                    "role": "source",
                    "server_cfg": primary_cfg,
                    "db_name": resolved,
                    "message": (
                        f"Create a NEW sample source database '{resolved}' on {primary_cfg.db_type} "
                        "and seed it with 10 sample tables? Existing databases will not be modified."
                    ),
                }
                st.rerun()

        with col_tgt:
            tgt_db_name = st.text_input(
                "Empty Target Database Name",
                value=DEFAULT_TARGET_DB_NAME,
                key="mode2_tgt_name_input",
            )
            if st.button(
                "Create empty target database",
                disabled=not _is_server_login_ready(target_srv_cfg),
                use_container_width=True,
                key="btn_mode2_create_tgt",
            ):
                assert target_srv_cfg is not None
                folder_key = "mode2_tgt_sqlite_dir" if diff_target else "mode2_srv_sqlite_dir"
                resolved = _resolve_sqlite_db_name(
                    target_srv_cfg.db_type,
                    tgt_db_name or DEFAULT_TARGET_DB_NAME,
                    st.session_state.get(folder_key, ""),
                )
                st.session_state.pending_mode2_action = {
                    "action": "create",
                    "role": "target",
                    "server_cfg": target_srv_cfg,
                    "db_name": resolved,
                    "message": (
                        f"Create a NEW empty target database '{resolved}' on {target_srv_cfg.db_type}? "
                        "Existing databases will not be modified."
                    ),
                }
                st.rerun()

        m2_status = st.session_state.get("mode2_status")
        if m2_status is not None:
            ok, msg = m2_status
            if ok:
                st.success(msg)
            else:
                st.error(msg)

        # "Your test databases" panel
        if st.session_state.created_demo_databases:
            st.divider()
            h_col, btn_col = st.columns([4, 2])
            h_col.markdown("**Your test databases**")
            if btn_col.button(
                "Clean up demo databases",
                use_container_width=True,
                key="btn_mode2_cleanup_inline",
            ):
                st.session_state.pending_mode2_action = {
                    "action": "cleanup",
                    "message": (
                        "Remove only the demo databases (migration_demo_source / "
                        "migration_demo_target) created by this app? Existing databases will not be touched."
                    ),
                }
                st.rerun()

            db_cols = st.columns(min(len(st.session_state.created_demo_databases), 2))
            for idx, entry in enumerate(st.session_state.created_demo_databases):
                with db_cols[idx % 2]:
                    with st.container(border=True):
                        role_label = "Target" if entry["role"] == "target" else "Source"
                        st.markdown(f"**{entry['database']}** (`{role_label}` · `{entry['db_type']}`)")
                        st.caption(f"Server: `{entry['server']}`")
                        try:
                            tbls = inspect_database_tables(entry["seeded_cfg"])
                        except Exception:
                            tbls = []
                        if tbls:
                            total_rows = sum((t["row_count"] or 0) for t in tbls)
                            st.caption(f"{len(tbls)} table(s), {total_rows} row(s)")
                            summary_str = ", ".join(
                                f"{t['table_name']} ({t['row_count'] if t['row_count'] is not None else '?'})"
                                for t in tbls
                            )
                            st.text(summary_str)
                        else:
                            st.caption("0 tables (empty)")


def _render_manual_check_panel(val_results: list[TableValidationResult]) -> None:
    src_cfg = st.session_state.last_source_cfg
    tgt_cfg = st.session_state.last_target_cfg
    if src_cfg is None or tgt_cfg is None:
        return

    info = build_manual_check_info(
        src_cfg, tgt_cfg, [r.table_name for r in val_results]
    )

    st.subheader("Check it manually")
    st.caption(
        "Verify the migrated tables and row counts directly in your SQL client using the details and queries below."
    )

    dl1, dl2 = st.columns(2)
    dl1.download_button(
        "⬇️ Download SQL script",
        data=info["combined_sql"].encode("utf-8"),
        file_name="verify_migration.sql",
        mime="application/sql",
        use_container_width=True,
    )
    dl2.download_button(
        "⬇️ Download sample data script",
        data=generate_sample_data_sql(src_cfg.db_type).encode("utf-8"),
        file_name="sample_data.sql",
        mime="application/sql",
        use_container_width=True,
    )

    col_src, col_tgt = st.columns(2)
    for col, label, side_info, instr, sql_text in (
        (col_src, "Source Database", info["source"], info["source_instructions"], info["source_sql"]),
        (col_tgt, "Target Database", info["target"], info["target_instructions"], info["target_sql"]),
    ):
        with col:
            with st.container(border=True):
                st.markdown(f"**{label}**")
                st.write(f"DB Type: `{side_info['db_type']}` | Database: `{side_info['database']}`")
                if side_info.get("resolved_path"):
                    st.write(f"File Path: `{side_info['resolved_path']}`")
                elif side_info.get("host"):
                    port_part = f":{side_info['port']}" if side_info.get("port") else ""
                    st.write(f"Server: `{side_info['host']}{port_part}`")
                st.info(instr)
                st.code(sql_text, language="sql")


def _render_results_dashboard() -> None:
    val_results: list[TableValidationResult] = st.session_state.validation_results
    mig_results: list[TableMigrationResult] = st.session_state.migration_results
    is_demo: bool = st.session_state.is_demo

    if not val_results:
        if st.session_state.app_mode == "mode1":
            st.info(
                "Configure Source & Target connections in the sidebar, click **Test Connection** on each side, "
                "and run **Migrate and Validate** or **Validate only (no changes)**."
            )
        return

    # Run provenance label
    run_mode = st.session_state.run_mode
    run_label = (
        "Migrated and validated"
        if run_mode == "migrated_and_validated"
        else ("Validated only" if run_mode == "validated_only" else "")
    )
    if run_label:
        prov_parts = [f"**{run_label}**"]
        if st.session_state.run_id:
            prov_parts.append(f"Run ID: `{st.session_state.run_id}`")
        if st.session_state.generated_at:
            prov_parts.append(f"Timestamp: `{st.session_state.generated_at}`")
        st.info("  |  ".join(prov_parts))

    # 1. Metric cards
    total_tables = len(val_results)
    correct_count = sum(1 for r in val_results if r.status == STATUS_CORRECT)
    partial_count = sum(1 for r in val_results if r.status == STATUS_PARTIAL)
    failed_count = sum(1 for r in val_results if r.status == STATUS_FAILED)
    success_pct = round((correct_count / total_tables) * 100, 1) if total_tables else 0.0

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Total Tables", total_tables)
    m2.metric("Transferred Correctly", correct_count)
    m3.metric("Partially Transferred", partial_count)
    m4.metric("Failed", failed_count)
    m5.metric("Success %", f"{success_pct}%")

    # 2. Donut chart & 3. Bar chart
    chart_col1, chart_col2 = st.columns(2)
    with chart_col1:
        donut_df = pd.DataFrame(
            {
                "Status": ["Correct", "Partial", "Failed"],
                "Count": [correct_count, partial_count, failed_count],
            }
        )
        fig_donut = px.pie(
            donut_df,
            names="Status",
            values="Count",
            hole=0.55,
            title="Validation Status Breakdown",
            color="Status",
            color_discrete_map={
                "Correct": "#28a745",
                "Partial": "#ffc107",
                "Failed": "#dc3545",
            },
        )
        st.plotly_chart(fig_donut, use_container_width=True)

    with chart_col2:
        bar_df = pd.DataFrame(
            [
                {
                    "Table": r.table_name,
                    "Source Rows": r.source_rows,
                    "Target Rows": r.target_rows,
                }
                for r in val_results
            ]
        )
        fig_bar = go.Figure(
            data=[
                go.Bar(name="Source Rows", x=bar_df["Table"], y=bar_df["Source Rows"]),
                go.Bar(name="Target Rows", x=bar_df["Table"], y=bar_df["Target Rows"]),
            ]
        )
        fig_bar.update_layout(
            barmode="group",
            title="Source Rows vs Target Rows per Table",
            xaxis_title="Table",
            yaxis_title="Row Count",
        )
        st.plotly_chart(fig_bar, use_container_width=True)

    # 4. Color-coded results table (filterable by status)
    st.subheader("Validation Results")
    status_filter = st.multiselect(
        "Filter by Status",
        options=[STATUS_CORRECT, STATUS_PARTIAL, STATUS_FAILED],
        default=[STATUS_CORRECT, STATUS_PARTIAL, STATUS_FAILED],
    )

    mig_map = {m.table_name: m for m in mig_results}
    rows_data: list[dict[str, Any]] = []
    for r in val_results:
        if r.status not in status_filter:
            continue
        m = mig_map.get(r.table_name)
        err_note = r.error_message or (m.error_message if m else "")
        if is_demo and r.status == STATUS_FAILED:
            err_note = f"{err_note} — {DEMO_FAILED_EXPLANATION}" if err_note else DEMO_FAILED_EXPLANATION
        rows_data.append(
            {
                "Table": r.table_name,
                "Status": r.status,
                "Source Rows": r.source_rows,
                "Target Rows": r.target_rows,
                "Cols (Src/Tgt)": f"{r.source_col_count}/{r.target_col_count}",
                "Sample Mismatches": f"{r.sample_mismatches}/{r.sample_checked}",
                "Duration (s)": m.duration_seconds if m else None,
                "Error / Notes": err_note,
            }
        )

    results_df = pd.DataFrame(rows_data)
    if not results_df.empty:
        styled = results_df.style.map(_style_status, subset=["Status"])
        st.dataframe(styled, use_container_width=True, hide_index=True)

    # Extra tables in target (listed separately, not counted as failures)
    extra_tables: list[str] = st.session_state.get("extra_target_tables") or []
    if extra_tables:
        with st.container(border=True):
            st.subheader("Extra tables in target")
            st.caption("Present in target database only — not counted as failures.")
            st.write(", ".join(f"`{t}`" for t in extra_tables))

    # 5. Expander per failed/partial table with error and column-level diff
    problem_tables = [r for r in val_results if r.status != STATUS_CORRECT]
    if problem_tables:
        st.subheader("Failed & Partial Table Diagnostics")
        for r in problem_tables:
            with st.expander(f"{r.status} — {r.table_name}", expanded=is_demo):
                if is_demo and r.status == STATUS_FAILED:
                    st.info(DEMO_FAILED_EXPLANATION)
                if r.error_message:
                    st.error(r.error_message)
                if r.column_diffs:
                    diff_df = pd.DataFrame([asdict(d) for d in r.column_diffs])
                    st.dataframe(diff_df, use_container_width=True, hide_index=True)

    # 6. Export Report
    st.subheader("Export Report")
    dl_col1, dl_col2 = st.columns(2)
    csv_bytes = results_df.to_csv(index=False).encode("utf-8") if not results_df.empty else b""
    json_bytes = json.dumps([r.to_dict() for r in val_results], indent=2).encode("utf-8")

    dl_col1.download_button(
        "⬇️ Download Report (CSV)",
        data=csv_bytes,
        file_name="migration_validation_report.csv",
        mime="text/csv",
        use_container_width=True,
    )
    dl_col2.download_button(
        "⬇️ Download Report (JSON)",
        data=json_bytes,
        file_name="migration_validation_report.json",
        mime="application/json",
        use_container_width=True,
    )

    # 7. Check it manually panel
    _render_manual_check_panel(val_results)


def _execute_demo_with_progress() -> None:
    st.session_state.trigger_demo = False
    stepper_box = st.empty()
    progress_bar = st.progress(0, text="Creating sample data...")

    step_labels = {
        "creating": "**Creating sample data** → Migrating → Validating → Done",
        "migrating": "Creating sample data → **Migrating** → Validating → Done",
        "validating": "Creating sample data → Migrating → **Validating** → Done",
        "done": "Creating sample data → Migrating → Validating → **Done**",
    }

    def _on_step(step: str, pct: int, msg: str) -> None:
        stepper_box.info(step_labels.get(step, msg))
        progress_bar.progress(pct, text=msg)

    try:
        src_cfg, tgt_cfg, mig_results, val_results, extra_tables = run_demo_flow(
            demo_dir=Path(DEMO_DIR_NAME), progress_cb=_on_step
        )
        st.session_state.last_source_cfg = src_cfg
        st.session_state.last_target_cfg = tgt_cfg
        st.session_state.migration_results = mig_results
        st.session_state.validation_results = val_results
        st.session_state.extra_target_tables = extra_tables
        st.session_state.run_mode = "migrated_and_validated"
        st.session_state.run_id = str(uuid.uuid4())
        st.session_state.generated_at = datetime.now(timezone.utc).isoformat()
        st.session_state.is_demo = True
        stepper_box.success(step_labels["done"])
    except Exception as exc:
        st.error(f"Demo failed: {exc}")


def main() -> None:
    st.set_page_config(
        page_title="Database Migration Validator",
        page_icon="🗄️",
        layout="wide",
    )
    _init_session_state()

    mode = st.session_state.app_mode
    if mode is None:
        _render_landing_page()
        return

    _render_top_bar()

    if mode == "demo":
        if st.session_state.trigger_demo:
            _execute_demo_with_progress()
        _render_results_dashboard()
        return

    if mode == "mode2":
        _render_mode2_panel()

    _render_sidebar_and_run_actions()
    _render_results_dashboard()


if __name__ == "__main__":
    main()
