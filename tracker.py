import datetime
import io
import os
import sqlite3
import numpy as np
import pandas as pd
import requests

# Safe dynamic imports for all analytical modules
try:
    from float_cornering import calculate_float_cornering
except ImportError:
    def calculate_float_cornering(accumulation_df, shareholding_meta_df):
        return pd.DataFrame()

try:
    from dark_accumulation import detect_dark_accumulation
except ImportError:
    def detect_dark_accumulation(df_daily_quotes):
        return pd.DataFrame()

try:
    from whale_options import fetch_nse_participant_oi
except ImportError:
    def fetch_nse_participant_oi(date_str=None):
        return pd.DataFrame()

try:
    from breadth_engine import calculate_advance_decline_line, detect_breadth_divergence
except ImportError:
    def calculate_advance_decline_line(df_market_breadth):
        return pd.DataFrame()
    def detect_breadth_divergence(df_index_with_ad, window=10):
        return pd.DataFrame()


DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "whale_tracker.db")

TIER_1_SUPER_INVESTORS = {
    "NALANDA INDIA EQUITY FUND": {"weight": 3.0, "style": "Long-Term Compounder"},
    "RADHAKISHAN DAMANI": {"weight": 3.0, "style": "Value / Quality"},
    "ASHISH KACHOLIA": {"weight": 2.5, "style": "Small-Cap Alpha"},
    "MUKUL AGRAWAL": {"weight": 2.5, "style": "Momentum / Growth"},
    "VIJAY KEDIA": {"weight": 2.0, "style": "Multi-Bagger Hunt"},
    "WESTBRIDGE CROSBY": {"weight": 3.0, "style": "PE Public Markets"},
    "NEMISH SHAH": {"weight": 2.5, "style": "Concentrated Value"},
    "MADHUSUDAN KELA": {"weight": 2.5, "style": "Special Situations"},
    "SUNIL SINGHANIA": {"weight": 2.5, "style": "Abakkus Alpha"},
    "QUANT MUTUAL FUND": {"weight": 2.0, "style": "High-Velocity Institutional"},
}


def init_db():
    """Initializes the SQLite database tables if they do not exist."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS bulk_deals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            deal_date TEXT,
            symbol TEXT,
            client_name TEXT,
            deal_type TEXT,
            quantity INTEGER,
            price REAL,
            value_cr REAL,
            deal_source TEXT,
            behavior_tag TEXT,
            investor_weight REAL,
            UNIQUE(deal_date, symbol, client_name, deal_type, quantity, price)
        )
    """)
    conn.commit()
    conn.close()


def _classify_super_investor(client_name: str):
    """Returns (weight, style) if client matches a Tier-1 Super Investor."""
    if not isinstance(client_name, str):
        return 1.0, "Standard Institutional"
    upper_name = client_name.upper()
    for name, meta in TIER_1_SUPER_INVESTORS.items():
        if name in upper_name:
            return meta["weight"], meta["style"]
    return 1.0, "Standard Institutional"


def _tag_behavior(row):
    """Tags institutional order execution style based on deal size and source."""
    val_cr = row.get("value_cr", 0)
    deal_type = str(row.get("deal_type", "")).upper()
    source = str(row.get("deal_source", "")).upper()

    if "SELL" in deal_type:
        return "Institutional Distribution"
    if source == "BLOCK" or val_cr >= 50.0:
        return "Aggressive Block"
    return "Stealth Drip"


def _create_nse_session() -> requests.Session:
    """Creates a requests session with browser headers and NSE homepage cookies."""
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/125.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Referer": "https://www.nseindia.com/",
        "Connection": "keep-alive",
    })
    try:
        session.get("https://www.nseindia.com", timeout=10)
    except Exception:
        pass
    return session


