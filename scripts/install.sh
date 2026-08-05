#!/bin/bash
# ============================================================
#  NH VPN — one-click installer
#  L2TP/IPsec (PSK, IKEv1) + IKEv2 (EAP-MSCHAPv2) via StrongSwan
#  Web panel + Telegram bot + official Ookla speedtest
#  Usage: sudo bash install.sh   (on Ubuntu 22.04/24.04)
# ============================================================
set -e
[ "$(id -u)" -eq 0 ] || { echo "لطفاً با روت (sudo) اجرا کنید"; exit 1; }

echo "==================================================="
echo "               نصب NH VPN"
echo "==================================================="
[ -z "$DOMAIN" ] && read -rp "دامنه پنل (مثال vpn.example.com): " DOMAIN
[ -z "$EMAIL" ] && read -rp "ایمیل برای گواهی SSL: " EMAIL
[ -z "$PANEL_USER" ] && read -rp "نام کاربری ورود به پنل: " PANEL_USER
[ -z "$PANEL_PASS" ] && { read -rsp "رمز عبور ورود به پنل: " PANEL_PASS; echo; }
[ -z "$PANEL_PORT" ] && read -rp "پورت داخلی پنل [8088]: " PANEL_PORT
PANEL_PORT=${PANEL_PORT:-8088}
[ -z "$VPN_PSK" ] && read -rp "کلید مشترک L2TP/IPsec (PSK): " VPN_PSK
[ -z "$V1USER" ] && read -rp "اولین کاربر VPN (نام کاربری): " V1USER
[ -z "$V1PASS" ] && { read -rsp "رمز اولین کاربر VPN: " V1PASS; echo; }
[ -z "$TG_TOKEN" ] && read -rp "توکن بات تلگرام (اختیاری، Enter برای رد شدن): " TG_TOKEN
if [ -n "$TG_TOKEN" ]; then
  [ -z "$TG_CHAT" ] && read -rp "چت‌آیدی ادمین تلگرام: " TG_CHAT
fi

export DEBIAN_FRONTEND=noninteractive
INSTALL_DIR=/opt/nh-vpn
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EXT_IF=$(ip route show default | awk '{print $5; exit}')

echo ">> سواپ (اگه سرور کم‌رمه)..."
if [ ! -f /swapfile ] && [ "$(free -m | awk '/Mem:/{print $2}')" -lt 3000 ]; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo ">> نصب پیش‌نیازها..."
apt-get update -qq
apt-get -yqq install strongswan strongswan-pki libcharon-extra-plugins libstrongswan-extra-plugins \
  xl2tpd nginx certbot python3-certbot-nginx python3-venv python3-pip iptables-persistent >/dev/null

echo ">> پیکربندی sysctl / فوروارد..."
sed -i '/net.ipv4.ip_forward/d' /etc/sysctl.conf
echo "net.ipv4.ip_forward=1" >> /etc/sysctl.conf
sysctl -p >/dev/null

echo ">> nginx + SSL (باید قبل از IKEv2 آماده باشه، از همون گواهی استفاده می‌کنیم)..."
mkdir -p /var/www/html
cat > /etc/nginx/sites-available/nh-vpn-bootstrap <<EOF
server {
    listen 80;
    server_name ${DOMAIN};
    root /var/www/html;
}
EOF
ln -sf /etc/nginx/sites-available/nh-vpn-bootstrap /etc/nginx/sites-enabled/nh-vpn
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl restart nginx
certbot certonly --nginx -d "$DOMAIN" --non-interactive --agree-tos -m "$EMAIL" || \
  echo "!! دریافت SSL ناموفق بود؛ دامنه باید به این سرور اشاره کند و پورت 80 باز باشد."

echo ">> ساخت CA/گواهی L2TP-PSK و اتصال گواهی Let's Encrypt برای IKEv2..."
mkdir -p /etc/ipsec.d/{cacerts,certs,private}
if [ -d "/etc/letsencrypt/live/${DOMAIN}" ]; then
  cp "/etc/letsencrypt/live/${DOMAIN}/fullchain.pem" /etc/ipsec.d/certs/le-cert.pem
  cp "/etc/letsencrypt/live/${DOMAIN}/privkey.pem" /etc/ipsec.d/private/le-key.pem
  chmod 600 /etc/ipsec.d/private/le-key.pem
  KEY_ALGO=$(openssl pkey -in /etc/ipsec.d/private/le-key.pem -text -noout 2>/dev/null | head -1 | grep -qi "EC" && echo ECDSA || echo RSA)
