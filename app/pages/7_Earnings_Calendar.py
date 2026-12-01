"""Financial results (earnings) calendar for active S&P 100, NASDAQ-100, and S&P 500 database stocks."""
import datetime as dt
import io

import pandas as pd
import streamlit as st

import ui_common as ui
from src.collect import earnings_calendar as ec

st.set_page_config(page_title="Financial results calendar", layout="wide", page_icon=":material/calendar_month:")
st.title("Financial results calendar")
st.caption("Upcoming and recent earnings announcements filtered strictly to active S&P 100, NASDAQ-100, and S&P 500 members in your database.")

today_ny = dt.datetime.now(ec.NY_TZ).date()


@st.cache_data(ttl="6h", max_entries=16, show_spinner="Loading earnings calendar from Yahoo Finance ...")
def _cached_calendar(start_date: dt.date, end_date: dt.date) -> pd.DataFrame:
    return ec.build_calendar(ui.tech(), start_date, end_date, today=today_ny)


@st.cache_data(ttl="6h", max_entries=64, show_spinner="Fetching stock earnings history ...")
def _cached_ticker_details(ticker: str):
    return ec.fetch_ticker_details(ticker)


@st.cache_data(ttl=300, max_entries=4)
def _cached_members() -> pd.DataFrame:
    return ec.active_members_info(ui.tech())


BUCKETS = [
    "All (S&P 500 + NASDAQ 100)",
    "Mega Cap 30",
    "S&P 100",
    "NASDAQ 100",
    "S&P 500",
]

WINDOWS = {
    "this_week": "This week",
    "next_14": "Next 14 days",
    "next_30": "Next 30 days",
    "next_90": "Next 90 days",
    "recent_30": "Recent 30 days",
    "custom": "Custom range",
}

c1, c2, c3 = st.columns([2, 2, 1], vertical_alignment="bottom")
bucket_pick = c1.selectbox("Index universe", BUCKETS, key="ecal_bucket")
search_q = c2.text_input("Filter ticker or company", placeholder="e.g. CRM, AVGO, Costco", key="ecal_search")
if c3.button("Refresh data", icon=":material/refresh:", width="stretch", key="ecal_refresh"):
    _cached_calendar.clear()
    _cached_ticker_details.clear()

w_col, t_col = st.columns([3, 2], vertical_alignment="bottom")
win_pick = w_col.segmented_control(
    "Time window",
    options=list(WINDOWS),
    default="next_30",
    format_func=WINDOWS.get,
    key="ecal_window",
)
if win_pick is None:
    win_pick = "next_30"

timing_pick = t_col.pills(
    "Release timing",
    options=["BMO", "AMC", "TBD"],
    default=["BMO", "AMC", "TBD"],
    selection_mode="multi",
    format_func=lambda x: {"BMO": "Before Open (BMO)", "AMC": "After Close (AMC)", "TBD": "Other / TBD"}[x],
    key="ecal_timing",
)

if win_pick == "this_week":
    monday = today_ny - dt.timedelta(days=today_ny.weekday())
    d_start, d_end = monday, monday + dt.timedelta(days=6)
elif win_pick == "next_14":
    d_start, d_end = today_ny, today_ny + dt.timedelta(days=14)
elif win_pick == "next_30":
    d_start, d_end = today_ny, today_ny + dt.timedelta(days=30)
elif win_pick == "next_90":
    d_start, d_end = today_ny, today_ny + dt.timedelta(days=90)
elif win_pick == "recent_30":
    d_start, d_end = today_ny - dt.timedelta(days=30), today_ny
else:
    r1, r2 = st.columns(2)
    d_start = r1.date_input("From", value=today_ny, key="ecal_from")
    d_end = r2.date_input("To", value=today_ny + dt.timedelta(days=30), key="ecal_to")
    if d_start > d_end:
        st.error("'From' date must be on or before 'To' date.", icon=":material/error:")
        st.stop()

raw_df = _cached_calendar(d_start, d_end)

if raw_df.empty:
    st.info(f"No earnings announcements found between {d_start} and {d_end} for your database stocks.")
    st.stop()

df = raw_df.copy()
if bucket_pick == "Mega Cap 30":
    df = df[df["mcap_rank"] <= 30]
elif bucket_pick == "S&P 100":
    df = df[df["in_sp100"]]
elif bucket_pick == "NASDAQ 100":
    df = df[df["in_ndx"]]
elif bucket_pick == "S&P 500":
    df = df[df["in_sp500"]]

if timing_pick:
    allowed_codes = set(timing_pick)
    if "TBD" in allowed_codes:
        allowed_codes.add("TAS")
    df = df[df["timing_code"].isin(allowed_codes)]

if search_q.strip():
    q = search_q.strip().lower()
    df = df[
        df["ticker"].str.lower().str.contains(q, na=False)
        | df["company"].str.lower().str.contains(q, na=False)
    ]

