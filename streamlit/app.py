"""
Indian Mandi Price Intelligence Dashboard
Easy-to-read, numbers-first, plain-English agricultural price tracker.
"""

import os, time, json, logging
from datetime import datetime, timedelta, date
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger("dashboard")

DATA_DIR   = Path(os.getenv("DATA_DIR", "./data"))
GOLD_PATH  = DATA_DIR / "gold" / "mandi_gold"
ALERTS_DIR = DATA_DIR / "alerts"
REFRESH_S  = 60

COMMODITY_INFO = {
    "Tomato":    {"emoji": "🍅", "note": "Highly seasonal — spikes in summer & winter"},
    "Onion":     {"emoji": "🧅", "note": "Major export crop; drought causes sharp spikes"},
    "Rice":      {"emoji": "🌾", "note": "Govt MSP-backed; generally stable"},
    "Wheat":     {"emoji": "🌿", "note": "Rabi crop; prices rise before harvest (Mar–Apr)"},
    "Cotton":    {"emoji": "🌸", "note": "Kharif crop; driven by textile industry demand"},
    "Potato":    {"emoji": "🥔", "note": "Cold-storage dependent; UP is largest producer"},
    "Maize":     {"emoji": "🌽", "note": "Feed grain; poultry demand holds prices up"},
    "Soybean":   {"emoji": "🫘", "note": "Oilseed; very sensitive to monsoon"},
    "Sugarcane": {"emoji": "🎋", "note": "Govt FRP sets the minimum price floor"},
    "Mustard":   {"emoji": "🌼", "note": "Rabi oilseed; edible oil prices drive it"},
}
STATE_REGIONS = {
    "Maharashtra": "West",  "Gujarat": "West",     "Rajasthan": "West",
    "Uttar Pradesh": "North","Punjab": "North",
    "Karnataka": "South",   "Andhra Pradesh": "South","Tamil Nadu": "South",
    "Madhya Pradesh": "Central",
    "West Bengal": "East",
}

# ─────────────────────────────────────────────────────────────────────────────
# Page config
# ─────────────────────────────────────────────────────────────────────────────
st.set_page_config(page_title="Mandi Price Watch", page_icon="🌾",
                   layout="wide", initial_sidebar_state="expanded")

st.markdown("""
<style>
.block-container{padding-top:.6rem;padding-bottom:0}
div[data-testid="metric-container"]{
    background:linear-gradient(135deg,#f1f8e9,#e8f5e9);
    border:1px solid #a5d6a7;border-radius:10px;padding:12px 16px;
    box-shadow:0 2px 4px rgba(0,0,0,.06)}
.card-up{background:#e8f5e9;border-left:5px solid #2e7d32;
    padding:10px 14px;border-radius:6px;margin:4px 0}
.card-down{background:#fce4ec;border-left:5px solid #c62828;
    padding:10px 14px;border-radius:6px;margin:4px 0}
.card-neutral{background:#fff8e1;border-left:5px solid #f9a825;
    padding:10px 14px;border-radius:6px;margin:4px 0}
.info-box{background:#e3f2fd;border-left:4px solid #1976d2;
    padding:10px 14px;border-radius:4px;margin:8px 0}
.big-num{font-size:2rem;font-weight:700;color:#1b5e20}
.tag-green{background:#c8e6c9;color:#1b5e20;border-radius:12px;
    padding:2px 10px;font-size:.8rem;font-weight:600}
.tag-red{background:#ffcdd2;color:#b71c1c;border-radius:12px;
    padding:2px 10px;font-size:.8rem;font-weight:600}
.tag-gray{background:#f5f5f5;color:#555;border-radius:12px;
    padding:2px 10px;font-size:.8rem;font-weight:600}
</style>
""", unsafe_allow_html=True)


# ─────────────────────────────────────────────────────────────────────────────
# Data loaders
# ─────────────────────────────────────────────────────────────────────────────
@st.cache_data(ttl=REFRESH_S)
def load_gold() -> pd.DataFrame:
    if not GOLD_PATH.exists():
        return pd.DataFrame()
    try:
        from deltalake import DeltaTable
        df = DeltaTable(str(GOLD_PATH)).to_pandas()
        df["price_date"] = pd.to_datetime(df["price_date"]).dt.tz_convert(None)
        for col in ("commodity", "mandi", "state"):
            df[col] = df[col].str.title()
        return df
    except Exception as exc:
        logger.warning(f"deltalake failed: {exc}")
        return pd.DataFrame()


@st.cache_data(ttl=REFRESH_S)
def compute_price_changes(df: pd.DataFrame) -> pd.DataFrame:
    """Daily / weekly / monthly price change per commodity."""
    rows = []
    for commodity in sorted(df["commodity"].unique()):
        cdf = (df[df["commodity"] == commodity]
               .groupby("price_date")["avg_price"].mean().sort_index())
        if cdf.empty:
            continue
        today_price = cdf.iloc[-1]
        today_date  = cdf.index[-1]

        def _chg(days):
            cutoff = today_date - pd.Timedelta(days=days)
            hist = cdf[cdf.index <= cutoff]
            ref  = hist.iloc[-1] if not hist.empty else today_price
            chg  = today_price - ref
            pct  = (chg / ref * 100) if ref else 0.0
            return round(chg, 0), round(pct, 1)

        d_chg, d_pct = _chg(1)
        w_chg, w_pct = _chg(7)
        m_chg, m_pct = _chg(30)

        avg_30d = cdf[cdf.index >= today_date - pd.Timedelta(days=30)].mean()
        vs_avg  = round((today_price - avg_30d) / avg_30d * 100, 1) if avg_30d else 0.0

        # Trend label from 7-day slope
        recent = cdf.tail(7)
        if len(recent) >= 3:
            slope = recent.iloc[-1] - recent.iloc[0]
            std   = recent.std() if recent.std() > 0 else 1
            trend = ("↑ Rising" if slope > std * 0.3
                     else "↓ Falling" if slope < -std * 0.3
                     else "→ Stable")
        else:
            trend = "→ Stable"

        # Simple traffic light vs 30-day avg
        light = ("🟢 Cheap" if vs_avg < -5
                 else "🔴 Expensive" if vs_avg > 5
                 else "🟡 Normal")

        info = COMMODITY_INFO.get(commodity, {"emoji": "🌱"})
        rows.append(dict(
            commodity=commodity, emoji=info["emoji"],
            today_price=round(today_price, 0),
            daily_chg=d_chg, daily_pct=d_pct,
            week_chg=w_chg,  week_pct=w_pct,
            month_chg=m_chg, month_pct=m_pct,
            avg_30d=round(avg_30d, 0), vs_avg_pct=vs_avg,
            trend=trend, light=light,
        ))
    return pd.DataFrame(rows)


def _arrow(val):
    return "▲" if val > 0 else ("▼" if val < 0 else "—")

def _color_chg(val):
    return "🟢" if val > 0 else ("🔴" if val < 0 else "⚪")

