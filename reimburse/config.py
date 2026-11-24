"""Loads settings from the .env file next to run.py."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _get(key, default=None):
    v = os.getenv(key, default)
    return v.strip() if isinstance(v, str) else v


# --- Plaid ---
PLAID_CLIENT_ID = _get("PLAID_CLIENT_ID")
PLAID_SECRET = _get("PLAID_SECRET")
PLAID_ENV = _get("PLAID_ENV", "sandbox")  # "sandbox" for testing, "production" for real cards

# --- Telegram ---
TELEGRAM_BOT_TOKEN = _get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = _get("TELEGRAM_CHAT_ID")  # only this chat can use the bot

# --- Spreadsheet ---
EXCEL_MODE = _get("EXCEL_MODE", "onedrive")  # "onedrive" or "local"
ONEDRIVE_PATH = _get("ONEDRIVE_PATH", "Documents/Reimbursements.xlsx")
MS_CLIENT_ID = _get("MS_CLIENT_ID")
MS_AUTHORITY = _get("MS_AUTHORITY", "https://login.microsoftonline.com/common")
LOCAL_XLSX = _get("LOCAL_XLSX", str(BASE_DIR / "Reimbursements.xlsx"))
SHEET_NAME = _get("SHEET_NAME", "")  # blank = first sheet
# Which column gets what, starting at column A. Use "-" to leave a column empty.
# Keys: date, merchant, category, amount, card, note
EXCEL_COLUMNS = [c.strip() for c in _get("EXCEL_COLUMNS", "date,merchant,category,amount,card").split(",")]
DATE_FORMAT = _get("DATE_FORMAT", "m/d/yyyy")

# --- Behavior ---
SYNC_MINUTES = int(_get("SYNC_MINUTES", "60"))
INITIAL_LOOKBACK_DAYS = int(_get("INITIAL_LOOKBACK_DAYS", "7"))
# "all" = ask about every purchase; "likely" = only ask about ones that look like gas/food
ASK_MODE = _get("ASK_MODE", "all")

DB_PATH = BASE_DIR / "data.sqlite3"
MS_TOKEN_CACHE = BASE_DIR / "ms_token_cache.json"


def require(*keys):
    missing = [k for k in keys if not globals().get(k)]
    if missing:
        raise SystemExit(f"Missing in .env: {', '.join(missing)}")
