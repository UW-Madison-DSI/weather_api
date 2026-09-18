import os
from datetime import date, timedelta

import altair as alt
import httpx
import numpy as np
import pandas as pd
import streamlit as st

from key_manager_ui.api_client import safe_get

API_URL = os.environ.get("API_URL", "http://weatherapi:80/admin")

_STATUS_COLORS = {
    "complete": "#4CAF50",
    "processing": "#2196F3",
    "pending": "#FF9800",
    "error": "#F44336",
    "cancelled": "#9E9E9E",
}

_VAR_TYPE_SCALE = alt.Scale(
    domain=["ALL", "Single"],
    range=["#2196F3", "#FF9800"],
)

_FREQ_MAP = {
    "hour": "h",
    "4 hours": "4h",
    "day": "D",
    "week": "W",
}


def get_client():
    return httpx.Client(
        base_url=API_URL,
        cookies=st.session_state.auth_cookies,
        headers={"Accept": "application/json"},
    )


def _fmt_s(s):
    if s is None or (isinstance(s, float) and np.isnan(s)):
        return "—"
    s = int(s)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60}s"
    return f"{s // 3600}h {(s % 3600) // 60}m"


def _fetch_all_jobs(start_iso, end_iso, status_filter, type_filter, max_records=5000):
    """Page through /batch-jobs/history and return all records up to max_records."""
    all_jobs, page = [], 1
    while len(all_jobs) < max_records:
        params = {"start_date": start_iso, "end_date": end_iso, "page": page, "page_size": 500}
        if status_filter != "all":
            params["status"] = status_filter
        if type_filter == "all_vars":
            params["is_all_vars"] = "true"
        elif type_filter == "single_var":
            params["is_all_vars"] = "false"
        with get_client() as c:
            r = c.get("/batch-jobs/history", params=params)
        if r.status_code != 200:
            st.error(f"Error fetching history: {r.status_code}")
            break
        data = r.json()
        all_jobs.extend(data.get("jobs", []))
        if page >= data.get("pages", 1):
            break
        page += 1
    return all_jobs[:max_records]


def _band_line_cross(df_raw, metric_col, title, y_label):
    """
    Build a mean (solid line) ± 1 std-dev (shaded band) chart over time,
    with outliers (> mean + 2·std) rendered as crosses.
    """
    df = df_raw[df_raw[metric_col].notna()].copy()
    if df.empty:
        return None

    agg = (
        df.groupby(["bucket", "var_type"])[metric_col]
        .agg(mean="mean", std="std", count="count")
        .reset_index()
    )
    agg["std"] = agg["std"].fillna(0)
    agg["upper"] = agg["mean"] + agg["std"]
    agg["lower"] = (agg["mean"] - agg["std"]).clip(lower=0)

    # outliers: individual points > mean + 2·std for that bucket
    df = df.merge(agg[["bucket", "var_type", "mean", "std"]], on=["bucket", "var_type"], how="left")
    outliers = df[df[metric_col] > df["mean"] + 2 * df["std"]].copy()

    color = alt.Color("var_type:N", scale=_VAR_TYPE_SCALE, legend=alt.Legend(title="Var Type"))

    band = (
        alt.Chart(agg)
        .mark_area(opacity=0.18)
        .encode(
            x=alt.X("bucket:T", title="Time"),
            y=alt.Y("lower:Q", title=y_label, axis=alt.Axis(format="~s")),
            y2="upper:Q",
            color=color,
        )
    )
    line = (
        alt.Chart(agg)
        .mark_line(strokeWidth=2)
        .encode(
            x="bucket:T",
            y=alt.Y("mean:Q", axis=alt.Axis(format="~s")),
            color=color,
            tooltip=[
                alt.Tooltip("bucket:T", title="Time"),
                alt.Tooltip("var_type:N", title="Type"),
                alt.Tooltip("mean:Q", title="Mean", format=".1f"),
                alt.Tooltip("std:Q", title="Std Dev", format=".1f"),
                alt.Tooltip("count:Q", title="Jobs"),
            ],
        )
    )
    crosses = (
        alt.Chart(outliers)
        .mark_point(shape="cross", size=70, strokeWidth=2, opacity=0.75)
        .encode(
            x="bucket:T",
            y=alt.Y(f"{metric_col}:Q", axis=alt.Axis(format="~s")),
            color=color,
            tooltip=[
                alt.Tooltip("bucket:T", title="Time"),
                alt.Tooltip("var_type:N", title="Type"),
                alt.Tooltip(f"{metric_col}:Q", title=y_label, format=".0f"),
            ],
        )
    )
    return (band + line + crosses).properties(title=title, height=220).interactive()


