"""Tiny Telegram Bot API wrapper using long polling (no public URL needed)."""
import requests

from . import config


def _api(method, http_timeout=30, files=None, **params):
    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/{method}"
    if files:
        r = requests.post(url, data=params, files=files, timeout=http_timeout)
    else:
        r = requests.post(url, json=params, timeout=http_timeout)
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method} failed: {data}")
    return data["result"]


def keyboard(rows):
    """rows = [[(label, callback_data), ...], ...]"""
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


def send(text, buttons=None, chat_id=None):
    params = {"chat_id": chat_id or config.TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"}
    if buttons:
        params["reply_markup"] = keyboard(buttons)
    return _api("sendMessage", **params)


def edit(message_id, text, buttons=None):
    return _api("editMessageText", chat_id=config.TELEGRAM_CHAT_ID, message_id=message_id,
                text=text, parse_mode="HTML",
                reply_markup=keyboard(buttons) if buttons else {"inline_keyboard": []})


def answer_callback(callback_id, text=""):
    return _api("answerCallbackQuery", callback_query_id=callback_id, text=text)


def send_document(filename, data, caption=""):
    return _api("sendDocument", http_timeout=60, files={"document": (filename, data)},
                chat_id=config.TELEGRAM_CHAT_ID, caption=caption)


def get_updates(offset, wait=30):
    return _api("getUpdates", http_timeout=wait + 10, offset=offset, timeout=wait,
                allowed_updates=["message", "callback_query"])
