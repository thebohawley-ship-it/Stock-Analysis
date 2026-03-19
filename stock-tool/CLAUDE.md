# Stock Market Analytics Tool

## Project Overview
A Streamlit web app that tracks stocks, sends email alerts at NYSE open/close, and fires emergency email alerts when a watched stock moves +/- 2% in a single day.

## Tech Stack
- **Frontend/UI:** Streamlit
- **Stock Data:** yfinance (free, no API key needed)
- **Auth & Database:** Supabase (user accounts + watchlist storage)
- **Email Alerts:** SendGrid
- **Scheduling:** APScheduler (background scheduler inside Streamlit)
- **Charts:** Plotly
- **Deployment:** Streamlit Community Cloud
- **Environment Variables:** python-dotenv (.env file)

## Environment Variables
All secrets are stored in a .env file (see .env.example). Load them with python-dotenv.
Never hardcode API keys. Use os.environ.get() or dotenv load_dotenv().

## Build Commands
- Install dependencies: `pip3 install -r requirements.txt`
- Run locally: `streamlit run app.py`
- Always test locally before deploying

## App Structure
Build everything in a single file: `app.py`

---

## Feature Specifications

### 0. User Authentication (Login / Signup)
- Use Supabase for all auth and user data storage
- The app should show a login/signup screen before anything else if the user is not logged in
- Signup form: Email address + Password + Confirm Password
- Login form: Email + Password
- After login, show the full dashboard
- Add a "Log out" button in the top right corner
- Each user has their own watchlist stored in Supabase (not shared between users)
- When a user adds/removes stocks from their watchlist, save changes to Supabase immediately
- When a user logs in, load their saved watchlist from Supabase
- Use Streamlit session state to track logged-in user across page interactions
- The Supabase table for watchlists: `watchlists` with columns: `id`, `user_id`, `ticker`, `created_at`
- Market alerts (open/close/2% alerts) should send to each registered user's email address
- Pull all user emails from Supabase `auth.users` table when sending scheduled alerts

### 1. Top 10 Stocks Section
- Display a ranked table of the top 10 biggest movers of the day (by % change)
- Pull from a curated list of 50 major stocks across sectors:
  AAPL, MSFT, GOOGL, AMZN, NVDA, META, TSLA, BRK-B, JPM, JNJ,
  V, UNH, XOM, PG, MA, HD, CVX, MRK, ABBV, PEP,
  KO, AVGO, COST, MCD, WMT, BAC, TMO, CSCO, ABT, ACN,
  LLY, DHR, TXN, NEE, PM, RTX, UPS, SPGI, MS, BLK,
  AMGN, SBUX, AMD, INTC, QCOM, GS, CAT, DE, BA, DIS
- For each stock show: Rank, Ticker, Company Name, Current Price, $ Change, % Change, Volume
- Color code: green for positive, red for negative
- Add a "Refresh" button to manually update
- Auto-refresh every 5 minutes during market hours (9:30am - 4:00pm ET)

### 2. Watchlist Section
- User can add any stock ticker to their personal watchlist
- Input field + "Add Stock" button
- Remove button next to each stock in the list
- Persist watchlist using Streamlit session state (and optionally a local JSON file)
- For each watchlist stock show:
  - Ticker and company name
  - Current price
  - Opening price (today)
  - $ change and % change from open
  - Day high and day low
  - Volume
  - A small sparkline chart (using Plotly) showing intraday price movement
- Stocks with +/- 2% move should be highlighted with a colored border/badge

### 3. NYSE Open Alert (9:30 AM ET)
Triggered automatically at 9:30 AM Eastern Time every weekday.
Send an email containing:
- Subject: "Market Open — Daily Brief [DATE]"
- Top 10 movers at open (based on pre-market or opening prices)
- Each watchlist stock with its opening price
- Format should be clean and easy to read on mobile

### 4. NYSE Close Alert (4:00 PM ET)
Triggered automatically at 4:00 PM Eastern Time every weekday.
Send an email containing:
- Subject: "Market Close — End of Day Summary [DATE]"
- Final top 10 movers of the day
- Each watchlist stock with:
  - Opening price
  - Closing price
  - $ change and % change for the full day
  - Whether it triggered a 2% alert during the day
- Format clean and mobile-friendly

### 5. Emergency 2% Alert
- Background job polls watchlist stocks every 5 minutes during market hours
- If any stock moves +/- 2% from its opening price, immediately send an email:
  - Subject: "[ALERT] AAPL is down 2.3% today"
  - Body: Current price, opening price, % change, and a brief summary
- Only send one alert per stock per day (don't spam if it stays at -2%)
- Reset the alert tracker each morning at 9:30 AM

### 6. Market Hours Awareness
- Only run polling and send alerts on weekdays
- Do not send alerts on weekends or US market holidays
- Show a "Market is closed" badge in the UI when outside trading hours
- Show "Market is open" badge with a green dot during trading hours (9:30am-4:00pm ET)

---

## UI Layout
Use Streamlit columns and containers for clean layout:

```
--- If not logged in ---
[ LOGIN / SIGNUP SCREEN ]
[ Email ][ Password ][ Login Button ]
[ Don't have an account? Sign up ]

--- If logged in ---
[ STOCK MARKET DASHBOARD ]    [Market Status: OPEN 🟢]  [Log Out]

[ Top 10 Movers Today ]              [ My Watchlist ]
+----+--------+-------+------+       +--------+-------+------+
| #  | Ticker | Price | %Chg |       | Ticker | Price | %Chg |
+----+--------+-------+------+       +--------+-------+------+
                                     [ + Add ticker input    ]
```

- Use st.columns() to split top 10 and watchlist side by side
- Use st.dataframe() with color formatting for the top 10 table
- Use st.metric() for watchlist cards
- Use Plotly sparklines for intraday charts in watchlist
- Dark theme preferred (Streamlit dark config)

---

## Error Handling
- If yfinance fails to fetch a ticker, show a graceful error message (not a crash)
- If SendGrid credentials are missing, log a warning but don't crash the app
- If a ticker doesn't exist, tell the user "Ticker not found" when they try to add it
- Wrap all external API calls in try/except blocks

---

## File Structure
```
stock-tool/
├── app.py              # Main Streamlit app (build everything here)
├── requirements.txt    # Already created
├── .env                # User fills this in (never commit to git)
├── .env.example        # Template showing what vars are needed
├── .gitignore          # Must include .env
└── CLAUDE.md           # This file
```

---

## Important Notes
- Use python-dotenv to load .env at the top of app.py
- The APScheduler should start in a background thread when the app loads
- Test all alert functions manually before relying on the scheduler
- yfinance ticker info: use `yf.Ticker("AAPL").fast_info` for speed
- For intraday data use: `yf.download(ticker, period="1d", interval="5m")`
- NYSE timezone: America/New_York
- Supabase client: initialize with SUPABASE_URL and SUPABASE_ANON_KEY from .env
- Use supabase.auth.sign_up() for registration and supabase.auth.sign_in_with_password() for login
- Store the supabase session in st.session_state after login
- Always check st.session_state for logged-in user before showing the dashboard
