"""Shared helpers: settings, paths, database connections."""
from collections.abc import Mapping
import datetime as dt
import os
import tomllib
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]

with open(ROOT / "config" / "settings.toml", "rb") as _f:
    SETTINGS = tomllib.load(_f)


_SECRETS_FILE = ROOT / "config" / "secrets.toml"
if _SECRETS_FILE.exists():
    with open(_SECRETS_FILE, "rb") as _f:
        SECRETS = tomllib.load(_f)
else:
    SECRETS = {}

# private values live in secrets.toml (never uploaded) and override settings.toml - e.g. [edgar] contact_email
_edgar = SECRETS.get("edgar") or {}
if _edgar.get("contact_email"):
    SETTINGS.setdefault("edgar", {})["contact_email"] = _edgar["contact_email"]


def path(key: str) -> Path:
    return ROOT / SETTINGS["paths"][key]


DATA_DIR = path("data_dir")
RAW_DIR = path("raw_dir")
LOGS_DIR = path("logs_dir")
EXPORTS_DIR = path("exports_dir")
TECH_DB = DATA_DIR / "technicals.duckdb"
FUND_DB = DATA_DIR / "fundamentals.duckdb"
MD_TECH_DB = "stockresearch_tech"
MD_FUND_DB = "stockresearch_fund"

START_DATE = dt.date.fromisoformat(SETTINGS["history"]["start_date"])
OVERLAP_DAYS = int(SETTINGS["history"]["overlap_days"])


def _st_motherduck_token() -> str:
    try:
        import streamlit as st
        tok = str(st.secrets.get("MOTHERDUCK_TOKEN", "")).strip()
        if tok:
            return tok
        md_sec = st.secrets.get("motherduck") or {}
        if isinstance(md_sec, Mapping) and md_sec.get("token"):
            return str(md_sec["token"]).strip()
    except Exception:
        pass
    return ""


def motherduck_token() -> str:
    """Return MotherDuck token from env, config/secrets.toml, or Streamlit secrets."""
    tok = os.environ.get("MOTHERDUCK_TOKEN", "").strip()
    if tok:
        return tok
    md = SECRETS.get("motherduck") or {}
    tok = str(md.get("token", "")).strip()
    if tok:
        return tok
    return _st_motherduck_token()


def _md_db_name(db_path: Path) -> str | None:
    try:
        p = Path(db_path).resolve()
        if p == TECH_DB.resolve():
            return MD_TECH_DB
        if p == FUND_DB.resolve():
            return MD_FUND_DB
    except Exception:
        pass
    return None


def using_motherduck(db_path: Path = TECH_DB, read_only: bool = True) -> bool:
    """True when connections for db_path should target MotherDuck instead of local files."""
    md_name = _md_db_name(db_path)
    if not md_name:
        return False
    tok = motherduck_token()
    if not tok:
        return False
    force = os.environ.get("USE_MOTHERDUCK", "").strip().lower() in ("1", "true", "yes")
    if force:
        return True
    if _st_motherduck_token():
        return True
    return bool(read_only and not Path(db_path).exists())


def connect(db_path: Path = TECH_DB, read_only: bool = False):
    if using_motherduck(db_path, read_only=read_only):
        tok = motherduck_token()
        md_name = _md_db_name(db_path)
        return duckdb.connect(f"md:{md_name}?motherduck_token={tok}")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(db_path), read_only=read_only)


def run(con, sql: str, params=None):
    """Execute one statement and read its whole result (required by DuckDB 2.x)."""
    return con.execute(sql, params or []).fetchall()


def read_tickers(args=None) -> list[str]:
    """Tickers from the command line, otherwise from tickers.txt (# starts a comment)."""
    if args:
        return [a.strip().upper() for a in args if a.strip()]
    lines = path("tickers_file").read_text().splitlines()
    out = []
    for line in lines:
        t = line.split("#")[0].strip().upper()
        if t and t not in out:
            out.append(t)
    return out
