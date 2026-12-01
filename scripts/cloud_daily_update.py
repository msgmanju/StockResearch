"""Run the fast daily price & technicals update via MotherDuck (for GitHub Actions or headless runs).

Steps:
1. Pull stockresearch_tech from MotherDuck into data/technicals.duckdb (preserving PRIMARY KEY schemas).
2. Run daily_update.py (--no-membership --no-fundamentals --no-screen --no-market-cap).
3. Sync updated rows back to MotherDuck (scripts/sync_motherduck.py --tech-only).
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import duckdb  # noqa: E402
from src.common import MD_TECH_DB, TECH_DB, motherduck_token  # noqa: E402

TECH_SCHEMAS = {
    "audit_issues": 'CREATE TABLE IF NOT EXISTS audit_issues(run_id VARCHAR, ticker VARCHAR, check_name VARCHAR, date DATE, field VARCHAR, our_value DOUBLE, other_value DOUBLE, diff_pct DOUBLE, note VARCHAR)',
    "audit_runs": 'CREATE TABLE IF NOT EXISTS audit_runs(run_id VARCHAR, run_at TIMESTAMP, ticker VARCHAR, dataset VARCHAR, check_name VARCHAR, status VARCHAR, n_checked INTEGER, n_failed INTEGER, detail VARCHAR)',
    "corporate_actions": 'CREATE TABLE IF NOT EXISTS corporate_actions(ticker VARCHAR, date DATE, "action" VARCHAR, "value" DOUBLE, "source" VARCHAR, loaded_at TIMESTAMP, PRIMARY KEY(ticker, date, "action"))',
    "cusip_map": 'CREATE TABLE IF NOT EXISTS cusip_map(cusip VARCHAR PRIMARY KEY, ticker VARCHAR, figi_name VARCHAR, "source" VARCHAR, fetched_at TIMESTAMP)',
    "etf_holdings": 'CREATE TABLE IF NOT EXISTS etf_holdings(etf VARCHAR, period DATE, "session" DATE, ticker VARCHAR, "name" VARCHAR, title VARCHAR, cusip VARCHAR, shares DOUBLE, value_usd DOUBLE, price DOUBLE, "match" VARCHAR, PRIMARY KEY(etf, period, cusip))',
    "index_changes": 'CREATE TABLE IF NOT EXISTS index_changes(index_name VARCHAR, date DATE, "action" VARCHAR, ticker VARCHAR, ticker_at_time VARCHAR, company VARCHAR, reason VARCHAR, "source" VARCHAR, applied BOOLEAN, built_at TIMESTAMP)',
    "index_membership": 'CREATE TABLE IF NOT EXISTS index_membership(index_name VARCHAR NOT NULL, ticker VARCHAR NOT NULL, ticker_at_time VARCHAR, company VARCHAR, start_date DATE NOT NULL, end_date DATE, start_known BOOLEAN, "source" VARCHAR, note VARCHAR, built_at TIMESTAMP)',
    "index_snapshots": 'CREATE TABLE IF NOT EXISTS index_snapshots(index_name VARCHAR, snap_date DATE, ticker VARCHAR, company VARCHAR, "source" VARCHAR, captured_at TIMESTAMP, PRIMARY KEY(index_name, snap_date, ticker))',
    "load_log": 'CREATE TABLE IF NOT EXISTS load_log(run_id VARCHAR, run_at TIMESTAMP, ticker VARCHAR, dataset VARCHAR, "source" VARCHAR, "mode" VARCHAR, requested_from DATE, first_date DATE, last_date DATE, "rows" INTEGER, status VARCHAR, message VARCHAR, raw_file VARCHAR)',
    "market_cap": 'CREATE TABLE IF NOT EXISTS market_cap(ticker VARCHAR PRIMARY KEY, fetched_on DATE, market_cap DOUBLE, price DOUBLE, shares DOUBLE, currency VARCHAR, raw_file VARCHAR)',
    "price_corrections": 'CREATE TABLE IF NOT EXISTS price_corrections(ticker VARCHAR, date DATE, field VARCHAR, "value" DOUBLE NOT NULL, origin VARCHAR NOT NULL, "source" VARCHAR, note VARCHAR, added_at TIMESTAMP, PRIMARY KEY(ticker, date, field))',
    "price_coverage": 'CREATE TABLE IF NOT EXISTS price_coverage(ticker VARCHAR PRIMARY KEY, status VARCHAR, "source" VARCHAR, member_first DATE, member_last DATE, member_days INTEGER, days_with_price INTEGER, coverage DOUBLE, price_first DATE, price_last DATE, first_missing DATE, late_start BOOLEAN, note VARCHAR, checked_at TIMESTAMP)',
    "prices_daily": 'CREATE TABLE IF NOT EXISTS prices_daily(ticker VARCHAR, date DATE, open DOUBLE, high DOUBLE, low DOUBLE, "close" DOUBLE, adj_close DOUBLE, volume BIGINT, "source" VARCHAR NOT NULL, loaded_at TIMESTAMP NOT NULL, PRIMARY KEY(ticker, date))',
    "sr_daily": 'CREATE TABLE IF NOT EXISTS sr_daily(ticker VARCHAR, date DATE, ref_close DOUBLE, support DOUBLE, support_touches INTEGER, resistance DOUBLE, resistance_touches INTEGER, calc_version VARCHAR, calculated_at TIMESTAMP, PRIMARY KEY(ticker, date))',
    "stock_status": 'CREATE TABLE IF NOT EXISTS stock_status(ticker VARCHAR PRIMARY KEY, status VARCHAR, reason VARCHAR, price_source VARCHAR, first_date DATE, last_date DATE, audit_type VARCHAR, run_id VARCHAR, audited_at TIMESTAMP)',
    "swing_points": 'CREATE TABLE IF NOT EXISTS swing_points(ticker VARCHAR, date DATE, kind VARCHAR, price DOUBLE, confirmed_date DATE, PRIMARY KEY(ticker, date, kind))',
    "technicals_daily": 'CREATE TABLE IF NOT EXISTS technicals_daily(ticker VARCHAR, date DATE, "close" DOUBLE, low_52w DOUBLE, high_52w DOUBLE, avg_close_52w DOUBLE, low_6m DOUBLE, days_52w INTEGER, days_6m INTEGER, calc_version VARCHAR, calculated_at TIMESTAMP, PRIMARY KEY(ticker, date))',
    "update_log": 'CREATE TABLE IF NOT EXISTS update_log(run_id VARCHAR, run_at TIMESTAMP, target_session DATE, status VARCHAR, summary VARCHAR)',
}


def pull_tech_from_motherduck(token: str, target_path: Path = TECH_DB):
    """Download stockresearch_tech from MotherDuck into a local DuckDB file with full PK schemas."""
    t0 = time.time()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(".tmp.duckdb")
    tmp_path.unlink(missing_ok=True)

    print(f"Pulling {MD_TECH_DB} from MotherDuck to {target_path} ...")
    con = duckdb.connect(f"md:?motherduck_token={token}")
    try:
        con.execute(f"ATTACH '{tmp_path}' AS local_dst")
        con.execute("USE local_dst")
        for ddl in TECH_SCHEMAS.values():
            con.execute(ddl)
        md_tables = [
            r[0]
            for r in con.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_catalog = ? AND table_schema = 'main' ORDER BY 1",
                [MD_TECH_DB],
            ).fetchall()
        ]
        for idx, tbl in enumerate(md_tables, 1):
            t_tbl = time.time()
            if tbl in TECH_SCHEMAS:
                con.execute(f'INSERT INTO local_dst.main."{tbl}" SELECT * FROM "{MD_TECH_DB}".main."{tbl}"')
            else:
                con.execute(f'CREATE TABLE local_dst.main."{tbl}" AS SELECT * FROM "{MD_TECH_DB}".main."{tbl}"')
            cnt = con.execute(f'SELECT count(*) FROM local_dst.main."{tbl}"').fetchone()[0]
            print(f"  ({idx}/{len(md_tables)}) {tbl}: {cnt:,} rows ({time.time() - t_tbl:.1f}s)")
        con.execute(f'USE "{MD_TECH_DB}"')
        con.execute("DETACH local_dst")
    finally:
        con.close()

    tmp_path.replace(target_path)
    print(f"Pulled {MD_TECH_DB} in {time.time() - t0:.1f}s")


def main(args=None):
    ap = argparse.ArgumentParser(description="Pull from MotherDuck, run daily update, and sync back")
    ap.add_argument("--with-market-cap", action="store_true", help="Also refresh Yahoo market_cap table")
    ns = ap.parse_args(args)

    token = motherduck_token()
    if not token:
        print("ERROR: MOTHERDUCK_TOKEN not configured.", file=sys.stderr)
        return 1

    if not TECH_DB.exists():
        pull_tech_from_motherduck(token, TECH_DB)

    from scripts import daily_update, sync_motherduck

    update_args = ["--no-membership", "--no-fundamentals", "--no-screen"]
    if not ns.with_market_cap:
        update_args.append("--no-market-cap")

    status = daily_update.main(update_args)
    sync_motherduck.main(["--tech-only"])
    print(f"\nCloud daily update finished (status={status}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
