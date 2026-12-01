"""Financial results (earnings) calendar filtered to active S&P 100, NASDAQ-100, and S&P 500 database members."""
import datetime as dt
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf

from src.common import run

NY_TZ = ZoneInfo("America/New_York")
MIN_MCAP_USD = 2_000_000_000  # below smallest S&P 500 member (~$6.7B), skips microcaps
CHUNK_DAYS = 14


def active_members_info(tcon) -> pd.DataFrame:
    """Return active database index members (SP100, NDX, SP500) with latest price, 52w high, and market cap."""
    rows = run(
        tcon,
        """
        WITH mem AS (
            SELECT ticker,
                   any_value(company) AS company,
                   list(DISTINCT index_name) AS idx_list
            FROM index_membership
            WHERE end_date IS NULL AND index_name IN ('SP100', 'NDX', 'SP500')
            GROUP BY ticker
        ),
        latest_dt AS (
            SELECT max(date) AS dt FROM prices_daily WHERE ticker = 'QQQ'
        ),
        px AS (
            SELECT p.ticker, p.close AS last_close, t.high_52w
            FROM prices_daily p
            CROSS JOIN latest_dt l
            LEFT JOIN technicals_daily t ON t.ticker = p.ticker AND t.date = p.date
            WHERE p.date = l.dt
        ),
        mc AS (
            SELECT ticker, market_cap, shares FROM market_cap
        )
        SELECT m.ticker,
               m.company,
               m.idx_list,
               px.last_close,
               px.high_52w,
               coalesce(mc.shares * px.last_close, mc.market_cap) AS mcap_usd
        FROM mem m
        LEFT JOIN px ON px.ticker = m.ticker
        LEFT JOIN mc ON mc.ticker = m.ticker
        ORDER BY m.ticker
        """,
    )
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["ticker", "company", "idx_list", "last_close", "high_52w", "mcap_usd"])
    df["idx_list"] = df["idx_list"].apply(
        lambda xs: sorted(xs, key=lambda x: {"SP100": 0, "NDX": 1, "SP500": 2}.get(x, 9)) if xs is not None else []
    )
    df["in_sp100"] = df["idx_list"].apply(lambda xs: "SP100" in xs)
    df["in_ndx"] = df["idx_list"].apply(lambda xs: "NDX" in xs)
    df["in_sp500"] = df["idx_list"].apply(lambda xs: "SP500" in xs)
    df["market_cap_b"] = df["mcap_usd"] / 1e9
    df["mcap_rank"] = df["mcap_usd"].rank(ascending=False, method="min")
    df["pct_from_52w_high"] = np.where(
        df["high_52w"].notna() & (df["high_52w"] > 0),
        (df["last_close"] / df["high_52w"] - 1.0) * 100.0,
        np.nan,
    )
    return df


def _normalize_timing(raw_timing: str, et_hour: int) -> tuple[str, str]:
    """Map Yahoo Timing code + ET hour to (short_code, readable_label)."""
    t = str(raw_timing or "").strip().upper()
    if t == "BMO":
        return "BMO", "Before Open (BMO)"
    if t == "AMC":
        return "AMC", "After Close (AMC)"
    if t == "TAS":
        if et_hour < 10:
            return "BMO", "Before Open (Reported)"
        if et_hour >= 15:
            return "AMC", "After Close (Reported)"
        return "TAS", "Reported"
    return "TBD", "Time TBD"


