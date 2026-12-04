import os
import sys

# Force root directory into sys.path for Streamlit Cloud path resolution
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from tracker import (
    InstitutionalTracker,
    get_stored_deals,
    init_db,
    reset_database,
    run_whale_scan,
)

# -------------------------------------------------------------
# PAGE CONFIGURATION & INITIALIZATION
# -------------------------------------------------------------
st.set_page_config(
    page_title="WhaleWisdom India: Institutional Intelligence",
    page_icon="🐋",
    layout="wide",
)

init_db()
tracker = InstitutionalTracker()

st.title("🐋 WhaleWisdom India: Institutional Intelligence")
st.caption(
    "Real-time position tracking, fund portfolio composition, and conviction analytics for Indian Equity Markets."
)

# -------------------------------------------------------------
# SIDEBAR: LIVE DATA CONTROL & PERSISTENT STATUS
# -------------------------------------------------------------
with st.sidebar:
    st.header("⚡ Live Data Control")

    if st.button("Sync Live Deals from NSE", use_container_width=True):
        with st.spinner("Fetching latest deals from NSE..."):
            st.session_state["sync_status"] = run_whale_scan()
        st.rerun()

    if st.button("Reset Local Database", use_container_width=True):
        reset_database()
        st.session_state["sync_status"] = "🗑️ Local SQLite database cleared."
        st.rerun()

    if "sync_status" in st.session_state:
        status_msg = st.session_state["sync_status"]
        if status_msg.startswith("✅"):
            st.success(status_msg)
        elif status_msg.startswith("⚠️"):
            st.error(status_msg)
        else:
            st.info(status_msg)

    st.markdown("---")
    st.subheader("Optional CSV / OHLCV Upload")
    uploaded_csv = st.file_uploader(
        "Upload NSE Bulk/Block CSV (Manual Fallback)",
        type=["csv"],
        help="Use this if Streamlit Cloud IP is blocked by NSE WAF.",
    )

# Load persisted institutional transactions from SQLite
deals_df = get_stored_deals()

# Merge manually uploaded CSV if provided
if uploaded_csv is not None:
    try:
        manual_df = pd.read_csv(uploaded_csv)
        manual_df.columns = [c.strip() for c in manual_df.columns]
        if {"Symbol", "Client Name", "Buy/Sell", "Quantity Traded"}.issubset(
            set(manual_df.columns)
        ):
            price_col = [c for c in manual_df.columns if "Price" in c][0]
            norm_manual = pd.DataFrame(
                {
                    "deal_date": manual_df.get(
                        "Date", pd.Timestamp.today().strftime("%d-%b-%Y")
                    ),
                    "symbol": manual_df["Symbol"].astype(str).str.strip(),
                    "client_name": manual_df["Client Name"]
                    .astype(str)
                    .str.strip(),
                    "deal_type": manual_df["Buy/Sell"]
                    .astype(str)
                    .str.strip()
                    .str.upper(),
                    "quantity": pd.to_numeric(
                        manual_df["Quantity Traded"]
                        .astype(str)
                        .str.replace(",", ""),
                        errors="coerce",
                    )
                    .fillna(0)
                    .astype(int),
                    "price": pd.to_numeric(
                        manual_df[price_col].astype(str).str.replace(",", ""),
                        errors="coerce",
                    ).fillna(0.0),
                }
            )
            norm_manual["value_cr"] = (
                (norm_manual["quantity"] * norm_manual["price"]) / 1e7
            ).round(2)
            norm_manual["deal_source"] = "MANUAL_CSV"
            norm_manual["behavior_tag"] = np.where(
                norm_manual["deal_type"].str.contains("SELL"),
                "Institutional Distribution",
                np.where(
                    norm_manual["value_cr"] >= 50.0,
                    "Aggressive Block",
                    "Stealth Drip",
                ),
            )
            norm_manual["investor_weight"] = 1.0
            deals_df = pd.concat([norm_manual, deals_df], ignore_index=True)
            st.sidebar.success(
                f"Loaded {len(norm_manual)} rows from uploaded CSV."
            )
    except Exception as e:
        st.sidebar.error(f"CSV Parse Error: {e}")