# KPI strip
monday_cur = today_ny - dt.timedelta(days=today_ny.weekday())
friday_cur = monday_cur + dt.timedelta(days=6)
this_week_cnt = int(((df["report_date"] >= monday_cur) & (df["report_date"] <= friday_cur)).sum())
reported_df = df[df["reported_eps"].notna()]
beat_cnt = int((reported_df["surprise_pct"] > 0).sum()) if len(reported_df) else 0
upcoming_df = df[df["status"] == "Upcoming"].sort_values(["market_cap_b", "report_date"], ascending=[False, True])
if len(upcoming_df):
    top_row = upcoming_df.iloc[0]
    top_label = f"{top_row['ticker']}"
    top_delta = f"{top_row['report_date']:%b %d} • ${top_row['market_cap_b']:,.0f}B" if pd.notna(top_row["market_cap_b"]) else f"{top_row['report_date']:%b %d}"
else:
    top_label, top_delta = "-", "None in window"

with st.grid(4):
    st.metric("Results in view", f"{len(df)}", f"{int((df['status'] == 'Upcoming').sum())} upcoming", border=True)
    st.metric("This week", f"{this_week_cnt}", f"{monday_cur:%b %d} – {friday_cur:%b %d}", border=True)
    beat_delta = f"{beat_cnt}/{len(reported_df)} beat est." if len(reported_df) else "None reported yet"
    st.metric("Already reported", f"{len(reported_df)}", beat_delta, border=True)
    st.metric("Largest upcoming", top_label, top_delta, border=True)

if df.empty:
    st.info("No stocks match the selected index, timing, and search filters.")
else:
    view_mode = st.segmented_control(
        "View",
        options=["agenda", "table"],
        default="agenda",
        format_func=lambda x: {"agenda": "Daily agenda", "table": "Full table"}[x],
        key="ecal_view_mode",
    )
    if view_mode is None:
        view_mode = "agenda"

    if view_mode == "agenda":
        for rep_date, grp in df.groupby("report_date", sort=True):
            is_today = rep_date == today_ny
            day_tag = " (Today)" if is_today else ""
            with st.container(border=True):
                st.subheader(f"{rep_date:%A, %b %d, %Y}{day_tag} — {len(grp)} stock(s)")
                bmo = grp[grp["timing_code"] == "BMO"]
                amc = grp[grp["timing_code"] == "AMC"]
                other = grp[~grp["timing_code"].isin(["BMO", "AMC"])]

                sections = []
                if len(bmo):
                    sections.append(("Before market open (BMO)", bmo))
                if len(amc):
                    sections.append(("After market close (AMC)", amc))
                if len(other):
                    sections.append(("Other / time TBD", other))

                for sec_title, sub in sections:
                    st.caption(f"**{sec_title}**")
                    disp_sub = sub[
                        [
                            "ticker",
                            "company",
                            "idx_list",
                            "quarter_label",
                            "market_cap_b",
                            "last_close",
                            "pct_from_52w_high",
                            "eps_estimate",
                            "reported_eps",
                            "surprise_pct",
                            "status",
                        ]
                    ]
                    st.dataframe(
                        disp_sub,
                        hide_index=True,
                        width="stretch",
                        alt=f"Earnings announcements on {rep_date} ({sec_title})",
                        column_config={
                            "ticker": st.column_config.TextColumn("Ticker", width="small"),
                            "company": st.column_config.TextColumn("Company", width="medium"),
                            "idx_list": st.column_config.MultiselectColumn("Indexes", options=["SP100", "NDX", "SP500"], color="auto"),
                            "quarter_label": st.column_config.TextColumn("Quarter"),
                            "market_cap_b": st.column_config.NumberColumn("Mkt cap ($B)", format="$%.1fB"),
                            "last_close": st.column_config.NumberColumn("Last close", format="$%.2f"),
                            "pct_from_52w_high": st.column_config.NumberColumn("vs 52w high", format="%+.1f%%"),
                            "eps_estimate": st.column_config.NumberColumn("EPS est.", format="$%.2f"),
                            "reported_eps": st.column_config.NumberColumn("Reported EPS", format="$%.2f"),
                            "surprise_pct": st.column_config.NumberColumn("Surprise", format="%+.1f%%"),
                            "status": st.column_config.TextColumn("Status"),
                        },
                    )
    else:
        disp = df[
            [
                "report_date",
                "timing",
                "ticker",
                "company",
                "idx_list",
                "quarter_label",
                "market_cap_b",
                "last_close",
                "pct_from_52w_high",
                "eps_estimate",
                "reported_eps",
                "surprise_pct",
                "status",
            ]
        ]
        st.dataframe(
            disp,
            hide_index=True,
            width="stretch",
            height=540,
            alt="Financial results calendar for S&P 100, NASDAQ-100, and S&P 500 stocks",
            column_config={
                "report_date": st.column_config.DateColumn("Date", format="YYYY-MM-DD"),
                "timing": st.column_config.TextColumn("Timing"),
                "ticker": st.column_config.TextColumn("Ticker"),
                "company": st.column_config.TextColumn("Company"),
                "idx_list": st.column_config.MultiselectColumn("Indexes", options=["SP100", "NDX", "SP500"], color="auto"),
                "quarter_label": st.column_config.TextColumn("Quarter"),
                "market_cap_b": st.column_config.NumberColumn("Mkt cap ($B)", format="$%.1fB"),
                "last_close": st.column_config.NumberColumn("Last close", format="$%.2f"),
                "pct_from_52w_high": st.column_config.NumberColumn("vs 52w high", format="%+.1f%%"),
                "eps_estimate": st.column_config.NumberColumn("EPS est.", format="$%.2f"),
                "reported_eps": st.column_config.NumberColumn("Reported EPS", format="$%.2f"),
                "surprise_pct": st.column_config.NumberColumn("Surprise", format="%+.1f%%"),
                "status": st.column_config.TextColumn("Status"),
            },
        )

    # Export Excel
    buf = io.BytesIO()
    export_df = df.copy()
    export_df["idx_list"] = export_df["idx_list"].apply(lambda xs: ", ".join(xs))
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        export_df.to_excel(writer, sheet_name="Earnings Calendar", index=False)
    st.download_button(
        "Download calendar (Excel)",
        data=buf.getvalue(),
        file_name=f"earnings_calendar_{d_start}_to_{d_end}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        icon=":material/download:",
        width="content",
    )