# ── PAGE SETUP ─────────────────────────────────────────────────────────────────
st.set_page_config(page_title="Admin: Batch Jobs", layout="wide", page_icon="⛈️")
st.markdown("<style>#MainMenu {visibility: hidden;}</style>", unsafe_allow_html=True)

# ── SESSION STATE ──────────────────────────────────────────────────────────────
if "auth_cookies" not in st.session_state:
    st.session_state.auth_cookies = None
if "user_info" not in st.session_state:
    st.session_state.user_info = None

for _k, _v in [
    ("bj_active_data", None),
    ("bj_jobs_data", None),  # raw history records for charts + table
    ("bj_start_date", date.today()),
    ("bj_end_date", date.today()),
    ("bj_time_unit", "hour"),
    ("bj_status_filter", "all"),
    ("bj_type_filter", "all"),
    ("bj_page", 1),
    ("bj_page_size", 50),
    ("bj_selected_pending", []),  # persisted cancel selection — pending
    ("bj_selected_processing", []),  # persisted cancel selection — processing
]:
    if _k not in st.session_state:
        st.session_state[_k] = _v

# ── AUTH GATE ──────────────────────────────────────────────────────────────────
if st.session_state.auth_cookies is None:
    st.warning("You must be logged in to access this page.")
    st.stop()
if not st.session_state.user_info.get("is_admin"):
    st.error("Admin access required.")
    st.stop()


# ── DIALOG ─────────────────────────────────────────────────────────────────────
@st.dialog("Confirm: Cancel Batch Jobs")
def cancel_jobs_dialog(job_ids: list[str], has_processing: bool = False):
    n = len(job_ids)
    st.warning(f"Cancel {n} job(s)?")
    if has_processing:
        st.info(
            "Some selected jobs are currently **processing**. "
            "Cancellation is best-effort: the job will be marked cancelled immediately, "
            "but the background download thread may run briefly longer before stopping."
        )
    for jid in job_ids:
        st.caption(f"• `{jid}`")
    if st.button("Cancel Jobs", type="primary"):
        failed = []
        for jid in job_ids:
            with get_client() as c:
                r = c.post(f"/batch-jobs/{jid}/cancel")
            if r.status_code != 200:
                failed.append(f"{jid[:8]}…: {r.json().get('detail', 'error')}")
        if failed:
            st.error("Some cancellations failed:\n" + "\n".join(failed))
        else:
            st.success(f"Cancelled {n} job(s).")
            st.session_state.bj_active_data = None
            st.session_state.bj_selected_pending = []
            st.session_state.bj_selected_processing = []
            st.rerun()


# ── SIDEBAR ─────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.write(f"Logged in as: **{st.session_state.user_info.get('email')}**")
    if st.button("Logout"):
        with get_client() as c:
            c.get("/logout")
        st.session_state.auth_cookies = None
        st.session_state.user_info = None
        st.rerun()

st.title("Admin: Batch Jobs")

# ══════════════════════════════════════════════════════════════════════════════
# SECTION 1 — ACTIVE JOBS SNAPSHOT
# ══════════════════════════════════════════════════════════════════════════════
_ah, _ar = st.columns([8, 1])
_ah.subheader("Active Jobs")
if _ar.button("Refresh", key="bj_refresh_active"):
    st.session_state.bj_active_data = None
    st.session_state.bj_selected_pending = []
    st.session_state.bj_selected_processing = []

if st.session_state.bj_active_data is None:
    resp = safe_get("/batch-jobs/active")
    if resp.status_code == 200:
        st.session_state.bj_active_data = resp.json()
    else:
        st.error(f"Could not load active jobs: {resp.status_code}")
        st.session_state.bj_active_data = {"jobs": [], "total": 0}

active_jobs = st.session_state.bj_active_data.get("jobs", [])
pending = [j for j in active_jobs if j["status"] == "pending"]
processing = [j for j in active_jobs if j["status"] == "processing"]

_m1, _m2 = st.columns(2)
_m1.metric("Pending", len(pending))
_m2.metric("Processing", len(processing))


def _active_df(jobs):
    df = pd.DataFrame(jobs)
    df["type"] = df["is_all_vars"].map({True: "ALL", False: "Single"})
    df["wait"] = df["wait_so_far_seconds"].apply(_fmt_s)
    df["est"] = df["estimated_seconds"].apply(_fmt_s)
    return df


