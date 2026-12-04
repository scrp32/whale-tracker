import io
import sqlite3
import datetime
import pandas as pd
import requests
import streamlit as st

DB_PATH = "whale_tracker.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS bulk_deals (
            deal_date TEXT,
            symbol TEXT,
            client_name TEXT,
            deal_type TEXT,
            quantity INTEGER,
            price REAL,
            value_cr REAL
        )
    """)
    conn.commit()
    conn.close()

def sync_nse_bulk_deals():
    """Fetches NSE Bulk & Block deals from NSE Archives (bypasses main API Akamai block)."""
    init_db()
    session = requests.Session()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.nseindia.com/"
    }

    # NSE Archives direct CSV endpoints (much more reliable from cloud IPs)
    urls = [
        "https://archives.nseindia.com/content/equities/bulk.csv",
        "https://archives.nseindia.com/content/equities/block.csv"
    ]

    all_deals = []
    errors = []

    for url in urls:
        try:
            res = session.get(url, headers=headers, timeout=15)
            if res.status_code == 200 and len(res.text) > 100:
                df = pd.read_csv(io.StringIO(res.text))
                df.columns = [c.strip() for c in df.columns]
                
                # Normalize NSE archive column names
                clean_df = pd.DataFrame({
                    "deal_date": df["Date"],
                    "symbol": df["Symbol"],
                    "client_name": df["Client Name"],
                    "deal_type": df["Buy/Sell"],
                    "quantity": pd.to_numeric(df["Quantity Traded"].astype(str).str.replace(",", ""), errors="coerce").fillna(0).astype(int),
                    "price": pd.to_numeric(df["Trade Price / Wght. Avg. Price"].astype(str).str.replace(",", ""), errors="coerce").fillna(0.0),
                })
                clean_df["value_cr"] = ((clean_df["quantity"] * clean_df["price"]) / 1e7).round(2)
                all_deals.append(clean_df)
            else:
                errors.append(f"{url} returned HTTP {res.status_code}")
        except Exception as e:
            errors.append(f"{url} error: {str(e)}")

    if not all_deals:
        return 0, errors

    final_df = pd.concat(all_deals, ignore_index=True)

    conn = sqlite3.connect(DB_PATH)
    # Replace with latest synced batch (or append + deduplicate)
    final_df.to_sql("bulk_deals", conn, if_exists="replace", index=False)
    conn.close()

    return len(final_df), errors
