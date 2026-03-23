import json
import matplotlib
import numpy as np
import pandas as pd
from pathlib import Path
import matplotlib.pyplot as plt
from scipy.stats import gaussian_kde

from weather_api.perf.monitor import RequestPerfCollector, StepTiming, load_perf_log


matplotlib.use("Agg")


_STEP_COLORS = {
    "hrrrzarr_download": "steelblue",
    "s3_upload": "darkorange",
    "register_raster": "crimson",
    "postgis_fetch": "seagreen",
    "format_result_da": "mediumpurple",
    "get_missing_timestamps": "goldenrod",
    "upload_pipeline_total": "slategray",
    "fetch_data": "teal",
}
_DEFAULT_COLOR = "gray"


def plot_request(
    source: Path | RequestPerfCollector,
    request_id: str | None = None,
    output_path: Path | None = None,
):
    if isinstance(source, RequestPerfCollector):
        steps = source.steps
        req_id = source.request_id
        total_ms = source.elapsed_ms()
        var = source.var
        shape_type = source.shape_type
        n_ts = source.n_timestamps
    else:
        path = Path(source)
        rows = []
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                if request_id is None or rec["request_id"] == request_id:
                    rows.append(rec)
        if not rows:
            raise ValueError(f"No matching request found in {path}")
        rec = rows[-1]
        steps = [
            StepTiming(
                step=s["step"],
                start_ms=s["start_ms"],
                duration_ms=s["duration_ms"],
                metadata=s.get("metadata", {}),
            )
            for s in rec["steps"]
        ]
        req_id = rec["request_id"]
        total_ms = rec["total_ms"]
        var = rec["var"]
        shape_type = rec["shape_type"]
        n_ts = rec["n_timestamps"]

    fig, ax = plt.subplots(figsize=(12, max(4, len(steps) * 0.4 + 2)))

    step_names = list(dict.fromkeys(s.step for s in steps))
    y_map = {name: i for i, name in enumerate(step_names)}

    for s in steps:
        y = y_map[s.step]
        color = _STEP_COLORS.get(s.step, _DEFAULT_COLOR)
        ax.barh(y, s.duration_ms, left=s.start_ms, height=0.6, color=color, alpha=0.7)

    ax.set_yticks(list(y_map.values()))
    ax.set_yticklabels(list(y_map.keys()))
    ax.set_xlabel("ms from request start")
    ax.set_xlim(0, total_ms * 1.05)
    ax.set_title(
        f"{req_id[:8]} | var={var} | shape={shape_type} | n_timestamps={n_ts} | total={total_ms:.0f}ms"
    )
    ax.invert_yaxis()
    fig.tight_layout()

    if output_path:
        fig.savefig(output_path)
    return fig


def plot_perf_log_summary(
    data: Path | pd.DataFrame,
    last_n: int = 100,
    output_path: "Path | None" = None,
) -> plt.Figure:
    match data:
        case Path():
            df = load_perf_log(data)
        case pd.DataFrame():
            df = data
        case _:
            raise ValueError(f"data must be a Path or Dataframe") 

    if df.empty:
        raise ValueError("No records found in perf log")

    # Keep only the last_n unique requests
    unique_ids = df["request_id"].unique()[-last_n:]
    df = df[df["request_id"].isin(unique_ids)]

    step_names = df["step"].unique()
    data_by_step = [df[df["step"] == s]["duration_ms"].dropna().tolist() for s in step_names]

    fig, ax = plt.subplots(figsize=(max(8, len(step_names) * 1.5), 6))
    ax.boxplot(data_by_step, labels=step_names, vert=True)
    ax.set_ylabel("duration_ms")
    ax.set_xlabel("step")
    ax.set_title(f"Step duration distribution (last {last_n} requests)")
    plt.xticks(rotation=30, ha="right")
    fig.tight_layout()

    if output_path:
        fig.savefig(output_path)
    return fig


def plot_perf_log_detailed(
    data: Path | pd.DataFrame,
    last_n: int = 100,
    output_path: "Path | None" = None,
) -> plt.Figure:
    """
    Per-step layout (left to right): box plot | one-sided KDE | jittered points.
    The three elements are placed beside each other with no overlap.
    KDE is one-sided (extends rightward from its base position).
    Jittered points are scattered along the duration_ms (y) axis.
    """
    match data:
        case Path():
            df = load_perf_log(data)
        case pd.DataFrame():
            df = data
        case _:
            raise ValueError(f"data must be a Path or Dataframe") 

    if df.empty:
        raise ValueError("No records found in perf log")

    unique_ids = df["request_id"].unique()[-last_n:]
    df = df[df["request_id"].isin(unique_ids)]

    step_names = list(df["step"].unique())
    n = len(step_names)
    data_by_step = [df[df["step"] == s]["duration_ms"].dropna().to_numpy() for s in step_names]

    # Layout constants (all in x-axis data units)
    GROUP_SPACING = 1.5   # distance between adjacent group centres
    BOX_OFFSET    = -0.45 # box centre relative to group centre
    BOX_WIDTH     = 0.22
    KDE_OFFSET    = -0.05 # KDE left edge relative to group centre
    KDE_MAX_WIDTH = 0.28  # rightward extent of KDE at its widest
    JIT_OFFSET    =  0.40 # jitter strip centre relative to group centre
    JIT_SPREAD    =  0.07 # ±x spread for jitter

    centers = [(i + 1) * GROUP_SPACING for i in range(n)]
    box_positions = [c + BOX_OFFSET for c in centers]

    rng = np.random.default_rng(0)
    fig, ax = plt.subplots(figsize=(max(8, n * 2.2), 6))

    bp = ax.boxplot(
        data_by_step,
        positions=box_positions,
        vert=True,
        patch_artist=True,
        widths=BOX_WIDTH,
        zorder=3,
        manage_ticks=False,
    )
    for patch in bp["boxes"]:
        patch.set(facecolor="white", alpha=0.85)

    colors = list(_STEP_COLORS.values())

    for i, (center, vals) in enumerate(zip(centers, data_by_step)):
        if len(vals) < 2:
            continue

        color = colors[i % len(colors)]

        # One-sided KDE — extends rightward from kde_base
        kde_base = center + KDE_OFFSET
        kde = gaussian_kde(vals, bw_method="scott")
        y_grid = np.linspace(vals.min(), vals.max(), 300)
        density = kde(y_grid)
        density_scaled = density / density.max() * KDE_MAX_WIDTH
        ax.fill_betweenx(
            y_grid,
            kde_base,
            kde_base + density_scaled,
            alpha=0.35,
            color=color,
            zorder=1,
        )
        ax.plot(kde_base + density_scaled, y_grid, lw=1.0, color=color, alpha=0.75, zorder=2)

        # Jittered points — scattered vertically along duration_ms
        jitter = rng.uniform(-JIT_SPREAD, JIT_SPREAD, size=len(vals))
        ax.scatter(
            center + JIT_OFFSET + jitter,
            vals,
            s=18,
            alpha=0.5,
            color=color,
            zorder=4,
            linewidths=0,
        )

    ax.set_ylabel("duration_ms")
    ax.set_xlabel("step")
    ax.set_title(f"Step duration distribution (last {last_n} requests) — box | KDE | points")
    ax.set_xticks(centers)
    ax.set_xticklabels(step_names, rotation=30, ha="right")
    ax.set_xlim(centers[0] - GROUP_SPACING * 0.6, centers[-1] + GROUP_SPACING * 0.6)
    fig.tight_layout()

    if output_path:
        fig.savefig(output_path)
    return fig