def fmt_chg(chg, pct):
    sign = "+" if chg >= 0 else ""
    return f"{sign}₹{chg:,.0f}  ({sign}{pct:.1f}%)"


# ─────────────────────────────────────────────────────────────────────────────
# Load
# ─────────────────────────────────────────────────────────────────────────────
df_all = load_gold()

# ─────────────────────────────────────────────────────────────────────────────
# Header
# ─────────────────────────────────────────────────────────────────────────────
hc1, hc2 = st.columns([3, 1])
with hc1:
    st.title("🌾 Indian Mandi Price Watch")
    st.caption(
        "Wholesale agricultural prices across India — updated every 6 hours via Airflow + PySpark + Delta Lake. "
        "All prices in **₹ per quintal** (1 quintal = 100 kg)."
    )
with hc2:
    if not df_all.empty:
        mx = df_all["price_date"].max().date()
        age = (date.today() - mx).days
        st.metric("Data as of", str(mx), delta=f"{'Live' if age==0 else f'{age}d ago'}")
        st.metric("Total records", f"{len(df_all):,}")

with st.expander("❓ New here? Start reading — What is a Mandi? What is a Quintal?"):
    st.markdown("""
**🏪 What is a Mandi?**
A Mandi is a government-regulated wholesale market where farmers bring their harvest to sell to
traders and processors. Think of it as a farmers' market but at a massive industrial scale —
thousands of tonnes of vegetables, grains, and oilseeds change hands every day.

**⚖️ What is a Quintal?**
A unit of weight = **100 kg**. So ₹2,000/quintal means ₹20 per kg.

**📊 What is Modal Price (Avg Price here)?**
The price at which the highest number of transactions happened on that day.
It's the most "typical" price a farmer received.

**📦 What is Arrival (Total Quantity)?**
How many quintals of a commodity physically arrived at the mandi that day.
High arrival → more supply → usually lower prices. Low arrival → scarce → prices go up.

**⚡ What is Volatility?**
How much prices differ across mandis. High volatility = same crop priced very differently in
different cities, which often signals a supply-chain or transport problem.

**🛣️ How does this pipeline work?**
```
Agmarknet API (Data.gov.in)  →  Raw JSON (Bronze)  →  PySpark Clean (Silver)  →  PySpark Aggregate (Gold)  →  This Dashboard
```
The pipeline runs on Apache Airflow every 6 hours, so prices update 4 times a day.
""")

if df_all.empty:
    st.error("Gold layer not found. Run: `python scripts/ingest_data.py --backfill && python scripts/spark_transform.py`")
    st.stop()

# ─────────────────────────────────────────────────────────────────────────────
# Sidebar
# ─────────────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.header("🔧 Filters")
    all_commodities = sorted(df_all["commodity"].unique())
    all_states      = sorted(df_all["state"].unique())
    all_mandis      = sorted(df_all["mandi"].unique())
    min_date        = df_all["price_date"].min().date()
    max_date        = df_all["price_date"].max().date()

    selected_commodities = st.multiselect("Commodities", all_commodities,
                                          default=all_commodities[:5])
    selected_states      = st.multiselect("States", all_states, default=all_states)
    date_range = st.date_input("Date range",
                               value=(max(min_date, max_date - timedelta(days=29)), max_date),
                               min_value=min_date, max_value=max_date)
    st.divider()
    chart2_commodity  = st.selectbox("🛒 Shopping Guide — pick crop",
                                      selected_commodities if selected_commodities else all_commodities)
    anomaly_threshold = st.slider("Anomaly alert threshold (%)", 5, 50, 20, 5,
                                  help="Flag a price as unusual if it moves more than this % in one day")
    show_ma           = st.checkbox("Show 7-day trend line", value=True)
    st.divider()
    auto_refresh = st.checkbox("Auto-refresh (60 s)")
    st.divider()
    st.markdown(f"**Pipeline**\n- Data up to: `{max_date}`\n- Records: `{len(df_all):,}`\n"
                f"- Commodities: `{len(all_commodities)}`\n- States: `{len(all_states)}`")

# ─────────────────────────────────────────────────────────────────────────────
# Derived frames
# ─────────────────────────────────────────────────────────────────────────────
if len(date_range) == 2:
    start_dt, end_dt = pd.Timestamp(date_range[0]), pd.Timestamp(date_range[1])
else:
    start_dt = end_dt = pd.Timestamp(date_range[0])

df_window = df_all[(df_all["price_date"] >= start_dt) & (df_all["price_date"] <= end_dt)]
df_filtered = df_window[df_window["commodity"].isin(selected_commodities)
                        & df_window["state"].isin(selected_states)]

# Full price history limited to the user's commodity + state selection (no date window)
df_cs_filtered = df_all[df_all["commodity"].isin(selected_commodities)
                        & df_all["state"].isin(selected_states)]
_ref = df_cs_filtered if not df_cs_filtered.empty else df_all
_ref_max = _ref["price_date"].max()

latest_day  = _ref[_ref["price_date"] == _ref_max]
prev_day    = _ref[_ref["price_date"].dt.date == (_ref_max.date() - timedelta(days=1))]

chg_df = compute_price_changes(df_cs_filtered)

anomaly_df = pd.DataFrame()
if not df_cs_filtered.empty:
    df2 = df_cs_filtered.copy(); df2["dt"] = df2["price_date"].dt.date
    dates_sorted = sorted(df2["dt"].unique(), reverse=True)
    if len(dates_sorted) >= 2:
        t = df2[df2["dt"] == dates_sorted[0]][["commodity","mandi","state","avg_price"]]
        p = df2[df2["dt"] == dates_sorted[1]][["commodity","mandi","state","avg_price"]]
        mg = t.merge(p, on=["commodity","mandi","state"], suffixes=("_today","_prev"))
        mg["change_pct"] = ((mg["avg_price_today"]-mg["avg_price_prev"])/mg["avg_price_prev"]*100).round(2)
        anomaly_df = mg[mg["change_pct"].abs() > anomaly_threshold].sort_values("change_pct",ascending=False)


# ─────────────────────────────────────────────────────────────────────────────
# FILTER CONTEXT — show what's being analysed
# ─────────────────────────────────────────────────────────────────────────────
_all_comm_set   = set(all_commodities)
_all_state_set  = set(all_states)
_sel_comm_set   = set(selected_commodities)
_sel_state_set  = set(selected_states)
_is_all_comm    = _sel_comm_set == _all_comm_set
_is_all_states  = _sel_state_set == _all_state_set

def _fmt_list(items, n=4):
    shown = list(items)[:n]
    tail  = f" +{len(items)-n} more" if len(items) > n else ""
    return ", ".join(shown) + tail

if not _is_all_comm or not _is_all_states:
    _ctx_parts = []
    if not _is_all_comm:
        _ctx_parts.append(f"**Crops ({len(selected_commodities)}):** {_fmt_list(selected_commodities)}")
    if not _is_all_states:
        _ctx_parts.append(f"**States ({len(selected_states)}):** {_fmt_list(selected_states, 3)}")
    st.info(
        "🔍 **Filtered analysis** — " + " · ".join(_ctx_parts) +
        "  \n_All metrics, scorecards, and charts below reflect only this selection. "
        "Adjust filters in the sidebar to change scope._"
    )
