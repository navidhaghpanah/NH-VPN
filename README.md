# NH VPN

پنل مدیریت VPN با پشتیبانی هم‌زمان از **L2TP/IPsec** و **IKEv2 (EAP-MSCHAPv2)** — بدون نیاز به اپ جانبی، مستقیم از تنظیمات پیش‌فرض VPN در iOS و اندروید قابل اتصاله.

## امکانات

- L2TP/IPsec (PSK) + IKEv2 با یوزرنیم/پسورد ساده، هر دو با یک کاربر مشترک
- پنل وب فارسی (RTL) با وضعیت زنده‌ی سرور: آپ‌تایم، حافظه، دیسک، ترافیک دانلود/آپلود لحظه‌ای
- مدیریت کاربر: سهمیه‌ی ترافیک، انقضای زمانی، تمدید، صفر کردن مصرف
- مسدودسازی خودکار کاربران بعد از اتمام سهمیه یا انقضا
- ربات تلگرام: `/status`، `/users`، `/backup`
- بک‌آپ یک‌کلیکی (از پنل یا بات تلگرام)
- نصب کاملاً خودکار با یک اسکریپت، شامل گواهی SSL (Let's Encrypt)

## نصب

روی یک سرور تازه‌ی Ubuntu 22.04/24.04 به‌صورت روت:

```bash
curl -fsSL https://raw.githubusercontent.com/navidhaghpanah/NH-VPN/main/scripts/install.sh -o install.sh
sudo bash install.sh
```

اسکریپت این موارد رو می‌پرسه: دامنه، ایمیل SSL، یوزر/پسورد پنل، پورت داخلی پنل، PSK مشترک L2TP، اولین کاربر VPN، و (اختیاری) توکن/چت‌آیدی بات تلگرام. در پایان یه خلاصه‌ی کامل از همه‌ی اطلاعات ورود چاپ می‌شه.

**پیش‌نیاز:** دامنه باید به IP سرور اشاره کنه و پورت‌های `UDP 500/4500/1701` و `TCP 80/443` باز باشن.

## اتصال کاربر (بدون اپ جانبی)

- **iOS**: Settings → General → VPN → Add VPN Configuration → Type: `IKEv2` (یا `L2TP`) → Server: دامنه → یوزرنیم/پسورد
- **Android**: Settings → Network → VPN → Add → Type: `IKEv2/IPSec MSCHAPv2` (یا `L2TP/IPSec PSK`)

## معماری

| بخش | فناوری |
|---|---|
| IPsec/IKE | strongSwan (L2TP transport + IKEv2 EAP-MSCHAPv2) |
| L2TP | xl2tpd + pppd |
| پنل وب | Flask + gunicorn، پشت nginx با SSL خودکار |
| ذخیره‌سازی | فایل‌های JSON ساده در `/etc/nh-vpn/` |

منبع حقیقت کاربران یک فایل JSON مشترک هست (`/etc/nh-vpn/users.json`)؛ هر تغییر خودکار هم `chap-secrets` (L2TP) و هم بلوک EAP در `ipsec.secrets` (IKEv2) رو بازسازی می‌کنه، پس هر دو پروتکل از یک یوزر/پسورد استفاده می‌کنن.

## توسعه محلی

```bash
python -m venv venv
venv/bin/pip install -r requirements.txt
NH_VPN_CONFIG=./dev-config.json NH_VPN_USERS=./dev-users.json NH_VPN_USAGE=./dev-usage.json venv/bin/python wsgi.py
```

## License

MIT