# ── Processing (with cancel) ──────────────────────────────────────────────────
st.markdown("**Processing**")
if processing:
    df_proc = _active_df(processing)

    proc_event = st.dataframe(
        df_proc[
            [
                "id",
                "type",
                "endpoint_type",
                "output_format",
                "n_missing",
                "wait",
                "est",
                "user_email",
            ]
        ].rename(
            columns={
                "id": "Job ID",
                "type": "Var Type",
                "endpoint_type": "Endpoint",
                "output_format": "Format",
                "n_missing": "Hours",
                "wait": "Running For",
                "est": "Estimated",
                "user_email": "User",
            }
        ),
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="multi-row",
        key="bj_processing_table",
    )

    current_proc_sel = [df_proc.iloc[i]["id"] for i in proc_event.selection.rows]
    if current_proc_sel:
        st.session_state.bj_selected_processing = current_proc_sel

    n_proc_sel = len(st.session_state.bj_selected_processing)
    _pi, _pb = st.columns([7, 2])
    _pi.caption(
        f"{n_proc_sel} job(s) selected." if n_proc_sel else "Select rows above to cancel them."
    )
    if _pb.button(
        f"Cancel {n_proc_sel} job(s)" if n_proc_sel else "Cancel Selected",
        type="primary",
        disabled=(n_proc_sel == 0),
        key="bj_cancel_proc_btn",
    ):
        cancel_jobs_dialog(st.session_state.bj_selected_processing, has_processing=True)
else:
    st.caption("No jobs currently processing.")

# ── Pending (with cancel) ─────────────────────────────────────────────────────
st.markdown("**Pending**")
if pending:
    df_pend = _active_df(pending)

    pend_event = st.dataframe(
        df_pend[
            [
                "id",
                "type",
                "endpoint_type",
                "output_format",
                "n_missing",
                "wait",
                "est",
                "user_email",
            ]
        ].rename(
            columns={
                "id": "Job ID",
                "type": "Var Type",
                "endpoint_type": "Endpoint",
                "output_format": "Format",
                "n_missing": "Hours",
                "wait": "Waiting For",
                "est": "Estimated",
                "user_email": "User",
            }
        ),
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="multi-row",
        key="bj_pending_table",
    )

    # Always sync selection to session state so it survives the button-click rerun
    current_sel = [df_pend.iloc[i]["id"] for i in pend_event.selection.rows]
    if current_sel:  # only overwrite when non-empty
        st.session_state.bj_selected_pending = current_sel

    n_sel = len(st.session_state.bj_selected_pending)
    _ci, _cb = st.columns([7, 2])
    _ci.caption(f"{n_sel} job(s) selected." if n_sel else "Select rows above to cancel them.")
    if _cb.button(
        f"Cancel {n_sel} job(s)" if n_sel else "Cancel Selected",
        type="primary",
        disabled=(n_sel == 0),
        key="bj_cancel_btn",
    ):
        cancel_jobs_dialog(st.session_state.bj_selected_pending)
else:
    st.caption("No jobs currently pending.")

st.divider()

# ══════════════════════════════════════════════════════════════════════════════
# SECTION 2 — HISTORICAL REPORT
# ══════════════════════════════════════════════════════════════════════════════
st.subheader("Historical Report")

_c1, _c2, _c3, _c4, _c5, _c6 = st.columns([2, 2, 2, 2, 2, 1], vertical_alignment="bottom")
with _c1:
    hist_start = st.date_input("From", value=st.session_state.bj_start_date, key="bj_start_input")
with _c2:
    hist_end = st.date_input("To", value=st.session_state.bj_end_date, key="bj_end_input")
with _c3:
    _unit_opts = list(_FREQ_MAP.keys())
    hist_unit = st.selectbox(
        "Aggregate by",
        options=_unit_opts,
        index=_unit_opts.index(st.session_state.bj_time_unit),
        key="bj_unit_sel",
    )
with _c4:
    _type_opts = ["all", "all_vars", "single_var"]
    hist_type = st.selectbox(
        "Var type",
        options=_type_opts,
        format_func=lambda x: {
            "all": "All types",
            "all_vars": "ALL vars only",
            "single_var": "Single var only",
        }[x],
        index=_type_opts.index(st.session_state.bj_type_filter),
        key="bj_type_sel",
    )