else:
    st.caption("💡 Showing all commodities and states — use sidebar filters to narrow the analysis.")

# ─────────────────────────────────────────────────────────────────────────────
# TOP BANNER — plain-English daily summary
# ─────────────────────────────────────────────────────────────────────────────
st.markdown("### 📣 Today's Market in Plain English")

if not chg_df.empty:
    up_count   = (chg_df["daily_pct"] > 0).sum()
    down_count = (chg_df["daily_pct"] < 0).sum()
    flat_count = (chg_df["daily_pct"] == 0).sum()

    best_buy   = chg_df.loc[chg_df["vs_avg_pct"].idxmin()]
    biggest_up = chg_df.loc[chg_df["daily_pct"].idxmax()]
    biggest_dn = chg_df.loc[chg_df["daily_pct"].idxmin()]

    bc1, bc2, bc3, bc4 = st.columns(4)
    bc1.metric("📈 Crops up today",   up_count,   help="Commodities with a price increase vs yesterday")
    bc2.metric("📉 Crops down today", down_count, help="Commodities with a price decrease vs yesterday")
    bc3.metric("🛒 Best Buy Today",
               f"{best_buy['emoji']} {best_buy['commodity']}",
               f"{best_buy['vs_avg_pct']:+.1f}% vs 30d avg",
               delta_color="inverse",
               help="This crop is the most below its 30-day average — good time to buy")
    bc4.metric("🔥 Biggest Mover",
               f"{biggest_up['emoji']} {biggest_up['commodity']}",
               f"{biggest_up['daily_pct']:+.1f}% today",
               help="Crop with the largest single-day price increase")

    banner_parts = []
    if up_count > down_count:
        banner_parts.append(f"**Most crops are more expensive than yesterday** ({up_count} up, {down_count} down).")
    elif down_count > up_count:
        banner_parts.append(f"**Most crops are cheaper than yesterday** ({down_count} down, {up_count} up).")
    else:
        banner_parts.append("**Prices are mostly stable today.**")

    if best_buy["vs_avg_pct"] < -5:
        banner_parts.append(
            f"**{best_buy['emoji']} {best_buy['commodity']}** is {abs(best_buy['vs_avg_pct']):.0f}% "
            f"CHEAPER than its 30-day average — a good buying opportunity."
        )
    if biggest_up["daily_pct"] > 10:
        banner_parts.append(
            f"**{biggest_up['emoji']} {biggest_up['commodity']}** jumped "
            f"{biggest_up['daily_pct']:.1f}% overnight — watch this crop."
        )
    if biggest_dn["daily_pct"] < -10:
        banner_parts.append(
            f"**{biggest_dn['emoji']} {biggest_dn['commodity']}** dropped "
            f"{abs(biggest_dn['daily_pct']):.1f}% overnight."
        )

    st.info("  ".join(banner_parts))

st.divider()


# ─────────────────────────────────────────────────────────────────────────────
# PRICE CHANGE SCORECARD — daily / weekly / monthly in numbers
# ─────────────────────────────────────────────────────────────────────────────
st.markdown("### 💰 Price Changes at a Glance — Daily · Weekly · Monthly")
st.caption(
    "All price changes shown in **₹ per quintal** AND **%**. "
    "🟢 = price went UP (good for sellers, bad for buyers) · "
    "🔴 = price went DOWN · ⚪ = unchanged."
)

if not chg_df.empty:
    sc_cols = st.columns(min(5, len(chg_df)))
    for i, (_, row) in enumerate(chg_df.iterrows()):
        col = sc_cols[i % len(sc_cols)]
        with col:
            d_ico = _color_chg(row["daily_pct"])
            w_ico = _color_chg(row["week_pct"])
            m_ico = _color_chg(row["month_pct"])
            st.markdown(f"""
**{row['emoji']} {row['commodity']}**
`₹{row['today_price']:,.0f}/qtl`

{row['light']} &nbsp; {row['trend']}

| Period | Change (₹) | Change (%) |
|--------|-----------|------------|
| Today  | {d_ico} `{'+' if row['daily_chg']>=0 else ''}₹{row['daily_chg']:,.0f}` | `{row['daily_pct']:+.1f}%` |
| Week   | {w_ico} `{'+' if row['week_chg']>=0 else ''}₹{row['week_chg']:,.0f}` | `{row['week_pct']:+.1f}%` |
| Month  | {m_ico} `{'+' if row['month_chg']>=0 else ''}₹{row['month_chg']:,.0f}` | `{row['month_pct']:+.1f}%` |

_30d avg: ₹{row['avg_30d']:,.0f}_
""")
    st.caption(
        "**How to read this:** Each card shows a commodity's current price and how much it changed "
        "in the last day, last 7 days, and last 30 days. "
        "The 🟢/🔴 icons show direction. The traffic light (🟢 Cheap / 🟡 Normal / 🔴 Expensive) "
        "compares today's price to the 30-day average."
    )

st.divider()


# ─────────────────────────────────────────────────────────────────────────────
# TABS
# ─────────────────────────────────────────────────────────────────────────────
tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
    "📊 Market Pulse",
    "🗺️ Overview",
    "📈 Price Trends",
    "🛒 Shopping Guide",
    "🚨 Alerts",
    "🔍 Data",
])


# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — MARKET PULSE (enhanced summary)
# ══════════════════════════════════════════════════════════════════════════════
with tab1:
    st.markdown("""
**What is this tab?**
A single-screen summary of everything important — which crops are rising, which are falling,
and what you should pay attention to today.
""")

    # ── Big change table ───────────────────────────────────────────────────────
    st.subheader("📋 Full Price Change Table — All Commodities")
    st.caption(
        "This table shows every commodity with its current price and changes over different time periods. "
        "Click any column header to sort. Green = price increased · Red = decreased."
    )

    if not chg_df.empty:
        display = chg_df.copy()
        display["Commodity"]   = display["emoji"] + "  " + display["commodity"]
        display["Today (₹)"]   = display["today_price"].apply(lambda v: f"₹{v:,.0f}")
        display["Status"]      = display["light"] + "  " + display["trend"]
        display["Daily ₹"]     = display.apply(lambda r: f"{'+' if r.daily_chg>=0 else ''}₹{r.daily_chg:,.0f}", axis=1)
        display["Daily %"]     = display["daily_pct"].apply(lambda v: f"{v:+.1f}%")
        display["Weekly ₹"]    = display.apply(lambda r: f"{'+' if r.week_chg>=0 else ''}₹{r.week_chg:,.0f}", axis=1)
        display["Weekly %"]    = display["week_pct"].apply(lambda v: f"{v:+.1f}%")
        display["Monthly ₹"]   = display.apply(lambda r: f"{'+' if r.month_chg>=0 else ''}₹{r.month_chg:,.0f}", axis=1)
        display["Monthly %"]   = display["month_pct"].apply(lambda v: f"{v:+.1f}%")
        display["vs 30d Avg"]  = display["vs_avg_pct"].apply(lambda v: f"{v:+.1f}%")
        display["30d Avg (₹)"] = display["avg_30d"].apply(lambda v: f"₹{v:,.0f}")

        st.dataframe(
            display[["Commodity","Today (₹)","Status",
                      "Daily ₹","Daily %",
                      "Weekly ₹","Weekly %",
                      "Monthly ₹","Monthly %",
                      "vs 30d Avg","30d Avg (₹)"]],
            use_container_width=True, hide_index=True,
        )

    # ── Rising vs falling chart ────────────────────────────────────────────────
    st.subheader("📊 Who's Up, Who's Down — Daily Price Change (%)")
    st.caption(
        "Bars going RIGHT (green) = price increased today. Bars going LEFT (red) = price decreased. "
        "Longer bar = bigger move."
    )

    if not chg_df.empty:
        bc = chg_df.sort_values("daily_pct")
        colors = ["#c62828" if v < 0 else "#2e7d32" for v in bc["daily_pct"]]
        labels = bc["emoji"] + " " + bc["commodity"]

        fig_bar = go.Figure(go.Bar(
            x=bc["daily_pct"], y=labels,
            orientation="h",
            marker_color=colors,
            text=bc["daily_pct"].apply(lambda v: f"{v:+.1f}%"),
            textposition="outside",
            customdata=bc[["today_price","daily_chg"]].values,
            hovertemplate="<b>%{y}</b><br>Change: %{x:+.1f}%<br>Today: ₹%{customdata[0]:,.0f}<br>Δ ₹%{customdata[1]:+,.0f}<extra></extra>",
        ))
        fig_bar.add_vline(x=0, line_width=1.5, line_color="black")
        fig_bar.update_layout(
            plot_bgcolor="#fafafa", height=360,
            xaxis_title="Daily Price Change (%)",
            yaxis_title="", xaxis_zeroline=False,
        )
        st.plotly_chart(fig_bar, use_container_width=True)

    # ── Weekly vs Monthly grouped ──────────────────────────────────────────────
    st.subheader("📅 Week vs Month — How Far Have Prices Moved?")
    st.caption(
        "Each group of bars shows: last 7 days (dark) vs last 30 days (light). "
        "If the 30-day bar is much bigger than the 7-day one, the price moved mostly earlier in the month."
    )

    if not chg_df.empty:
        fig_wm = go.Figure()
        fig_wm.add_trace(go.Bar(
            name="7-day change (%)",
            x=chg_df["emoji"] + " " + chg_df["commodity"],
            y=chg_df["week_pct"],
            marker_color="#1565c0",
            text=chg_df["week_pct"].apply(lambda v: f"{v:+.1f}%"),
            textposition="outside",
        ))
        fig_wm.add_trace(go.Bar(
            name="30-day change (%)",
            x=chg_df["emoji"] + " " + chg_df["commodity"],
            y=chg_df["month_pct"],
            marker_color="#90caf9",
            text=chg_df["month_pct"].apply(lambda v: f"{v:+.1f}%"),
            textposition="outside",
        ))
        fig_wm.add_hline(y=0, line_width=1.5, line_color="black")
        fig_wm.update_layout(
            barmode="group",
            plot_bgcolor="#fafafa", height=380,
            yaxis_title="Price Change (%)",
            legend_title_text="Period",
            hovermode="x unified",
        )
        st.plotly_chart(fig_wm, use_container_width=True)

    # ── Price vs 30-day average gauge ─────────────────────────────────────────
    st.subheader("🎯 Is Today's Price HIGH or LOW? — vs 30-Day Average")
    st.caption(
        "This shows how today's price compares to the average of the last 30 days. "
        "Above 0% = MORE expensive than usual. Below 0% = CHEAPER than usual. "
        "Rule of thumb: >+10% = significantly expensive · <−10% = bargain territory."
    )

    if not chg_df.empty:
        fig_avg = go.Figure()
        colors_avg = ["#c62828" if v > 5 else "#2e7d32" if v < -5 else "#f9a825"
                      for v in chg_df["vs_avg_pct"]]
        fig_avg.add_trace(go.Bar(
            x=chg_df["emoji"] + " " + chg_df["commodity"],
            y=chg_df["vs_avg_pct"],
            marker_color=colors_avg,
            text=chg_df["vs_avg_pct"].apply(lambda v: f"{v:+.1f}%"),
            textposition="outside",
            hovertemplate="<b>%{x}</b><br>vs 30d avg: %{y:+.1f}%<extra></extra>",
        ))
        fig_avg.add_hline(y=0,  line_color="black", line_width=1.5)
        fig_avg.add_hline(y=10,  line_color="#c62828", line_dash="dot",
                          annotation_text="Expensive zone (+10%)", annotation_position="right")
        fig_avg.add_hline(y=-10, line_color="#2e7d32", line_dash="dot",
                          annotation_text="Bargain zone (−10%)",   annotation_position="right")
        fig_avg.update_layout(
            plot_bgcolor="#fafafa", height=380,
            yaxis_title="% above / below 30-day average",
            xaxis_title="",
        )
        st.plotly_chart(fig_avg, use_container_width=True)


# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — OVERVIEW
# ══════════════════════════════════════════════════════════════════════════════
with tab2:
    st.markdown("""
**What is this tab?**
A bird's-eye view of prices across India today — which states are expensive, which crops
cost the most, and a summary table of all commodities.
""")

    # ── State bar ─────────────────────────────────────────────────────────────
    st.subheader("🗺️ Which States Have the Highest Prices Today?")
    st.caption(
        "Average price across ALL commodities in each state. Higher = more expensive market overall. "
        "This is influenced by the crop mix — a state reporting only Cotton will look expensive "
        "vs one only reporting Sugarcane."
    )

    if not latest_day.empty:
        state_today = (
            latest_day.groupby("state")
            .agg(avg_price=("avg_price","mean"), n_crops=("commodity","nunique"))
            .reset_index().sort_values("avg_price", ascending=True)
        )
        state_today["region"] = state_today["state"].map(STATE_REGIONS).fillna("Other")
        fig_st = px.bar(
            state_today, x="avg_price", y="state", orientation="h",
            color="region",
            color_discrete_map={"North":"#1565c0","South":"#2e7d32","West":"#e65100",
                                "East":"#6a1b9a","Central":"#00838f","Other":"#888"},
            hover_data={"n_crops": True, "avg_price":":.0f"},
            text=state_today["avg_price"].apply(lambda v: f"₹{v:,.0f}"),
            labels={"avg_price":"Avg Price (₹/qtl)","state":"State","region":"Region","n_crops":"Crops reported"},
            title="Average Price by State — Today (all commodities)",
        )
        fig_st.update_traces(textposition="outside")
        fig_st.update_layout(plot_bgcolor="#fafafa", height=430, coloraxis_showscale=False)
        st.plotly_chart(fig_st, use_container_width=True)

        st.markdown(
            '<div class="info-box">💡 <b>Example:</b> If Punjab shows ₹3,000 and Tamil Nadu shows ₹2,500, '
            'it means on average, crops sell for ₹500/qtl more in Punjab today — '
            'but this could simply be because Punjab reports more expensive crops like Wheat.</div>',
            unsafe_allow_html=True,
        )

    st.divider()

    # ── Top 5 crops ───────────────────────────────────────────────────────────
    st.subheader("🏆 Most Expensive Crops Right Now")
    st.caption("Ranked by today's average price (₹/quintal). Hover the ❓ to learn about each crop.")

    if not latest_day.empty:
        top5 = latest_day.groupby("commodity")["avg_price"].mean().nlargest(5).reset_index()
        cols = st.columns(5)
        for i, (_, row) in enumerate(top5.iterrows()):
            info = COMMODITY_INFO.get(row["commodity"], {"emoji":"🌱","note":""})
            chg_row = chg_df[chg_df["commodity"]==row["commodity"]]
            delta_str = (f"{chg_row.iloc[0]['daily_pct']:+.1f}% today"
                         if not chg_row.empty else None)
            cols[i].metric(
                f"{info['emoji']} {row['commodity']}",
                f"₹{row['avg_price']:,.0f}",
                delta=delta_str,
                help=info["note"],
            )

    st.divider()

    # ── Summary table ─────────────────────────────────────────────────────────
    st.subheader("📋 30-Day Summary Table")
    st.caption(
        "One row per commodity showing the range of prices recorded over the date window. "
        "**Volatility** = how differently the same crop is priced across different mandis — "
        "high volatility means some mandis are much cheaper than others."
    )

    if not df_filtered.empty:
        summ = (
            df_filtered.groupby("commodity")
            .agg(avg_price=("avg_price","mean"), min_price=("min_price","min"),
                 max_price=("max_price","max"),
                 volatility=("price_volatility","mean") if "price_volatility" in df_filtered.columns else ("avg_price","std"),
                 mandis=("mandi","nunique"), days=("price_date","nunique"))
            .reset_index().sort_values("avg_price",ascending=False)
        )
        summ["emoji"] = summ["commodity"].map(lambda c: COMMODITY_INFO.get(c,{}).get("emoji","🌱"))
        summ["Commodity"] = summ["emoji"] + "  " + summ["commodity"]
        st.dataframe(
            summ[["Commodity","avg_price","min_price","max_price","volatility","mandis","days"]],
            use_container_width=True, hide_index=True,
            column_config={
                "Commodity":  st.column_config.TextColumn("Commodity"),
                "avg_price":  st.column_config.NumberColumn("Avg Price (₹/qtl)", format="₹%.0f",
                              help="Average modal price across all mandis and days"),
                "min_price":  st.column_config.NumberColumn("Lowest Recorded (₹)", format="₹%.0f",
                              help="Cheapest single mandi price in the window"),
                "max_price":  st.column_config.NumberColumn("Highest Recorded (₹)", format="₹%.0f",
                              help="Most expensive single mandi price in the window"),
                "volatility": st.column_config.NumberColumn("Price Spread (₹)",    format="%.0f",
                              help="Standard deviation — how different prices are across mandis"),
                "mandis":     st.column_config.NumberColumn("Mandis Reporting"),
                "days":       st.column_config.NumberColumn("Days of Data"),
            },
        )


# ══════════════════════════════════════════════════════════════════════════════
# TAB 3 — PRICE TRENDS
# ══════════════════════════════════════════════════════════════════════════════
with tab3:
    st.markdown("""
**What is this tab?**
How prices have changed over days and weeks — useful for spotting trends, seasonal patterns,
and whether a price spike is a one-off or part of a longer climb.
""")

    # ── Trend chart ───────────────────────────────────────────────────────────
    st.subheader("📈 Price Over Time — Selected Crops")
    st.caption(
        "Each line = one commodity's average price per day. "
        + ("The **dashed lines** are 7-day moving averages — they smooth out daily noise "
           "so you can see the real direction. " if show_ma else "")
        + "**Tip:** Click a commodity name in the legend to hide/show it."
    )

    if df_filtered.empty:
        st.info("No data — adjust sidebar filters.")
    else:
        trend = (df_filtered.groupby(["price_date","commodity"])["avg_price"]
                 .mean().reset_index().sort_values("price_date"))

        if show_ma:
            trend["ma7"] = trend.groupby("commodity")["avg_price"].transform(
                lambda s: s.rolling(7, min_periods=1).mean())

        fig1 = px.line(trend, x="price_date", y="avg_price", color="commodity",
                       markers=True,
                       labels={"price_date":"Date","avg_price":"Avg Price (₹/qtl)","commodity":"Crop"},
                       title="Daily Average Price — Selected Crops")
        fig1.update_traces(line=dict(width=2.5))
        fig1.update_layout(hovermode="x unified", plot_bgcolor="#fafafa",
                           height=440, xaxis_title="")

        if show_ma:
            for crop in trend["commodity"].unique():
                sub = trend[trend["commodity"]==crop]
                peak = sub.loc[sub["avg_price"].idxmax()]
                fig1.add_scatter(x=sub["price_date"], y=sub["ma7"], mode="lines",
                                 name=f"{crop} (7-day avg)", line=dict(width=1.5,dash="dash"),
                                 opacity=0.6, showlegend=True)
                fig1.add_annotation(x=peak["price_date"], y=peak["avg_price"],
                                    text=f"Peak ₹{peak['avg_price']:,.0f}",
                                    showarrow=True, arrowhead=2, font=dict(size=9),
                                    ax=0, ay=-30, opacity=0.75)

        st.plotly_chart(fig1, use_container_width=True)

    # ── Price calendar heatmap ────────────────────────────────────────────────
    st.subheader("📅 Price Calendar — Was Today Cheap or Expensive?")
    st.caption(
        "A calendar-style heatmap: darker green = higher price, lighter = lower price. "
        "Great for spotting which days of the month tend to be expensive."
    )

    cal_commodity = st.selectbox("Pick a crop for the calendar",
                                 selected_commodities if selected_commodities else all_commodities,
                                 key="cal")
    cal_df = (df_cs_filtered[df_cs_filtered["commodity"]==cal_commodity]
              .groupby("price_date")["avg_price"].mean().reset_index())
    cal_df["day"]  = cal_df["price_date"].dt.day
    cal_df["week"] = cal_df["price_date"].dt.isocalendar().week.astype(int)
    cal_df["dow"]  = cal_df["price_date"].dt.dayofweek
    cal_df["date_str"] = cal_df["price_date"].dt.strftime("%Y-%m-%d")

    if not cal_df.empty:
        pivot_cal = cal_df.pivot_table(index="week", columns="dow", values="avg_price", aggfunc="mean")
        day_names = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"]
        pivot_cal.columns = [day_names[c] for c in pivot_cal.columns]

        fig_cal = px.imshow(
            pivot_cal, color_continuous_scale="YlGn",
            labels=dict(color="Avg Price (₹)", x="Day of Week", y="Week Number"),
            title=f"{cal_commodity} — Price by Week × Day of Week",
            text_auto=".0f",
            aspect="auto",
        )
        fig_cal.update_layout(height=340)
        st.plotly_chart(fig_cal, use_container_width=True)
        st.caption("Each cell shows the average ₹/quintal for that day of the week in that week number. "
                   "Darker cells = more expensive days.")

    # ── Price range band ──────────────────────────────────────────────────────
    st.subheader("📉 Price Range — Cheapest to Most Expensive Mandi")
    st.caption(
        "The shaded area shows the gap between the cheapest and most expensive mandi each day. "
        "A wide band means huge price differences across India — same crop, very different price "
        "depending on where you sell. The solid line is the average."
    )

    range_crop = st.selectbox("Pick a crop for the range band",
                              selected_commodities if selected_commodities else all_commodities,
                              key="range_crop")
    rdf = df_filtered[df_filtered["commodity"]==range_crop]
    if not rdf.empty:
        rband = (rdf.groupby("price_date")
                 .agg(avg=("avg_price","mean"), lo=("min_price","min"), hi=("max_price","max"))
                 .reset_index())
        fig_band = go.Figure()
        fig_band.add_trace(go.Scatter(x=rband["price_date"], y=rband["hi"],
                                      mode="lines", line=dict(width=0),
                                      name="Highest mandi", showlegend=True))
        fig_band.add_trace(go.Scatter(x=rband["price_date"], y=rband["lo"],
                                      mode="lines", line=dict(width=0),
                                      fill="tonexty", fillcolor="rgba(46,125,50,.15)",
                                      name="Lowest–Highest range"))
        fig_band.add_trace(go.Scatter(x=rband["price_date"], y=rband["avg"],
                                      mode="lines+markers", line=dict(color="#2e7d32",width=2.5),
                                      name="Average price"))
        fig_band.update_layout(
            title=f"{range_crop} — Daily Price Range across All Mandis",
            yaxis_title="Price (₹/qtl)", plot_bgcolor="#fafafa",
            height=340, hovermode="x unified")
        st.plotly_chart(fig_band, use_container_width=True)

    # ── Volatility ────────────────────────────────────────────────────────────
    if "price_volatility" in df_filtered.columns and not df_filtered.empty:
        st.subheader("⚡ Price Spread Over Time (Volatility)")
        st.caption(
            "Higher = bigger price differences across mandis on that day. "
            "A spike usually means a supply crunch in some regions while others have surplus."
        )
        vol = (df_filtered.groupby(["price_date","commodity"])["price_volatility"]
               .mean().reset_index())
        fig_v = px.area(vol, x="price_date", y="price_volatility", color="commodity",
                        labels={"price_date":"Date","price_volatility":"Price Spread (₹)","commodity":"Crop"},
                        title="How Much Do Prices Differ Across Mandis? (Higher = More Unequal)")
        fig_v.update_layout(plot_bgcolor="#fafafa", height=320, hovermode="x unified")
        st.plotly_chart(fig_v, use_container_width=True)