def _parse_nse_csv(raw_text: str, source_label: str) -> pd.DataFrame:
    """Normalizes NSE Bulk/Block CSV columns across archive and API formats."""
    df = pd.read_csv(io.StringIO(raw_text))
    df.columns = [c.strip() for c in df.columns]

    col_map = {
        "Date": "deal_date",
        "Symbol": "symbol",
        "Client Name": "client_name",
        "Buy/Sell": "deal_type",
        "Quantity Traded": "quantity",
        "Trade Price / Wght. Avg. Price": "price",
    }

    # Handle minor header variations in NSE downloads
    for col in list(df.columns):
        if "Price" in col and "price" not in col_map.values():
            col_map[col] = "price"
        elif "Quantity" in col and "quantity" not in col_map.values():
            col_map[col] = "quantity"

    df = df.rename(columns=col_map)
    required = ["deal_date", "symbol", "client_name", "deal_type", "quantity", "price"]
    if not all(col in df.columns for col in required):
        return pd.DataFrame()

    clean_df = df[required].copy()
    clean_df["symbol"] = clean_df["symbol"].astype(str).str.strip()
    clean_df["client_name"] = clean_df["client_name"].astype(str).str.strip()
    clean_df["deal_type"] = clean_df["deal_type"].astype(str).str.strip().str.upper()
    clean_df["quantity"] = (
        pd.to_numeric(clean_df["quantity"].astype(str).str.replace(",", ""), errors="coerce")
        .fillna(0)
        .astype(int)
    )
    clean_df["price"] = (
        pd.to_numeric(clean_df["price"].astype(str).str.replace(",", ""), errors="coerce")
        .fillna(0.0)
    )
    clean_df["value_cr"] = ((clean_df["quantity"] * clean_df["price"]) / 1e7).round(2)
    clean_df["deal_source"] = source_label
    clean_df["behavior_tag"] = clean_df.apply(_tag_behavior, axis=1)
    clean_df["investor_weight"] = clean_df["client_name"].apply(
        lambda x: _classify_super_investor(x)[0]
    )
    return clean_df[clean_df["quantity"] > 0]