with _c5:
    _status_opts = ["all", "complete", "error", "cancelled", "processing", "pending"]
    hist_status = st.selectbox(
        "Status",
        options=_status_opts,
        format_func=lambda x: "All statuses" if x == "all" else x.capitalize(),
        index=_status_opts.index(st.session_state.bj_status_filter),
        key="bj_status_sel",
    )
with _c6:
    load_hist = st.button("Load", type="primary", key="bj_load_hist")

if load_hist:
    st.session_state.bj_start_date = hist_start
    st.session_state.bj_end_date = hist_end
    st.session_state.bj_time_unit = hist_unit
    st.session_state.bj_type_filter = hist_type
    st.session_state.bj_status_filter = hist_status
    st.session_state.bj_jobs_data = None
    st.session_state.bj_page = 1

# ── Fetch all job records (once, cached) ─────────────────────────────────────
if st.session_state.bj_jobs_data is None:
    _start_iso = st.session_state.bj_start_date.isoformat()
    _end_iso = (st.session_state.bj_end_date + timedelta(days=1)).isoformat()
    with st.spinner("Loading job data…"):
        fetched = _fetch_all_jobs(
            _start_iso,
            _end_iso,
            st.session_state.bj_status_filter,
            st.session_state.bj_type_filter,
        )
    st.session_state.bj_jobs_data = fetched
    if len(fetched) == 5000:
        st.warning(
            "Result capped at 5 000 records — narrow the date range or add filters for full detail."
        )

hist_all = st.session_state.bj_jobs_data or []

if not hist_all:
    st.info("No jobs found for the selected criteria.")