# ══════════════════════════════════════════════════════════════════════════════
# TAB 4 — SHOPPING GUIDE
# ══════════════════════════════════════════════════════════════════════════════
with tab4:
    st.markdown(f"""
**What is this tab?**
If you're a buyer, trader, or farmer asking *"Where can I buy {chart2_commodity} cheapest today?"*
— this is your tab. It shows which mandis have the lowest prices and which states offer the best value.
""")

    # ── Cheapest mandis table ──────────────────────────────────────────────────
    st.subheader(f"🛒 Where to Buy {chart2_commodity} Cheapest — Today")
    st.caption(
        f"All mandis reporting {chart2_commodity} on the most recent date, ranked cheapest first. "
        "The '% below average' column tells you how much you'd save vs the national average."
    )

    crop_latest = df_cs_filtered[
        (df_cs_filtered["commodity"] == chart2_commodity) &
        (df_cs_filtered["price_date"] == df_cs_filtered["price_date"].max())
    ]
    # National average for reference (all states, same crop, latest day in full dataset)
    _nat_latest = df_all[
        (df_all["commodity"] == chart2_commodity) &
        (df_all["price_date"] == df_all["price_date"].max())
    ]
    nat_avg_all = _nat_latest["avg_price"].mean() if not _nat_latest.empty else None

    if crop_latest.empty:
        st.info(f"No data for {chart2_commodity} on the latest date (within selected states).")
    else:
        sel_avg = crop_latest["avg_price"].mean()
        shop_df = (
            crop_latest.groupby(["mandi","state"])
            .agg(price=("avg_price","mean"), qty=("total_quantity","sum"))
            .reset_index().sort_values("price")
        )
        # vs selected-state average for fair comparison within filter scope
        shop_df["vs_national"] = ((shop_df["price"] - sel_avg) / sel_avg * 100).round(1)
        shop_df["Saving/qtl"] = (sel_avg - shop_df["price"]).apply(
            lambda v: f"Save ₹{v:,.0f}" if v > 0 else f"Pay ₹{abs(v):,.0f} extra"
        )

        # Top 3 cheapest highlighted
        c1, c2, c3 = st.columns(3)
        for idx, col in enumerate([c1, c2, c3]):
            if idx < len(shop_df):
                r = shop_df.iloc[idx]
                col.metric(
                    f"#{idx+1} Cheapest — {r['mandi']}",
                    f"₹{r['price']:,.0f}/qtl",
                    f"{r['vs_national']:+.1f}% vs selection avg",
                    delta_color="inverse",
                    help=f"State: {r['state']} · Arrivals: {r['qty']:,.0f} qtl",
                )

        _nat_ref = f" · National avg (all states): ₹{nat_avg_all:,.0f}/qtl" if nat_avg_all else ""
        st.markdown(f"**Selected-states avg today: ₹{sel_avg:,.0f}/qtl**{_nat_ref}")

        st.dataframe(
            shop_df.rename(columns={
                "mandi":"Mandi","state":"State",
                "price":"Price (₹/qtl)","qty":"Arrivals (qtl)",
                "vs_national":"% vs Avg",
            }),
            use_container_width=True, hide_index=True,
            column_config={
                "Price (₹/qtl)":  st.column_config.NumberColumn(format="₹%.0f"),
                "Arrivals (qtl)": st.column_config.NumberColumn(format="%.0f",
                                  help="Higher arrivals = more supply = usually cheaper"),
                "% vs Avg":       st.column_config.NumberColumn(format="%+.1f%%",
                                  help="Negative = cheaper than average. Positive = more expensive"),
            },
        )

    st.divider()

    # ── Best state ────────────────────────────────────────────────────────────
    st.subheader(f"🗺️ Which State is Cheapest for {chart2_commodity}?")
    crop_state = df_cs_filtered[
        (df_cs_filtered["commodity"] == chart2_commodity) &
        (df_cs_filtered["price_date"] >= start_dt) & (df_cs_filtered["price_date"] <= end_dt)
    ]
    if not crop_state.empty:
        state_avg = (crop_state.groupby("state")["avg_price"].mean()
                     .reset_index().sort_values("avg_price"))
        nat = state_avg["avg_price"].mean()
        state_avg["vs_nat"] = ((state_avg["avg_price"] - nat) / nat * 100).round(1)
        colors_s = ["#2e7d32" if v <= 0 else "#c62828" for v in state_avg["vs_nat"]]

        fig_st2 = go.Figure(go.Bar(
            x=state_avg["avg_price"], y=state_avg["state"],
            orientation="h", marker_color=colors_s,
            text=state_avg["avg_price"].apply(lambda v: f"₹{v:,.0f}"),
            textposition="outside",
            customdata=state_avg["vs_nat"].values,
            hovertemplate="<b>%{y}</b><br>Price: ₹%{x:,.0f}<br>vs national avg: %{customdata:+.1f}%<extra></extra>",
        ))
        fig_st2.add_vline(x=nat, line_dash="dot", line_color="black",
                          annotation_text=f"National avg ₹{nat:,.0f}", annotation_position="top right")
        fig_st2.update_layout(
            title=f"{chart2_commodity} — Average Price by State (cheapest on left)",
            plot_bgcolor="#fafafa", height=380, xaxis_title="Avg Price (₹/qtl)")
        st.plotly_chart(fig_st2, use_container_width=True)

    st.divider()

    # ── Volume leaders (most supply) ──────────────────────────────────────────
    st.subheader("📦 Which Mandis Have the Most Supply? (Volume Leaders)")
    st.caption(
        "Mandis with high arrivals usually have more competitive prices — "
        "too much supply pushes prices down. If you want volume AND a fair price, look here."
    )

    if not crop_latest.empty:
        vol_df = (
            crop_latest.groupby(["mandi","state"])["total_quantity"].sum()
            .reset_index().sort_values("total_quantity",ascending=False).head(15)
        )
        fig_vol = px.bar(
            vol_df, x="total_quantity", y="mandi", orientation="h",
            color="state",
            labels={"total_quantity":"Arrivals (quintals)","mandi":"Mandi","state":"State"},
            title=f"Top 15 Mandis by {chart2_commodity} Arrivals Today (quintals)",
            text=vol_df["total_quantity"].apply(lambda v: f"{v:,.0f} qtl"),
        )
        fig_vol.update_traces(textposition="outside")
        fig_vol.update_layout(plot_bgcolor="#fafafa", height=420)
        st.plotly_chart(fig_vol, use_container_width=True)
        st.caption("Higher arrivals = more supply = usually cheaper prices. "
                   "Buy from high-arrival mandis for the best combination of price and availability.")

    st.divider()

    # ── Day-of-week pattern ───────────────────────────────────────────────────
    st.subheader(f"📆 Which Day of the Week is {chart2_commodity} Cheapest?")
    st.caption(
        "Averaged over the last 30 days — some commodities are systematically cheaper on "
        "certain days (e.g., Monday after a weekend surplus, or Friday before market closure)."
    )

    dow_df = df_cs_filtered[df_cs_filtered["commodity"]==chart2_commodity].copy()
    if not dow_df.empty:
        dow_df["dow_name"] = dow_df["price_date"].dt.day_name()
        dow_df["dow_num"]  = dow_df["price_date"].dt.dayofweek
        dow_avg = (dow_df.groupby(["dow_name","dow_num"])["avg_price"]
                   .mean().reset_index().sort_values("dow_num"))
        overall_mean = dow_avg["avg_price"].mean()
        dow_avg["is_cheap"] = dow_avg["avg_price"] < overall_mean
        cheapest_day = dow_avg.loc[dow_avg["avg_price"].idxmin(), "dow_name"]

        fig_dow = px.bar(
            dow_avg, x="dow_name", y="avg_price",
            color="is_cheap",
            color_discrete_map={True:"#2e7d32", False:"#ef9a9a"},
            labels={"dow_name":"Day of Week","avg_price":"Avg Price (₹/qtl)","is_cheap":"Below weekly avg"},
            title=f"{chart2_commodity} — Average Price by Day of Week",
            text=dow_avg["avg_price"].apply(lambda v: f"₹{v:,.0f}"),
        )
        fig_dow.add_hline(y=overall_mean, line_dash="dot", line_color="black",
                          annotation_text=f"Overall avg ₹{overall_mean:,.0f}")
        fig_dow.update_traces(textposition="outside")
        fig_dow.update_layout(plot_bgcolor="#fafafa", height=340, showlegend=False)
        st.plotly_chart(fig_dow, use_container_width=True)
        st.success(f"💡 Historically, **{cheapest_day}** has the lowest average {chart2_commodity} price.")


