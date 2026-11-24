"""Send your bot any message in Telegram, then run this to see your chat ID."""
from reimburse import config, telegram

if __name__ == "__main__":
    config.require("TELEGRAM_BOT_TOKEN")
    seen = {u["message"]["chat"]["id"]: u["message"]["chat"].get("first_name", "")
            for u in telegram.get_updates(0, wait=5) if "message" in u}
    if not seen:
        print("No messages yet — open your bot in Telegram, tap Start, then run this again.")
    for cid, name in seen.items():
        print(f"TELEGRAM_CHAT_ID={cid}   ({name})")
