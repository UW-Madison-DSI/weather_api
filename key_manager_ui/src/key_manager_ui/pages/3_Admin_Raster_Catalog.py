import os
from datetime import date, timedelta

import altair as alt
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


st.set_page_config(page_title="Admin: Raster Catalog", layout="wide", page_icon="⛈️")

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
    ("rc_start_date", date.today() - timedelta(days=7)),
    ("rc_end_date", date.today()),
    ("rc_segments", None),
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
st.title("Admin: Raster Catalog")

# ── SECTION A: SUMMARY ────────────────────────────────────────────────────────
_col_hdr, _col_refresh = st.columns([10, 1])
_col_hdr.subheader("Catalog Summary")
if _col_refresh.button("Refresh", key="refresh_catalog"):
    st.rerun()

cat_resp = safe_get("/catalog-stats")

if cat_resp.status_code == 503:
    st.warning(f"Raster catalog unavailable: {cat_resp.json().get('detail')}")
    st.stop()
elif cat_resp.status_code != 200:
    st.error("Could not load catalog statistics.")
    st.stop()

cat_data = cat_resp.json()
summary = cat_data.get("summary", {})
by_var = cat_data.get("by_variable", [])

# Top-level metrics
total = summary.get("total_tiles", 0)
oldest_all = summary.get("oldest_timepoint", "")
newest_all = summary.get("newest_timepoint", "")

col_total, col_oldest, col_newest = st.columns(3)
col_total.metric("Total Tiles", f"{total:,}")
col_oldest.metric("Oldest Timepoint", oldest_all[:16].replace("T", " ") if oldest_all else "—")
col_newest.metric("Newest Timepoint", newest_all[:16].replace("T", " ") if newest_all else "—")

if by_var:
    df_cat = pd.DataFrame(by_var)

    # Per-storage-type summary row
    st.divider()
    storage_types = sorted(df_cat["storage_type"].unique())
    storage_cols = st.columns(len(storage_types))
    for col, stype in zip(storage_cols, storage_types, strict=True):
        subset = df_cat[df_cat["storage_type"] == stype]
        count = subset["tile_count"].sum()
        oldest = subset["oldest"].min()
        newest = subset["newest"].max()
        col.metric(f"{stype} tiles", f"{count:,}")
        col.caption(
            f"Oldest: {oldest[:16].replace('T', ' ') if oldest else '—'}  \n"
            f"Newest: {newest[:16].replace('T', ' ') if newest else '—'}"
        )

    st.divider()

    # Grouped bar chart: tiles per variable coloured by storage type
    chart_summary = (
        alt.Chart(df_cat)
        .mark_bar()
        .encode(
            x=alt.X("data_var:N", title="Variable", sort=None),
            y=alt.Y("tile_count:Q", title="Tile Count"),
            color=alt.Color(
                "storage_type:N",
                scale=alt.Scale(domain=["in_db", "out_db"], range=["#2196F3", "#FF9800"]),
                legend=alt.Legend(title="Storage"),
            ),
            xOffset="storage_type:N",
            tooltip=[
                alt.Tooltip("data_var:N", title="Variable"),
                alt.Tooltip("storage_type:N", title="Storage"),
                alt.Tooltip("tile_count:Q", title="Tiles"),
                alt.Tooltip("oldest:T", title="Oldest", format="%Y-%m-%d %H:%M"),
                alt.Tooltip("newest:T", title="Newest", format="%Y-%m-%d %H:%M"),
            ],
        )
        .properties(width="container", height=300, title="Tiles by Variable and Storage Type")
    )
    st.altair_chart(chart_summary, width="stretch")

    # Pivot detail table
    st.caption("Full detail by variable and storage type")
    pivot = df_cat.pivot_table(
        index="data_var",
        columns="storage_type",
        values="tile_count",
        aggfunc="sum",
        fill_value=0,
    ).reset_index()
    pivot.columns.name = None
    st.dataframe(pivot, width="stretch", hide_index=True)
