import json
import os
from pathlib import Path

from flask import Flask

CONFIG_PATH = Path(os.environ.get("NH_VPN_CONFIG", "/etc/nh-vpn/config.json"))
USERS_PATH = Path(os.environ.get("NH_VPN_USERS", "/etc/nh-vpn/users.json"))
USAGE_PATH = Path(os.environ.get("NH_VPN_USAGE", "/etc/nh-vpn/usage.json"))
STATE_DIR = USERS_PATH.parent


def load_config() -> dict:
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text())
    return {}


def create_app() -> Flask:
    app = Flask(__name__)
    cfg = load_config()
    app.config["NH_VPN"] = cfg
    app.secret_key = cfg.get("secret_key", os.urandom(24).hex())

    from .routes import bp

    app.register_blueprint(bp)
    return app
