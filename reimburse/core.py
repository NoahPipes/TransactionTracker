"""The actual workflow: sync → ask → record → write to Excel."""
import html
import logging
from datetime import date, datetime, timedelta

from . import categorize, config, plaid_api, storage, telegram

log = logging.getLogger("reimburse")

EMOJI = {"Gas": "⛽", "Food": "🍔"}


# ---------- Plaid sync ----------

def _row_from_plaid(t):
    pfc = t.get("personal_finance_category") or {}
    return {
        "plaid_id": t["transaction_id"],
        "account_id": t["account_id"],
        "date": t.get("authorized_date") or t["date"],
        "merchant": t.get("merchant_name") or t.get("name") or "Unknown",
        "amount": t["amount"],
        "pfc_primary": pfc.get("primary"),
        "pfc_detailed": pfc.get("detailed"),
        "pending": t.get("pending", False),
    }


def ingest(conn, item_id, added, modified, removed, first_sync=False, today=None):
    """Stores new posted transactions. Pending ones are ignored: tips and gas-pump holds change
    the amount, and Plaid re-sends the final version once it posts."""
    today = today or date.today()
    cutoff = (today - timedelta(days=config.INITIAL_LOOKBACK_DAYS)).isoformat()
    new_count = 0
    for t in added:
        r = _row_from_plaid(t)
        if r["pending"]:
            continue
        if not categorize.should_ask(r["amount"], r["pfc_primary"], config.ASK_MODE, r["pfc_detailed"]):
            status = "skipped"
        elif first_sync and r["date"] < cutoff:
            status = "skipped"  # don't flood you with a month of history on day one
        else:
            status = "new"
            new_count += 1
        conn.execute(
            """INSERT OR IGNORE INTO txns(plaid_id,item_id,account_id,date,merchant,amount,
               pfc_primary,pfc_detailed,status) VALUES (?,?,?,?,?,?,?,?,?)""",
            (r["plaid_id"], item_id, r["account_id"], r["date"], r["merchant"], r["amount"],
             r["pfc_primary"], r["pfc_detailed"], status))
    for t in modified:
        r = _row_from_plaid(t)
        conn.execute("UPDATE txns SET merchant=?, amount=?, date=? WHERE plaid_id=? AND in_excel=0",
                     (r["merchant"], r["amount"], r["date"], r["plaid_id"]))
    for t in removed:
        row = conn.execute("SELECT * FROM txns WHERE plaid_id=?", (t["transaction_id"],)).fetchone()
        if row and not row["in_excel"]:
            conn.execute("UPDATE txns SET status='removed' WHERE id=?", (row["id"],))
            if row["tg_message_id"] and row["status"] == "asked":
                _safe_edit(row["tg_message_id"], f"<s>{_describe(conn, row)}</s>\n(Bank removed this charge)")
    conn.commit()
    return new_count


def sync_all(conn):
    for item in conn.execute("SELECT * FROM items WHERE needs_relink=0").fetchall():
        try:
            first = item["cursor"] is None
            added, modified, removed, cursor = plaid_api.sync_transactions(item["access_token"], item["cursor"])
            n = ingest(conn, item["item_id"], added, modified, removed, first_sync=first)
            conn.execute("UPDATE items SET cursor=? WHERE item_id=?", (cursor, item["item_id"]))
            conn.commit()
            log.info("%s: %d new to ask about", item["institution"], n)
        except plaid_api.PlaidError as e:
            log.warning("Plaid error for %s: %s", item["institution"], e)
            if e.code == "ITEM_LOGIN_REQUIRED":
                conn.execute("UPDATE items SET needs_relink=1 WHERE item_id=?", (item["item_id"],))
                conn.commit()
                telegram.send(f"⚠️ {html.escape(item['institution'] or 'A bank')} needs you to log in again.\n"
                              f"On the Pi run: <code>python link.py</code> and click “Re-connect”.")


# ---------- Asking ----------

def _card_label(conn, account_id):
    a = conn.execute("SELECT name, mask FROM accounts WHERE account_id=?", (account_id,)).fetchone()
    if not a:
        return "Card"
    return f"{a['name']} ••{a['mask']}" if a["mask"] else a["name"]


def _describe(conn, row):
    d = datetime.strptime(row["date"], "%Y-%m-%d").strftime("%b %-d")
    return (f"💳 <b>${row['amount']:,.2f}</b> at {html.escape(row['merchant'])}\n"
            f"{d} · {html.escape(_card_label(conn, row['account_id']))}")


def _buttons(row):
    g = categorize.guess(row["pfc_primary"], row["pfc_detailed"])
    gas, food = ("⛽ Gas", f"gas:{row['id']}"), ("🍔 Food", f"food:{row['id']}")
    first = [food, gas] if g == "Food" else [gas, food]
    return [first, [("❌ Not reimbursable", f"no:{row['id']}")]]


def ask_new(conn):
    rows = conn.execute("SELECT * FROM txns WHERE status='new' ORDER BY date, id").fetchall()
    for row in rows:
        g = categorize.guess(row["pfc_primary"], row["pfc_detailed"])
        hint = f"\nLooks like: {EMOJI[g]} {g}" if g else ""
        msg = telegram.send(f"{_describe(conn, row)}{hint}\n\nAsk Mom &amp; Dad to reimburse?",
                            _buttons(row))
        conn.execute("UPDATE txns SET status='asked', tg_message_id=? WHERE id=?",
                     (msg["message_id"], row["id"]))
        conn.commit()