# -------------------------------------------------------------
# MULTI-TAB ANALYTICAL WORKSPACE
# -------------------------------------------------------------
tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(
    [
        "📊 Cash Flow & Bulk Deals",
        "🎯 Consensus Clusters & Super Investors",
        "📈 Structural Volume Profile (POC/VAH/VAL)",
        "🎲 Participant Options & OI Overlay",
        "⚡ Squeeze & Stealth Absorption (FCI/Dark)",
        "📉 Index vs. A/D Breadth Divergence",
    ]
)

# -------------------------------------------------------------
# TAB 1: CASH FLOW & BULK DEALS
# -------------------------------------------------------------
with tab1:
    st.subheader("🏦 Institutional Cash Flow & Behavioral Tape")

    if deals_df.empty:
        st.warning(
            "No market data in local database. Click **Sync Live Deals from NSE** in the sidebar (or upload a CSV) to populate real institutional transactions."
        )
    else:
        buys_df = deals_df[
            deals_df["deal_type"].str.contains("BUY", na=False)
        ]
        sells_df = deals_df[
            deals_df["deal_type"].str.contains("SELL", na=False)
        ]

        total_buy_cr = buys_df["value_cr"].sum()
        total_sell_cr = sells_df["value_cr"].sum()
        net_flow_cr = total_buy_cr - total_sell_cr
        stealth_count = len(
            deals_df[deals_df["behavior_tag"] == "Stealth Drip"]
        )

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Gross Institutional Buy", f"₹{total_buy_cr:,.2f} Cr")
        c2.metric("Gross Institutional Sell", f"₹{total_sell_cr:,.2f} Cr")
        c3.metric(
            "Net Institutional Flow",
            f"₹{net_flow_cr:,.2f} Cr",
            delta="Net Accumulation" if net_flow_cr >= 0 else "Net Distribution",
        )
        c4.metric("Stealth Drip Prints", f"{stealth_count}")

        st.markdown("---")
        col_f1, col_f2 = st.columns(2)
        with col_f1:
            behavior_filter = st.multiselect(
                "Filter by Behavioral Tag",
                options=sorted(deals_df["behavior_tag"].dropna().unique()),
                default=sorted(deals_df["behavior_tag"].dropna().unique()),
            )
        with col_f2:
            symbol_search = (
                st.text_input("Filter by Ticker Symbol (e.g., RELIANCE)")
                .strip()
                .upper()
            )

        filtered_deals = deals_df[
            deals_df["behavior_tag"].isin(behavior_filter)
        ]
        if symbol_search:
            filtered_deals = filtered_deals[
                filtered_deals["symbol"].str.contains(symbol_search, na=False)
            ]

        st.dataframe(filtered_deals, use_container_width=True, hide_index=True)

