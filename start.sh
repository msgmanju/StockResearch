#!/bin/zsh
# Update the databases to the last completed trading day, sync to MotherDuck if configured, then open the app.
#   ./start.sh            update + sync + app
#   ./start.sh --quick    prices + technicals only (skip index lists, SEC fundamentals, market cap)
cd "$(dirname "$0")"
source .venv/bin/activate
if [[ "$1" == "--quick" ]]; then
  python scripts/daily_update.py --no-membership --no-fundamentals --no-screen --no-market-cap || exit 1
else
  python scripts/daily_update.py || exit 1
fi
if python -c "from src.common import motherduck_token; raise SystemExit(0 if motherduck_token() else 1)" 2>/dev/null; then
  echo
  echo "Syncing updated data to MotherDuck ..."
  python scripts/sync_motherduck.py || exit 1
fi
echo
echo "Starting the app (close it with Ctrl+C) ..."
streamlit run app/Home.py
