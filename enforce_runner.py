import time

from app.vpn import enforce_quotas_and_expiry

if __name__ == "__main__":
    while True:
        try:
            enforce_quotas_and_expiry()
        except Exception:
            pass
        time.sleep(30)