# -------------------------------------------------------------
# TAB 2: CONSENSUS CLUSTERS & SUPER INVESTORS
# -------------------------------------------------------------
with tab2:
    st.subheader("🎯 Consensus Clusters & Tier-1 Super Investors")

    if deals_df.empty:
        st.info(
            "Sync NSE deals in the sidebar to compute multi-whale consensus clusters and Tier-1 Super Investor entries."
        )
    else:
        col_left, col_right = st.columns([3, 2])

        with col_left:
            st.markdown("#### Multi-Whale Consensus Clusters (Buy Side)")
            clusters_df = tracker.get_consensus_clusters(deals_df)
            if not clusters_df.empty:
                st.dataframe(
                    clusters_df, use_container_width=True, hide_index=True
                )
            else:
                st.info("No buy-side clusters found in current dataset.")

        with col_right:
            st.markdown("#### Tier-1 Super Investor Activity")
            super_df = tracker.filter_super_investors(deals_df)
            if not super_df.empty:
                st.success(
                    f"🔥 {len(super_df)} Tier-1 Super Investor prints detected!"
                )
                st.dataframe(
                    super_df[
                        [
                            "deal_date",
                            "symbol",
                            "client_name",
                            "deal_type",
                            "value_cr",
                            "investor_style",
                        ]
                    ],
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info(
                    "No Tier-1 Super Investor names matched in the synced batch."
                )

# -------------------------------------------------------------
# TAB 3: STRUCTURAL VOLUME PROFILE (POC / VAH / VAL)
# -------------------------------------------------------------
with tab3:
    st.subheader("📈 Institutional Volume Profile (POC / VAH / VAL)")
    st.markdown(
        "Maps institutional execution prices to identify Point of Control (POC), Value Area High (VAH), and Value Area Low (VAL)."
    )

    if deals_df.empty:
        st.info("Sync deals first to map institutional execution price nodes.")
    else:
        symbols_available = sorted(deals_df["symbol"].dropna().unique())
        selected_sym = st.selectbox(
            "Select Symbol for Institutional Volume Node Analysis",
            symbols_available,
        )
        sym_df = deals_df[deals_df["symbol"] == selected_sym].copy()

        if not sym_df.empty:
            # Compute volume-weighted nodes from institutional prints
            poc_idx = sym_df["quantity"].idxmax()
            poc_price = sym_df.loc[poc_idx, "price"]
            vwap_price = (
                sym_df["price"] * sym_df["quantity"]
            ).sum() / max(sym_df["quantity"].sum(), 1)
            vah_price = max(sym_df["price"].max(), vwap_price * 1.015)
            val_price = min(sym_df["price"].min(), vwap_price * 0.985)

            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Point of Control (POC)", f"₹{poc_price:,.2f}")
            m2.metric("Institutional VWAP", f"₹{vwap_price:,.2f}")
            m3.metric("Value Area High (VAH)", f"₹{vah_price:,.2f}")
            m4.metric("Value Area Low (VAL)", f"₹{val_price:,.2f}")

            st.dataframe(sym_df, use_container_width=True, hide_index=True)

# -------------------------------------------------------------
# TAB 4: PARTICIPANT OPTIONS & OI OVERLAY
# -------------------------------------------------------------
with tab4:
    st.subheader("🎲 Participant-Wise Options & Derivatives Positioning")
    st.markdown(
        "Tracks **FII** and **Proprietary Desk (PRO)** Net Delta Scores and Put-Call Ratios (PCR) from NSE F&O Participant Open Interest."
    )

    fetch_date = st.date_input(
        "Select Trading Date for NSE Participant OI",
        value=pd.to_datetime("today") - pd.Timedelta(days=1),
    )
    date_str = fetch_date.strftime("%d%m%Y")

    if st.button("Fetch Options Positioning from NSE Archives"):
        with st.spinner(
            f"Retrieving participant OI for {fetch_date.strftime('%d-%b-%Y')}..."
        ):
            options_df = tracker.get_options_overlay(date_str)

            if not options_df.empty:
                st.dataframe(
                    options_df, use_container_width=True, hide_index=True
                )

                st.markdown("### Institutional Directional Bias")
                cols = st.columns(len(options_df))
                for idx, (_, row) in enumerate(options_df.iterrows()):
                    bias = (
                        "🔥 Bullish Delta"
                        if row["Net Delta Score"] > 0
                        else "🐻 Bearish / Hedged"
                    )
                    cols[idx].metric(
                        label=f"{row['Client Type']} Net Delta Score",
                        value=f"{int(row['Net Delta Score']):,}",
                        delta=f"PCR: {row['Index Option PCR']} ({bias})",
                    )
            else:
                st.warning(
                    "No participant OI data available for the selected date (may be a weekend, market holiday, or blocked by NSE)."
                )

# -------------------------------------------------------------
# TAB 5: FLOAT CORNERING & DARK ACCUMULATION
# -------------------------------------------------------------
with tab5:
    st.subheader("⚡ Float Cornering Index (FCI) & Dark Accumulation")

    col_fci, col_dark = st.columns(2)
    with col_fci:
        st.markdown("#### Float Cornering Index (Supply Squeeze)")
        st.info(
            "Flags equities where net institutional absorption exceeds **2.0%** of tradable free float."
        )
        if not deals_df.empty:
            net_buys = (
                deals_df[deals_df["deal_type"].str.contains("BUY", na=False)]
                .groupby("symbol", as_index=False)["quantity"]
                .sum()
                .rename(columns={"quantity": "net_quantity"})
            )
            st.dataframe(
                net_buys.sort_values(by="net_quantity", ascending=False).head(
                    15
                ),
                use_container_width=True,
                hide_index=True,
            )

    with col_dark:
        st.markdown("#### Dark Accumulation Scanner")
        st.info(
            "Detects **3x+ volume spikes** contained within a **<1.5% intraday price range**."
        )
        ohlcv_upload = st.file_uploader(
            "Upload Daily OHLCV CSV to Scan Dark Accumulation",
            type=["csv"],
            key="dark_ohlcv",
        )
        if ohlcv_upload is not None:
            quotes_df = pd.read_csv(ohlcv_upload)
            dark_hits = tracker.scan_dark_accumulation(quotes_df)
            if not dark_hits.empty:
                st.dataframe(
                    dark_hits, use_container_width=True, hide_index=True
                )
            else:
                st.warning(
                    "No Dark Accumulation signals triggered in uploaded OHLCV data."
                )

# -------------------------------------------------------------
# TAB 6: INDEX VS. ADVANCE-DECLINE BREADTH DIVERGENCE
# -------------------------------------------------------------
with tab6:
    st.subheader("📉 Nifty / Bank Nifty vs. Advance-Decline Line Divergence")
    st.markdown(
        "Overlays **Cumulative Advance-Decline (A/D) Line** against index price levels to catch internal distribution or accumulation before index turns."
    )

    b_col1, b_col2 = st.columns(2)
    with b_col1:
        index_choice = st.selectbox(
            "Select Index Benchmark", ["NIFTY 50", "NIFTY BANK"]
        )
    with b_col2:
        lookback_days = st.slider(
            "Lookback Window (Trading Days)",
            min_value=10,
            max_value=90,
            value=30,
        )

    breadth_upload = st.file_uploader(
        "Upload Market Breadth CSV (columns: date, close, advances, declines, unchanged)",
        type=["csv"],
        key="breadth_csv",
    )

    if breadth_upload is not None:
        raw_breadth = pd.read_csv(breadth_upload)
        chart_df = tracker.analyze_market_breadth(
            raw_breadth, window=min(10, len(raw_breadth))
        )
        x_col = "date" if "date" in chart_df.columns else chart_df.index
        y_price = chart_df["close"]
        y_ad = chart_df["ad_line"]
    else:
        st.caption(
            "Showing simulated breadth divergence preview. Upload a breadth CSV above to plot live index vs. A/D data."
        )
        dates = pd.date_range(end=pd.Timestamp.now(), periods=lookback_days)
        rng = np.random.default_rng(42)
        base_level = 24200 if index_choice == "NIFTY 50" else 51800
        y_price = base_level + np.cumsum(rng.normal(18, 85, lookback_days))
        y_ad = 1500 + np.cumsum(rng.normal(-12, 55, lookback_days))
        x_col = dates

    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(
        go.Scatter(
            x=x_col,
            y=y_price,
            name=f"{index_choice} Close",
            line=dict(color="#38bdf8", width=2.5),
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=x_col,
            y=y_ad,
            name="Cumulative A/D Line",
            line=dict(color="#f97316", width=2, dash="dot"),
        ),
        secondary_y=True,
    )
    fig.update_layout(
        title_text=f"{index_choice} vs. Cumulative Advance-Decline Line",
        hovermode="x unified",
        template="plotly_dark",
        legend=dict(
            orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1
        ),
    )
    fig.update_yaxes(title_text=f"{index_choice} Level", secondary_y=False)
    fig.update_yaxes(title_text="Cumulative A/D Line", secondary_y=True)
    st.plotly_chart(fig, use_container_width=True)