def resend_unanswered(conn):
    rows = conn.execute("SELECT id FROM txns WHERE status='asked'").fetchall()
    conn.execute("UPDATE txns SET status='new' WHERE status='asked'")
    conn.commit()
    ask_new(conn)
    return len(rows)


def handle_callback(conn, cb):
    action, _, txn_id = cb["data"].partition(":")
    row = conn.execute("SELECT * FROM txns WHERE id=?", (int(txn_id),)).fetchone()
    if not row:
        telegram.answer_callback(cb["id"], "Not found")
        return
    if row["in_excel"]:
        telegram.answer_callback(cb["id"], "Already in the sheet — edit it there.")
        return
    if action == "undo":
        conn.execute("UPDATE txns SET status='asked', category=NULL WHERE id=?", (row["id"],))
        conn.commit()
        _safe_edit(row["tg_message_id"], f"{_describe(conn, row)}\n\nAsk Mom &amp; Dad to reimburse?",
                   _buttons(row))
        telegram.answer_callback(cb["id"])
        return
    if action == "no":
        conn.execute("UPDATE txns SET status='no', category=NULL WHERE id=?", (row["id"],))
        conn.commit()
        _safe_edit(row["tg_message_id"], f"{_describe(conn, row)}\n❌ Not reimbursable",
                   [[("↩️ Change", f"undo:{row['id']}")]])
        telegram.answer_callback(cb["id"], "Skipped")
        return
    cat = {"gas": "Gas", "food": "Food"}[action]
    conn.execute("UPDATE txns SET status='yes', category=? WHERE id=?", (cat, row["id"]))
    conn.commit()
    telegram.answer_callback(cb["id"], f"{cat} ✓")
    flush_excel(conn)


def _safe_edit(message_id, text, buttons=None):
    try:
        telegram.edit(message_id, text, buttons)
    except Exception as e:  # message too old, etc.
        log.debug("edit failed: %s", e)


# ---------- Excel ----------

def flush_excel(conn, notify_lock=True):
    rows = conn.execute("SELECT * FROM txns WHERE status='yes' AND in_excel=0 ORDER BY date, id").fetchall()
    if not rows:
        return 0
    payload = [{"date": r["date"], "merchant": r["merchant"], "category": r["category"],
                "amount": round(r["amount"], 2), "card": _card_label(conn, r["account_id"]), "note": ""}
               for r in rows]
    try:
        storage.append(payload)
    except storage.FileLocked:
        if notify_lock and conn.execute("SELECT value FROM kv WHERE key='lock_warned'").fetchone() is None:
            telegram.send("📄 The spreadsheet is open somewhere, so I couldn't save. "
                          "I'll keep trying every few minutes.")
            conn.execute("INSERT OR REPLACE INTO kv VALUES('lock_warned','1')")
            conn.commit()
        return 0
    except Exception as e:
        log.exception("Excel write failed")
        telegram.send(f"⚠️ Couldn't update the spreadsheet: {html.escape(str(e))[:300]}")
        return 0
    conn.execute("DELETE FROM kv WHERE key='lock_warned'")
    for r in rows:
        conn.execute("UPDATE txns SET in_excel=1 WHERE id=?", (r["id"],))
        _safe_edit(r["tg_message_id"], f"{_describe(conn, r)}\n{EMOJI[r['category']]} {r['category']} — added to sheet ✅")
    conn.commit()
    return len(rows)


# ---------- Commands ----------

def totals_text(conn, month=None):
    month = month or date.today().strftime("%Y-%m")
    rows = conn.execute("""SELECT category, SUM(amount) s, COUNT(*) n FROM txns
                           WHERE status='yes' AND substr(date,1,7)=? GROUP BY category""", (month,)).fetchall()
    if not rows:
        return f"Nothing marked for reimbursement in {month} yet."
    total = sum(r["s"] for r in rows)
    lines = [f"{EMOJI.get(r['category'], '')} {r['category']}: ${r['s']:,.2f} ({r['n']})" for r in rows]
    return f"<b>{month}</b>\n" + "\n".join(lines) + f"\n<b>Total: ${total:,.2f}</b>"


HELP = ("I'll message you when a purchase posts on your cards.\n\n"
        "/total — this month's reimbursable total\n"
        "/pending — re-send purchases you haven't answered\n"
        "/sync — check the banks now\n"
        "/sheet — send me a copy of the spreadsheet")


def handle_message(conn, msg):
    text = (msg.get("text") or "").strip().split("@")[0].lower()
    if text in ("/start", "/help"):
        telegram.send(HELP)
    elif text == "/total":
        telegram.send(totals_text(conn))
    elif text == "/pending":
        n = resend_unanswered(conn)
        if n == 0:
            telegram.send("You're all caught up 🎉")
    elif text == "/sync":
        sync_all(conn)
        before = conn.execute("SELECT COUNT(*) FROM txns WHERE status='new'").fetchone()[0]
        ask_new(conn)
        if before == 0:
            telegram.send("Checked — no new purchases.")
    elif text == "/sheet":
        data, _ = storage.download()
        name = (config.ONEDRIVE_PATH if config.EXCEL_MODE == "onedrive" else config.LOCAL_XLSX).split("/")[-1]
        telegram.send_document(name, data, "Here's the current sheet")
