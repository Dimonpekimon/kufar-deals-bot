# -*- coding: utf-8 -*-
"""Telegram-бот «Выгодные предложения Kufar».

Запуск:  python bot.py
Токен: переменная окружения BOT_TOKEN, файл .env рядом со скриптом,
аргумент `python bot.py 123456:ABC...`, либо бот сам спросит токен в консоли и запомнит его.
Зависимостей нет — только стандартная библиотека Python 3.9+.
"""
import html
import json
import logging
import os
import re
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request

import kufar
from storage import Storage

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Чтобы консоль Windows не падала на кириллице при перенаправленном выводе
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except Exception:
        pass

TOKEN_RE = re.compile(r"\d{5,15}:[A-Za-z0-9_-]{25,}")
TOKEN_FORMAT_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{25,}$")
TOKEN_FILE_NAMES = (".env", ".env.txt", "env.txt", "token.txt", "токен.txt")


def _clean_token(raw):
    """Чистит токен от кавычек, пробелов, невидимых символов и лишнего «BOT_TOKEN=»."""
    if not raw:
        return ""
    s = str(raw).strip().strip("\ufeff")
    for ch in ("\u200b", "\u200c", "\u200d", "\ufeff", "\u00a0"):
        s = s.replace(ch, " ")
    if "=" in s:
        s = s.split("=", 1)[1]
    s = s.strip().strip('"').strip("'").strip("<>").strip()
    s = re.sub(r"\s+", "", s)
    return s


def _extract_token_from_text(text):
    m = TOKEN_RE.search(text or "")
    return m.group(0) if m else ""


def _load_dotenv():
    path = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == "BOT_TOKEN":
                    v = _clean_token(v)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except Exception:
        logging.exception("Не удалось прочитать .env")


_load_dotenv()

TOKEN = _clean_token(os.environ.get("BOT_TOKEN", ""))
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "600"))
SIZE = int(os.environ.get("CATEGORY_SIZE", "200"))
MIN_GROUP = int(os.environ.get("MIN_GROUP", "5"))
DEFAULT_THRESHOLD = float(os.environ.get("DEFAULT_THRESHOLD", "0.30"))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE_DIR, "bot.db"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("kufar-bot")

db = Storage(DB_PATH)
_last_prune = [0.0]


# --------------------------------------------------------------------------- токен
def check_token(token):
    """Проверяет токен через getMe. Возвращает (ok, username, текст_ошибки)."""
    token = _clean_token(token)
    if not token:
        return False, "", "токен пустой"
    if not TOKEN_FORMAT_RE.match(token):
        return False, "", ("токен не похож на настоящий: он должен быть вида "
                           "123456789:AAH... (цифры, двоеточие, ~35 символов букв/цифр/_-). "
                           "Похоже, он скопирован не полностью или с лишними символами")
    url = f"https://api.telegram.org/bot{token}/getMe"
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        if d.get("ok"):
            return True, (d.get("result") or {}).get("username", ""), ""
        return False, "", d.get("description") or "Telegram отклонил токен"
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            desc = json.loads(body).get("description", "")
        except Exception:
            desc = ""
        if e.code == 401:
            return False, "", ("Telegram ответил 401 Unauthorized — токен неверный или отозван. "
                               "Открой @BotFather → /mybots → выбери бота → API Token и скопируй заново")
        if e.code == 404:
            return False, "", ("Telegram ответил 404 — такого бота нет. "
                               "Токен обрезан или в нём опечатка; скопируй его из @BotFather заново")
        return False, "", f"Telegram ответил HTTP {e.code}: {desc or body[:150]}"
    except Exception as e:
        return False, "", f"нет связи с api.telegram.org ({e}). Проверь интернет/VPN и попробуй ещё раз"


def save_token(token):
    """Записывает токен в .env рядом с bot.py, чтобы больше не спрашивать."""
    path = os.path.join(BASE_DIR, ".env")
    try:
        lines = []
        found = False
        if os.path.exists(path):
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                for line in f:
                    if line.strip().startswith("BOT_TOKEN"):
                        lines.append(f"BOT_TOKEN={token}\n")
                        found = True
                    else:
                        lines.append(line if line.endswith("\n") else line + "\n")
        if not found:
            lines.insert(0, f"BOT_TOKEN={token}\n")
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(lines)
        return path
    except Exception as e:
        log.warning("Не смог сохранить .env: %s", e)
        return ""


def resolve_token():
    """Ищет токен: аргумент командной строки → окружение/.env → .env.txt / token.txt."""
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == "--token" and i + 1 < len(args):
            return _clean_token(args[i + 1])
        if ":" in a and a.strip()[:1].isdigit():
            return _clean_token(a)
    if TOKEN:
        return TOKEN
    for name in TOKEN_FILE_NAMES:
        p = os.path.join(BASE_DIR, name)
        if not os.path.exists(p):
            continue
        try:
            with open(p, encoding="utf-8-sig", errors="replace") as f:
                t = _extract_token_from_text(f.read())
            if t:
                if name != ".env":
                    log.info("Токен найден в файле %s", name)
                return t
        except Exception:
            continue
    return ""


