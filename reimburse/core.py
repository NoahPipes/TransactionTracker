"""The actual workflow: sync → ask → record → write to Excel."""
import html
import logging
import time
from datetime import date, datetime, timedelta

from . import categorize, config, db, excel, plaid_api, storage, telegram

log = logging.getLogger("reimburse")

EMOJI = {"Gas": "⛽", "Food": "🍔", "Other": "📦"}
CATEGORY_BUTTONS = {"gas": "Gas", "food": "Food", "other": "Other"}
# After you tap ❌, the purchase can still be changed for this long before it's saved to the log.
UNDO_WINDOW_MIN = 15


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
    other = ("📦 Other", f"other:{row['id']}")
    first = [food, gas] if g == "Food" else [gas, food]
    return [first + [other], [("❌ Not reimbursable", f"no:{row['id']}")]]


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
    if row["no_logged"]:
        telegram.answer_callback(cb["id"], "Already saved to your Not Reimbursed log — edit it there.")
        return
    if action == "undo":
        conn.execute("UPDATE txns SET status='asked', category=NULL, answered_at=NULL WHERE id=?", (row["id"],))
        conn.commit()
        _safe_edit(row["tg_message_id"], f"{_describe(conn, row)}\n\nAsk Mom &amp; Dad to reimburse?",
                   _buttons(row))
        telegram.answer_callback(cb["id"])
        return
    if action == "no":
        conn.execute("UPDATE txns SET status='no', category=NULL, answered_at=datetime('now') WHERE id=?",
                     (row["id"],))
        conn.commit()
        _safe_edit(row["tg_message_id"], f"{_describe(conn, row)}\n❌ Not reimbursable",
                   [[("↩️ Change", f"undo:{row['id']}")]])
        telegram.answer_callback(cb["id"], "Skipped")
        return
    cat = CATEGORY_BUTTONS[action]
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

def _notify_once(conn, key, text, every_hours=None):
    """Telegram warning that doesn't repeat every 5 minutes.
    every_hours=None: send once, then stay quiet until the problem clears."""
    last = db.kv_get(conn, key)
    if last is not None and (every_hours is None or time.time() - float(last) < every_hours * 3600):
        return
    telegram.send(text)
    db.kv_set(conn, key, time.time())


def _try_save(conn, write):
    """Runs one spreadsheet write. True if it worked; otherwise warns (sparingly) and returns False."""
    try:
        write()
        return True
    except storage.FileLocked:
        _notify_once(conn, "warn_lock", "📄 The spreadsheet is open somewhere, so I couldn't save. "
                                        "I'll keep trying every few minutes.")
    except Exception as e:
        log.exception("Excel write failed")
        _notify_once(conn, "warn_excel", f"⚠️ Couldn't update the spreadsheet: {html.escape(str(e))[:300]}",
                     every_hours=6)
    return False


def _payload(conn, r, category):
    return {"date": r["date"], "merchant": r["merchant"], "category": category,
            "amount": round(r["amount"], 2), "card": _card_label(conn, r["account_id"]), "note": ""}


def flush_excel(conn):
    """Saves approved purchases to the reimbursement sheet, and (if enabled) purchases you said no to
    to the Not Reimbursed log once their undo window has passed. Returns how many rows were saved."""
    yes_rows = conn.execute("SELECT * FROM txns WHERE status='yes' AND in_excel=0 ORDER BY date, id").fetchall()
    no_rows = []
    if config.LOG_NOT_REIMBURSED:
        no_rows = conn.execute(
            """SELECT * FROM txns WHERE status='no' AND no_logged=0
               AND answered_at <= datetime('now', ?) ORDER BY date, id""",
            (f"-{UNDO_WINDOW_MIN} minutes",)).fetchall()
    if not yes_rows and not no_rows:
        return 0

    yes_payload = [_payload(conn, r, r["category"]) for r in yes_rows]
    no_payload = [_payload(conn, r, categorize.guess(r["pfc_primary"], r["pfc_detailed"]) or "") for r in no_rows]

    def append_yes(data):
        return excel.append_rows(data, yes_payload, config.EXCEL_COLUMNS, config.SHEET_NAME, config.DATE_FORMAT)

    def append_no(data):
        return excel.append_rows(data, no_payload, config.NO_COLUMNS, config.NO_SHEET_NAME,
                                 config.DATE_FORMAT, create_if_missing=True)

    saved_yes = saved_no = False
    if no_rows and not config.NO_LOG_PATH:
        # The log is a sheet in the same workbook: one download + upload, so the two never clash.
        def both(data):
            return append_no(append_yes(data) if yes_rows else data)
        saved_yes = saved_no = _try_save(conn, lambda: storage.modify(both))
        saved_yes = saved_yes and bool(yes_rows)
    else:
        if yes_rows:
            saved_yes = _try_save(conn, lambda: storage.modify(append_yes))
        if no_rows:  # separate file
            saved_no = _try_save(conn, lambda: storage.modify(
                append_no, path=config.NO_LOG_PATH, new_columns=config.NO_COLUMNS,
                new_title=config.NO_SHEET_NAME))

    if (saved_yes or not yes_rows) and (saved_no or not no_rows):
        conn.execute("DELETE FROM kv WHERE key IN ('warn_lock','warn_excel','lock_warned')")
    if saved_yes:
        for r in yes_rows:
            conn.execute("UPDATE txns SET in_excel=1 WHERE id=?", (r["id"],))
            _safe_edit(r["tg_message_id"],
                       f"{_describe(conn, r)}\n{EMOJI[r['category']]} {r['category']} — added to sheet ✅")
    if saved_no:
        for r in no_rows:
            conn.execute("UPDATE txns SET no_logged=1 WHERE id=?", (r["id"],))
            _safe_edit(r["tg_message_id"], f"{_describe(conn, r)}\n❌ Not reimbursable — saved to your log")
    conn.commit()
    return (len(yes_rows) if saved_yes else 0) + (len(no_rows) if saved_no else 0)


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