def fetch_yahoo_window(start_date: dt.date, end_date: dt.date) -> pd.DataFrame:
    """Fetch earnings calendar events from Yahoo Finance across [start_date, end_date]."""
    chunks: list[pd.DataFrame] = []
    cur = start_date
    while cur <= end_date:
        nxt = min(cur + dt.timedelta(days=CHUNK_DAYS), end_date + dt.timedelta(days=1))
        cal = yf.Calendars(start=cur, end=nxt)
        for off in range(0, 5000, 100):
            part = cal.get_earnings_calendar(
                market_cap=MIN_MCAP_USD,
                filter_most_active=False,
                limit=100,
                offset=off,
            )
            if part is None or part.empty:
                break
            chunks.append(part)
            if len(part) < 100:
                break
        cur = nxt

    if not chunks:
        return pd.DataFrame()

    raw = pd.concat(chunks).reset_index()
    raw = raw.rename(columns={"Symbol": "ticker"})
    raw["ticker"] = raw["ticker"].astype(str).str.strip().str.upper()

    ts = pd.to_datetime(raw["Event Start Date"], utc=True, errors="coerce")
    ts_ny = ts.dt.tz_convert(NY_TZ)
    raw["report_date"] = ts_ny.dt.date
    raw["et_hour"] = ts_ny.dt.hour.fillna(12).astype(int)

    norm = [
        _normalize_timing(t, h) for t, h in zip(raw.get("Timing", ""), raw["et_hour"])
    ]
    raw["timing_code"] = [x[0] for x in norm]
    raw["timing"] = [x[1] for x in norm]

    raw = raw.dropna(subset=["report_date"])
    raw = raw[(raw["report_date"] >= start_date) & (raw["report_date"] <= end_date)]
    raw = raw.drop_duplicates(subset=["ticker", "report_date"], keep="first")

    out = pd.DataFrame(
        {
            "ticker": raw["ticker"],
            "yahoo_company": raw.get("Company", ""),
            "report_date": raw["report_date"],
            "timing_code": raw["timing_code"],
            "timing": raw["timing"],
            "event_name": raw.get("Event Name", "").fillna("").astype(str).replace({"nan": "", "None": ""}),
            "eps_estimate": pd.to_numeric(raw.get("EPS Estimate"), errors="coerce"),
            "reported_eps": pd.to_numeric(raw.get("Reported EPS"), errors="coerce"),
            "surprise_pct": pd.to_numeric(raw.get("Surprise(%)"), errors="coerce"),
        }
    )
    return out.reset_index(drop=True)


def build_calendar(tcon, start_date: dt.date, end_date: dt.date, today: dt.date | None = None) -> pd.DataFrame:
    """Return earnings calendar events restricted exclusively to active DB index members."""
    members = active_members_info(tcon)
    events = fetch_yahoo_window(start_date, end_date)
    if members.empty or events.empty:
        return pd.DataFrame()

    today = today or dt.datetime.now(NY_TZ).date()
    merged = events.merge(members, on="ticker", how="inner")
    if merged.empty:
        return merged

    merged["company"] = np.where(
        merged["company"].fillna("").str.strip() != "",
        merged["company"],
        merged["yahoo_company"],
    )
    merged["status"] = np.where(
        merged["reported_eps"].notna() | (merged["report_date"] < today),
        "Reported",
        "Upcoming",
    )
    merged["quarter_label"] = (
        merged["event_name"].str.replace(" Earnings Announcement", "", regex=False).str.strip()
    )
    timing_order = {"BMO": 0, "AMC": 1, "TBD": 2, "TAS": 3}
    merged["_t_ord"] = merged["timing_code"].map(timing_order).fillna(9)
    merged = merged.sort_values(["report_date", "_t_ord", "market_cap_b"], ascending=[True, True, False])
    return merged.drop(columns=["_t_ord", "yahoo_company"]).reset_index(drop=True)


def fetch_ticker_details(ticker: str) -> tuple[dict, pd.DataFrame]:
    """Fetch next expected earnings summary and historical/upcoming earnings dates for one ticker."""
    tk = yf.Ticker(ticker)
    cal = tk.calendar or {}
    try:
        hist = tk.get_earnings_dates(limit=10)
    except Exception:
        hist = pd.DataFrame()
    if hist is not None and not hist.empty:
        hist = hist.reset_index()
        if "Earnings Date" in hist.columns:
            hist["Earnings Date"] = pd.to_datetime(hist["Earnings Date"], utc=True, errors="coerce").dt.tz_convert(NY_TZ).dt.date
    else:
        hist = pd.DataFrame()
    return cal, hist
