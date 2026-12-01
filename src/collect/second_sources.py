"""
Independent daily prices used only to audit Yahoo: Nasdaq.com (last ~1 year) and Stooq (currently
blocks automated downloads). Tiingo was removed in Nov 2026 (no longer used).
Each fetch returns a DataFrame (date, open, high, low, close, volume) and saves
the untouched response under data/raw/<source>/prices/<TICKER>/.
"""
import datetime as dt
import io

import pandas as pd
import requests

from src.common import RAW_DIR

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}
COLS = ["date", "open", "high", "low", "close", "volume"]


def _save_raw(source, ticker, text, ext):
    folder = RAW_DIR / source / "prices" / ticker
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / f"{ticker}_{dt.datetime.now():%Y%m%d_%H%M%S_%f}.{ext}"
    f.write_text(text)
    return f


def _num(x):
    if x is None:
        return float("nan")
    s = str(x).replace("$", "").replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return float("nan")


# ---------------------------------------------------------------- Nasdaq.com
NASDAQ_URL = "https://api.nasdaq.com/api/quote/{sym}/historical"


def nasdaq(ticker: str, start: dt.date, end: dt.date, http=requests.get) -> pd.DataFrame:
    sym = ticker.replace("-", ".")            # BRK-B -> BRK.B
    headers = dict(HEADERS, Origin="https://www.nasdaq.com", Referer="https://www.nasdaq.com/")
    rows = []
    year_start = max(start, dt.date(end.year - 1, 1, 1))     # Nasdaq serves ~1 year only
    while year_start <= end:                  # one request per calendar year
        year_end = min(dt.date(year_start.year, 12, 31), end)
        r = http(NASDAQ_URL.format(sym=sym), headers=headers, timeout=30,
                 params={"assetclass": "stocks", "fromdate": year_start.isoformat(),
                         "todate": year_end.isoformat(), "limit": 9999})
        r.raise_for_status()
        _save_raw("nasdaq", ticker, r.text, "json")
        data = (r.json() or {}).get("data") or {}
        rows += ((data.get("tradesTable") or {}).get("rows")) or []
        year_start = year_end + dt.timedelta(days=1)
    if not rows:
        return pd.DataFrame(columns=COLS)
    df = pd.DataFrame(rows)
    out = pd.DataFrame({
        "date": pd.to_datetime(df["date"], format="%m/%d/%Y").dt.date,
        "open": df["open"].map(_num), "high": df["high"].map(_num),
        "low": df["low"].map(_num), "close": df["close"].map(_num),
        "volume": df["volume"].map(_num),
    })
    return out.drop_duplicates("date").sort_values("date").reset_index(drop=True)


# ---------------------------------------------------------------- Stooq
STOOQ_URL = "https://stooq.com/q/d/l/"


def stooq(ticker: str, start: dt.date, end: dt.date, http=requests.get) -> pd.DataFrame:
    sym = ticker.lower().replace(".", "-") + ".us"
    r = http(STOOQ_URL, headers=HEADERS, timeout=30,
             params={"s": sym, "d1": f"{start:%Y%m%d}", "d2": f"{end:%Y%m%d}", "i": "d"})
    r.raise_for_status()
    _save_raw("stooq", ticker, r.text, "csv")
    if not r.text.lstrip().lower().startswith("date"):
        raise ValueError(f"Stooq did not return CSV data: {r.text[:80]!r}")
    df = pd.read_csv(io.StringIO(r.text))
    df.columns = [c.strip().lower() for c in df.columns]
    if "volume" not in df:
        df["volume"] = float("nan")
    df["date"] = pd.to_datetime(df["date"]).dt.date
    return df[COLS].sort_values("date").reset_index(drop=True)


SOURCES = {"nasdaq": nasdaq, "stooq": stooq}
