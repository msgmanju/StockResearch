"""Sync local DuckDB databases (technicals.duckdb, fundamentals.duckdb) to MotherDuck.

Usage:
    python scripts/sync_motherduck.py           # incremental sync (fast daily updates)
    python scripts/sync_motherduck.py --full    # full rebuild of MotherDuck databases
"""
import argparse
import datetime as dt
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import duckdb  # noqa: E402
from src.common import FUND_DB, MD_FUND_DB, MD_TECH_DB, TECH_DB, motherduck_token  # noqa: E402

# Large time-series tables in technicals.duckdb that support date-based incremental sync
DATE_TABLES_TECH = ("prices_daily", "technicals_daily", "sr_daily", "swing_points")
# Large tables in fundamentals.duckdb that change only when SEC filings update
STATIC_UNLESS_CHANGED = ("fund_facts", "fund_snapshots")


def _connect_md(token: str):
    return duckdb.connect(f"md:?motherduck_token={token}")


def _table_list(con, catalog: str) -> list[str]:
    rows = con.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_catalog = ? AND table_schema = 'main' ORDER BY 1",
        [catalog],
    ).fetchall()
    return [r[0] for r in rows]


def _sync_full_db(con, local_path: Path, md_name: str, local_alias: str):
    t0 = time.time()
    print(f"\n[{md_name}] Full sync from {local_path.name} ...")
    con.execute(f"ATTACH '{local_path}' AS {local_alias} (READ_ONLY)")
    con.execute(f"CREATE DATABASE IF NOT EXISTS \"{md_name}\"")
    tables = _table_list(con, local_alias)
    for idx, tbl in enumerate(tables, 1):
        t_tbl = time.time()
        cnt = con.execute(f'SELECT count(*) FROM {local_alias}."{tbl}"').fetchone()[0]
        print(f"  ({idx}/{len(tables)}) {tbl} ({cnt:,} rows)...", end=" ", flush=True)
        con.execute(f'CREATE OR REPLACE TABLE "{md_name}".main."{tbl}" AS SELECT * FROM {local_alias}."{tbl}"')
        print(f"done ({time.time() - t_tbl:.1f}s)")
    con.execute(f"DETACH {local_alias}")
    print(f"[{md_name}] Full sync completed in {time.time() - t0:.1f}s")


