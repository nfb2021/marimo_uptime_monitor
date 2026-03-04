# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "marimo",
#     "duckdb>=1.0",
#     "httpx>=0.27",
#     "plotly>=5.18",
#     "pandas>=2.0",
# ]
# ///

import marimo

__generated_with = "0.9.0"
app = marimo.App(width="medium", app_title="Data Source Availability")


@app.cell
def _():
    import importlib
    from datetime import datetime, timezone

    import duckdb
    import marimo as mo
    import pandas as pd
    import plotly.graph_objects as go
    import plotly.io as pio

    import monitor_sources as _ms
    importlib.reload(_ms)
    from monitor_sources import DB_PATH

    # --- Dark theme for plotly ---
    DARK_TEMPLATE = go.layout.Template(
        layout=go.Layout(
            paper_bgcolor="#1e1e2e",
            plot_bgcolor="#1e1e2e",
            font=dict(color="#cdd6f4", family="Inter, system-ui, sans-serif"),
            xaxis=dict(
                gridcolor="#45475a",
                linecolor="#585b70",
                zerolinecolor="#585b70",
            ),
            yaxis=dict(
                gridcolor="#45475a",
                linecolor="#585b70",
                zerolinecolor="#585b70",
            ),
            legend=dict(bgcolor="rgba(0,0,0,0)"),
        )
    )
    pio.templates["dark_monitor"] = DARK_TEMPLATE
    pio.templates.default = "dark_monitor"

    # --- Colorblind-safe palette (Okabe-Ito, brightened for dark bg) ---
    SOURCE_STYLES: dict[str, dict] = {
        "GISTEMP CSV": {
            "color": "#56b4e9",  # sky blue
            "dash": "solid",
            "symbol": "circle",
        },
        "SOI text": {
            "color": "#e69f00",  # amber
            "dash": "dash",
            "symbol": "square",
        },
        "OPeNDAP SST": {
            "color": "#cc79a7",  # rose
            "dash": "dot",
            "symbol": "diamond",
        },
    }

    STATUS_UP_COLOR = "#a6e3a1"   # soft green (high contrast on dark)
    STATUS_DOWN_COLOR = "#f38ba8"  # soft red-pink
    return (
        DB_PATH,
        SOURCE_STYLES,
        STATUS_DOWN_COLOR,
        STATUS_UP_COLOR,
        datetime,
        duckdb,
        go,
        mo,
        pd,
        timezone,
    )


# ---------------------------------------------------------------------------
# Reactive state: holds the dataframe.  Charts only re-render when the
# setter is called with genuinely new data (i.e. row count changed).
# ---------------------------------------------------------------------------


@app.cell
def _(mo, pd):
    get_df, set_df = mo.state(pd.DataFrame())
    return get_df, set_df


# ---------------------------------------------------------------------------
# Controls: manual check button + auto-refresh timer
# ---------------------------------------------------------------------------


@app.cell
def _(mo):
    check_now_button = mo.ui.run_button(
        label="Check now",
        tooltip="Run an availability check and write results to the database.",
        kind="warn",
    )
    probe_interval = mo.ui.refresh(
        options=["1m", "5m", "15m", "30m", "1h"],
        default_interval="30m",
        label="Probe interval",
    )
    refresh = mo.ui.refresh(
        options=["10s", "30s", "1m", "5m"],
        default_interval="10s",
        label="Poll DB",
    )
    mo.hstack([check_now_button, probe_interval, refresh], justify="end", gap=1)
    return check_now_button, probe_interval, refresh


# ---------------------------------------------------------------------------
# Manual check: runs the monitor, writes to DB, then bumps state
# ---------------------------------------------------------------------------


@app.cell
async def _(DB_PATH, check_now_button, datetime, duckdb, mo, pd, set_df, timezone):
    mo.stop(not check_now_button.value)

    from monitor_sources import _ensure_db, check_all_sources, store_results

    _results = await check_all_sources()
    _ts = datetime.now(tz=timezone.utc)
    _con = _ensure_db(DB_PATH)
    store_results(_con, _results, _ts)

    _fresh: pd.DataFrame = _con.execute(
        "SELECT * FROM checks ORDER BY timestamp"
    ).fetchdf()
    _con.close()
    set_df(_fresh)

    _lines = []
    for _r in _results:
        _icon = "OK" if _r.reachable else "DOWN"
        _latency = f"{_r.response_time_ms:.0f} ms" if _r.response_time_ms else "—"
        _lines.append(f"- **{_r.source}**: {_icon} ({_latency})")

    mo.callout(
        mo.md("**Check complete**\n\n" + "\n".join(_lines)),
        kind="success",
    )
    return


