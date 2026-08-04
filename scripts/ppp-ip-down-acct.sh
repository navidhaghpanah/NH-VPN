#!/bin/bash
# PPP ip-down hook: accumulate this session's L2TP traffic into usage.json.
IF="$1"
USER="$PEERNAME"
[ -z "$USER" ] && exit 0
NH_VPN_USAGE=/etc/nh-vpn/usage.json /usr/bin/python3 - "$USER" "${BYTES_RCVD:-0}" "${BYTES_SENT:-0}" <<'PY'
import json, sys, fcntl, os

path = os.environ.get("NH_VPN_USAGE", "/etc/nh-vpn/usage.json")
user, rx, tx = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
os.makedirs(os.path.dirname(path), exist_ok=True)
if not os.path.exists(path):
    open(path, "w").write("{}")
f = open(path, "r+")
fcntl.flock(f, fcntl.LOCK_EX)
try:
    data = json.load(f)
except Exception:
    data = {}
entry = data.get(user, {"rx": 0, "tx": 0})
entry["rx"] += rx
entry["tx"] += tx
data[user] = entry
f.seek(0)
f.truncate()
json.dump(data, f)
PY
exit 0