def _sync_incremental_db(con, local_path: Path, md_name: str, local_alias: str, overlap_days: int = 14):
    t0 = time.time()
    dbs = {r[0] for r in con.execute("SHOW DATABASES").fetchall()}
    if md_name not in dbs:
        _sync_full_db(con, local_path, md_name, local_alias)
        return

    print(f"\n[{md_name}] Incremental sync from {local_path.name} ...")
    con.execute(f"ATTACH '{local_path}' AS {local_alias} (READ_ONLY)")
    local_tables = _table_list(con, local_alias)
    md_tables = set(_table_list(con, md_name))

    for tbl in local_tables:
        t_tbl = time.time()
        if tbl not in md_tables:
            cnt = con.execute(f'SELECT count(*) FROM {local_alias}."{tbl}"').fetchone()[0]
            print(f"  + {tbl} (new table, {cnt:,} rows)...", end=" ", flush=True)
            con.execute(f'CREATE TABLE "{md_name}".main."{tbl}" AS SELECT * FROM {local_alias}."{tbl}"')
            print(f"done ({time.time() - t_tbl:.1f}s)")
            continue

        loc_cnt = con.execute(f'SELECT count(*) FROM {local_alias}."{tbl}"').fetchone()[0]
        md_cnt = con.execute(f'SELECT count(*) FROM "{md_name}".main."{tbl}"').fetchone()[0]

        if tbl in DATE_TABLES_TECH:
            loc_max = con.execute(f'SELECT max(date) FROM {local_alias}."{tbl}"').fetchone()[0]
            md_max = con.execute(f'SELECT max(date) FROM "{md_name}".main."{tbl}"').fetchone()[0]
            if loc_cnt == md_cnt and loc_max == md_max:
                print(f"  = {tbl}: up to date ({md_max}, {loc_cnt:,} rows)")
                continue
            if md_max is not None and loc_max is not None:
                cutoff = md_max - dt.timedelta(days=overlap_days)
                loc_before = con.execute(
                    f'SELECT count(*) FROM {local_alias}."{tbl}" WHERE date < ?', [cutoff]
                ).fetchone()[0]
                md_before = con.execute(
                    f'SELECT count(*) FROM "{md_name}".main."{tbl}" WHERE date < ?', [cutoff]
                ).fetchone()[0]
                if loc_before == md_before:
                    new_rows = con.execute(
                        f'SELECT count(*) FROM {local_alias}."{tbl}" WHERE date >= ?', [cutoff]
                    ).fetchone()[0]
                    print(f"  ^ {tbl}: updating dates >= {cutoff} ({new_rows:,} rows)...", end=" ", flush=True)
                    con.execute(f'DELETE FROM "{md_name}".main."{tbl}" WHERE date >= ?', [cutoff])
                    con.execute(
                        f'INSERT INTO "{md_name}".main."{tbl}" '
                        f'SELECT * FROM {local_alias}."{tbl}" WHERE date >= ?',
                        [cutoff],
                    )
                    print(f"done ({time.time() - t_tbl:.1f}s)")
                    continue
            print(f"  * {tbl}: history changed ({md_cnt:,} -> {loc_cnt:,}), replacing...", end=" ", flush=True)
            con.execute(f'CREATE OR REPLACE TABLE "{md_name}".main."{tbl}" AS SELECT * FROM {local_alias}."{tbl}"')
            print(f"done ({time.time() - t_tbl:.1f}s)")

        elif tbl in STATIC_UNLESS_CHANGED and loc_cnt == md_cnt:
            print(f"  = {tbl}: unchanged ({loc_cnt:,} rows)")

        else:
            if loc_cnt == md_cnt and tbl in ("audit_issues", "audit_runs", "load_log", "etf_holdings", "index_snapshots"):
                print(f"  = {tbl}: unchanged ({loc_cnt:,} rows)")
                continue
            print(f"  ~ {tbl} ({loc_cnt:,} rows)...", end=" ", flush=True)
            con.execute(f'CREATE OR REPLACE TABLE "{md_name}".main."{tbl}" AS SELECT * FROM {local_alias}."{tbl}"')
            print(f"done ({time.time() - t_tbl:.1f}s)")

    con.execute(f"DETACH {local_alias}")
    print(f"[{md_name}] Sync completed in {time.time() - t0:.1f}s")


def main(args=None):
    ap = argparse.ArgumentParser(description="Sync local DuckDB databases to MotherDuck")
    ap.add_argument("--full", action="store_true", help="Full replace of all tables in MotherDuck")
    ap.add_argument("--tech-only", action="store_true", help="Sync only technicals.duckdb")
    ap.add_argument("--fund-only", action="store_true", help="Sync only fundamentals.duckdb")
    ns = ap.parse_args(args)

    token = motherduck_token()
    if not token:
        print(
            "ERROR: No MotherDuck token found.\n"
            "Add your token to config/secrets.toml:\n\n"
            "[motherduck]\n"
            'token = "YOUR_MOTHERDUCK_TOKEN"\n',
            file=sys.stderr,
        )
        return 1

    con = _connect_md(token)
    try:
        if not ns.fund_only:
            if ns.full:
                _sync_full_db(con, TECH_DB, MD_TECH_DB, "local_tech")
            else:
                _sync_incremental_db(con, TECH_DB, MD_TECH_DB, "local_tech")
        if not ns.tech_only:
            if ns.full:
                _sync_full_db(con, FUND_DB, MD_FUND_DB, "local_fund")
            else:
                _sync_incremental_db(con, FUND_DB, MD_FUND_DB, "local_fund")
    finally:
        con.close()
    print("\nMotherDuck sync finished successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