# ---------------------------------------------------------------------------
# Auto-probe: fires on the probe_interval timer, same logic as manual check
# ---------------------------------------------------------------------------


@app.cell
async def _(DB_PATH, datetime, duckdb, pd, probe_interval, set_df, timezone):
    probe_interval.value  # subscribe to the probe timer

    from monitor_sources import _ensure_db as _db_init
    from monitor_sources import check_all_sources as _check
    from monitor_sources import store_results as _store

    _results = await _check()
    _ts = datetime.now(tz=timezone.utc)
    _con = _db_init(DB_PATH)
    _store(_con, _results, _ts)

    _fresh: pd.DataFrame = _con.execute(
        "SELECT * FROM checks ORDER BY timestamp"
    ).fetchdf()
    _con.close()
    set_df(_fresh)
    return


# ---------------------------------------------------------------------------
# Poller: cheap DB row-count check on every refresh tick.
# Only pushes new data into state when rows were actually added.
# ---------------------------------------------------------------------------


@app.cell
def _(DB_PATH, duckdb, get_df, mo, pd, refresh, set_df):
    refresh.value  # subscribe to the timer

    if not DB_PATH.exists():
        mo.stop(
            True,
            mo.md(
                "**No database found.** Run "
                "`uv run python monitor_sources.py --once` first to create "
                f"`{DB_PATH}`."
            ),
        )

    _con = duckdb.connect(str(DB_PATH), read_only=True)
    _new_count: int = _con.execute("SELECT count(*) FROM checks").fetchone()[0]
    _old_count = len(get_df())

    if _new_count != _old_count:
        _fresh: pd.DataFrame = _con.execute(
            "SELECT * FROM checks ORDER BY timestamp"
        ).fetchdf()
        set_df(_fresh)

    _con.close()
    return


# ---------------------------------------------------------------------------
# From here on, every cell reads `get_df()`.
# They only re-run when `set_df(...)` is called with new data.
# ---------------------------------------------------------------------------


@app.cell
def _(mo):
    mo.md("""# Data Source Availability Dashboard""")
    return


@app.cell
def _(STATUS_DOWN_COLOR, STATUS_UP_COLOR, get_df, mo, pd):
    _df = get_df()
    _latest: pd.DataFrame = (
        _df.sort_values("timestamp")
        .groupby("source")
        .tail(1)
        .reset_index(drop=True)
    )

    _cards = []
    for _, _row in _latest.iterrows():
        _up = bool(_row["reachable"])
        _bg = "rgba(166,227,161,0.15)" if _up else "rgba(243,139,168,0.15)"
        _border = STATUS_UP_COLOR if _up else STATUS_DOWN_COLOR
        _icon = "UP" if _up else "DOWN"
        _latency = (
            f"{_row['response_time_ms']:.0f} ms"
            if pd.notna(_row["response_time_ms"])
            else "—"
        )
        _error_text = f"  \nError: `{_row['error']}`" if _row["error"] else ""
        _ts_str = _row["timestamp"].strftime("%Y-%m-%d %H:%M UTC")

        _cards.append(
            mo.md(
                f"<div style='"
                f"background:{_bg};"
                f"border-left:4px solid {_border};"
                f"border-radius:8px;"
                f"padding:12px 16px;"
                f"'>"
                f"<strong style='font-size:1.1em'>{_row['source']}</strong><br>"
                f"<span style='color:{_border};font-weight:700;"
                f"font-size:1.3em'>{_icon}</span><br>"
                f"Latency: {_latency}<br>"
                f"<span style='opacity:0.7;font-size:0.85em'>{_ts_str}</span>"
                f"{_error_text}"
                f"</div>"
            )
        )

    mo.hstack(_cards, gap=1)
    return