else:
    st.info("No catalog data found.")

st.divider()

# ── SECTION B: COVERAGE REPORT ────────────────────────────────────────────────
st.subheader("Data Coverage Report")
st.caption(
    "Shows contiguous time segments where data exists for each variable, coloured by storage type."
)

col_start, col_end, col_btn = st.columns([2, 2, 1], vertical_alignment="bottom")
with col_start:
    cov_start = st.date_input("From", value=st.session_state.rc_start_date, key="rc_start_input")
with col_end:
    cov_end = st.date_input("To", value=st.session_state.rc_end_date, key="rc_end_input")
with col_btn:
    run_coverage = st.button("Generate Report", type="primary", key="run_coverage")

if run_coverage:
    st.session_state.rc_start_date = cov_start
    st.session_state.rc_end_date = cov_end
    st.session_state.rc_segments = None  # clear cache to force refetch

    with get_client() as client:
        cov_resp = client.get(
            "/catalog-coverage",
            params={
                "start_date": cov_start.isoformat(),
                "end_date": (cov_end + timedelta(days=1)).isoformat(),
            },
        )
    if cov_resp.status_code == 200:
        st.session_state.rc_segments = cov_resp.json().get("segments", [])
    elif cov_resp.status_code == 503:
        st.warning(f"Coverage query unavailable: {cov_resp.json().get('detail')}")
    else:
        st.error("Could not load coverage data.")

if st.session_state.rc_segments is not None:
    segments = st.session_state.rc_segments
    if not segments:
        st.info("No coverage data found for this range.")
    else:
        df_cov = pd.DataFrame(segments)
        df_cov["start"] = pd.to_datetime(df_cov["start"], utc=True)
        df_cov["end"] = pd.to_datetime(df_cov["end"], utc=True)
        # Extend end by 1 hour so single-timepoint segments are visible as a bar
        df_cov["bar_end"] = df_cov["end"] + pd.Timedelta(hours=1)

        var_order = sorted(df_cov["data_var"].unique())

        gantt = (
            alt.Chart(df_cov)
            .mark_bar(size=18)
            .encode(
                x=alt.X("start:T", title="Time"),
                x2="bar_end:T",
                y=alt.Y("data_var:N", title="Variable", sort=var_order),
                color=alt.Color(
                    "storage_type:N",
                    scale=alt.Scale(domain=["in_db", "out_db"], range=["#2196F3", "#FF9800"]),
                    legend=alt.Legend(title="Storage"),
                ),
                tooltip=[
                    alt.Tooltip("data_var:N", title="Variable"),
                    alt.Tooltip("storage_type:N", title="Storage"),
                    alt.Tooltip("start:T", title="From", format="%Y-%m-%d %H:%M"),
                    alt.Tooltip("end:T", title="To", format="%Y-%m-%d %H:%M"),
                    alt.Tooltip("timepoint_count:Q", title="Timepoints"),
                ],
            )
            .properties(
                width="container",
                height=alt.Step(28),
                title=f"Coverage {cov_start} → {cov_end}",
            )
        )
        st.altair_chart(gantt, width="stretch")

        # Summary table below chart
        df_summary_cov = (
            df_cov.groupby(["data_var", "storage_type"])
            .agg(
                segments=("start", "count"),
                total_timepoints=("timepoint_count", "sum"),
                earliest=("start", "min"),
                latest=("end", "max"),
            )
            .reset_index()
        )
        df_summary_cov["earliest"] = df_summary_cov["earliest"].dt.strftime("%Y-%m-%d %H:%M")
        df_summary_cov["latest"] = df_summary_cov["latest"].dt.strftime("%Y-%m-%d %H:%M")
        st.caption("Coverage summary")
        st.dataframe(df_summary_cov, width="stretch", hide_index=True)
else:
    st.info("Set a date range and click Generate Report.")
