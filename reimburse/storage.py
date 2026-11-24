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


def main_path():
    return config.LOCAL_XLSX if config.EXCEL_MODE == "local" else config.ONEDRIVE_PATH


def _item_url(path):
    return f"{GRAPH}/me/drive/root:/{quote(path)}:"


# ---------- public API ----------

def download(path=None, new_columns=None, new_title="Reimbursements"):
    """Returns (bytes, etag) for the workbook at `path` (default: the main reimbursement sheet).
    If the file doesn't exist yet and `new_columns` is given, a fresh empty workbook is returned."""
    path = path or main_path()
    if config.EXCEL_MODE == "local":
        p = Path(path)
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(excel.new_workbook_bytes(new_columns or config.EXCEL_COLUMNS, new_title))
        return p.read_bytes(), None
    h = {"Authorization": f"Bearer {_token()}"}
    meta = requests.get(_item_url(path), headers=h, timeout=30)
    if meta.status_code == 404:
        if new_columns:
            return excel.new_workbook_bytes(new_columns, new_title), None
        raise RuntimeError(f"Couldn't find '{path}' in your OneDrive.")
    meta.raise_for_status()
    etag = meta.json()["eTag"]
    r = requests.get(_item_url(path) + "/content", headers=h, timeout=60)
    r.raise_for_status()
    return r.content, etag


def upload(data, etag, path=None):
    path = path or main_path()
    if config.EXCEL_MODE == "local":
        Path(path).write_bytes(data)
        return
    h = {"Authorization": f"Bearer {_token()}",
         "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    if etag:
        h["If-Match"] = etag  # don't clobber edits made since we downloaded
    r = requests.put(_item_url(path) + "/content", headers=h, data=data, timeout=60)
    if r.status_code in (409, 412, 423):
        raise FileLocked(r.text[:200])
    r.raise_for_status()


def modify(transform, path=None, new_columns=None, new_title="Reimbursements"):
    """Download a workbook, run transform(bytes) -> bytes on it, upload the result."""
    data, etag = download(path, new_columns, new_title)
    upload(transform(data), etag, path)