else
  echo "!! گواهی SSL موجود نیست، IKEv2 کار نخواهد کرد تا SSL درست بشه."
  KEY_ALGO=RSA
fi

echo ">> پیکربندی strongSwan (L2TP + IKEv2 EAP)..."
cat > /etc/ipsec.conf <<EOF
config setup
  charondebug="ike 1, knl 1, cfg 0"
  uniqueids=no

conn %default
  ikelifetime=60m
  keylife=20m
  rekeymargin=3m
  keyingtries=1

conn l2tp-psk
  auto=add
  keyexchange=ikev1
  authby=secret
  type=transport
  left=%defaultroute
  leftprotoport=17/1701
  right=%any
  rightprotoport=17/%any
  rekey=no

conn ikev2-eap
  auto=add
  keyexchange=ikev2
  left=%defaultroute
  leftid=${DOMAIN}
  leftcert=le-cert.pem
  leftsendcert=always
  leftsubnet=0.0.0.0/0,::/0
  right=%any
  rightid=%any
  rightauth=eap-mschapv2
  eap_identity=%identity
  rightsourceip=192.168.44.0/24,fddd:600:600:600::/64
  rightdns=8.8.8.8,8.8.4.4
  dpdaction=clear
  dpddelay=35s
  rekey=no
EOF

cat > /etc/ipsec.secrets <<EOF
: ${KEY_ALGO} le-key.pem
%any  %any  : PSK "${VPN_PSK}"

# --- NH-VPN EAP users (auto-generated, do not edit) ---
# --- end NH-VPN EAP users ---
EOF

echo ">> پیکربندی xl2tpd..."
cat > /etc/xl2tpd/xl2tpd.conf <<EOF
[global]
port = 1701

[lns default]
ip range = 192.168.42.10-192.168.42.250
local ip = 192.168.42.1
require chap = yes
refuse pap = yes
require authentication = yes
name = l2tpd
pppoptfile = /etc/ppp/options.xl2tpd
length bit = yes
EOF

cat > /etc/ppp/options.xl2tpd <<EOF
+mschap-v2
ipcp-accept-local
ipcp-accept-remote
noccp
auth
mtu 1280
mru 1280
proxyarp
lcp-echo-failure 30
lcp-echo-interval 20
connect-delay 5000
ms-dns 8.8.8.8
ms-dns 8.8.4.4
EOF

touch /etc/ppp/chap-secrets
mkdir -p /etc/ppp/ip-down.d
install -m 755 "$SRC_DIR/scripts/ppp-ip-down-acct.sh" /etc/ppp/ip-down.d/60-nh-vpn-acct

echo ">> NAT / فایروال..."
iptables -t nat -C POSTROUTING -s 192.168.42.0/24 -o "$EXT_IF" -j MASQUERADE 2>/dev/null || \
  iptables -t nat -A POSTROUTING -s 192.168.42.0/24 -o "$EXT_IF" -j MASQUERADE
iptables -t nat -C POSTROUTING -s 192.168.44.0/24 -o "$EXT_IF" -j MASQUERADE 2>/dev/null || \
  iptables -t nat -A POSTROUTING -s 192.168.44.0/24 -o "$EXT_IF" -j MASQUERADE
iptables -C FORWARD -s 192.168.42.0/24 -j ACCEPT 2>/dev/null || iptables -A FORWARD -s 192.168.42.0/24 -j ACCEPT
iptables -C FORWARD -s 192.168.44.0/24 -j ACCEPT 2>/dev/null || iptables -A FORWARD -s 192.168.44.0/24 -j ACCEPT
iptables -C FORWARD -d 192.168.44.0/24 -j ACCEPT 2>/dev/null || iptables -A FORWARD -d 192.168.44.0/24 -j ACCEPT
netfilter-persistent save >/dev/null 2>&1 || true

echo ">> نصب Ookla speedtest CLI رسمی..."
if [ ! -x /usr/local/bin/speedtest ]; then
  curl -sL https://install.speedtest.net/app/cli/ookla-speedtest-1.2.0-linux-x86_64.tgz -o /tmp/speedtest.tgz
  tar xzf /tmp/speedtest.tgz -C /tmp speedtest
  mv /tmp/speedtest /usr/local/bin/speedtest
  chmod +x /usr/local/bin/speedtest
  rm -f /tmp/speedtest.tgz
  /usr/local/bin/speedtest --accept-license --accept-gdpr --format=json >/dev/null 2>&1 || true
fi

