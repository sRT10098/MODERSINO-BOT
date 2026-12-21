import os
import time
import sqlite3
import threading
import logging
from datetime import datetime
from functools import wraps
from html import escape

import requests
from flask import Flask, request, Response, redirect, url_for

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("modersino")

TOKEN = os.getenv("RUBIKA_BOT_TOKEN", "").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "").strip()
DB_PATH = os.getenv("DB_PATH", "modersino.db")
PORT = int(os.getenv("PORT", "8080"))
SITE_URL = os.getenv("SITE_URL", "https://modersino-bot.s00072635.workers.dev/").strip()
POLL_SECONDS = 3

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET", "change-this-secret")

def db():
    con = sqlite3.connect(DB_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS users (
            chat_id TEXT PRIMARY KEY, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id TEXT NOT NULL, service TEXT NOT NULL, details TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'ثبت‌شده', created_at TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS states (
            chat_id TEXT PRIMARY KEY, state TEXT NOT NULL, service TEXT
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        )""")
        con.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('offset_id','')")

def api(method, payload=None):
    if not TOKEN:
        raise RuntimeError("RUBIKA_BOT_TOKEN is not configured")
    url = f"https://botapi.rubika.ir/v3/{TOKEN}/{method}"
    response = requests.post(url, json=payload or {}, timeout=25)
    response.raise_for_status()
    data = response.json()
    if data.get("status") != "OK":
        raise RuntimeError(f"Rubika API error: {data}")
    return data.get("data") or {}

def send(chat_id, text, keypad=True):
    payload = {"chat_id": str(chat_id), "text": text}
    if keypad:
        payload.update({
            "chat_keypad_type": "New",
            "chat_keypad": {
                "rows": [
                    {"buttons":[{"id":"services","type":"Simple","button_text":"🧾 خدمات"},{"id":"faq","type":"Simple","button_text":"❓ سوالات متداول"}]},
                    {"buttons":[{"id":"new_order","type":"Simple","button_text":"📥 ثبت درخواست"},{"id":"status","type":"Simple","button_text":"🔎 پیگیری"}]},
                    {"buttons":[{"id":"website","type":"Simple","button_text":"🤖 ورود به سایت هوشمند"},{"id":"operator","type":"Simple","button_text":"👤 اپراتور"}]},
                    {"buttons":[{"id":"home","type":"Simple","button_text":"🏠 منوی اصلی"}]}
                ],
                "resize_keyboard": True,
                "one_time_keyboard": False
            }
        })
    return api("sendMessage", payload)

def save_user(chat_id):
    now = datetime.now().isoformat(timespec="seconds")
    with db() as con:
        con.execute("""INSERT INTO users(chat_id,first_seen,last_seen) VALUES(?,?,?)
            ON CONFLICT(chat_id) DO UPDATE SET last_seen=excluded.last_seen""",
            (str(chat_id), now, now))

def set_state(chat_id, state, service=None):
    with db() as con:
        con.execute("""INSERT INTO states(chat_id,state,service) VALUES(?,?,?)
            ON CONFLICT(chat_id) DO UPDATE SET state=excluded.state,service=excluded.service""",
            (str(chat_id), state, service))

def get_state(chat_id):
    with db() as con:
        row = con.execute("SELECT state,service FROM states WHERE chat_id=?", (str(chat_id),)).fetchone()
    return (row["state"], row["service"]) if row else ("", None)

SERVICES = [
    "چاپ و پرینت",
    "اسکن و کپی",
    "ثبت‌نام دانشگاه و آزمون",
    "خدمات اینترنتی و اداری",
    "کارت سوخت و خدمات دولتی",
    "سایر خدمات"
]

def show_services(chat_id):
    lines = "\n".join(f"{i+1}. {name}" for i, name in enumerate(SERVICES))
    send(chat_id, "خدمات کافی‌نت مدرسینو:\n\n" + lines + "\n\nبرای ثبت درخواست، «ثبت درخواست» را بزن.")

FAQ_TEXT = (
    "❓ راهنمای سریع مدرسینو\\n\\n"
    "۱) خدمات مدرسینو چیست؟\\n"
    "چاپ و پرینت، اسکن و کپی، ثبت‌نام دانشگاه و آزمون، خدمات اینترنتی و اداری، کارت سوخت و سایر خدمات.\\n\\n"
    "۲) چطور درخواست ثبت کنم؟\\n"
    "از منوی «ثبت درخواست» خدمت را انتخاب کن و توضیحات لازم را بفرست. کد پیگیری دریافت می‌کنی.\\n\\n"
    "۳) چطور سفارشم را پیگیری کنم؟\\n"
    "از گزینه «پیگیری» استفاده کن تا آخرین درخواست‌های ثبت‌شده برای همین حساب نمایش داده شود.\\n\\n"
    "۴) مدارک لازم برای ثبت‌نام‌ها چیست؟\\n"
    "مدارک با توجه به نوع ثبت‌نام و سازمان مربوط متفاوت است. نوع ثبت‌نام را در سایت بپرس تا راهنمایی دقیق‌تری بگیری.\\n\\n"
    "۵) قیمت خدمات چقدر است؟\\n"
    "هزینه به نوع خدمت و جزئیات درخواست بستگی دارد؛ برای اعلام هزینه دقیق با اپراتور هماهنگ کن.\\n\\n"
    "۶) چطور با پشتیبانی صحبت کنم؟\\n"
    "گزینه «ارتباط با اپراتور» را بزن.\\n\\n"
    "برای سوال‌های آزاد و راهنمایی هوشمند، وارد سایت مدرسینو شو:\\n" + SITE_URL
)

def show_website(chat_id):
    send(chat_id, "🤖 دستیار هوشمند مدرسینو در سایت راهنمایی‌ات می‌کند.\\n\\nسوالت را با زبان خودت بپرس، درباره خدمات اطلاعات بگیر و درخواستت را پیگیری کن:\\n" + SITE_URL)


def create_order(chat_id, service, details):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with db() as con:
        cur = con.execute(
            "INSERT INTO orders(chat_id,service,details,created_at) VALUES(?,?,?,?)",
            (str(chat_id), service, details, now)
        )
        order_id = cur.lastrowid
    set_state(chat_id, "")
    send(chat_id, f"✅ درخواست شما ثبت شد.\nشماره پیگیری: #{order_id}\nخدمت: {service}\nوضعیت: ثبت‌شده\n\nبرای پیگیری بعدی از دکمه «پیگیری» استفاده کن.")
    admin_id = os.getenv("ADMIN_CHAT_ID", "").strip()
    if admin_id:
        try:
            send(admin_id, f"📥 درخواست جدید مدرسینو\nشماره: #{order_id}\nکاربر: {chat_id}\nخدمت: {service}\nتوضیحات: {details}", keypad=False)
        except Exception:
            log.exception("Could not notify admin")
        
def handle_text(chat_id, text, button_id=None):
    save_user(chat_id)
    value = (text or "").strip()
    action = button_id or value

    if action in ("/start", "شروع", "🏠 منوی اصلی", "منوی اصلی", "home"):
        set_state(chat_id, "")
        send(chat_id, "سلام 👋\nبه مدرسینو خوش آمدی.\n\nدرباره خدمات، ثبت درخواست و پیگیری از من راهنمایی بگیر. برای سوال‌های تخصصی‌تر وارد سایت و دستیار هوشمند مدرسینو شو. از منوی زیر انتخاب کن.")
        return

    if action in ("🧾 خدمات", "خدمات", "services"):
        show_services(chat_id)
        return

    if action in ("❓ سوالات متداول", "سوالات متداول", "faq"):
        send(chat_id, FAQ_TEXT)
        return

    if action in ("🤖 ورود به سایت هوشمند", "ورود به سایت", "website", "سایت"):
        show_website(chat_id)
        return

    if action in ("📥 ثبت درخواست", "ثبت درخواست", "new_order"):
        set_state(chat_id, "choose_service")
        lines = "\n".join(f"{i+1}) {name}" for i, name in enumerate(SERVICES))
        send(chat_id, "برای ثبت درخواست، شماره خدمت را بفرست:\n\n" + lines)
        return

    if action in ("🔎 پیگیری", "پیگیری", "status"):
        with db() as con:
            rows = con.execute("SELECT id,service,status,created_at FROM orders WHERE chat_id=? ORDER BY id DESC LIMIT 5", (str(chat_id),)).fetchall()
        if not rows:
            send(chat_id, "هنوز درخواستی برای این حساب ثبت نشده است.")
        else:
            body = "\n".join(f"#{r['id']} | {r['service']}\nوضعیت: {r['status']} | {r['created_at']}" for r in rows)
            send(chat_id, "آخرین درخواست‌های شما:\n\n" + body)
        return

    if action in ("👤 ارتباط با اپراتور", "ارتباط با اپراتور", "operator"):
        admin_id = os.getenv("ADMIN_CHAT_ID", "").strip()
        send(chat_id, "پیامت را در همین گفتگو بنویس تا برای اپراتور ارسال شود. برای درخواست‌های رسمی، از ثبت درخواست استفاده کن.")
        set_state(chat_id, "operator_message")
        return

    state, service = get_state(chat_id)
    if state == "choose_service":
        try:
            index = int(value) - 1
            if index < 0 or index >= len(SERVICES):
                raise ValueError()
        except ValueError:
            send(chat_id, "لطفاً فقط شماره یکی از خدمات را بفرست؛ مثلاً 1.")
            return
        set_state(chat_id, "order_details", SERVICES[index])
        send(chat_id, f"خدمت انتخاب‌شده: {SERVICES[index]}\n\nحالا توضیحات درخواستت را بنویس. اطلاعات حساس مثل رمز عبور یا کدهای یک‌بارمصرف را ارسال نکن.")
        return

    if state == "order_details":
        if len(value) < 3:
            send(chat_id, "لطفاً کمی بیشتر توضیح بده تا درخواستت ثبت شود.")
            return
        create_order(chat_id, service or "نامشخص", value[:1500])
        return

    if state == "operator_message":
        admin_id = os.getenv("ADMIN_CHAT_ID", "").strip()
        if admin_id:
            try:
                send(admin_id, f"پیام مشتری مدرسینو\nشناسه: {chat_id}\nمتن: {value[:1500]}", keypad=False)
                send(chat_id, "✅ پیام به اپراتور ارسال شد.")
            except Exception:
                send(chat_id, "ارسال پیام انجام نشد؛ لطفاً کمی بعد دوباره تلاش کن.")
        else:
            send(chat_id, "ارتباط مستقیم هنوز فعال نشده است. لطفاً از طریق شماره یا مراجعه حضوری با کافی‌نت تماس بگیر.")
        set_state(chat_id, "")
        return

    send(chat_id, "متوجه نشدم. از دکمه‌های منو استفاده کن یا /start را بفرست.")

def process_update(update):
    if not isinstance(update, dict):
        return
    kind = update.get("type")
    if kind == "NewMessage":
        msg = update.get("new_message") or {}
        chat_id = update.get("chat_id")
        if not chat_id or msg.get("sender_type") == "Bot":
            return
        text_value = msg.get("text", "")
        aux = msg.get("aux_data") or {}
        handle_text(chat_id, text_value, aux.get("button_id"))
    elif kind == "StartedBot":
        chat_id = update.get("chat_id")
        if chat_id:
            handle_text(chat_id, "/start")

def poll_loop():
    if not TOKEN:
        log.warning("Bot polling disabled: RUBIKA_BOT_TOKEN is missing")
        return
    try:
        me = api("getMe")
        log.info("Rubika bot connected: %s", me)
    except Exception:
        log.exception("Rubika getMe failed; polling will still retry")
    while True:
        try:
            with db() as con:
                row = con.execute("SELECT value FROM settings WHERE key='offset_id'").fetchone()
            offset = row["value"] if row else ""
            payload = {"limit": 50}
            if offset:
                payload["offset_id"] = offset
            result = api("getUpdates", payload)
            for update in result.get("updates", []):
                process_update(update)
            next_offset = result.get("next_offset_id")
            if next_offset:
                with db() as con:
                    con.execute("UPDATE settings SET value=? WHERE key='offset_id'", (str(next_offset),))
            time.sleep(1 if result.get("updates") else POLL_SECONDS)
        except Exception:
            log.exception("Polling error")
            time.sleep(5)

def require_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        auth = request.authorization
        if not ADMIN_PASSWORD:
            return Response("Set ADMIN_PASSWORD in environment variables first.", 503)
        if not auth or auth.username != "admin" or auth.password != ADMIN_PASSWORD:
            return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="Modersino Admin"'})
        return fn(*args, **kwargs)
    return wrapper

@app.get("/")
def home():
    return """<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>مدرسینو | سامانه مدیریت</title>
    <style>
    body{font-family:Tahoma,Arial;background:#f3f5f8;margin:0;color:#172033}
    header{background:#172b4d;color:white;padding:22px 5%;font-size:22px;font-weight:bold}
    main{max-width:1000px;margin:28px auto;padding:0 16px}
    .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:14px}
    .card{background:white;border-radius:16px;padding:20px;box-shadow:0 5px 20px #13294b10}
    .num{font-size:30px;font-weight:bold;margin-top:8px;color:#2457a6}
    a{color:#2457a6}
    </style><header>مدرسینو <small> / پنل مدیریت</small></header>
    <main><h2>سامانه مدیریت کافی‌نت</h2><p>نسخه آزمایشی اولیه فعال است.</p>
    <div class="grid">
    <div class="card">وضعیت سرویس<div class="num">آنلاین</div></div>
    <div class="card">مدیریت سفارش‌ها<div class="num"><a href="/admin">ورود به پنل</a></div></div>
    </div></main></html>"""

@app.get("/health")
def health():
    return {"ok": True, "service": "modersino"}

@app.get("/admin")
@require_admin
def admin():
    with db() as con:
        users = con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        total = con.execute("SELECT COUNT(*) n FROM orders").fetchone()["n"]
        pending = con.execute("SELECT COUNT(*) n FROM orders WHERE status='ثبت‌شده'").fetchone()["n"]
        rows = con.execute("SELECT id,chat_id,service,details,status,created_at FROM orders ORDER BY id DESC LIMIT 100").fetchall()
    trs = "".join(
        "<tr>" + "".join(f"<td>{escape(str(row[k]))}</td>" for k in ("id","chat_id","service","details","status","created_at")) + "</tr>"
        for row in rows
    )
    return f"""<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>پنل مدرسینو</title>
    <style>body{{font-family:Tahoma;background:#f4f6fa;padding:18px;color:#172033}}.stats{{display:flex;gap:12px;flex-wrap:wrap}}.box{{background:white;padding:16px;border-radius:12px;min-width:130px}}table{{border-collapse:collapse;width:100%;background:white;margin-top:18px}}td,th{{padding:10px;border-bottom:1px solid #e5e8ef;text-align:right}}.wrap{{overflow:auto}}</style>
    <h2>پنل مدیریت مدرسینو</h2><div class="stats">
    <div class="box">کاربران ثبت‌شده: <b>{users}</b></div><div class="box">کل سفارش‌ها: <b>{total}</b></div><div class="box">در انتظار بررسی: <b>{pending}</b></div></div>
    <h3>آخرین سفارش‌ها</h3><div class="wrap"><table><tr><th>شماره</th><th>شناسه چت</th><th>خدمت</th><th>توضیحات</th><th>وضعیت</th><th>زمان</th></tr>{trs}</table></div></html>"""

# Initialize the database and start one polling thread when the web process imports this module.
init_db()
if TOKEN and os.getenv("DISABLE_BOT_POLLING", "0") != "1":
    threading.Thread(target=poll_loop, daemon=True, name="rubika-poller").start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)
