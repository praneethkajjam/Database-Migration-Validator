"""Streamlit dashboard for Database Migration & Validation."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict
from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv

from adapters import get_adapter, get_supported_databases
from adapters.base import ConnectionConfig
from migrate import MigrationEngine, TableMigrationResult
from validate import (
    STATUS_CORRECT,
    STATUS_FAILED,
    STATUS_PARTIAL,
    MigrationValidator,
    TableValidationResult,
)

load_dotenv()
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))

DEFAULT_PORTS: dict[str, int] = {
    "mysql": 3306,
    "postgres": 5432,
    "mssql": 1433,
    "oracle": 1521,
}


def _env_default(prefix: str, field: str, fallback: str = "") -> str:
    return os.getenv(f"{prefix}_{field}", fallback)


def _render_connection_inputs(prefix: str, title: str) -> ConnectionConfig:
    st.sidebar.subheader(title)
    supported = get_supported_databases()
    env_type = _env_default(prefix, "DB_TYPE", "sqlite").lower()
    default_idx = supported.index(env_type) if env_type in supported else 0

    db_type = st.sidebar.selectbox(
        f"{title} Type",
        options=supported,
        index=default_idx,
        key=f"{prefix}_db_type",
    )

    if db_type == "sqlite":
        default_db = _env_default(
            prefix,
            "DATABASE",
            "./sample_source.db" if prefix == "SOURCE" else "./sample_target.db",
        )
        database = st.sidebar.text_input(
            f"{title} SQLite Path",
            value=default_db,
            key=f"{prefix}_database_sqlite",
        )
        return ConnectionConfig(db_type=db_type, database=database)

    host = st.sidebar.text_input(
        f"{title} Host",
        value=_env_default(prefix, "HOST", "localhost"),
        key=f"{prefix}_host",
    )
    default_port = _env_default(
        prefix, "PORT", str(DEFAULT_PORTS.get(db_type, 0) or "")
    )
    port_str = st.sidebar.text_input(
        f"{title} Port",
        value=default_port,
        key=f"{prefix}_port",
    )
    user = st.sidebar.text_input(
        f"{title} User",
        value=_env_default(prefix, "USER", ""),
        key=f"{prefix}_user",
    )
    password = st.sidebar.text_input(
        f"{title} Password",
        value=_env_default(prefix, "PASSWORD", ""),
        type="password",
        key=f"{prefix}_password",
    )
    database = st.sidebar.text_input(
        f"{title} Database / Service",
        value=_env_default(prefix, "DATABASE", ""),
        key=f"{prefix}_database",
    )

    return ConnectionConfig(
        db_type=db_type,
        host=host,
        port=int(port_str) if port_str.strip().isdigit() else None,
        user=user,
        password=password,
        database=database,
    )


def _style_status(val: str) -> str:
    if val == STATUS_CORRECT:
        return "background-color: #d4edda; color: #155724; font-weight: 600;"
    if val == STATUS_PARTIAL:
        return "background-color: #fff3cd; color: #856404; font-weight: 600;"
    if val == STATUS_FAILED:
        return "background-color: #f8d7da; color: #721c24; font-weight: 600;"
    return ""


def main() -> None:
    st.set_page_config(
        page_title="Database Migration Validator",
        page_icon="🗄️",
        layout="wide",
    )
    st.title("🗄️ Generic Database Migration Validator")
    st.caption(
        "Migrate schemas and data across SQL dialects via a pluggable adapter architecture, then verify integrity."
    )

    # Session state initialization
    if "migration_results" not in st.session_state:
        st.session_state.migration_results = []
    if "validation_results" not in st.session_state:
        st.session_state.validation_results = []
    if "available_tables" not in st.session_state:
        st.session_state.available_tables = []

    # Sidebar
    source_cfg = _render_connection_inputs("SOURCE", "Source DB")
    st.sidebar.divider()
    target_cfg = _render_connection_inputs("TARGET", "Target DB")
    st.sidebar.divider()

    if st.sidebar.button("🔌 Test Connections", use_container_width=True):
        with get_adapter(source_cfg) as src:
            src_ok, src_msg = src.test_connection()
            if src_ok:
                st.sidebar.success(f"Source: {src_msg}")
                st.session_state.available_tables = src.list_tables()
            else:
                st.sidebar.error(f"Source: {src_msg}")

        with get_adapter(target_cfg) as tgt:
            tgt_ok, tgt_msg = tgt.test_connection()
            if tgt_ok:
                st.sidebar.success(f"Target: {tgt_msg}")
            else:
                st.sidebar.error(f"Target: {tgt_msg}")

    # Refresh table list if empty and source is sqlite file that exists
    if not st.session_state.available_tables:
        try:
            with get_adapter(source_cfg) as src:
                ok, _ = src.test_connection()
                if ok:
                    st.session_state.available_tables = src.list_tables()
        except Exception:
            pass

    selected_tables = st.sidebar.multiselect(
        "Select Tables",
        options=st.session_state.available_tables,
        default=st.session_state.available_tables,
    )

    batch_size = st.sidebar.number_input(
        "Batch Size",
        min_value=50,
        max_value=50000,
        value=int(os.getenv("MIGRATION_BATCH_SIZE", "1000")),
        step=100,
    )

    col_btn1, col_btn2 = st.sidebar.columns(2)
    run_migration = col_btn1.button("🚀 Run Migration", use_container_width=True)
    run_validation = col_btn2.button("🔍 Run Validation", use_container_width=True)
    retry_failed = st.sidebar.button("🔁 Retry Failed", use_container_width=True)

    # Execution handlers
    if run_migration or retry_failed:
        progress_bar = st.progress(0, text="Initializing migration...")
        status_text = st.empty()

        def _on_progress(done: int, total: int, tbl: str, state: str) -> None:
            pct = int((done / max(total, 1)) * 100)
            progress_bar.progress(pct, text=f"{state}: {tbl} ({done}/{total})")
            status_text.info(f"Table `{tbl}` -> **{state}**")

        with get_adapter(source_cfg) as src, get_adapter(target_cfg) as tgt:
            engine = MigrationEngine(src, tgt, batch_size=int(batch_size))
            mig_results = engine.migrate(
                selected_tables=selected_tables if selected_tables else None,
                retry_failed_only=retry_failed,
                progress_callback=_on_progress,
            )
            st.session_state.migration_results = mig_results

            validator = MigrationValidator(src, tgt)
            val_tables = (
                [r.table_name for r in mig_results]
                if mig_results
                else selected_tables
            )
            st.session_state.validation_results = validator.validate_all(
                val_tables if val_tables else None
            )

        progress_bar.progress(100, text="Migration & validation complete!")

    elif run_validation:
        with st.spinner("Running post-migration validation..."):
            with get_adapter(source_cfg) as src, get_adapter(target_cfg) as tgt:
                validator = MigrationValidator(src, tgt)
                st.session_state.validation_results = validator.validate_all(
                    selected_tables if selected_tables else None
                )

    val_results: list[TableValidationResult] = st.session_state.validation_results
    mig_results: list[TableMigrationResult] = st.session_state.migration_results

    if not val_results:
        st.info(
            "Configure Source & Target connections in the sidebar, click **Test Connections**, and run **Run Migration** or **Run Validation**."
        )
        return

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
        rows_data.append(
            {
                "Table": r.table_name,
                "Status": r.status,
                "Source Rows": r.source_rows,
                "Target Rows": r.target_rows,
                "Cols (Src/Tgt)": f"{r.source_col_count}/{r.target_col_count}",
                "Sample Mismatches": f"{r.sample_mismatches}/{r.sample_checked}",
                "Duration (s)": m.duration_seconds if m else None,
                "Error / Notes": r.error_message or (m.error_message if m else ""),
            }
        )

    results_df = pd.DataFrame(rows_data)
    if not results_df.empty:
        styled = results_df.style.map(_style_status, subset=["Status"])
        st.dataframe(styled, use_container_width=True, hide_index=True)

    # 5. Expander per failed/partial table with error and column-level diff
    problem_tables = [r for r in val_results if r.status != STATUS_CORRECT]
    if problem_tables:
        st.subheader("Failed & Partial Table Diagnostics")
        for r in problem_tables:
            with st.expander(f"{r.status} — {r.table_name}"):
                if r.error_message:
                    st.error(r.error_message)
                if r.column_diffs:
                    diff_df = pd.DataFrame([asdict(d) for d in r.column_diffs])
                    st.dataframe(diff_df, use_container_width=True, hide_index=True)

    # 7. Download report (CSV and JSON)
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


if __name__ == "__main__":
    main()
