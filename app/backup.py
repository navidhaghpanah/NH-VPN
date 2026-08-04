import tarfile
import time
from pathlib import Path

BACKUP_SOURCES = [
    Path("/etc/nh-vpn"),
    Path("/etc/ppp/chap-secrets"),
    Path("/etc/ipsec.secrets"),
]
BACKUP_DIR = Path("/var/backups/nh-vpn")


def create_backup() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_path = BACKUP_DIR / f"nh-vpn-backup-{stamp}.tar.gz"
    with tarfile.open(out_path, "w:gz") as tar:
        for src in BACKUP_SOURCES:
            if src.exists():
                tar.add(src, arcname=src.name)
    return out_path
