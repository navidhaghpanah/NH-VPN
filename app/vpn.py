"""Manages the single source-of-truth user store and regenerates the
system auth files (PPP chap-secrets for L2TP, ipsec.secrets EAP block
for IKEv2) from it. Also tracks per-user traffic quota / expiry, same
model as the old panel, but unified across both VPN modes."""

import datetime
import json
import re
import secrets
import subprocess
from pathlib import Path

from . import CONFIG_PATH, USAGE_PATH, USERS_PATH

CHAP_SECRETS = Path("/etc/ppp/chap-secrets")
IPSEC_SECRETS = Path("/etc/ipsec.secrets")
GB = 1024**3
PSK_RE = re.compile(r'(%any\s+%any\s+:\s+PSK\s+")([^"]*)(")')

EAP_BLOCK_START = "# --- NH-VPN EAP users (auto-generated, do not edit) ---"
EAP_BLOCK_END = "# --- end NH-VPN EAP users ---"


def _jload(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def _jsave(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))


def save_config(cfg: dict) -> None:
    _jsave(CONFIG_PATH, cfg)


OPTIONS_XL2TPD = Path("/etc/ppp/options.xl2tpd")
IPSEC_CONF = Path("/etc/ipsec.conf")
DNS_RE_PPP = re.compile(r"^ms-dns .*$", re.M)
DNS_RE_IKE = re.compile(r"(rightdns=)([^\n]*)")


def get_dns() -> list[str]:
    text = OPTIONS_XL2TPD.read_text() if OPTIONS_XL2TPD.exists() else ""
    return re.findall(r"^ms-dns (\S+)", text, re.M)


def set_dns(dns_list: list[str]) -> None:
    dns_list = [d.strip() for d in dns_list if d.strip()][:2] or ["8.8.8.8", "8.8.4.4"]

    ppp_text = OPTIONS_XL2TPD.read_text() if OPTIONS_XL2TPD.exists() else ""
    ppp_text = re.sub(r"^ms-dns .*\n?", "", ppp_text, flags=re.M)
    ppp_text = ppp_text.rstrip("\n") + "\n" + "\n".join(f"ms-dns {d}" for d in dns_list) + "\n"
    OPTIONS_XL2TPD.write_text(ppp_text)

    ike_text = IPSEC_CONF.read_text() if IPSEC_CONF.exists() else ""
    ike_text = DNS_RE_IKE.sub(lambda m: m.group(1) + ",".join(dns_list), ike_text)
    IPSEC_CONF.write_text(ike_text)

    subprocess.call(["systemctl", "reload-or-restart", "xl2tpd"])
    subprocess.call(["ipsec", "reload"])


def get_psk() -> str:
    text = IPSEC_SECRETS.read_text() if IPSEC_SECRETS.exists() else ""
    m = PSK_RE.search(text)
    return m.group(2) if m else ""


def set_psk(new_psk: str) -> None:
    text = IPSEC_SECRETS.read_text() if IPSEC_SECRETS.exists() else ""
    if PSK_RE.search(text):
        text = PSK_RE.sub(lambda m: m.group(1) + new_psk + m.group(3), text)
    else:
        text = f'%any  %any  : PSK "{new_psk}"\n' + text
    IPSEC_SECRETS.write_text(text)
    subprocess.call(["ipsec", "rereadsecrets"])


def list_users() -> dict:
    users = _jload(USERS_PATH)
    changed = False
    for info in users.values():
        if "id" not in info:
            info["id"] = secrets.token_hex(4)
            changed = True
    if changed:
        _jsave(USERS_PATH, users)
    return users


def get_usage() -> dict:
    return _jload(USAGE_PATH)


def _valid_username(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "", name or "")


def add_user(username: str, password: str, quota_gb: float, days: int = 0, custom_id: str = "", expire: str = None) -> None:
    username = _valid_username(username)
    if not username or not password:
        return
    users = list_users()
    try:
        quota = int(float(quota_gb) * GB)
    except Exception:
        quota = 20 * GB

    if expire is None:
        try:
            d = int(days)
        except Exception:
            d = 0
        expire = "" if d <= 0 else (datetime.date.today() + datetime.timedelta(days=d)).isoformat()

    users[username] = {
        "id": custom_id.strip() or secrets.token_hex(4),
        "password": password,
        "quota": quota,
        "created": datetime.date.today().isoformat(),
        "expire": expire,
        "blocked": False,
    }
    _jsave(USERS_PATH, users)
    _sync_secrets(users)


