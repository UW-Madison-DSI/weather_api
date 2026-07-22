import os
from datetime import date, timedelta

import httpx
import pandas as pd
import streamlit as st

from key_manager_ui.api_client import safe_get

API_URL = os.environ.get("API_URL", "http://weatherapi:80/admin")


def get_client():
    return httpx.Client(
        base_url=API_URL,
        cookies=st.session_state.auth_cookies,
        headers={"Accept": "application/json"},
    )


st.set_page_config(page_title="Admin: API Key Usage Tracking", layout="wide", page_icon="⛈️")

st.markdown(
    "<style>#MainMenu {visibility: hidden;}</style>",
    unsafe_allow_html=True,
)

# --- SESSION STATE INIT ---
if "auth_cookies" not in st.session_state:
    st.session_state.auth_cookies = None
if "user_info" not in st.session_state:
    st.session_state.user_info = None
for _key, _default in [
    ("ku_summary_data", None),
    ("ku_lifetime_data", None),
    ("ku_search", ""),
    ("ku_search_type", "email"),
    ("ku_key_status", "all"),
    ("ku_start_date", date.today()),
    ("ku_end_date", date.today()),
    ("ku_page", 1),
    ("ku_page_size", 50),
]:
    if _key not in st.session_state:
        st.session_state[_key] = _default

# --- AUTH GATE ---
if st.session_state.auth_cookies is None:
    st.warning("You must be logged in to access this page.")
    st.stop()

if not st.session_state.user_info.get("is_admin"):
    st.error("Admin access required.")
    st.stop()


# --- DIALOG DEFINITIONS (must be defined before any rendering) ---


@st.dialog("Confirm: Deactivate Key")
def deactivate_key_dialog(key_id: int, preview: str):
    st.warning(f"Deactivate key `{preview}`? The key will stop working but can be reactivated.")
    if st.button("Deactivate Key", type="primary"):
        with get_client() as client:
            r = client.post(f"/keys/{key_id}/deactivate")
        if r.status_code == 200:
            st.success("Key deactivated.")
            st.session_state.ku_summary_data = None
            st.session_state.ku_lifetime_data = None
            st.rerun()
        else:
            st.error(r.json().get("detail", "Failed."))


@st.dialog("Confirm: Reactivate Key")
def reactivate_key_dialog(key_id: int, preview: str):
    st.info(f"Reactivate key `{preview}`?")
    if st.button("Reactivate Key", type="primary"):
        with get_client() as client:
            r = client.post(f"/keys/{key_id}/reactivate")
        if r.status_code == 200:
            st.success("Key reactivated.")
            st.session_state.ku_summary_data = None
            st.session_state.ku_lifetime_data = None
            st.rerun()
        else:
            st.error(r.json().get("detail", "Failed."))


@st.dialog("Confirm: Permanently Delete Key")
def delete_key_dialog(key_id: int, preview: str):
    st.error(f"DANGER: Permanently delete key `{preview}`? This cannot be undone.")
    if st.button("Delete Key Permanently", type="primary"):
        with get_client() as client:
            r = client.post(f"/keys/{key_id}/delete")
        if r.status_code == 200:
            st.success("Key deleted.")
            st.session_state.ku_summary_data = None
            st.session_state.ku_lifetime_data = None
            st.rerun()
        else:
            st.error(r.json().get("detail", "Failed."))


def _render_key_actions(key_id: int, preview: str, is_active: bool, suffix: str):
    """Render deactivate/reactivate and delete buttons for a selected key."""
    st.caption(f"Selected key: `{preview}`")
    col_toggle, col_delete, _ = st.columns([2, 2, 6])
    with col_toggle:
        if is_active:
            if st.button("Deactivate Key", key=f"deact{suffix}"):
                deactivate_key_dialog(key_id, preview)
        else:
            if st.button("Reactivate Key", key=f"react{suffix}"):
                reactivate_key_dialog(key_id, preview)
    with col_delete:
        if st.button("Delete Key Permanently", key=f"del{suffix}", type="primary"):
            delete_key_dialog(key_id, preview)