# ══════════════════════════════════════════════════════════════════════════════
# TAB 5 — ALERTS
# ══════════════════════════════════════════════════════════════════════════════
with tab5:
    st.markdown(f"""
**What is this tab?**
Price alerts flag when a crop's price changes more than **{anomaly_threshold}%** in a single day.
This could mean a sudden shortage (price spike 🔴) or a market glut (price crash 🔵).
Adjust the threshold in the sidebar.
""")

    st.subheader(f"🚨 Overnight Price Alerts — >{anomaly_threshold}% Change")

    if anomaly_df.empty:
        st.success(
            f"✅ No unusual price moves today (all commodities changed less than {anomaly_threshold}%).\n\n"
            "The market is behaving normally. Try lowering the threshold in the sidebar to see smaller moves."
        )
    else:
        spikes = anomaly_df[anomaly_df["change_pct"] > 0]
        drops  = anomaly_df[anomaly_df["change_pct"] < 0]
        a1, a2, a3 = st.columns(3)
        a1.metric("🔴 Price Spikes (crop got expensive)", len(spikes))
        a2.metric("🔵 Price Drops (crop got cheaper)",   len(drops))
        a3.metric("Total alerts",                        len(anomaly_df))

        st.markdown("#### What happened? (Plain English)")
        for _, row in anomaly_df.head(5).iterrows():
            direction = "jumped UP" if row["change_pct"] > 0 else "dropped DOWN"
            emoji = "🔴" if row["change_pct"] > 0 else "🔵"
            info = COMMODITY_INFO.get(row["commodity"], {"emoji":"🌱"})
            css = "card-up" if row["change_pct"] > 0 else "card-down"
            st.markdown(
                f'<div class="{css}">{emoji} <b>{info["emoji"]} {row["commodity"]}</b> in '
                f'<b>{row["mandi"]}, {row["state"]}</b> {direction} by '
                f'<b>{abs(row["change_pct"]):.1f}%</b> overnight — '
                f'from ₹{row["avg_price_prev"]:,.0f} to ₹{row["avg_price_today"]:,.0f}/qtl '
                f'({"+" if row["change_pct"]>0 else ""}₹{row["avg_price_today"]-row["avg_price_prev"]:,.0f})</div>',
                unsafe_allow_html=True,
            )

        st.markdown("#### Full Alert Table")
        tbl = anomaly_df.copy()
        tbl["Direction"] = tbl["change_pct"].apply(lambda v: "🔴 Spike" if v>0 else "🔵 Drop")
        tbl["Change (₹)"] = (tbl["avg_price_today"] - tbl["avg_price_prev"]).apply(lambda v: f"{'+' if v>=0 else ''}₹{v:,.0f}")
        tbl["Change (%)"] = tbl["change_pct"].apply(lambda v: f"{'+' if v>=0 else ''}{v:.1f}%")
        tbl["Prev Price"]    = tbl["avg_price_prev"].apply(lambda v: f"₹{v:,.0f}")
        tbl["Current Price"] = tbl["avg_price_today"].apply(lambda v: f"₹{v:,.0f}")
        st.dataframe(
            tbl[["Direction","commodity","mandi","state","Prev Price","Current Price","Change (₹)","Change (%)"]],
            use_container_width=True, hide_index=True,
            column_config={
                "Direction":  st.column_config.TextColumn("Direction"),
                "commodity":  st.column_config.TextColumn("Crop"),
                "mandi":      st.column_config.TextColumn("Mandi"),
                "state":      st.column_config.TextColumn("State"),
            },
        )

        fig_anom = go.Figure(go.Bar(
            x=anomaly_df["commodity"] + " @ " + anomaly_df["mandi"],
            y=anomaly_df["change_pct"],
            marker_color=["#c62828" if v>0 else "#1565c0" for v in anomaly_df["change_pct"]],
            text=anomaly_df["change_pct"].apply(lambda v: f"{v:+.1f}%"),
            textposition="outside",
        ))
        fig_anom.add_hline(y=0, line_color="black", line_width=1.5)
        fig_anom.update_layout(
            title="Overnight Price Change — All Alerts (🔴 Spike · 🔵 Drop)",
            yaxis_title="Price Change (%)", plot_bgcolor="#fafafa",
            height=380, xaxis_tickangle=-30,
        )
        st.plotly_chart(fig_anom, use_container_width=True)

    st.divider()
    st.subheader("📜 Historical Alert Log")
    st.caption("Past alerts saved by the pipeline. Shows recurring problem commodities.")

    alert_files = sorted(ALERTS_DIR.glob("anomalies_*.json"), reverse=True)[:14]
    if not alert_files:
        st.info("No alert files yet in data/alerts/")
    else:
        rows = []
        for f in alert_files:
            try:
                data = json.loads(f.read_text())
                run_date = data.get("metadata",{}).get("date", f.stem.replace("anomalies_",""))
                for a in data.get("anomalies",[]):
                    pct = a.get("change_pct", 0)
                    rows.append({
                        "Date": run_date,
                        "Direction": "🔴 Spike" if pct>0 else "🔵 Drop",
                        "Crop": a.get("commodity",""),
                        "Mandi": a.get("mandi",""),
                        "State": a.get("state",""),
                        "Change": f"{'+' if pct>=0 else ''}{pct:.1f}%",
                    })
            except Exception:
                continue
        if rows:
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        else:
            st.info("Alert files found but no anomaly records inside them yet.")


