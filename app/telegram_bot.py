"""Minimal Telegram bot integration: push notifications + a small
long-polling command loop (/status, /users) restricted to an admin
chat id. No external dependencies beyond the stdlib."""

import json
import threading
import time
import urllib.parse
import urllib.request

from . import backup as backup_mod
from . import load_config
from . import status as status_mod
from . import vpn


def _api(token: str, method: str, **params) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = urllib.parse.urlencode(params).encode()
    try:
        with urllib.request.urlopen(url, data=data, timeout=15) as r:
            return json.loads(r.read())
    except Exception:
        return {}


def _send_document(token: str, chat_id: str, file_path) -> None:
    url = f"https://api.telegram.org/bot{token}/sendDocument"
    boundary = "----NHVPNBoundary"
    file_path = str(file_path)
    filename = file_path.rsplit("/", 1)[-1]
    with open(file_path, "rb") as f:
        file_bytes = f.read()

    parts = []
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n")
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{filename}\"\r\n"
        "Content-Type: application/gzip\r\n\r\n"
    )
    body = "".join(parts).encode() + file_bytes + f"\r\n--{boundary}--\r\n".encode()

    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    try:
        urllib.request.urlopen(req, timeout=30)
    except Exception:
        pass


def notify(text: str) -> None:
    cfg = load_config()
    token = cfg.get("telegram_bot_token")
    chat_id = cfg.get("telegram_chat_id")
    if not token or not chat_id:
        return
    _api(token, "sendMessage", chat_id=chat_id, text=text)


def _status_text() -> str:
    users = vpn.list_users()
    usage = vpn.get_usage()
    conns = status_mod.ipsec_active_connections()
    mem = status_mod.memory_info()
    total_used = sum(u.get("rx", 0) + u.get("tx", 0) for u in usage.values())
    return (
        "\U0001F4E1 NH VPN Status\n"
        f"Uptime: {status_mod.fmt_uptime(status_mod.uptime_seconds())}\n"
        f"RAM: {mem['pct']}%\n"
        f"Users: {len(users)}\n"
        f"Active connections: {len(conns)}\n"
        f"Total traffic: {status_mod.fmt_bytes(total_used)}"
    )


def _handle_update(token: str, admin_chat_id: str, update: dict) -> None:
    msg = update.get("message") or {}
    chat_id = str(msg.get("chat", {}).get("id", ""))
    text = (msg.get("text") or "").strip()
    if chat_id != str(admin_chat_id):
        return
    if text == "/status":
        _api(token, "sendMessage", chat_id=chat_id, text=_status_text())
    elif text == "/users":
        users = vpn.list_users()
        lines = [f"- {u} (expires: {info.get('expire') or 'never'})" for u, info in users.items()]
        _api(token, "sendMessage", chat_id=chat_id, text="\n".join(lines) or "no users")
    elif text == "/backup":
        path = backup_mod.create_backup()
        _send_document(token, chat_id, path)
    elif text == "/start":
        _api(token, "sendMessage", chat_id=chat_id, text="NH VPN bot online. Commands: /status /users /backup")


def run_polling_loop() -> None:
    offset = 0
    while True:
        cfg = load_config()
        token = cfg.get("telegram_bot_token")
        admin_chat_id = cfg.get("telegram_chat_id")
        if not token or not admin_chat_id:
            time.sleep(5)
            continue
        try:
            resp = _api(token, "getUpdates", offset=offset, timeout=25)
            for update in resp.get("result", []):
                offset = update["update_id"] + 1
                _handle_update(token, admin_chat_id, update)
        except Exception:
            time.sleep(5)


def start_background_bot() -> None:
    t = threading.Thread(target=run_polling_loop, daemon=True)
    t.start()