NO_TOKEN_HELP = (
    "Токен бота не задан.\n"
    "1. Открой в Telegram @BotFather → /newbot (или /mybots → выбери бота → API Token).\n"
    "2. Скопируй токен вида 123456789:AAH... и вставь его в файл .env рядом с bot.py:\n"
    "   BOT_TOKEN=123456789:AAH...\n"
    "3. Запусти python bot.py снова."
)


# --------------------------------------------------------------------------- Telegram API
def tg(method, payload=None, timeout=40):
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN не задан")
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        log.warning("TG %s -> HTTP %s: %s", method, e.code, body[:300])
        return {"ok": False, "error": body}


def send_message(chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return tg("sendMessage", payload)


def send_photo(chat_id, photo, caption, reply_markup=None):
    payload = {"chat_id": chat_id, "photo": photo, "caption": caption, "parse_mode": "HTML"}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return tg("sendPhoto", payload, timeout=25)


# --------------------------------------------------------------------------- клавиатуры
def kb_categories(user_id, prefix="t"):
    sub_ids = {s["cat_id"] for s in db.subs(user_id)}
    items = list(kufar.CATEGORIES.items())
    rows = []
    for i in range(0, len(items), 2):
        row = []
        for cid, (name, emoji) in items[i:i + 2]:
            if prefix == "t":
                mark = "✅ " if cid in sub_ids else ""
                text = f"{mark}{emoji} {name}"
            else:
                text = f"{emoji} {name}"
            row.append({"text": text[:60], "callback_data": f"{prefix}:{cid}"})
        rows.append(row)
    if prefix == "t":
        rows.append([{"text": "🔕 Отключить все категории", "callback_data": "stopall"}])
    return {"inline_keyboard": rows}


def url_kb(url):
    return {"inline_keyboard": [[{"text": "🔗 Открыть на Kufar", "url": url}]]}


# --------------------------------------------------------------------------- текст сообщений
def deal_caption(d):
    title = html.escape((d["title"] or "Без названия")[:140])
    disc = int(round(d["discount"] * 100))
    lines = [
        f"🔥 <b>−{disc}% к медиане</b>",
        f'<a href="{html.escape(d["url"])}">{title}</a>',
        "",
    ]
    price = f"💰 <b>{kufar.fmt_price(d['price_byn'])}</b>"
    if d["price_usd"] > 0:
        price += f" ≈ ${d['price_usd']:,.0f}"
    price += f" · медиана {kufar.fmt_price(d['median'])}"
    lines.append(price)
    lines.append(f"📊 Похожих объявлений в выборке: {d['group_size']}")
    meta = []
    place = d["area"] or d["region"]
    if place:
        meta.append("📍 " + html.escape(place))
    if d["list_time"]:
        meta.append("🕒 " + kufar.fmt_time(d["list_time"]))
    if meta:
        lines.append(" · ".join(meta))
    if d["company"]:
        seller = f" · {html.escape(d['seller'][:40])}" if d["seller"] else ""
        lines.append(f"🏢 Компания{seller}")
    return "\n".join(lines)


def send_deal(chat_id, d):
    caption = deal_caption(d)
    markup = url_kb(d["url"])
    if d.get("image"):
        res = send_photo(chat_id, d["image"], caption, markup)
        if res.get("ok"):
            return True
    res = send_message(chat_id, caption, markup)
    return bool(res.get("ok"))


WELCOME = (
    "👋 <b>Привет! Я ищу выгодные предложения на Kufar.</b>\n\n"
    "Как я работаю: каждые {mins} мин смотрю свежие объявления в выбранных категориях, "
    "сравниваю цену с медианой по похожим товарам и присылаю те, что дешевле рынка "
    "на {pct}% и больше.\n\n"
    "Выбери категории — начну следить (нажми, чтобы включить/выключить):"
)

HELP = (
    "<b>Команды</b>\n"
    "/start — выбрать категории\n"
    "/my — мои подписки\n"
    "/top — топ выгодных прямо сейчас\n"
    "/threshold 25 — порог скидки в % (сейчас {pct}%)\n"
    "/pause — пауза уведомлений\n"
    "/resume — возобновить\n"
    "/stop — отключить все категории\n\n"
    "⚠️ Я не гарантирую, что объявление честное: бот — это фильтр, "
    "который экономит время. Перед покупкой проверяй продавца и товар."
)


# --------------------------------------------------------------------------- рассылка
def run_cycle():
    subs = db.active_subs()
    if not subs:
        return
    by_cat = {}
    for s in subs:
        by_cat.setdefault(s["cat_id"], []).append(s)

    for cat_id, cat_subs in by_cat.items():
        try:
            raw = kufar.fetch_ads(cat_id, size=SIZE)
        except Exception as e:
            log.warning("Kufar cat=%s ошибка: %s", cat_id, e)
            continue
        ads = [kufar.normalize(a, cat_id) for a in raw]
        if not ads:
            continue
        deals = kufar.find_deals(ads, min_group=MIN_GROUP)
        seen = db.seen_ids([a["ad_id"] for a in ads])
        now = int(time.time())
        sent_count = 0

        for d in deals:
            if d["ad_id"] in seen:
                continue
            for s in cat_subs:
                if s["paused"]:
                    continue
                if d["discount"] < (s["threshold"] or DEFAULT_THRESHOLD):
                    continue
                # не присылаем объявления, которые были опубликованы до подписки
                if d["list_time"] and d["list_time"] < s["created_at"] - 600:
                    continue
                if db.was_sent(s["user_id"], d["ad_id"]):
                    continue
                if send_deal(s["chat_id"], d):
                    db.mark_sent(s["user_id"], d["ad_id"])
                    sent_count += 1
                    time.sleep(0.07)

        db.mark_seen([(a["ad_id"], now) for a in ads])
        log.info("cat=%s ads=%d deals=%d sent=%d", cat_id, len(ads), len(deals), sent_count)
        time.sleep(0.8)

    if time.time() - _last_prune[0] > 3600:
        db.prune(14)
        _last_prune[0] = time.time()


def worker_loop():
    log.info("Воркер запущен, интервал %s сек", POLL_SECONDS)
    while True:
        try:
            run_cycle()
        except Exception:
            log.error("Ошибка цикла:\n%s", traceback.format_exc())
        time.sleep(POLL_SECONDS)


def send_top(chat_id, cat_id):
    try:
        raw = kufar.fetch_ads(cat_id, size=SIZE)
        ads = [kufar.normalize(a, cat_id) for a in raw]
        deals = kufar.find_deals(ads, min_group=MIN_GROUP, min_discount=0.10)
    except Exception as e:
        send_message(chat_id, f"⚠️ Не смог получить данные Kufar: {html.escape(str(e))}")
        return
    name = kufar.CATEGORIES.get(cat_id, ("Категория", ""))[0]
    if not deals:
        send_message(chat_id, f"🤷 Сейчас в «{html.escape(name)}» явных выгод не видно. Попробуй позже или другую категорию.")
        return
    top = deals[:5]
    send_message(chat_id, f"🔎 <b>Топ выгод в «{html.escape(name)}»</b> (из {len(ads)} свежих объявлений)")
    for d in top:
        send_deal(chat_id, d)
        time.sleep(0.1)


# --------------------------------------------------------------------------- обработка апдейтов
def handle_message(msg):
    chat = msg.get("chat") or {}
    user = msg.get("from") or {}
    chat_id = chat.get("id")
    user_id = user.get("id")
    if not chat_id or not user_id:
        return
    db.ensure_user(user_id, chat_id, DEFAULT_THRESHOLD)
    text = (msg.get("text") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""

    if cmd in ("/start", "/help", "/categories"):
        welcome = WELCOME.format(mins=max(1, POLL_SECONDS // 60), pct=int(DEFAULT_THRESHOLD * 100))
        send_message(chat_id, welcome, kb_categories(user_id))
        if cmd == "/help":
            send_message(chat_id, HELP.format(pct=int(DEFAULT_THRESHOLD * 100)))
        return

    if cmd == "/my":
        subs = db.subs(user_id)
        u = db.get_user(user_id) or {}
        if not subs:
            send_message(chat_id, "Пока нет подписок. /start — выбрать категории.")
            return
        lines = ["<b>Твои подписки:</b>"]
        for s in subs:
            name, emoji = kufar.CATEGORIES.get(s["cat_id"], (str(s["cat_id"]), "•"))
            lines.append(f"{emoji} {html.escape(name)} — от −{int(round(s['threshold'] * 100))}%")
        if u.get("paused"):
            lines.append("\n⏸ Уведомления на паузе (/resume — включить).")
        send_message(chat_id, "\n".join(lines), kb_categories(user_id))
        return

    if cmd == "/top":
        send_message(chat_id, "Выбери категорию — покажу топ выгод прямо сейчас:", kb_categories(user_id, prefix="top"))
        return

    if cmd == "/threshold":
        parts = text.split()
        if len(parts) < 2:
            u = db.get_user(user_id) or {}
            send_message(chat_id, f"Сейчас порог: −{int(round((u.get('threshold') or DEFAULT_THRESHOLD) * 100))}%.\n"
                                  "Чтобы изменить: <code>/threshold 25</code> (присылать при скидке от 25%).")
            return
        try:
            val = float(parts[1].replace("%", "").replace(",", "."))
        except ValueError:
            send_message(chat_id, "Не понял число. Пример: <code>/threshold 25</code>")
            return
        if val >= 1:
            val = val / 100.0
        val = max(0.05, min(0.85, val))
        db.set_threshold(user_id, val)
        send_message(chat_id, f"✅ Порог обновлён: присылаю объявления дешевле медианы на {int(round(val * 100))}% и больше.")
        return

    if cmd == "/pause":
        db.set_paused(user_id, True)
        send_message(chat_id, "⏸ Уведомления на паузе. /resume — включить обратно.")
        return

    if cmd == "/resume":
        db.set_paused(user_id, False)
        send_message(chat_id, "▶️ Уведомления снова включены.")
        return

    if cmd == "/stop":
        db.remove_all_subs(user_id)
        send_message(chat_id, "🔕 Все категории отключены. /start — включить заново.")
        return

    if text:
        send_message(chat_id, "Не знаю такую команду 🤔 Нажми /start, чтобы выбрать категории, или /help.")


def handle_callback(cb):
    data = cb.get("data") or ""
    user = cb.get("from") or {}
    msg = cb.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    user_id = user.get("id")
    if not chat_id or not user_id:
        return
    db.ensure_user(user_id, chat_id, DEFAULT_THRESHOLD)

    if data.startswith("t:"):
        cat_id = int(data.split(":", 1)[1])
        name, emoji = kufar.CATEGORIES.get(cat_id, (str(cat_id), "•"))
        if any(s["cat_id"] == cat_id for s in db.subs(user_id)):
            db.remove_sub(user_id, cat_id)
            tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": f"Отписался: {name}"})
        else:
            u = db.get_user(user_id) or {}
            db.add_sub(user_id, cat_id, u.get("threshold") or DEFAULT_THRESHOLD)
            tg("answerCallbackQuery", {"callback_query_id": cb["id"],
                                       "text": f"Подписался: {name}. Пришлю, когда появится выгода."})
        tg("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": msg.get("message_id"),
                                      "reply_markup": kb_categories(user_id)})
        return

    if data == "stopall":
        db.remove_all_subs(user_id)
        tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Все категории отключены"})
        tg("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": msg.get("message_id"),
                                      "reply_markup": kb_categories(user_id)})
        return

    if data.startswith("top:"):
        cat_id = int(data.split(":", 1)[1])
        tg("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Ищу выгоды…"})
        threading.Thread(target=send_top, args=(chat_id, cat_id), daemon=True).start()
        return

    tg("answerCallbackQuery", {"callback_query_id": cb["id"]})


def handle_update(upd):
    if "message" in upd:
        handle_message(upd["message"])
    elif "callback_query" in upd:
        handle_callback(upd["callback_query"])


def _ask_token():
    """Спрашивает токен в консоли. Возвращает очищенную строку или ''."""
    print("Вставь токен от @BotFather (вид: 123456789:AAH...) и нажми Enter.")
    print("Можно вставить строку целиком, например BOT_TOKEN=123456789:AAH... — я разберусь.\n")
    try:
        raw = input("> ")
    except (EOFError, KeyboardInterrupt):
        print("\nОтменено.")
        return ""
    token = _clean_token(raw)
    if not token:
        print("Пусто — токен не распознан.\n")
    return token


def main():
    global TOKEN
    token = resolve_token()
    try:
        interactive = bool(sys.stdin and sys.stdin.isatty())
    except Exception:
        interactive = False

    while True:
        if token:
            ok, username, err = check_token(token)
            if ok:
                TOKEN = token
                saved = save_token(token)
                print(f"✅ Токен принят: @{username}")
                if saved:
                    print(f"   Сохранил в {saved} — при следующем запуске вводить не придётся.")
                log.info("Бот запущен: @%s", username)
                break
            print(f"❌ Токен не принят: {err}\n")
            token = ""
            if not interactive:
                return 1
        elif not interactive:
            print(NO_TOKEN_HELP)
            return 1

        if not interactive:
            return 1
        token = _ask_token()
        if not token and not interactive:
            return 1

    threading.Thread(target=worker_loop, daemon=True).start()

    offset = 0
    while True:
        try:
            res = tg("getUpdates", {"offset": offset, "timeout": 25,
                                    "allowed_updates": ["message", "callback_query"]}, timeout=45)
            updates = res.get("result") or []
        except Exception as e:
            log.warning("getUpdates: %s", e)
            time.sleep(3)
            continue
        for upd in updates:
            offset = upd["update_id"] + 1
            try:
                handle_update(upd)
            except Exception:
                log.error("Ошибка обработки апдейта:\n%s", traceback.format_exc())


if __name__ == "__main__":
    sys.exit(main() or 0)