# ══════════════════════════════════════════════════════════════════════════════
# TAB 6 — DATA
# ══════════════════════════════════════════════════════════════════════════════
with tab6:
    st.markdown("""
**What is this tab?**
Browse the raw numbers that power every chart in this dashboard.
You can filter by crop and state, then download the result as a CSV file.
""")

    with st.expander("📖 What does each column mean?"):
        st.markdown("""
| Column | Plain English meaning |
|--------|-----------------------|
| `price_date` | The day this price was recorded |
| `commodity` | The crop (e.g., Tomato, Wheat) |
| `mandi` | The market where it was sold |
| `state` | Which Indian state that market is in |
| `avg_price` | Most common traded price that day at that mandi (₹ per quintal) |
| `min_price` | Cheapest any transaction happened |
| `max_price` | Most expensive any transaction happened |
| `total_quantity` | Total quintals that arrived at that mandi that day (1 qtl = 100 kg) |
| `price_volatility` | How much prices varied — high means big inconsistency |
| `record_count` | How many raw records were merged to create this row |
""")

    fc1, fc2, fc3 = st.columns(3)
    ex_crop  = fc1.selectbox("Filter by crop",  ["All"]+all_commodities, key="ex_c")
    ex_state = fc2.selectbox("Filter by state", ["All"]+all_states,      key="ex_s")
    ex_sort  = fc3.selectbox("Sort by", ["price_date","avg_price","total_quantity","price_volatility"], key="ex_sort")

    ex_df = df_all[(df_all["price_date"]>=start_dt)&(df_all["price_date"]<=end_dt)].copy()
    if ex_crop  != "All": ex_df = ex_df[ex_df["commodity"]==ex_crop]
    if ex_state != "All": ex_df = ex_df[ex_df["state"]==ex_state]
    ex_df = ex_df.sort_values(ex_sort, ascending=False)

    total = len(ex_df)
    st.markdown(f"Showing **{min(total,500):,}** of **{total:,}** records "
                f"(full dataset: {len(df_all):,} rows in Gold layer)")

    st.dataframe(ex_df.head(500), use_container_width=True, hide_index=True,
                 column_config={
                     "price_date":       st.column_config.DateColumn("Date"),
                     "avg_price":        st.column_config.NumberColumn("Avg Price (₹)", format="₹%.0f"),
                     "min_price":        st.column_config.NumberColumn("Min Price (₹)", format="₹%.0f"),
                     "max_price":        st.column_config.NumberColumn("Max Price (₹)", format="₹%.0f"),
                     "total_quantity":   st.column_config.NumberColumn("Arrivals (qtl)", format="%.0f"),
                     "price_volatility": st.column_config.NumberColumn("Volatility",    format="%.1f"),
                 })

    dl1, dl2 = st.columns([1,3])
    csv = ex_df.to_csv(index=False).encode("utf-8")
    dl1.download_button("⬇️ Download as CSV", csv,
                        f"mandi_{ex_crop}_{date_range[0]}_{date_range[-1]}.csv", "text/csv")
    dl2.caption(f"Downloads all {total:,} matching rows · Gold layer: `data/gold/mandi_gold/`")


# ─────────────────────────────────────────────────────────────────────────────
# Footer
# ─────────────────────────────────────────────────────────────────────────────
st.divider()
f1, f2, f3 = st.columns(3)
f1.caption(f"🕐 Loaded: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
f2.caption("📦 Gold Delta Layer via deltalake (Rust, no JVM needed)")
f3.caption("⚙️ Airflow 2.9 · PySpark 3.5 · Delta Lake 3.0")

if auto_refresh:
    time.sleep(REFRESH_S)
    st.rerun()
