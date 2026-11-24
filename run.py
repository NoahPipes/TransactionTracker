"""Main loop: listens to Telegram, syncs Plaid every SYNC_MINUTES, retries the sheet if it was locked."""
import logging
import time

from reimburse import config, core, db, telegram

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("reimburse")


def main():
    config.require("PLAID_CLIENT_ID", "PLAID_SECRET", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
    if config.EXCEL_MODE == "onedrive":
        config.require("MS_CLIENT_ID")
    conn = db.connect()
    if not conn.execute("SELECT 1 FROM items").fetchone():
        log.warning("No cards linked yet — run link.py first.")

    offset = int(db.kv_get(conn, "tg_offset", 0))
    next_sync = 0
    next_retry = 0
    while True:
        now = time.time()
        if now >= next_sync:
            try:
                core.sync_all(conn)
                core.ask_new(conn)
            except Exception:
                log.exception("sync failed")
            next_sync = now + config.SYNC_MINUTES * 60
        if now >= next_retry:
            try:
                core.flush_excel(conn)
            except Exception:
                log.exception("flush failed")
            next_retry = now + 5 * 60

        try:
            updates = telegram.get_updates(offset, wait=30)
        except Exception as e:
            log.warning("Telegram poll failed: %s", e)
            time.sleep(10)
            continue
        for u in updates:
            offset = u["update_id"] + 1
            db.kv_set(conn, "tg_offset", offset)
            try:
                if "callback_query" in u:
                    cb = u["callback_query"]
                    if str(cb["message"]["chat"]["id"]) != config.TELEGRAM_CHAT_ID:
                        continue
                    core.handle_callback(conn, cb)
                elif "message" in u:
                    msg = u["message"]
                    if str(msg["chat"]["id"]) != config.TELEGRAM_CHAT_ID:
                        telegram.send(f"This bot is private. (Your chat ID is {msg['chat']['id']})",
                                      chat_id=msg["chat"]["id"])
                        continue
                    core.handle_message(conn, msg)
            except Exception:
                log.exception("handling update failed")


if __name__ == "__main__":
    main()
