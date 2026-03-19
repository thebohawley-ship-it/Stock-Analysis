import os
import threading
from datetime import datetime, date
from zoneinfo import ZoneInfo

import streamlit as st
import yfinance as yf
import pandas as pd
import plotly.graph_objects as go
from dotenv import load_dotenv
from supabase import create_client, Client
from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import Mail
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

load_dotenv()

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Stock Market Dashboard",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="collapsed",
)

NYSE_TZ = ZoneInfo("America/New_York")

TOP_50 = [
    "AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META", "TSLA", "BRK-B", "JPM", "JNJ",
    "V", "UNH", "XOM", "PG", "MA", "HD", "CVX", "MRK", "ABBV", "PEP",
    "KO", "AVGO", "COST", "MCD", "WMT", "BAC", "TMO", "CSCO", "ABT", "ACN",
    "LLY", "DHR", "TXN", "NEE", "PM", "RTX", "UPS", "SPGI", "MS", "BLK",
    "AMGN", "SBUX", "AMD", "INTC", "QCOM", "GS", "CAT", "DE", "BA", "DIS",
]

# ---------------------------------------------------------------------------
# Supabase client
# ---------------------------------------------------------------------------
@st.cache_resource
def get_supabase() -> Client:
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_ANON_KEY", "")
    if not url or not key:
        return None
    return create_client(url, key)