def delete_user(username: str) -> None:
    users = list_users()
    if username in users:
        del users[username]
        _jsave(USERS_PATH, users)
    usage = get_usage()
    if username in usage:
        del usage[username]
        _jsave(USAGE_PATH, usage)
    _sync_secrets(users)


def edit_user(username: str, password: str = "", quota_gb: str = "", expire: str = "") -> None:
    """Directly overwrite a user's password/quota/expiry (absolute date,
    not additive like renew_user)."""
    users = list_users()
    if username not in users:
        return
    info = users[username]
    if password:
        info["password"] = password
    if quota_gb not in ("", None):
        try:
            info["quota"] = int(float(quota_gb) * GB)
        except Exception:
            pass
    if expire is not None:
        info["expire"] = expire
    users[username] = info
    _jsave(USERS_PATH, users)
    _sync_secrets(users)


def renew_user(username: str, days: int) -> None:
    users = list_users()
    if username not in users:
        return
    try:
        d = int(days)
    except Exception:
        d = 30
    base = datetime.date.today()
    cur = users[username].get("expire", "")
    if cur:
        try:
            c = datetime.date.fromisoformat(cur)
            if c > base:
                base = c
        except Exception:
            pass
    users[username]["expire"] = (base + datetime.timedelta(days=d)).isoformat()
    users[username]["blocked"] = False
    _jsave(USERS_PATH, users)


def reset_usage(username: str) -> None:
    usage = get_usage()
    if username in usage:
        del usage[username]
        _jsave(USAGE_PATH, usage)


def _sync_secrets(users: dict) -> None:
    """Regenerate PPP chap-secrets and the IKEv2 EAP block from `users`.
    Blocked users (over quota / expired) are omitted so new sessions
    fail auth immediately; already-open sessions drain naturally on
    their next rekey/DPD cycle."""
    active = {u: info for u, info in users.items() if not info.get("blocked")}

    chap_lines = [f'"{u}" l2tpd "{info["password"]}" *' for u, info in active.items()]
    CHAP_SECRETS.write_text("\n".join(chap_lines) + ("\n" if chap_lines else ""))

    secrets_text = IPSEC_SECRETS.read_text() if IPSEC_SECRETS.exists() else ""
    before, _, after_with_end = secrets_text.partition(EAP_BLOCK_START)
    _, _, after = after_with_end.partition(EAP_BLOCK_END)
    eap_lines = [EAP_BLOCK_START] + [f'{u} : EAP "{info["password"]}"' for u, info in active.items()] + [EAP_BLOCK_END]
    new_text = before.rstrip() + "\n\n" + "\n".join(eap_lines) + "\n" + after.lstrip("\n")
    IPSEC_SECRETS.write_text(new_text)

    subprocess.call(["ipsec", "rereadsecrets"])
    subprocess.call(["systemctl", "reload-or-restart", "xl2tpd"])


def enforce_quotas_and_expiry() -> None:
    """Recompute each user's blocked state from usage/expiry and
    re-sync the credential files. Meant to be called periodically by
    the nh-vpn-enforce service."""
    users = list_users()
    usage = get_usage()
    today = datetime.date.today()
    changed = False
    for name, info in users.items():
        total = usage.get(name, {}).get("rx", 0) + usage.get(name, {}).get("tx", 0)
        quota = info.get("quota", 0)
        over_quota = bool(quota) and total >= quota
        expired = False
        expire = info.get("expire", "")
        if expire:
            try:
                expired = datetime.date.fromisoformat(expire) < today
            except Exception:
                pass
        blocked = over_quota or expired
        if info.get("blocked") != blocked:
            info["blocked"] = blocked
            changed = True
    if changed:
        _jsave(USERS_PATH, users)
    _sync_secrets(users)
