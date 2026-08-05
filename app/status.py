import json
import re
import shutil
import subprocess
import time
from pathlib import Path

_RATE_STATE = Path("/run/nh-vpn-netrate.json")


_CPU_STATE = Path("/run/nh-vpn-cpurate.json")


def _read_cpu_ticks() -> tuple[int, int]:
    try:
        with open("/proc/stat") as f:
            parts = f.readline().split()[1:]
        nums = [int(x) for x in parts]
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
        total = sum(nums)
        return idle, total
    except Exception:
        return 0, 0


def cpu_percent() -> float:
    idle, total = _read_cpu_ticks()
    prev = {}
    try:
        prev = json.loads(_CPU_STATE.read_text())
    except Exception:
        pass
    pct = 0.0
    if prev.get("total") and total > prev["total"]:
        d_total = total - prev["total"]
        d_idle = idle - prev.get("idle", idle)
        pct = round(max(0.0, 100.0 * (d_total - d_idle) / d_total), 1)
    try:
        _CPU_STATE.write_text(json.dumps({"idle": idle, "total": total}))
    except Exception:
        pass
    return pct


def default_iface() -> str:
    out = _run(["ip", "route", "show", "default"])
    m = re.search(r"dev (\S+)", out)
    return m.group(1) if m else "eth0"


def _iface_bytes(iface: str) -> tuple[int, int]:
    try:
        with open(f"/sys/class/net/{iface}/statistics/rx_bytes") as f:
            rx = int(f.read())
        with open(f"/sys/class/net/{iface}/statistics/tx_bytes") as f:
            tx = int(f.read())
        return rx, tx
    except Exception:
        return 0, 0


def network_rate(iface: str | None = None) -> dict:
    """Bytes/sec since the previous call (persisted across requests via
    a small state file), so the dashboard can show a live speed."""
    iface = iface or default_iface()
    now = time.time()
    rx, tx = _iface_bytes(iface)
    prev = {}
    try:
        prev = json.loads(_RATE_STATE.read_text())
    except Exception:
        pass
    down_rate = up_rate = 0.0
    if prev.get("iface") == iface and prev.get("t"):
        dt = max(now - prev["t"], 0.001)
        down_rate = max(0, (rx - prev.get("rx", rx)) / dt)
        up_rate = max(0, (tx - prev.get("tx", tx)) / dt)
    try:
        _RATE_STATE.write_text(json.dumps({"t": now, "rx": rx, "tx": tx, "iface": iface}))
    except Exception:
        pass
    return {"down": down_rate, "up": up_rate}


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return ""


def uptime_seconds() -> float:
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
    except Exception:
        return 0.0


def load_average() -> tuple[float, float, float]:
    try:
        import os

        return os.getloadavg()
    except Exception:
        return (0.0, 0.0, 0.0)


def memory_info() -> dict:
    info = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                key, _, rest = line.partition(":")
                info[key] = int(rest.strip().split()[0]) * 1024
    except Exception:
        pass
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", 0)
    used = total - avail
    pct = round(used * 100 / total, 1) if total else 0
    return {"total": total, "used": used, "available": avail, "pct": pct}

def swap_info() -> dict:
    info = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                key, _, rest = line.partition(":")
                info[key] = int(rest.strip().split()[0]) * 1024
    except Exception:
        pass
    total = info.get("SwapTotal", 0)
    free = info.get("SwapFree", 0)
    used = total - free
    pct = round(used * 100 / total, 1) if total else 0
    return {"total": total, "used": used, "free": free, "pct": pct}


def connection_stats() -> dict:
    def count_lines(path):
        try:
            with open(path) as f:
                return max(0, sum(1 for _ in f) - 1)
        except Exception:
            return 0

    tcp = count_lines("/proc/net/tcp") + count_lines("/proc/net/tcp6")
    udp = count_lines("/proc/net/udp") + count_lines("/proc/net/udp6")
    return {"tcp": tcp, "udp": udp, "total": tcp + udp}


def disk_info() -> dict:
    total, used, free = shutil.disk_usage("/")
    pct = round(used * 100 / total, 1) if total else 0
    return {"total": total, "used": used, "free": free, "pct": pct}


def ipsec_active_connections() -> list[dict]:
    out = _run(["ipsec", "statusall"])
    conns = []
    for m in re.finditer(r"^(\S+)\[\d+\]: ESTABLISHED (\d+ \w+ ago), ([\d.:a-fA-F]+)\[([^\]]*)\]\.\.\.([\d.:a-fA-F]+)\[([^\]]*)\]", out, re.M):
        conns.append({
            "name": m.group(1),
            "since": m.group(2),
            "local": m.group(3),
            "local_id": m.group(4),
            "remote": m.group(5),
            "remote_id": m.group(6),
        })
    return conns


def service_status() -> dict:
    services = ["strongswan-starter", "xl2tpd", "nh-vpn-panel"]
    out = {}
    for s in services:
        r = subprocess.run(["systemctl", "is-active", s], capture_output=True, text=True)
        out[s] = r.stdout.strip()
    return out


def fmt_bytes(n: float) -> str:
    n = float(n)
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if n < 1024:
            return f"{n:.2f} {unit}"
        n /= 1024
    return f"{n:.2f} PB"


def fmt_uptime(seconds: float) -> str:
    seconds = int(seconds)
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, _ = divmod(seconds, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    return " ".join(parts)
