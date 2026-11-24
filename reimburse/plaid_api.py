"""Minimal Plaid REST client (no SDK needed)."""
import requests

from . import config

URLS = {
    "sandbox": "https://sandbox.plaid.com",
    "production": "https://production.plaid.com",
}


class PlaidError(Exception):
    def __init__(self, data):
        self.data = data
        self.code = data.get("error_code", "UNKNOWN")
        super().__init__(f"{self.code}: {data.get('error_message')}")


def _post(path, body):
    payload = {"client_id": config.PLAID_CLIENT_ID, "secret": config.PLAID_SECRET, **body}
    r = requests.post(URLS[config.PLAID_ENV] + path, json=payload, timeout=60)
    data = r.json()
    if r.status_code != 200:
        raise PlaidError(data)
    return data


def create_link_token(access_token=None):
    body = {
        "user": {"client_user_id": "owner"},
        "client_name": "Reimburse Bot",
        "country_codes": ["US"],
        "language": "en",
    }
    if access_token:  # update mode: re-login to an existing bank
        body["access_token"] = access_token
    else:
        body["products"] = ["transactions"]
        body["transactions"] = {"days_requested": 30}
    return _post("/link/token/create", body)["link_token"]


def exchange_public_token(public_token):
    data = _post("/item/public_token/exchange", {"public_token": public_token})
    return data["access_token"], data["item_id"]


def get_accounts(access_token):
    return _post("/accounts/get", {"access_token": access_token})["accounts"]


def sync_transactions(access_token, cursor):
    """Pulls every change since `cursor`. Returns (added, modified, removed, new_cursor)."""
    start = cursor
    while True:
        added, modified, removed = [], [], []
        cur = start
        try:
            while True:
                body = {"access_token": access_token, "count": 250}
                if cur:
                    body["cursor"] = cur
                data = _post("/transactions/sync", body)
                added += data["added"]
                modified += data["modified"]
                removed += data["removed"]
                cur = data["next_cursor"]
                if not data["has_more"]:
                    return added, modified, removed, cur
        except PlaidError as e:
            if e.code == "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION":
                continue  # Plaid says: restart from the original cursor
            raise
