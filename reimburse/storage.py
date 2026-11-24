"""Reads/writes the spreadsheet either on OneDrive (Microsoft Graph) or on the Pi's disk."""
from pathlib import Path
from urllib.parse import quote

import requests

from . import config, excel

GRAPH = "https://graph.microsoft.com/v1.0"
SCOPES = ["Files.ReadWrite"]


class FileLocked(Exception):
    """Someone has the workbook open / it changed while we were editing. Retry later."""


# ---------- Microsoft auth (device code, token cached on disk) ----------

def _msal_app():
    import msal
    cache = msal.SerializableTokenCache()
    if config.MS_TOKEN_CACHE.exists():
        cache.deserialize(config.MS_TOKEN_CACHE.read_text())
    app = msal.PublicClientApplication(config.MS_CLIENT_ID, authority=config.MS_AUTHORITY,
                                       token_cache=cache)
    return app, cache


def _save_cache(cache):
    if cache.has_state_changed:
        config.MS_TOKEN_CACHE.write_text(cache.serialize())
        config.MS_TOKEN_CACHE.chmod(0o600)


def interactive_login():
    app, cache = _msal_app()
    flow = app.initiate_device_flow(scopes=SCOPES)
    if "user_code" not in flow:
        raise SystemExit(f"Could not start login: {flow}")
    print(flow["message"])  # "go to https://microsoft.com/devicelogin and enter CODE"
    result = app.acquire_token_by_device_flow(flow)
    _save_cache(cache)
    if "access_token" not in result:
        raise SystemExit(f"Login failed: {result.get('error_description')}")
    print("Signed in as", result.get("id_token_claims", {}).get("preferred_username"))


def _token():
    app, cache = _msal_app()
    accounts = app.get_accounts()
    result = app.acquire_token_silent(SCOPES, account=accounts[0]) if accounts else None
    _save_cache(cache)
    if not result or "access_token" not in result:
        raise RuntimeError("Microsoft sign-in expired. On the Pi run: python onedrive_login.py")
    return result["access_token"]


def _item_url():
    return f"{GRAPH}/me/drive/root:/{quote(config.ONEDRIVE_PATH)}:"


# ---------- public API ----------

def download():
    """Returns (bytes, etag)."""
    if config.EXCEL_MODE == "local":
        p = Path(config.LOCAL_XLSX)
        if not p.exists():
            p.write_bytes(excel.new_workbook_bytes(config.EXCEL_COLUMNS))
        return p.read_bytes(), None
    h = {"Authorization": f"Bearer {_token()}"}
    meta = requests.get(_item_url(), headers=h, timeout=30)
    if meta.status_code == 404:
        raise RuntimeError(f"Couldn't find '{config.ONEDRIVE_PATH}' in your OneDrive.")
    meta.raise_for_status()
    etag = meta.json()["eTag"]
    r = requests.get(_item_url() + "/content", headers=h, timeout=60)
    r.raise_for_status()
    return r.content, etag


def upload(data, etag):
    if config.EXCEL_MODE == "local":
        Path(config.LOCAL_XLSX).write_bytes(data)
        return
    h = {"Authorization": f"Bearer {_token()}",
         "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    if etag:
        h["If-Match"] = etag  # don't clobber edits made since we downloaded
    r = requests.put(_item_url() + "/content", headers=h, data=data, timeout=60)
    if r.status_code in (409, 412, 423):
        raise FileLocked(r.text[:200])
    r.raise_for_status()


def append(rows):
    data, etag = download()
    new = excel.append_rows(data, rows, config.EXCEL_COLUMNS, config.SHEET_NAME, config.DATE_FORMAT)
    upload(new, etag)