def run_whale_scan() -> str:
    """
    Fetches live Bulk & Block deals from NSE Archives (primary) and NSE API (fallback),
    persists deduplicated records to SQLite, and returns a human-readable status string.
    """
    init_db()
    session = _create_nse_session()

    endpoints = [
        ("https://archives.nseindia.com/content/equities/bulk.csv", "BULK"),
        ("https://archives.nseindia.com/content/equities/block.csv", "BLOCK"),
    ]

    collected_frames = []
    errors = []

    for url, label in endpoints:
        try:
            res = session.get(url, timeout=15)
            if res.status_code == 200 and len(res.text.strip()) > 80 and "<html" not in res.text.lower():
                parsed = _parse_nse_csv(res.text, label)
                if not parsed.empty:
                    collected_frames.append(parsed)
                else:
                    errors.append(f"{label}: CSV parsed 0 valid rows.")
            else:
                errors.append(f"{label}: HTTP {res.status_code} (Blocked or empty)")
        except Exception as e:
            errors.append(f"{label}: {type(e).__name__} - {str(e)[:80]}")

    # Fallback to NSE JSON API if archives failed
    if not collected_frames:
        api_endpoints = [
            ("https://www.nseindia.com/api/snapshot-capital-market-largedeal", "LARGE_DEAL"),
        ]
        for url, label in api_endpoints:
            try:
                api_headers = {"Accept": "application/json, text/plain, */*"}
                res = session.get(url, headers=api_headers, timeout=15)
                if res.status_code == 200:
                    payload = res.json()
                    for key, sub_label in [("BULK_DEALS_DATA", "BULK"), ("BLOCK_DEALS_DATA", "BLOCK")]:
                        rows = payload.get(key, [])
                        if rows:
                            raw_df = pd.DataFrame(rows)
                            norm_df = pd.DataFrame({
                                "deal_date": raw_df.get("date", datetime.date.today().strftime("%d-%b-%Y")),
                                "symbol": raw_df.get("symbol", ""),
                                "client_name": raw_df.get("clientName", ""),
                                "deal_type": raw_df.get("buySell", "").astype(str).str.upper(),
                                "quantity": pd.to_numeric(raw_df.get("qty", 0), errors="coerce").fillna(0).astype(int),
                                "price": pd.to_numeric(raw_df.get("watp", 0), errors="coerce").fillna(0.0),
                            })
                            norm_df["value_cr"] = ((norm_df["quantity"] * norm_df["price"]) / 1e7).round(2)
                            norm_df["deal_source"] = sub_label
                            norm_df["behavior_tag"] = norm_df.apply(_tag_behavior, axis=1)
                            norm_df["investor_weight"] = norm_df["client_name"].apply(
                                lambda x: _classify_super_investor(x)[0]
                            )
                            collected_frames.append(norm_df[norm_df["quantity"] > 0])
                else:
                    errors.append(f"API Fallback: HTTP {res.status_code}")
            except Exception as e:
                errors.append(f"API Fallback: {type(e).__name__} - {str(e)[:80]}")

    if not collected_frames:
        err_summary = " | ".join(errors) if errors else "No data returned by NSE."
        return f"⚠️ Sync failed (0 deals). Details: {err_summary}"

    final_df = pd.concat(collected_frames, ignore_index=True)

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    inserted = 0
    for _, r in final_df.iterrows():
        cursor.execute("""
            INSERT OR IGNORE INTO bulk_deals 
            (deal_date, symbol, client_name, deal_type, quantity, price, value_cr, deal_source, behavior_tag, investor_weight)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            str(r["deal_date"]),
            str(r["symbol"]),
            str(r["client_name"]),
            str(r["deal_type"]),
            int(r["quantity"]),
            float(r["price"]),
            float(r["value_cr"]),
            str(r["deal_source"]),
            str(r["behavior_tag"]),
            float(r["investor_weight"]),
        ))
        if cursor.rowcount > 0:
            inserted += 1

    conn.commit()
    total_rows = pd.read_sql("SELECT COUNT(*) as cnt FROM bulk_deals", conn)["cnt"].iloc[0]
    conn.close()

    return f"✅ Synced {inserted} new deals ({len(final_df)} fetched, {total_rows} total in DB)."


def get_stored_deals() -> pd.DataFrame:
    """Loads all persisted institutional deals from SQLite."""
    init_db()
    conn = sqlite3.connect(DB_PATH)
    try:
        df = pd.read_sql("SELECT * FROM bulk_deals ORDER BY id DESC", conn)
    except Exception:
        df = pd.DataFrame()
    finally:
        conn.close()
    return df


def reset_database():
    """Clears the local SQLite database."""
    conn = sqlite3.connect(DB_PATH)
    conn.execute("DROP TABLE IF EXISTS bulk_deals")
    conn.commit()
    conn.close()
    init_db()


class InstitutionalTracker:
    """Unified analytical backend for WhaleWisdom NSE."""

    def __init__(self):
        init_db()
        self.super_investors_tier1 = list(TIER_1_SUPER_INVESTORS.keys())

    def sync_live_data(self) -> str:
        return run_whale_scan()

    def load_deals(self) -> pd.DataFrame:
        return get_stored_deals()

    def get_consensus_clusters(self, deals_df: pd.DataFrame) -> pd.DataFrame:
        """Finds stocks where multiple institutions or Tier-1 whales are accumulating."""
        if deals_df.empty:
            return pd.DataFrame()

        buys = deals_df[deals_df["deal_type"].str.contains("BUY", na=False)].copy()
        if buys.empty:
            return pd.DataFrame()

        clusters = buys.groupby("symbol").agg(
            whale_count=("client_name", "nunique"),
            total_qty=("quantity", "sum"),
            total_value_cr=("value_cr", "sum"),
            avg_buy_price=("price", "mean"),
            max_investor_weight=("investor_weight", "max"),
            buyers=("client_name", lambda x: ", ".join(sorted(set(x)))),
        ).reset_index()

        clusters["avg_buy_price"] = clusters["avg_buy_price"].round(2)
        clusters["conviction_score"] = (
            clusters["whale_count"] * clusters["max_investor_weight"] * np.log1p(clusters["total_value_cr"])
        ).round(2)

        return clusters.sort_values(by=["conviction_score", "total_value_cr"], ascending=False)

    def filter_super_investors(self, deals_df: pd.DataFrame) -> pd.DataFrame:
        """Filters deal feeds specifically for Tier-1 Super Investor entries."""
        if deals_df.empty:
            return pd.DataFrame()

        col = "client_name" if "client_name" in deals_df.columns else "investor_name"
        if col not in deals_df.columns:
            return pd.DataFrame()

        pattern = "|".join(self.super_investors_tier1)
        filtered = deals_df[deals_df[col].str.upper().str.contains(pattern, na=False)].copy()
        if not filtered.empty:
            meta = filtered[col].apply(_classify_super_investor)
            filtered["tier_weight"] = [m[0] for m in meta]
            filtered["investor_style"] = [m[1] for m in meta]
        return filtered

    def process_cash_and_float_signals(self, accumulation_df: pd.DataFrame, shareholding_meta_df: pd.DataFrame) -> pd.DataFrame:
        """Computes Float Cornering Index (FCI) across net institutional buys."""
        if accumulation_df.empty or shareholding_meta_df.empty:
            return pd.DataFrame()
        return calculate_float_cornering(accumulation_df, shareholding_meta_df)

    def scan_dark_accumulation(self, df_daily_quotes: pd.DataFrame) -> pd.DataFrame:
        """Detects stealth volume absorption days from daily OHLCV data."""
        if df_daily_quotes.empty:
            return pd.DataFrame()
        return detect_dark_accumulation(df_daily_quotes)

    def get_options_overlay(self, date_str: str = None) -> pd.DataFrame:
        """Fetches FII and Proprietary Desk derivatives positioning from NSE."""
        return fetch_nse_participant_oi(date_str)

    def analyze_market_breadth(self, df_market_breadth: pd.DataFrame, window: int = 10) -> pd.DataFrame:
        """Computes Cumulative A/D line and flags index breadth divergence."""
        if df_market_breadth.empty:
            return pd.DataFrame()
        ad_df = calculate_advance_decline_line(df_market_breadth)
        if "close" in ad_df.columns:
            return detect_breadth_divergence(ad_df, window=window)
        return ad_df