else:
    df_all = pd.DataFrame(hist_all)
    df_all["created_at"] = pd.to_datetime(df_all["created_at"], utc=True)
    df_all["var_type"] = df_all["is_all_vars"].map({True: "ALL", False: "Single"})
    df_all["bucket"] = df_all["created_at"].dt.floor(_FREQ_MAP[st.session_state.bj_time_unit])

    # ── Summary metrics ────────────────────────────────────────────────────────
    n_total = len(df_all)
    n_errors = (df_all["status"] == "error").sum()
    fail_rate = n_errors / n_total * 100 if n_total else 0
    tot_hours = df_all["n_missing"].sum(skipna=True)
    avg_wait = df_all["wait_seconds"].mean(skipna=True)
    avg_proc = df_all["processing_seconds"].mean(skipna=True)

    _ma, _mb, _mc, _md, _me = st.columns(5)
    _ma.metric("Total Jobs", f"{n_total:,}")
    _mb.metric("Failure Rate", f"{fail_rate:.1f}%")
    _mc.metric("Avg Wait", _fmt_s(avg_wait))
    _md.metric("Avg Processing", _fmt_s(avg_proc))
    _me.metric("Hours Fetched", f"{int(tot_hours):,}")

    # ── Chart 1: Job count over time ───────────────────────────────────────────
    st.markdown("**Job Count**")
    count_agg = df_all.groupby(["bucket", "var_type", "status"]).size().reset_index(name="count")
    count_chart = (
        alt.Chart(count_agg)
        .mark_bar(binSpacing=0)
        .encode(
            x=alt.X("bucket:T", title="Time"),
            y=alt.Y("count:Q", title="Jobs", stack="zero"),
            color=alt.Color(
                "status:N",
                scale=alt.Scale(domain=list(_STATUS_COLORS), range=list(_STATUS_COLORS.values())),
                legend=alt.Legend(title="Status"),
            ),
            column=alt.Column("var_type:N", title=None, header=alt.Header(labelFontSize=12)),
            tooltip=["bucket:T", "var_type:N", "status:N", "count:Q"],
        )
        .properties(height=180)
    )
    st.altair_chart(count_chart, width="content")

    # ── Chart 2: Failure rate over time ───────────────────────────────────────
    st.markdown("**Failure Rate**")
    fail_agg = (
        df_all.groupby(["bucket", "var_type"])
        .apply(
            lambda g: pd.Series(
                {
                    "failure_rate": (g["status"] == "error").sum() / len(g) * 100,
                    "count": len(g),
                }
            ),
            include_groups=False,
        )
        .reset_index()
    )
    fail_chart = (
        alt.Chart(fail_agg)
        .mark_line(point=True, strokeWidth=2)
        .encode(
            x=alt.X("bucket:T", title="Time"),
            y=alt.Y("failure_rate:Q", title="Failure Rate (%)", scale=alt.Scale(domain=[0, 100])),
            color=alt.Color(
                "var_type:N", scale=_VAR_TYPE_SCALE, legend=alt.Legend(title="Var Type")
            ),
            tooltip=[
                alt.Tooltip("bucket:T", title="Time"),
                alt.Tooltip("var_type:N", title="Type"),
                alt.Tooltip("failure_rate:Q", title="Failure %", format=".1f"),
                alt.Tooltip("count:Q", title="Jobs"),
            ],
        )
        .properties(height=180)
        .interactive()
    )
    st.altair_chart(fail_chart, width="stretch")

    # ── Chart 3: Wait time — mean ± std + outlier crosses ─────────────────────
    st.markdown("**Wait Time** (created → started)")
    wc = _band_line_cross(df_all, "wait_seconds", "Wait Time", "Wait (s)")
    if wc:
        st.altair_chart(wc, width="stretch")
    else:
        st.caption("No wait-time data available.")

    # ── Chart 4: Processing time — mean ± std + outlier crosses ──────────────
    st.markdown("**Processing Time** (started → completed)")
    pc = _band_line_cross(df_all, "processing_seconds", "Processing Time", "Processing (s)")
    if pc:
        st.altair_chart(pc, width="stretch")
    else:
        st.caption("No processing-time data available.")

    # ── Chart 5: Hours fetched — mean ± std + outlier crosses ─────────────────
    st.markdown("**Hours of Data Fetched per Job** (n_missing)")
    hc = _band_line_cross(df_all, "n_missing", "Hours Fetched per Job", "Hours")
    if hc:
        st.altair_chart(hc, width="stretch")
    else:
        st.caption("No hours-fetched data available.")

    # ── Chart 6: Top API keys ─────────────────────────────────────────────────
    top_keys = (
        df_all.groupby(["user_email", "api_key_prefix"])
        .size()
        .reset_index(name="job_count")
        .sort_values("job_count", ascending=False)
        .head(10)
    )
    if not top_keys.empty:
        st.markdown("**Most Active API Keys**")
        top_keys["label"] = top_keys["user_email"] + " (" + top_keys["api_key_prefix"] + ")"
        tk_chart = (
            alt.Chart(top_keys)
            .mark_bar(color="#2196F3")
            .encode(
                x=alt.X("job_count:Q", title="Jobs"),
                y=alt.Y("label:N", sort="-x", title=None),
                tooltip=["label:N", "job_count:Q"],
            )
            .properties(height=max(80, len(top_keys) * 28), title="Top Keys by Job Count")
        )
        st.altair_chart(tk_chart, width="stretch")

    st.divider()

    # ══════════════════════════════════════════════════════════════════════════
    # SECTION 3 — JOB HISTORY TABLE  (client-side pagination on cached data)
    # ══════════════════════════════════════════════════════════════════════════
    st.subheader("Job History")

    page_size = st.session_state.bj_page_size
    hist_total = len(df_all)
    hist_pages = max(1, (hist_total + page_size - 1) // page_size)
    page = min(st.session_state.bj_page, hist_pages)
    df_page = df_all.iloc[(page - 1) * page_size : page * page_size].copy()

    df_page["wait"] = df_page["wait_seconds"].apply(_fmt_s)
    df_page["processing"] = df_page["processing_seconds"].apply(_fmt_s)
    df_page["est"] = df_page["estimated_seconds"].apply(_fmt_s)

    disp_cols = {
        "id": "Job ID",
        "status": "Status",
        "var_type": "Var Type",
        "endpoint_type": "Endpoint",
        "output_format": "Format",
        "n_missing": "Hours",
        "wait": "Wait",
        "processing": "Processing",
        "est": "Estimated",
        "user_email": "User",
        "created_at": "Created",
        "error_message": "Error",
    }
    st.dataframe(
        df_page[[c for c in disp_cols if c in df_page.columns]].rename(columns=disp_cols),
        hide_index=True,
        width="stretch",
        column_config={
            "Job ID": st.column_config.TextColumn(width="medium"),
            "Error": st.column_config.TextColumn(width="large"),
        },
    )

    _pp, _pi, _pn = st.columns([1, 5, 1])
    with _pp:
        if st.button("← Previous", disabled=(page <= 1)):
            st.session_state.bj_page -= 1
            st.rerun()
    with _pi:
        st.caption(f"Page {page} of {hist_pages}  |  {hist_total:,} total jobs (filtered)")
    with _pn:
        if st.button("Next →", disabled=(page >= hist_pages)):
            st.session_state.bj_page += 1
            st.rerun()