# ---------------------------------------------------------------------------
# Session state defaults
# ---------------------------------------------------------------------------
def init_session():
    defaults = {
        "user": None,
        "session": None,
        "watchlist": [],
        "alert_sent_today": set(),  # tickers already alerted today
        "last_alert_reset": date.today(),
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


# ---------------------------------------------------------------------------
# Market hours helpers
# ---------------------------------------------------------------------------
def now_et() -> datetime:
    return datetime.now(NYSE_TZ)


def is_market_open() -> bool:
    n = now_et()
    if n.weekday() >= 5:
        return False
    market_open = n.replace(hour=9, minute=30, second=0, microsecond=0)
    market_close = n.replace(hour=16, minute=0, second=0, microsecond=0)
    return market_open <= n < market_close


def is_weekday() -> bool:
    return now_et().weekday() < 5


# ---------------------------------------------------------------------------
# Stock data helpers
# ---------------------------------------------------------------------------
@st.cache_data(ttl=300)
def fetch_top_movers() -> pd.DataFrame:
    rows = []
    tickers = yf.Tickers(" ".join(TOP_50))
    for sym in TOP_50:
        try:
            t = tickers.tickers[sym]
            info = t.fast_info
            prev_close = getattr(info, "previous_close", None) or getattr(info, "regularMarketPreviousClose", None)
            price = getattr(info, "last_price", None) or getattr(info, "regularMarketPrice", None)
            volume = getattr(info, "three_month_average_volume", None) or getattr(info, "regularMarketVolume", None)
            name = getattr(info, "quote_type", sym)
            # try to get short name
            try:
                name = t.info.get("shortName", sym)
            except Exception:
                name = sym
            if price and prev_close and prev_close > 0:
                chg = price - prev_close
                pct = (chg / prev_close) * 100
                rows.append({
                    "Ticker": sym,
                    "Company": name,
                    "Price": round(price, 2),
                    "$ Change": round(chg, 2),
                    "% Change": round(pct, 2),
                    "Volume": int(volume) if volume else 0,
                })
        except Exception:
            pass
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.reindex(df["% Change"].abs().sort_values(ascending=False).index)
    df.insert(0, "Rank", range(1, len(df) + 1))
    return df.head(10).reset_index(drop=True)


@st.cache_data(ttl=300)
def fetch_watchlist_data(tickers: tuple) -> dict:
    result = {}
    for sym in tickers:
        try:
            t = yf.Ticker(sym)
            info = t.fast_info
            price = getattr(info, "last_price", None) or getattr(info, "regularMarketPrice", None)
            open_price = getattr(info, "open", None) or getattr(info, "regularMarketOpen", None)
            day_high = getattr(info, "day_high", None) or getattr(info, "regularMarketDayHigh", None)
            day_low = getattr(info, "day_low", None) or getattr(info, "regularMarketDayLow", None)
            volume = getattr(info, "three_month_average_volume", None) or getattr(info, "regularMarketVolume", None)
            try:
                name = t.info.get("shortName", sym)
            except Exception:
                name = sym
            if price and open_price and open_price > 0:
                chg = price - open_price
                pct = (chg / open_price) * 100
            else:
                chg = pct = 0
            # intraday sparkline
            try:
                hist = yf.download(sym, period="1d", interval="5m", progress=False)
                sparkline = hist["Close"].dropna().tolist() if not hist.empty else []
            except Exception:
                sparkline = []
            result[sym] = {
                "name": name,
                "price": round(price, 2) if price else None,
                "open": round(open_price, 2) if open_price else None,
                "chg": round(chg, 2),
                "pct": round(pct, 2),
                "high": round(day_high, 2) if day_high else None,
                "low": round(day_low, 2) if day_low else None,
                "volume": int(volume) if volume else 0,
                "sparkline": sparkline,
            }
        except Exception as e:
            result[sym] = {"error": str(e)}
    return result


def validate_ticker(sym: str) -> bool:
    try:
        t = yf.Ticker(sym.upper())
        info = t.fast_info
        price = getattr(info, "last_price", None) or getattr(info, "regularMarketPrice", None)
        return price is not None and price > 0
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Supabase watchlist persistence
# ---------------------------------------------------------------------------
def load_watchlist_from_db(user_id: str) -> list:
    sb = get_supabase()
    if not sb:
        return []
    try:
        res = sb.table("watchlists").select("ticker").eq("user_id", user_id).execute()
        return [row["ticker"] for row in res.data]
    except Exception:
        return []


def add_ticker_to_db(user_id: str, ticker: str):
    sb = get_supabase()
    if not sb:
        return
    try:
        sb.table("watchlists").insert({"user_id": user_id, "ticker": ticker}).execute()
    except Exception:
        pass


def remove_ticker_from_db(user_id: str, ticker: str):
    sb = get_supabase()
    if not sb:
        return
    try:
        sb.table("watchlists").delete().eq("user_id", user_id).eq("ticker", ticker).execute()
    except Exception:
        pass


def get_all_user_emails() -> list:
    sb = get_supabase()
    if not sb:
        return []
    try:
        res = sb.auth.admin.list_users()
        return [u.email for u in res if u.email]
    except Exception:
        return []


# ---------------------------------------------------------------------------
# SendGrid email helpers
# ---------------------------------------------------------------------------
def send_email(to_emails: list, subject: str, html_body: str):
    api_key = os.environ.get("SENDGRID_API_KEY", "")
    from_email = os.environ.get("SENDGRID_FROM_EMAIL", "")
    if not api_key or not from_email:
        print("SendGrid not configured — skipping email")
        return
    try:
        sg = SendGridAPIClient(api_key)
        for email in to_emails:
            msg = Mail(from_email=from_email, to_emails=email, subject=subject, html_content=html_body)
            sg.send(msg)
    except Exception as e:
        print(f"Email error: {e}")


def build_open_email(top10_df: pd.DataFrame, watchlist_data: dict) -> str:
    today = now_et().strftime("%B %d, %Y")
    rows_html = ""
    for _, r in top10_df.iterrows():
        color = "#27ae60" if r["% Change"] >= 0 else "#e74c3c"
        rows_html += f"<tr><td>{r['Rank']}</td><td><b>{r['Ticker']}</b></td><td>{r['Company']}</td><td>${r['Price']}</td><td style='color:{color}'>{r['% Change']:+.2f}%</td></tr>"
    wl_html = ""
    for sym, d in watchlist_data.items():
        if "error" not in d:
            wl_html += f"<tr><td><b>{sym}</b></td><td>${d['price']}</td><td>Open: ${d['open']}</td></tr>"
    return f"""
    <html><body style='font-family:Arial,sans-serif;max-width:600px;margin:auto'>
    <h2>📈 Market Open — Daily Brief {today}</h2>
    <h3>Top 10 Movers at Open</h3>
    <table border='1' cellpadding='6' cellspacing='0' style='border-collapse:collapse;width:100%'>
    <tr style='background:#2c3e50;color:white'><th>#</th><th>Ticker</th><th>Company</th><th>Price</th><th>% Chg</th></tr>
    {rows_html}
    </table>
    <h3>Your Watchlist</h3>
    <table border='1' cellpadding='6' cellspacing='0' style='border-collapse:collapse;width:100%'>
    <tr style='background:#2c3e50;color:white'><th>Ticker</th><th>Price</th><th>Open</th></tr>
    {wl_html}
    </table>
    </body></html>
    """


def build_close_email(top10_df: pd.DataFrame, watchlist_data: dict, alerted: set) -> str:
    today = now_et().strftime("%B %d, %Y")
    rows_html = ""
    for _, r in top10_df.iterrows():
        color = "#27ae60" if r["% Change"] >= 0 else "#e74c3c"
        rows_html += f"<tr><td>{r['Rank']}</td><td><b>{r['Ticker']}</b></td><td>{r['Company']}</td><td>${r['Price']}</td><td style='color:{color}'>{r['% Change']:+.2f}%</td></tr>"
    wl_html = ""
    for sym, d in watchlist_data.items():
        if "error" not in d:
            alert_flag = "⚠️ 2% Alert Triggered" if sym in alerted else ""
            color = "#27ae60" if d["pct"] >= 0 else "#e74c3c"
            wl_html += f"<tr><td><b>{sym}</b></td><td>${d['open']}</td><td>${d['price']}</td><td style='color:{color}'>{d['pct']:+.2f}%</td><td>{alert_flag}</td></tr>"
    return f"""
    <html><body style='font-family:Arial,sans-serif;max-width:600px;margin:auto'>
    <h2>📉 Market Close — End of Day Summary {today}</h2>
    <h3>Final Top 10 Movers</h3>
    <table border='1' cellpadding='6' cellspacing='0' style='border-collapse:collapse;width:100%'>
    <tr style='background:#2c3e50;color:white'><th>#</th><th>Ticker</th><th>Company</th><th>Price</th><th>% Chg</th></tr>
    {rows_html}
    </table>
    <h3>Your Watchlist — End of Day</h3>
    <table border='1' cellpadding='6' cellspacing='0' style='border-collapse:collapse;width:100%'>
    <tr style='background:#2c3e50;color:white'><th>Ticker</th><th>Open</th><th>Close</th><th>% Chg</th><th>Alert</th></tr>
    {wl_html}
    </table>
    </body></html>
    """


def build_alert_email(ticker: str, price: float, open_price: float, pct: float) -> str:
    direction = "up" if pct > 0 else "down"
    color = "#27ae60" if pct > 0 else "#e74c3c"
    return f"""
    <html><body style='font-family:Arial,sans-serif;max-width:600px;margin:auto'>
    <h2 style='color:{color}'>⚠️ ALERT: {ticker} is {direction} {abs(pct):.1f}% today</h2>
    <p><b>Current Price:</b> ${price:.2f}</p>
    <p><b>Opening Price:</b> ${open_price:.2f}</p>
    <p><b>Change:</b> <span style='color:{color}'>{pct:+.2f}%</span></p>
    <p>This stock has moved more than 2% from its opening price today.</p>
    </body></html>
    """


# ---------------------------------------------------------------------------
# Scheduler jobs
# ---------------------------------------------------------------------------
_scheduler_lock = threading.Lock()
_scheduler_started = False

def job_market_open():
    if not is_weekday():
        return
    emails = get_all_user_emails()
    if not emails:
        return
    top10 = fetch_top_movers()
    # reset daily alerts
    if "alert_sent_today" in st.session_state:
        st.session_state["alert_sent_today"] = set()
    html = build_open_email(top10, {})
    subject = f"Market Open — Daily Brief {now_et().strftime('%B %d, %Y')}"
    send_email(emails, subject, html)


def job_market_close():
    if not is_weekday():
        return
    emails = get_all_user_emails()
    if not emails:
        return
    top10 = fetch_top_movers()
    alerted = st.session_state.get("alert_sent_today", set())
    html = build_close_email(top10, {}, alerted)
    subject = f"Market Close — End of Day Summary {now_et().strftime('%B %d, %Y')}"
    send_email(emails, subject, html)


def job_check_2pct_alerts():
    if not is_market_open():
        return
    # reset if new day
    today = date.today()
    if st.session_state.get("last_alert_reset") != today:
        st.session_state["alert_sent_today"] = set()
        st.session_state["last_alert_reset"] = today

    watchlist = st.session_state.get("watchlist", [])
    if not watchlist:
        return
    emails = get_all_user_emails()
    alerted = st.session_state.get("alert_sent_today", set())

    for sym in watchlist:
        if sym in alerted:
            continue
        try:
            t = yf.Ticker(sym)
            info = t.fast_info
            price = getattr(info, "last_price", None) or getattr(info, "regularMarketPrice", None)
            open_price = getattr(info, "open", None) or getattr(info, "regularMarketOpen", None)
            if price and open_price and open_price > 0:
                pct = ((price - open_price) / open_price) * 100
                if abs(pct) >= 2.0:
                    direction = "up" if pct > 0 else "down"
                    subject = f"[ALERT] {sym} is {direction} {abs(pct):.1f}% today"
                    html = build_alert_email(sym, price, open_price, pct)
                    send_email(emails, subject, html)
                    alerted.add(sym)
        except Exception:
            pass
    st.session_state["alert_sent_today"] = alerted


def start_scheduler():
    global _scheduler_started
    with _scheduler_lock:
        if _scheduler_started:
            return
        scheduler = BackgroundScheduler(timezone="America/New_York")
        scheduler.add_job(job_market_open, CronTrigger(day_of_week="mon-fri", hour=9, minute=30))
        scheduler.add_job(job_market_close, CronTrigger(day_of_week="mon-fri", hour=16, minute=0))
        scheduler.add_job(job_check_2pct_alerts, CronTrigger(day_of_week="mon-fri", minute="*/5"))
        scheduler.start()
        _scheduler_started = True


# ---------------------------------------------------------------------------
# Auth UI
# ---------------------------------------------------------------------------
def render_auth():
    st.markdown("<h1 style='text-align:center'>📈 Stock Market Dashboard</h1>", unsafe_allow_html=True)
    col1, col2, col3 = st.columns([1, 2, 1])
    with col2:
        tab_login, tab_signup = st.tabs(["Log In", "Sign Up"])

        sb = get_supabase()
        if not sb:
            st.error("Supabase not configured. Please set SUPABASE_URL and SUPABASE_ANON_KEY in your .env file.")
            return

        with tab_login:
            email = st.text_input("Email", key="login_email")
            password = st.text_input("Password", type="password", key="login_password")
            if st.button("Log In", use_container_width=True):
                try:
                    res = sb.auth.sign_in_with_password({"email": email, "password": password})
                    st.session_state["user"] = res.user
                    st.session_state["session"] = res.session
                    st.session_state["watchlist"] = load_watchlist_from_db(res.user.id)
                    st.rerun()
                except Exception as e:
                    st.error(f"Login failed: {e}")

        with tab_signup:
            new_email = st.text_input("Email", key="signup_email")
            new_pw = st.text_input("Password", type="password", key="signup_pw")
            confirm_pw = st.text_input("Confirm Password", type="password", key="confirm_pw")
            if st.button("Sign Up", use_container_width=True):
                if new_pw != confirm_pw:
                    st.error("Passwords do not match.")
                elif len(new_pw) < 6:
                    st.error("Password must be at least 6 characters.")
                else:
                    try:
                        res = sb.auth.sign_up({"email": new_email, "password": new_pw})
                        st.success("Account created! Please check your email to confirm, then log in.")
                    except Exception as e:
                        st.error(f"Signup failed: {e}")


# ---------------------------------------------------------------------------
# Dashboard UI
# ---------------------------------------------------------------------------
def render_market_status():
    if is_market_open():
        st.markdown(
            "<span style='background:#27ae60;color:white;padding:6px 14px;border-radius:20px;font-weight:bold'>🟢 Market Open</span>",
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            "<span style='background:#e74c3c;color:white;padding:6px 14px;border-radius:20px;font-weight:bold'>🔴 Market Closed</span>",
            unsafe_allow_html=True,
        )


def render_top10():
    st.subheader("Top 10 Movers Today")
    if st.button("🔄 Refresh", key="refresh_top10"):
        st.cache_data.clear()

    with st.spinner("Fetching market data..."):
        df = fetch_top_movers()

    if df.empty:
        st.info("No data available.")
        return

    def color_pct(val):
        color = "#27ae60" if val >= 0 else "#e74c3c"
        return f"color: {color}; font-weight: bold"

    def color_chg(val):
        color = "#27ae60" if val >= 0 else "#e74c3c"
        return f"color: {color}"

    styled = (
        df.style
        .applymap(color_pct, subset=["% Change"])
        .applymap(color_chg, subset=["$ Change"])
        .format({"Price": "${:.2f}", "$ Change": "{:+.2f}", "% Change": "{:+.2f}%", "Volume": "{:,.0f}"})
    )
    st.dataframe(styled, use_container_width=True, hide_index=True)


def render_sparkline(sparkline_data: list, ticker: str, pct: float) -> go.Figure:
    color = "#27ae60" if pct >= 0 else "#e74c3c"
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        y=sparkline_data,
        mode="lines",
        line=dict(color=color, width=1.5),
        showlegend=False,
    ))
    fig.update_layout(
        height=80,
        margin=dict(l=0, r=0, t=0, b=0),
        xaxis=dict(visible=False),
        yaxis=dict(visible=False),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    return fig


def render_watchlist():
    st.subheader("My Watchlist")
    user = st.session_state.get("user")
    watchlist = st.session_state.get("watchlist", [])

    # Add ticker
    col_input, col_btn = st.columns([3, 1])
    with col_input:
        new_ticker = st.text_input("Add ticker", placeholder="e.g. TSLA", label_visibility="collapsed", key="new_ticker_input")
    with col_btn:
        if st.button("Add Stock", use_container_width=True):
            sym = new_ticker.strip().upper()
            if not sym:
                st.warning("Enter a ticker symbol.")
            elif sym in watchlist:
                st.warning(f"{sym} is already in your watchlist.")
            elif not validate_ticker(sym):
                st.error(f"Ticker '{sym}' not found.")
            else:
                watchlist.append(sym)
                st.session_state["watchlist"] = watchlist
                if user:
                    add_ticker_to_db(user.id, sym)
                st.rerun()

    if not watchlist:
        st.info("Your watchlist is empty. Add some stocks above.")
        return

    with st.spinner("Loading watchlist data..."):
        data = fetch_watchlist_data(tuple(watchlist))

    alerted = st.session_state.get("alert_sent_today", set())

    for sym in watchlist:
        d = data.get(sym, {})
        if "error" in d:
            st.error(f"{sym}: {d['error']}")
            continue

        alert_flag = sym in alerted
        border_color = "#f39c12" if alert_flag else ("#27ae60" if d["pct"] >= 0 else "#e74c3c")
        pct_color = "#27ae60" if d["pct"] >= 0 else "#e74c3c"
        sign = "+" if d["pct"] >= 0 else ""

        with st.container():
            st.markdown(
                f"""<div style='border:2px solid {border_color};border-radius:10px;padding:12px;margin-bottom:10px'>
                <b style='font-size:1.1em'>{sym}</b> &nbsp; <span style='color:#aaa'>{d['name']}</span>
                {"&nbsp;&nbsp;<span style='background:#f39c12;color:black;padding:2px 8px;border-radius:12px;font-size:0.75em'>⚠️ 2% Alert</span>" if alert_flag else ""}
                <br>
                <span style='font-size:1.4em;font-weight:bold'>${d['price']}</span>
                &nbsp;<span style='color:{pct_color}'>{sign}{d['pct']:.2f}% ({sign}{d['chg']:.2f})</span>
                </div>""",
                unsafe_allow_html=True,
            )
            c1, c2, c3, c4, c5 = st.columns(5)
            c1.metric("Open", f"${d['open']}")
            c2.metric("High", f"${d['high']}")
            c3.metric("Low", f"${d['low']}")
            c4.metric("Volume", f"{d['volume']:,}")

            if d["sparkline"]:
                c5.plotly_chart(render_sparkline(d["sparkline"], sym, d["pct"]), use_container_width=True, config={"displayModeBar": False})

            if st.button(f"Remove {sym}", key=f"remove_{sym}"):
                watchlist.remove(sym)
                st.session_state["watchlist"] = watchlist
                if user:
                    remove_ticker_from_db(user.id, sym)
                st.rerun()


def render_dashboard():
    user = st.session_state.get("user")

    # Header row
    header_col, status_col, logout_col = st.columns([4, 2, 1])
    with header_col:
        st.markdown("<h2 style='margin:0'>📈 Stock Market Dashboard</h2>", unsafe_allow_html=True)
    with status_col:
        render_market_status()
    with logout_col:
        if st.button("Log Out"):
            sb = get_supabase()
            if sb:
                try:
                    sb.auth.sign_out()
                except Exception:
                    pass
            for key in ["user", "session", "watchlist", "alert_sent_today"]:
                st.session_state.pop(key, None)
            st.rerun()

    st.divider()

    left_col, right_col = st.columns([3, 2])
    with left_col:
        render_top10()
    with right_col:
        render_watchlist()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    init_session()
    start_scheduler()

    if st.session_state.get("user") is None:
        render_auth()
    else:
        render_dashboard()


if __name__ == "__main__":
    main()