st.divider()
lookup_exp = st.expander("Look up any single stock from your database (next date + past surprises)", on_change="rerun", icon=":material/search:")
if lookup_exp.open:
    with lookup_exp:
        mem_df = _cached_members()
        tickers = sorted(mem_df["ticker"].tolist()) if not mem_df.empty else []
        if not tickers:
            st.warning("No active index members found in database.")
        else:
            pick_t = st.selectbox("Select database stock", tickers, index=tickers.index("NVDA") if "NVDA" in tickers else 0, key="ecal_single_ticker")
            cal_info, hist_df = _cached_ticker_details(pick_t)
            row_info = mem_df[mem_df["ticker"] == pick_t].iloc[0]

            edates = cal_info.get("Earnings Date") or []
            next_dt = str(edates[0]) if edates else "TBD"
            eps_avg = cal_info.get("Earnings Average")
            rev_avg = cal_info.get("Revenue Average")

            eps_low = cal_info.get("Earnings Low")
            eps_high = cal_info.get("Earnings High")
            rev_low = cal_info.get("Revenue Low")
            rev_high = cal_info.get("Revenue High")
            eps_rng = (
                f"${eps_low:.2f} – ${eps_high:.2f}"
                if isinstance(eps_low, (int, float)) and isinstance(eps_high, (int, float))
                else "No range"
            )
            rev_rng = (
                f"${rev_low / 1e9:.2f}B – ${rev_high / 1e9:.2f}B"
                if isinstance(rev_low, (int, float)) and isinstance(rev_high, (int, float))
                else "No range"
            )

            with st.grid(4):
                st.metric("Next earnings date", next_dt, ", ".join(row_info["idx_list"]), delta_color="off", delta_arrow="off", border=True, height="stretch")
                st.metric("EPS consensus", f"${eps_avg:.2f}" if isinstance(eps_avg, (int, float)) else "-", eps_rng, delta_color="off", delta_arrow="off", border=True, height="stretch")
                st.metric("Revenue consensus", f"${rev_avg / 1e9:.2f}B" if isinstance(rev_avg, (int, float)) else "-", rev_rng, delta_color="off", delta_arrow="off", border=True, height="stretch")
                st.metric(
                    "Last close",
                    f"${row_info['last_close']:.2f}" if pd.notna(row_info["last_close"]) else "-",
                    f"{row_info['pct_from_52w_high']:+.1f}% vs 52w high" if pd.notna(row_info["pct_from_52w_high"]) else "No 52w data",
                    border=True,
                    height="stretch",
                )

            if not hist_df.empty:
                st.dataframe(
                    hist_df,
                    hide_index=True,
                    width="stretch",
                    alt=f"Upcoming and historical earnings dates for {pick_t}",
                    column_config={
                        "Earnings Date": st.column_config.DateColumn("Date", format="YYYY-MM-DD"),
                        "EPS Estimate": st.column_config.NumberColumn("EPS est.", format="$%.2f"),
                        "Reported EPS": st.column_config.NumberColumn("Reported EPS", format="$%.2f"),
                        "Surprise(%)": st.column_config.NumberColumn("Surprise", format="%+.2f%%"),
                    },
                )