# --- SIDEBAR ---
with st.sidebar:
    st.write(f"Logged in as: **{st.session_state.user_info.get('email')}**")
    if st.button("Logout"):
        with get_client() as client:
            client.get("/logout")
        st.session_state.auth_cookies = None
        st.session_state.user_info = None
        st.rerun()

# --- PAGE TITLE ---
st.title("Admin: API Key Usage Tracking")

# ── TOP-10 SUMMARY ────────────────────────────────────────────────────────────
_col_sum_hdr, _col_sum_refresh, _col_sum_lifetime = st.columns([6, 1, 2])
_col_sum_hdr.subheader("Top 10 Keys — Last 7 Days")
if _col_sum_refresh.button("Refresh", key="refresh_summary"):
    st.session_state.ku_summary_data = None
    st.session_state.ku_lifetime_data = None

load_lifetime = _col_sum_lifetime.button("Load Lifetime Stats", key="load_lifetime")

# Fetch week data if not cached
if st.session_state.ku_summary_data is None:
    resp = safe_get("/usage/summary", params={"include_lifetime": "false"})
    if resp.status_code == 200:
        st.session_state.ku_summary_data = resp.json().get("keys", [])
    else:
        st.error("Could not load usage summary.")

# Fetch lifetime data when button clicked
if load_lifetime:
    with get_client() as client:
        resp = client.get("/usage/summary", params={"include_lifetime": "true"})
    if resp.status_code == 200:
        st.session_state.ku_lifetime_data = resp.json().get("keys", [])
    else:
        st.error("Could not load lifetime stats.")

summary_rows = st.session_state.ku_lifetime_data or st.session_state.ku_summary_data

if summary_rows:
    df_sum_full = pd.DataFrame(summary_rows)
    df_sum_full["week_bytes"] = pd.to_numeric(df_sum_full["week_bytes"], errors="coerce").fillna(0)
    df_sum_full["week_bytes_mb"] = (df_sum_full["week_bytes"] / 1_048_576).round(3)

    df_sum_full["status"] = df_sum_full["is_active"].map({True: "Active", False: "Inactive"})
    display_cols = ["user_email", "key_hash_preview", "status", "week_requests", "week_bytes_mb"]

    if st.session_state.ku_lifetime_data:
        df_sum_full["total_bytes"] = pd.to_numeric(
            df_sum_full["total_bytes"], errors="coerce"
        ).fillna(0)
        df_sum_full["total_bytes_mb"] = (df_sum_full["total_bytes"] / 1_048_576).round(3)
        display_cols += ["total_requests", "total_bytes_mb"]

    display_cols.append("last_used")

    col_rename = {
        "user_email": "User Email",
        "key_hash_preview": "Key Hash",
        "status": "Status",
        "week_requests": "Week Requests",
        "week_bytes_mb": "Week Data (MB)",
        "total_requests": "Lifetime Requests",
        "total_bytes_mb": "Lifetime Data (MB)",
        "last_used": "Last Used",
    }

    df_sum_display = df_sum_full[[c for c in display_cols if c in df_sum_full.columns]].rename(
        columns=col_rename
    )

    event_sum = st.dataframe(
        df_sum_display,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="summary_table",
    )

    selected_sum = event_sum.selection.rows
    if selected_sum:
        row = df_sum_full.iloc[selected_sum[0]]
        _render_key_actions(
            key_id=int(row["key_id"]),
            preview=row["key_hash_preview"],
            is_active=bool(row["is_active"]),
            suffix="_sum",
        )
    else:
        st.caption("Select a row to manage that key.")

elif st.session_state.ku_summary_data is not None:
    st.info("No usage data recorded yet.")

st.divider()

# ── SEARCH / BROWSE ───────────────────────────────────────────────────────────
st.subheader("Search Usage Records")

col_type, col_input, col_status, col_start, col_end, col_btn = st.columns(
    [2, 3, 2, 2, 2, 1], vertical_alignment="bottom"
)
with col_type:
    search_type = st.selectbox(
        "Search by",
        options=["email", "key_hash"],
        format_func=lambda x: "Email" if x == "email" else "Key Hash Prefix",
        index=0 if st.session_state.ku_search_type == "email" else 1,
        key="ku_search_type_input",
    )