@app.cell
def _(SOURCE_STYLES, STATUS_DOWN_COLOR, STATUS_UP_COLOR, get_df, go, mo, pd):
    _df = get_df()
    fig_timeline = go.Figure()

    # Small vertical offset per source so lines cluster but don't overlap.
    _sources = list(SOURCE_STYLES.keys())
    _n = len(_sources)
    _jitter_step = 0.06  # offset between lines

    for _i, _src in enumerate(_sources):
        _style = SOURCE_STYLES[_src]
        _offset = (_i - (_n - 1) / 2) * _jitter_step  # center around 0
        _src_df: pd.DataFrame = _df[_df["source"] == _src].sort_values("timestamp")
        if _src_df.empty:
            continue

        _y = _src_df["reachable"].astype(float) + _offset
        _marker_colors = [
            STATUS_UP_COLOR if r else STATUS_DOWN_COLOR
            for r in _src_df["reachable"]
        ]

        fig_timeline.add_trace(
            go.Scatter(
                x=_src_df["timestamp"],
                y=_y,
                mode="lines+markers",
                line=dict(
                    color=_style["color"],
                    dash=_style["dash"],
                    width=2.5,
                    shape="hv",
                ),
                marker=dict(
                    color=_marker_colors,
                    symbol=_style["symbol"],
                    size=10,
                    line=dict(width=1.5, color="rgba(255,255,255,0.3)"),
                ),
                name=_src,
                hovertemplate=(
                    "<b>%{fullData.name}</b><br>"
                    "Time: %{x|%Y-%m-%d %H:%M}<br>"
                    "Status: %{customdata}<extra></extra>"
                ),
                customdata=[
                    "UP" if r else "DOWN" for r in _src_df["reachable"]
                ],
            )
        )

    fig_timeline.update_layout(
        yaxis=dict(
            tickvals=[0, 1],
            ticktext=["DOWN", "UP"],
            range=[-0.25, 1.25],
            showgrid=False,
        ),
        xaxis=dict(showgrid=True),
        height=260,
        margin=dict(l=60, r=20, t=10, b=40),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
    )

    mo.vstack([
        mo.md("## Uptime / Downtime Timeline"),
        mo.ui.plotly(fig_timeline),
    ])
    return


@app.cell
def _(SOURCE_STYLES, get_df, go, mo, pd):
    _df = get_df()
    _df_ok: pd.DataFrame = _df[_df["reachable"]].copy()

    fig_latency = go.Figure()

    for _src, _style in SOURCE_STYLES.items():
        _src_df = _df_ok[_df_ok["source"] == _src].sort_values("timestamp")
        if _src_df.empty:
            continue

        fig_latency.add_trace(
            go.Scatter(
                x=_src_df["timestamp"],
                y=_src_df["response_time_ms"],
                mode="lines+markers",
                line=dict(
                    color=_style["color"],
                    dash=_style["dash"],
                    width=2.5,
                ),
                marker=dict(
                    color=_style["color"],
                    symbol=_style["symbol"],
                    size=8,
                    line=dict(width=1, color="rgba(255,255,255,0.2)"),
                ),
                name=_src,
                hovertemplate=(
                    "<b>%{fullData.name}</b><br>"
                    "Time: %{x|%Y-%m-%d %H:%M}<br>"
                    "Latency: %{y:.0f} ms<extra></extra>"
                ),
            )
        )

    fig_latency.update_layout(
        yaxis_title="Response time (ms)",
        height=320,
        margin=dict(l=60, r=20, t=10, b=40),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
    )

    mo.vstack([
        mo.md("## Response Time Trends"),
        mo.ui.plotly(fig_latency),
    ])
    return


@app.cell
def _(get_df, mo):
    _df = get_df()
    _total = len(_df)
    _up = int(_df["reachable"].sum())
    _pct = (_up / _total * 100) if _total > 0 else 0

    mo.md(
        f"## Summary\n\n"
        f"**{_total}** checks total · "
        f"**{_up}** successful ({_pct:.1f}%) · "
        f"**{_total - _up}** failed"
    )
    return


if __name__ == "__main__":
    app.run()