echo ">> استقرار پنل..."
mkdir -p "$INSTALL_DIR"
cp -r "$SRC_DIR"/app "$SRC_DIR"/wsgi.py "$SRC_DIR"/enforce_runner.py "$SRC_DIR"/requirements.txt "$INSTALL_DIR"/
python3 -m venv "$INSTALL_DIR/venv"
"$INSTALL_DIR/venv/bin/pip" install -q --upgrade pip
"$INSTALL_DIR/venv/bin/pip" install -q -r "$INSTALL_DIR/requirements.txt"

mkdir -p /etc/nh-vpn
SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_hex(24))")
cat > /etc/nh-vpn/config.json <<EOF
{
  "panel_user": "${PANEL_USER}",
  "panel_pass": "${PANEL_PASS}",
  "domain": "${DOMAIN}",
  "server_ip": "$(curl -s -4 ifconfig.me || echo '')",
  "secret_key": "${SECRET_KEY}",
  "telegram_bot_token": "${TG_TOKEN}",
  "telegram_chat_id": "${TG_CHAT}"
}
EOF
[ -f /etc/nh-vpn/users.json ] || echo "{}" > /etc/nh-vpn/users.json
[ -f /etc/nh-vpn/usage.json ] || echo "{}" > /etc/nh-vpn/usage.json

echo ">> ساخت کاربر اول..."
NH_VPN_CONFIG=/etc/nh-vpn/config.json NH_VPN_USERS=/etc/nh-vpn/users.json NH_VPN_USAGE=/etc/nh-vpn/usage.json \
  "$INSTALL_DIR/venv/bin/python3" -c "
import sys; sys.path.insert(0, '$INSTALL_DIR')
from app.vpn import add_user
add_user('${V1USER}', '${V1PASS}', 20, 0)
"

cat > /etc/systemd/system/nh-vpn-panel.service <<EOF
[Unit]
Description=NH VPN web panel
After=network.target
[Service]
WorkingDirectory=${INSTALL_DIR}
Environment=NH_VPN_CONFIG=/etc/nh-vpn/config.json
Environment=NH_VPN_USERS=/etc/nh-vpn/users.json
Environment=NH_VPN_USAGE=/etc/nh-vpn/usage.json
ExecStart=${INSTALL_DIR}/venv/bin/gunicorn -w 2 -b 127.0.0.1:${PANEL_PORT} wsgi:app
Restart=always
User=root
[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/nh-vpn-enforce.service <<EOF
[Unit]
Description=NH VPN quota/expiry enforcement
After=network.target
[Service]
WorkingDirectory=${INSTALL_DIR}
Environment=NH_VPN_CONFIG=/etc/nh-vpn/config.json
Environment=NH_VPN_USERS=/etc/nh-vpn/users.json
Environment=NH_VPN_USAGE=/etc/nh-vpn/usage.json
ExecStart=${INSTALL_DIR}/venv/bin/python3 enforce_runner.py
Restart=always
User=root
[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now strongswan-starter xl2tpd nh-vpn-panel nh-vpn-enforce >/dev/null 2>&1
systemctl restart strongswan-starter xl2tpd nh-vpn-panel nh-vpn-enforce

echo ">> nginx نهایی (پنل پشت SSL)..."
cat > /etc/nginx/sites-available/nh-vpn <<EOF
server {
    listen 80;
    server_name ${DOMAIN};
    location / {
        proxy_pass http://127.0.0.1:${PANEL_PORT};
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_buffering off;
        proxy_read_timeout 90s;
        chunked_transfer_encoding on;
    }
}
EOF
ln -sf /etc/nginx/sites-available/nh-vpn /etc/nginx/sites-enabled/nh-vpn
nginx -t && systemctl restart nginx
certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos -m "$EMAIL" --redirect || \
  echo "!! فعال‌سازی SSL روی nginx ناموفق بود."

echo ""
echo "==================================================="
echo "  ✅ نصب NH VPN کامل شد"
echo "  پنل مدیریت : https://${DOMAIN}"
echo "  ورود پنل   : ${PANEL_USER}"
echo ""
echo "  اتصال VPN (بدون اپ جانبی، از تنظیمات خود گوشی):"
echo "  سرور       : ${DOMAIN}"
echo "  یوزر/پس    : ${V1USER}"
echo "  PSK (فقط L2TP): ${VPN_PSK}"
echo ""
echo "  iOS/Android → Settings → VPN → Add → نوع L2TP یا IKEv2"
echo "  راهنمای کامل: https://github.com/navidhaghpanah/NH-VPN/wiki"
echo "==================================================="