with col_input:
    search_query = st.text_input(
        "Search",
        value=st.session_state.ku_search,
        placeholder="Enter email fragment or key hash prefix...",
        label_visibility="collapsed",
        key="ku_search_query_input",
    )
with col_status:
    _status_options = ["all", "active", "inactive"]
    key_status = st.selectbox(
        "Key Status",
        options=_status_options,
        format_func=lambda x: {
            "all": "All Keys",
            "active": "Active Only",
            "inactive": "Inactive Only",
        }[x],
        index=_status_options.index(st.session_state.ku_key_status),
        key="ku_key_status_input",
    )
with col_start:
    start_date = st.date_input(
        "From",
        value=st.session_state.ku_start_date,
        key="ku_start_date_input",
    )
with col_end:
    end_date = st.date_input(
        "To",
        value=st.session_state.ku_end_date,
        key="ku_end_date_input",
    )
with col_btn:
    search_clicked = st.button("Search", type="primary", key="ku_search_btn")

if search_clicked:
    st.session_state.ku_search = search_query
    st.session_state.ku_search_type = search_type
    st.session_state.ku_key_status = key_status
    st.session_state.ku_start_date = start_date
    st.session_state.ku_end_date = end_date
    st.session_state.ku_page = 1
    st.rerun()

# --- FETCH USAGE RECORDS ---
params = {
    "search": st.session_state.ku_search or None,
    "search_type": st.session_state.ku_search_type,
    "key_status": st.session_state.ku_key_status,
    "page": st.session_state.ku_page,
    "page_size": st.session_state.ku_page_size,
    "start_date": st.session_state.ku_start_date.isoformat(),
    "end_date": (st.session_state.ku_end_date + timedelta(days=1)).isoformat(),
}

with get_client() as client:
    rec_resp = client.get("/usage/search", params=params)

if rec_resp.status_code != 200:
    st.error(f"Failed to load usage records: {rec_resp.status_code}")
    st.stop()

rec_result = rec_resp.json()
records = rec_result.get("records", [])
total_pages = rec_result.get("pages", 1)
total_records = rec_result.get("total", 0)

if not records:
    st.info("No usage records found.")
else:
    df_rec_full = pd.DataFrame(records)
    df_rec_full["bytes_returned"] = pd.to_numeric(
        df_rec_full["bytes_returned"], errors="coerce"
    ).fillna(0)
    df_rec_full["bytes_mb"] = (df_rec_full["bytes_returned"] / 1_048_576).round(3)
    df_rec_full["status"] = df_rec_full["is_active"].map({True: "Active", False: "Inactive"})

    rec_display_cols = {
        "timestamp": "Timestamp",
        "user_email": "User Email",
        "key_hash_preview": "Key Hash",
        "status": "Key Status",
        "endpoint_type": "Endpoint",
        "output_format": "Format",
        "bytes_mb": "Data (MB)",
    }
    df_rec_display = df_rec_full[[c for c in rec_display_cols if c in df_rec_full.columns]].rename(
        columns=rec_display_cols
    )

    event_rec = st.dataframe(
        df_rec_display,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="records_table",
    )

    selected_rec = event_rec.selection.rows
    if selected_rec:
        row = df_rec_full.iloc[selected_rec[0]]
        _render_key_actions(
            key_id=int(row["key_id"]),
            preview=row["key_hash_preview"],
            is_active=bool(row["is_active"]),
            suffix="_rec",
        )
    else:
        st.caption("Select a row to manage that key.")

# --- PAGINATION ---
col_prev, col_info, col_next = st.columns([1, 4, 1])
with col_prev:
    if st.button("← Previous", disabled=(st.session_state.ku_page <= 1)):
        st.session_state.ku_page -= 1
        st.rerun()
with col_info:
    st.caption(
        f"Page {st.session_state.ku_page} of {total_pages}  |  {total_records:,} total records"
    )
with col_next:
    if st.button("Next →", disabled=(st.session_state.ku_page >= total_pages)):
        st.session_state.ku_page += 1
        st.rerun()
