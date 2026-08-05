import functools
import subprocess

from flask import Blueprint, current_app, redirect, render_template, request, send_file, session, url_for

from . import backup as backup_mod
from . import status as status_mod
from . import telegram_bot, vpn
from .i18n import translator

bp = Blueprint("main", __name__)

_bot_started = False
RESTARTABLE_SERVICES = {"nh-vpn-panel", "xl2tpd", "strongswan-starter"}


def current_theme() -> str:
    return request.cookies.get("nh_theme", "dark")


def current_lang() -> str:
    return request.cookies.get("nh_lang", "fa")


@bp.app_context_processor
def inject_i18n():
    lang = current_lang()
    return {"t": translator(lang), "lang": lang, "theme": current_theme()}


def login_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("authed"):
            return redirect(url_for("main.login"))
        return view(*args, **kwargs)

    return wrapped


@bp.before_app_request
def _ensure_bot_started():
    global _bot_started
    if not _bot_started:
        _bot_started = True
        telegram_bot.start_background_bot()


@bp.route("/login", methods=["GET", "POST"])
def login():
    cfg = current_app.config["NH_VPN"]
    error = None
    if request.method == "POST":
        u = request.form.get("u", "")
        p = request.form.get("p", "")
        if u == cfg.get("panel_user") and p == cfg.get("panel_pass"):
            session["authed"] = True
            return redirect(url_for("main.dashboard"))
        error = True
    return render_template("login.html", error=error)


@bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("main.login"))


@bp.route("/")
@login_required
def dashboard():
    cfg = current_app.config["NH_VPN"]
    users = vpn.list_users()
    usage = vpn.get_usage()
    conns = status_mod.ipsec_active_connections()
    connected_ids = {c["remote_id"] for c in conns}

    rows = []
    for name, info in sorted(users.items()):
        u_usage = usage.get(name, {"rx": 0, "tx": 0})
        total = u_usage.get("rx", 0) + u_usage.get("tx", 0)
        quota = info.get("quota", 0)
        pct = min(100, int(total * 100 / quota)) if quota else 0
        rows.append({
            "id": info.get("id", "-"),
            "name": name,
            "password": info.get("password", ""),
            "online": name in connected_ids,
            "created": info.get("created", ""),
            "expire": info.get("expire", ""),
            "quota_gb": round(quota / (1024**3), 1) if quota else 0,
            "used": status_mod.fmt_bytes(total),
            "pct": pct,
            "over": bool(quota) and total >= quota,
        })

    total_traffic = sum(u.get("rx", 0) + u.get("tx", 0) for u in usage.values())
    rate = status_mod.network_rate()

    server = {
        "uptime": status_mod.fmt_uptime(status_mod.uptime_seconds()),
        "load": status_mod.load_average(),
        "cpu_pct": status_mod.cpu_percent(),
        "mem": status_mod.memory_info(),
        "swap": status_mod.swap_info(),
        "disk": status_mod.disk_info(),
        "services": status_mod.service_status(),
        "domain": cfg.get("domain", ""),
        "server_ip": cfg.get("server_ip", ""),
        "total_users": len(users),
        "total_traffic": status_mod.fmt_bytes(total_traffic),
        "down_rate": status_mod.fmt_bytes(rate["down"]) + "/s",
        "up_rate": status_mod.fmt_bytes(rate["up"]) + "/s",
    }
    return render_template("dashboard.html", rows=rows, server=server, n_online=len(connected_ids))


@bp.route("/backup")
@login_required
def backup():
    path = backup_mod.create_backup()
    return send_file(path, as_attachment=True, download_name=path.name)


@bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    cfg = current_app.config["NH_VPN"]
    saved = False
    if request.method == "POST":
        form = request.form.get("form")
        if form == "appearance":
            resp = redirect(url_for("main.settings"))
            resp.set_cookie("nh_theme", request.form.get("theme", "dark"), max_age=31536000)
            resp.set_cookie("nh_lang", request.form.get("lang", "fa"), max_age=31536000)
            return resp
        if form == "account":
            new_user = request.form.get("panel_user", "").strip()
            new_pass = request.form.get("panel_pass", "").strip()
            if new_user:
                cfg["panel_user"] = new_user
            if new_pass:
                cfg["panel_pass"] = new_pass
            vpn.save_config(cfg)
            saved = True
        elif form == "telegram":
            cfg["telegram_bot_token"] = request.form.get("telegram_bot_token", "").strip()
            cfg["telegram_chat_id"] = request.form.get("telegram_chat_id", "").strip()
            vpn.save_config(cfg)
            saved = True
        elif form == "psk":
            new_psk = request.form.get("vpn_psk", "").strip()
            if new_psk:
                vpn.set_psk(new_psk)
            saved = True
        elif form == "dns":
            vpn.set_dns([request.form.get("dns1", ""), request.form.get("dns2", "")])
            saved = True
    return render_template(
        "settings.html", cfg=cfg, saved=saved, current_psk=vpn.get_psk(), current_dns=vpn.get_dns()
    )


@bp.route("/api/stats")
@login_required
def api_stats():
    usage = vpn.get_usage()
    conns = status_mod.ipsec_active_connections()
    rate = status_mod.network_rate()
    return {
        "cpu": status_mod.cpu_percent(),
        "ram": status_mod.memory_info(),
        "swap": status_mod.swap_info(),
        "disk": status_mod.disk_info(),
        "down_rate": rate["down"],
        "up_rate": rate["up"],
        "down_rate_fmt": status_mod.fmt_bytes(rate["down"]) + "/s",
        "up_rate_fmt": status_mod.fmt_bytes(rate["up"]) + "/s",
        "connections": status_mod.connection_stats(),
        "online": len({c["remote_id"] for c in conns}),
        "total_traffic_fmt": status_mod.fmt_bytes(sum(u.get("rx", 0) + u.get("tx", 0) for u in usage.values())),
        "uptime_fmt": status_mod.fmt_uptime(status_mod.uptime_seconds()),
    }


@bp.route("/api/speedtest/ookla/stream", methods=["POST"])
@login_required
def speedtest_ookla_stream():
    def gen():
        proc = subprocess.Popen(
            ["/usr/local/bin/speedtest", "--accept-license", "--accept-gdpr", "-f", "jsonl", "--progress"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
        )
        try:
            for line in proc.stdout:
                line = line.strip()
                if line.startswith("{"):
                    yield line + "\n"
        finally:
            proc.wait(timeout=5)

    resp = current_app.response_class(gen(), mimetype="application/x-ndjson")
    resp.headers["X-Accel-Buffering"] = "no"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@bp.route("/add", methods=["POST"])
@login_required
def add():
    vpn.add_user(
        request.form.get("u", ""),
        request.form.get("p", ""),
        request.form.get("q", "20"),
        custom_id=request.form.get("id", ""),
        expire=request.form.get("expire", ""),
    )
    telegram_bot.notify(f"➕ New VPN user: {request.form.get('u','')}")
    return redirect(url_for("main.dashboard"))


@bp.route("/delete", methods=["POST"])
@login_required
def delete():
    name = request.form.get("u", "")
    vpn.delete_user(name)
    telegram_bot.notify(f"❌ VPN user removed: {name}")
    return redirect(url_for("main.dashboard"))


@bp.route("/renew", methods=["POST"])
@login_required
def renew():
    vpn.renew_user(request.form.get("u", ""), request.form.get("d", "30"))
    return redirect(url_for("main.dashboard"))


@bp.route("/edit", methods=["POST"])
@login_required
def edit():
    vpn.edit_user(
        request.form.get("u", ""),
        password=request.form.get("p", ""),
        quota_gb=request.form.get("q", ""),
        expire=request.form.get("expire", ""),
    )
    return redirect(url_for("main.dashboard"))


@bp.route("/service/restart", methods=["POST"])
@login_required
def service_restart():
    name = request.form.get("name", "")
    if name in RESTARTABLE_SERVICES:
        subprocess.call(["systemctl", "restart", name])
    return redirect(url_for("main.dashboard"))


@bp.route("/reset", methods=["POST"])
@login_required
def reset():
    vpn.reset_usage(request.form.get("u", ""))
    return redirect(url_for("main.dashboard"))
