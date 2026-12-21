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
SEARCH_SIZE = int(os.environ.get("SEARCH_SIZE", "100"))
FIND_TOP = int(os.environ.get("FIND_TOP", "5"))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE_DIR, "bot.db"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("kufar-bot")

db = Storage(DB_PATH)
_last_prune = [0.0]
PENDING = {}       # user_id -> {"cat": id, "field": "th"|"pr"|"kw"|"ex"|"find", "ts": float}
PENDING_TTL = 900  # 15 минут на ввод значения
LAST_QUERY = {}    # user_id -> последний поисковый запрос (для кнопки «Обновить»)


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


def edit_message(chat_id, message_id, text, reply_markup=None):
    """Редактирует сообщение; если нельзя — шлёт новое."""
    if not message_id:
        return send_message(chat_id, text, reply_markup)
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text,
               "parse_mode": "HTML", "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    res = tg("editMessageText", payload)
    if not res.get("ok") and "not modified" not in str(res.get("error", "")):
        return send_message(chat_id, text, reply_markup)
    return res


# --------------------------------------------------------------------------- форматирование
def url_kb(url):
    return {"inline_keyboard": [[{"text": "🔗 Открыть на Kufar", "url": url}]]}


def _short(s, n=58):
    return s if len(s) <= n else s[: n - 1] + "…"


def price_short(sub):
    lo, hi = sub.get("price_min"), sub.get("price_max")
    if lo is not None and hi is not None:
        return f"{lo:.0f}–{hi:.0f}"
    if lo is not None:
        return f"от {lo:.0f}"
    if hi is not None:
        return f"до {hi:.0f}"
    return "любая"


def price_text(sub):
    p = price_short(sub)
    return "любая" if p == "любая" else p + " BYN"


def thr_text(sub):
    return f"−{int(round((sub.get('threshold') or DEFAULT_THRESHOLD) * 100))}%"


# --------------------------------------------------------------------------- клавиатуры
def kb_main():
    keys = kufar.GROUP_ORDER
    rows = []
    for i in range(0, len(keys), 2):
        rows.append([{"text": kufar.GROUPS[k][0], "callback_data": f"g:{k}"} for k in keys[i:i + 2]])
    rows.append([{"text": "🔎 Поиск по словам", "callback_data": "find"},
                 {"text": "🔥 Топ выгод", "callback_data": "topmenu"}])
    rows.append([{"text": "📋 Мои подписки", "callback_data": "my"},
                 {"text": "ℹ️ О боте и командах", "callback_data": "about"}])
    return {"inline_keyboard": rows}


def kb_title():
    """Кнопки титульного экрана (/start)."""
    return {"inline_keyboard": [
        [{"text": "📂 Категории и подписки", "callback_data": "menu"}],
        [{"text": "🔎 Поиск по словам", "callback_data": "find"},
         {"text": "🔥 Топ выгод", "callback_data": "topmenu"}],
        [{"text": "📋 Мои подписки", "callback_data": "my"},
         {"text": "❓ Все команды", "callback_data": "help"}],
    ]}


def kb_find(query):
    """Кнопки под результатами поиска по словам."""
    rows = []
    if query:
        rows.append([{"text": "🔗 Все результаты на Kufar", "url": kufar.search_url(query)}])
    rows.append([{"text": "🔁 Обновить", "callback_data": "frepeat"},
                 {"text": "🔎 Другой запрос", "callback_data": "find"}])
    return {"inline_keyboard": rows}


def kb_groups_top():
    keys = kufar.GROUP_ORDER
    rows = []
    for i in range(0, len(keys), 2):
        rows.append([{"text": kufar.GROUPS[k][0], "callback_data": f"tg:{k}"} for k in keys[i:i + 2]])
    rows.append([{"text": "⬅️ В меню", "callback_data": "menu"}])
    return {"inline_keyboard": rows}


def kb_group(user_id, key, mode="subs"):
    """Категории одного раздела. mode='subs' — переключатели подписки, mode='top' — выбор для топа."""
    _, ids = kufar.GROUPS[key]
    sub_ids = {s["cat_id"] for s in db.subs(user_id)} if mode == "subs" else set()
    rows = []
    for i in range(0, len(ids), 2):
        row = []
        for cid in ids[i:i + 2]:
            name, emoji = kufar.CATEGORIES[cid]
            if mode == "subs":
                mark = "✅ " if cid in sub_ids else ""
                row.append({"text": _short(f"{mark}{emoji} {name}"), "callback_data": f"t:{cid}"})
            else:
                row.append({"text": _short(f"{emoji} {name}"), "callback_data": f"top:{cid}"})
        rows.append(row)
    if mode == "subs":
        for cid in ids:
            if cid in sub_ids:
                name, emoji = kufar.CATEGORIES[cid]
                rows.append([{"text": _short(f"⚙️ Настроить: {emoji} {name}"), "callback_data": f"s:{cid}"}])
        rows.append([{"text": "⬅️ В меню", "callback_data": "menu"}])
    else:
        rows.append([{"text": "⬅️ Назад", "callback_data": "topmenu"}])
    return {"inline_keyboard": rows}


def kb_settings(sub, cat):
    reg = sub.get("region") or 0
    comp = "скрывать" if sub.get("exclude_company") else "показывать"
    rows = [
        [{"text": f"🎯 Порог: {thr_text(sub)}", "callback_data": f"th:{cat}"},
         {"text": f"💵 Цена: {price_short(sub)}", "callback_data": f"pr:{cat}"}],
        [{"text": _short(f"📍 {kufar.REGIONS.get(reg, 'Регион')}"), "callback_data": f"rg:{cat}"},
         {"text": f"🏢 Компании: {comp}", "callback_data": f"co:{cat}"}],
        [{"text": "➕ Обязательные слова", "callback_data": f"kw:{cat}"},
         {"text": "🚫 Стоп-слова", "callback_data": f"ex:{cat}"}],
        [{"text": "🔄 Сбросить настройки", "callback_data": f"rs:{cat}"},
         {"text": "⬅️ Назад", "callback_data": f"g:{kufar.CAT_GROUP.get(cat, 'tech')}"}],
    ]
    return {"inline_keyboard": rows}


def kb_region(cat, current):
    codes = kufar.REGION_ORDER
    rows = []
    for i in range(0, len(codes), 2):
        row = []
        for code in codes[i:i + 2]:
            mark = "✅ " if code == current else ""
            row.append({"text": mark + kufar.REGIONS[code], "callback_data": f"rgset:{cat}:{code}"})
        rows.append(row)
    rows.append([{"text": "⬅️ Назад", "callback_data": f"s:{cat}"}])
    return {"inline_keyboard": rows}


# --------------------------------------------------------------------------- тексты
TITLE_TEXT = (
    "🎯 <b>Kufar Deals Bot</b>\n"
    "<i>Охотник за выгодными предложениями на Kufar.by</i>\n\n"
    "Я слежу за свежими объявлениями, сравниваю цену с медианой по похожим товарам "
    "и присылаю то, что продают заметно дешевле рынка.\n\n"
    "<b>Что умею</b>\n"
    "• 📂 142 категории в 13 разделах — подписка в один тап\n"
    "• 🔎 Поиск выгод по словам: просто напиши <code>gtx 1050 ti</code> или <code>iphone 13</code>\n"
    "• ⚙️ Свои настройки у каждой категории: порог, цена, регион, компании, слова\n"
    "• 🚫 Отсекаю мусор: «куплю», «на запчасти», «в кредит», реплики и услуги\n"
    "• ⏱ Проверяю объявления каждые {mins} мин\n\n"
    "<b>Команды</b>\n"
    "/start — этот экран\n"
    "/menu — категории и подписки\n"
    "/find gtx 1050 ti — поиск выгод по словам\n"
    "/top — топ выгод прямо сейчас\n"
    "/my — мои подписки и настройки\n"
    "/threshold 25 — общий порог скидки (сейчас −{pct}%)\n"
    "/pause · /resume — пауза и возобновление\n"
    "/stop — отключить все категории\n"
    "/help — справка\n\n"
    "👇 Выбери, что дальше, или просто напиши, что ищешь."
)

MENU_TEXT = (
    "👋 <b>Категории и подписки</b>\n\n"
    "Выбери раздел — внутри кнопки категорий: жми на категорию, чтобы включить или выключить слежку "
    "(✅ — уже слежу), и на ⚙️ под списком, чтобы настроить категорию под себя.\n\n"
    "Каждые {mins} мин сравниваю цены со свежими объявлениями и присылаю то, что дешевле рынка.\n"
    "🔎 Хочешь найти что-то конкретное — жми «Поиск по словам» или просто напиши, например: "
    "<code>gtx 1050 ti</code>."
)

FIND_PROMPT = (
    "🔎 <b>Поиск выгод по словам</b>\n\n"
    "Напиши, что ищешь, — например: <code>gtx 1050 ti</code>, <code>iphone 13</code>, "
    "<code>playstation 5</code>, <code>диван угловой</code>.\n"
    "Найду свежие объявления, посчитаю медиану по похожим и покажу то, что дешевле рынка.\n\n"
    "/cancel — отмена"
)

GROUP_TEXT = (
    "{title}\n\n"
    "✅ — уже слежу. Жми на категорию, чтобы включить или выключить.\n"
    "⚙️ под списком — тонкая настройка: порог, цена, регион, компании, слова."
)

GROUP_TOP_TEXT = "{title}\n\nВыбери категорию — покажу топ выгод прямо сейчас:"

HELP = (
    "<b>Команды</b>\n"
    "/start — титульный экран и меню\n"
    "/menu — категории и подписки\n"
    "/find gtx 1050 ti — поиск выгод по словам (или просто напиши фразу)\n"
    "/top — топ выгод прямо сейчас\n"
    "/my — мои подписки\n"
    "/threshold 25 — общий порог скидки для всех категорий (сейчас {pct}%)\n"
    "/pause — пауза уведомлений\n"
    "/resume — возобновить\n"
    "/stop — отключить все категории\n"
    "/cancel — отменить ввод\n\n"
    "<b>Поиск по словам</b>\n"
    "Напиши в чат что угодно — например <code>gtx 1050 ti</code> или <code>диван угловой</code>. "
    "Найду свежие объявления, посчитаю медиану по похожим товарам и покажу то, что дешевле рынка. "
    "Работают и запросы про аксессуары: <code>чехол iphone 13</code>, <code>игры nintendo switch</code>.\n\n"
    "<b>Тонкая настройка</b> — своя у каждой категории: /start → Категории и подписки → раздел → ⚙️ под списком:\n"
    "🎯 порог скидки · 💵 диапазон цен · 📍 регион (медиана считается по нему) · "
    "🏢 скрыть компании · ➕ обязательные слова · 🚫 стоп-слова.\n\n"
    "⚠️ Я не гарантирую, что объявление честное: бот — это фильтр, который экономит время. "
    "Перед покупкой проверяй продавца и товар."
)


def title_text(user_id):
    u = db.get_user(user_id) or {}
    return TITLE_TEXT.format(mins=max(1, POLL_SECONDS // 60),
                             pct=int(round((u.get("threshold") or DEFAULT_THRESHOLD) * 100)))


def settings_text(sub, cat):
    name, emoji = kufar.CATEGORIES.get(cat, (str(cat), "•"))
    inc = sub.get("include_words") or ""
    exc = sub.get("exclude_words") or ""
    return (
        f"⚙️ <b>{emoji} {html.escape(name)}</b>\n\n"
        f"🎯 Порог скидки: <b>{thr_text(sub)}</b> от медианы\n"
        f"💵 Цена: <b>{price_text(sub)}</b>\n"
        f"📍 Регион: <b>{kufar.REGIONS.get(sub.get('region') or 0, 'Вся Беларусь')}</b>\n"
        f"🏢 Компании: <b>{'скрывать' if sub.get('exclude_company') else 'показывать'}</b>\n"
        f"➕ Обязательные слова: <b>{html.escape(inc.replace(',', ', ')) if inc else '—'}</b>\n"
        f"🚫 Стоп-слова: <b>{html.escape(exc.replace(',', ', ')) if exc else '—'}</b>\n\n"
        "Меняй кнопками ниже. Медиана считается по объявлениям из выбранного региона."
    )


def my_text(user_id):
    subs = db.subs(user_id)
    u = db.get_user(user_id) or {}
    if not subs:
        return "📋 Подписок пока нет.\nНажми /start и выбери категории в меню."
    lines = ["📋 <b>Мои подписки</b>", ""]
    for s in subs:
        name, emoji = kufar.CATEGORIES.get(s["cat_id"], (str(s["cat_id"]), "•"))
        bits = [f"от {thr_text(s)}"]
        if s.get("region"):
            bits.append(kufar.REGIONS.get(s["region"], ""))
        if s.get("price_min") is not None or s.get("price_max") is not None:
            bits.append(price_text(s))
        if s.get("exclude_company"):
            bits.append("без компаний")
        if s.get("include_words"):
            bits.append("+" + s["include_words"].replace(",", ", +"))
        if s.get("exclude_words"):
            bits.append("−" + s["exclude_words"].replace(",", ", −"))
        lines.append(f"{emoji} <b>{html.escape(name)}</b> — " + html.escape(" · ".join(b for b in bits if b)))
    if u.get("paused"):
        lines.append("\n⏸ Уведомления на паузе (/resume — включить).")
    lines.append("\n⚙️ Тонкая настройка: /start → раздел → кнопка ⚙️ под списком категорий.")
    return "\n".join(lines)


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
    stat = f"📊 Похожих объявлений в выборке: {d['group_size']}"
    if d.get("savings"):
        stat += f" · экономия ≈ {kufar.fmt_price(d['savings'])}"
    lines.append(stat)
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


# --------------------------------------------------------------------------- поиск по словам
def _clean_query(text):
    q = re.sub(r"\s+", " ", (text or "").strip())
    q = q.strip(".,;:!?\"'«»")
    return q[:60].strip()


def send_find(chat_id, user_id, query):
    """Поиск выгод по ключевым словам: «gtx 1050 ti», «диван угловой» и т.п."""
    query = _clean_query(query)
    if len(query) < 2:
        send_message(chat_id, FIND_PROMPT)
        return
    LAST_QUERY[user_id] = query
    q_html = html.escape(query)
    res = send_message(chat_id, f"🔎 Ищу выгоды по запросу «{q_html}»…")
    mid = ((res or {}).get("result") or {}).get("message_id")
    try:
        raw = kufar.search_ads(query, size=SEARCH_SIZE)
    except Exception as e:
        edit_message(chat_id, mid, f"⚠️ Не смог получить данные Kufar: {html.escape(str(e))}")
        return

    ads = [kufar.normalize(a, kufar.ad_category(a, 0)) for a in raw]
    deals, st = kufar.find_query_deals(ads, query=query, min_group=MIN_GROUP)
    markup = kb_find(query)

    if not st["total"]:
        edit_message(chat_id, mid,
                     f"🤷 По запросу «{q_html}» на Kufar ничего не нашлось.\n"
                     "Попробуй короче или иначе: <code>gtx 1050</code>, <code>iphone 13</code>.\n"
                     "Меню категорий — /start.", markup)
        return

    lines = [f"🔎 <b>«{q_html}»</b>",
             f"Найдено объявлений: <b>{st['total']}</b> · выгоднее медианы: <b>{len(deals)}</b>"]
    groups = st.get("groups") or []
    if len(groups) == 1:
        g = groups[0]
        lines.append(f"Медиана: <b>{kufar.fmt_price(g['median'])}</b> · "
                     f"{html.escape(g['name'])}, похожих {g['n']}")
    elif groups:
        parts = [f"{html.escape(g['name'])} — <b>{kufar.fmt_price(g['median'])}</b>" for g in groups[:3]]
        lines.append("Медианы: " + " · ".join(parts))

    if deals:
        lines.append("")
        lines.append("⚠️ Проверяй продавца и товар: слишком низкая цена часто = реплика или неисправность.")
        edit_message(chat_id, mid, "\n".join(lines), markup)
        for d in deals[:FIND_TOP]:
            send_deal(chat_id, d)
            time.sleep(0.08)
        return

    cheap = st.get("cheapest") or []
    lines.append("")
    lines.append("Явных выгод (дешевле медианы на 10%+) сейчас нет. Самые дешёвые из найденных:")
    for a in cheap:
        lines.append(f"• <b>{kufar.fmt_price(a['price_byn'])}</b> — "
                     f'<a href="{html.escape(a["url"])}">{html.escape(_short(a["title"], 58))}</a>')
    edit_message(chat_id, mid, "\n".join(lines), markup)


# --------------------------------------------------------------------------- разбор пользовательского ввода
def parse_pct(text):
    m = re.search(r"\d+(?:[.,]\d+)?", (text or "").replace("%", " "))
    if not m:
        return None
    try:
        v = float(m.group(0).replace(",", "."))
    except ValueError:
        return None
    if v >= 1:
        v /= 100.0
    if v < 0.05 or v > 0.85:
        return None
    return round(v, 3)


def parse_price(text):
    """'1500-2500' / 'от 1000' / 'до 500' / 'любая' -> (lo, hi) или None при ошибке."""
    t = (text or "").lower().strip()
    t = re.sub(r"(byn|руб\.?|р\.?|бел\.?руб\.?)", " ", t).strip()
    if t in ("-", "любая", "любую", "любой", "нет", "сброс", "0", "без ограничений", "очистить"):
        return (None, None)
    nums = [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", t)]
    if not nums:
        return None
    if len(nums) >= 2:
        lo, hi = min(nums[0], nums[1]), max(nums[0], nums[1])
    elif t.startswith(("от", ">", "≥")):
        lo, hi = nums[0], None
    elif t.startswith(("до", "<", "≤", "не более", "max")):
        lo, hi = None, nums[0]
    elif t.endswith("-"):
        lo, hi = nums[0], None
    elif t.startswith("-"):
        lo, hi = None, nums[0]
    else:
        lo, hi = None, nums[0]  # одно число = максимальная цена
    if lo is not None and lo <= 0:
        lo = None
    if hi is not None and hi <= 0:
        return (None, None)
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
    return (lo, hi)


def parse_words(text):
    t = (text or "").strip().lower()
    if t in ("-", "нет", "очистить", "сброс"):
        return []
    out = []
    for part in re.split(r"[,;\n]+", t):
        p = part.strip().strip('"').strip("'")
        if not p or p in ("-", "нет"):
            continue
        p = p[:40]
        if p not in out:
            out.append(p)
    return out[:8]


def apply_pending(user_id, chat_id, p, text):
    cat, field = p["cat"], p["field"]
    PENDING.pop(user_id, None)
    if field == "find":
        threading.Thread(target=send_find, args=(chat_id, user_id, text), daemon=True).start()
        return
    sub = db.get_sub(user_id, cat)
    if not sub:
        send_message(chat_id, "Подписка на эту категорию не найдена — включи её заново в /start.")
        return
    name, emoji = kufar.CATEGORIES.get(cat, (str(cat), "•"))
    t = (text or "").strip()

    if field == "th":
        val = parse_pct(t)
        if val is None:
            PENDING[user_id] = {"cat": cat, "field": field, "ts": time.time()}
            send_message(chat_id, "Не понял 🤔 Пришли число от 5 до 85, например <code>25</code>.\n/cancel — отмена")
            return
        db.update_sub(user_id, cat, threshold=val)
        ok_msg = f"✅ Порог для «{html.escape(name)}»: {thr_text(db.get_sub(user_id, cat))}"

    elif field == "pr":
        parsed = parse_price(t)
        if parsed is None:
            PENDING[user_id] = {"cat": cat, "field": field, "ts": time.time()}
            send_message(chat_id, "Не понял 🤔 Примеры: <code>1500-2500</code>, <code>от 1000</code>, "
                                  "<code>до 500</code>, <code>любая</code>.\n/cancel — отмена")
            return
        db.update_sub(user_id, cat, price_min=parsed[0], price_max=parsed[1])
        ok_msg = f"✅ Цена для «{html.escape(name)}»: {price_text(db.get_sub(user_id, cat))}"

    else:  # kw / ex
        words = parse_words(t)
        if field == "kw":
            db.update_sub(user_id, cat, include_words=",".join(words))
            ok_msg = f"✅ Обязательные слова для «{html.escape(name)}»: {html.escape(', '.join(words)) if words else '—'}"
        else:
            db.update_sub(user_id, cat, exclude_words=",".join(words))
            ok_msg = f"✅ Стоп-слова для «{html.escape(name)}»: {html.escape(', '.join(words)) if words else '—'}"

    sub = db.get_sub(user_id, cat)
    send_message(chat_id, ok_msg)
    send_message(chat_id, settings_text(sub, cat), kb_settings(sub, cat))


# --------------------------------------------------------------------------- фильтры и рассылка
def _passes_filters(d, s):
    """Фильтры объявления под настройки подписки (без порога и времени)."""
    if s.get("price_min") is not None and d["price_byn"] < s["price_min"]:
        return False
    if s.get("price_max") is not None and d["price_byn"] > s["price_max"]:
        return False
    if s.get("exclude_company") and d["company"]:
        return False
    title = (d["title"] or "").lower()
    inc = [w for w in (s.get("include_words") or "").split(",") if w]
    if inc and not any(w in title for w in inc):
        return False
    exc = [w for w in (s.get("exclude_words") or "").split(",") if w]
    if exc and any(w in title for w in exc):
        return False
    return True


def _match_sub(d, s):
    if s.get("paused"):
        return False
    if d["discount"] < (s.get("threshold") or DEFAULT_THRESHOLD):
        return False
    # не присылаем объявления, которые были опубликованы до подписки
    if d["list_time"] and s.get("created_at") and d["list_time"] < s["created_at"] - 600:
        return False
    return _passes_filters(d, s)


def run_cycle():
    subs = db.active_subs()
    if not subs:
        return
    # группируем подписки по (категория, регион): медиана считается по своему региону
    scopes = {}
    for s in subs:
        scopes.setdefault((s["cat_id"], s.get("region") or 0), []).append(s)

    for (cat_id, reg), scope_subs in scopes.items():
        scope = f"{cat_id}:{reg}"
        try:
            raw = kufar.fetch_ads(cat_id, size=SIZE, region=reg or None)
        except Exception as e:
            log.warning("Kufar cat=%s reg=%s ошибка: %s", cat_id, reg, e)
            continue
        ads = [kufar.normalize(a, cat_id) for a in raw]
        if not ads:
            continue
        deals = kufar.find_deals(ads, min_group=MIN_GROUP)
        seen = db.seen_ids([a["ad_id"] for a in ads], scope)
        now = int(time.time())
        sent_count = 0

        for d in deals:
            if d["ad_id"] in seen:
                continue
            for s in scope_subs:
                if not _match_sub(d, s):
                    continue
                if db.was_sent(s["user_id"], d["ad_id"]):
                    continue
                if send_deal(s["chat_id"], d):
                    db.mark_sent(s["user_id"], d["ad_id"])
                    sent_count += 1
                    time.sleep(0.07)

        db.mark_seen([(a["ad_id"], scope, now) for a in ads])
        log.info("cat=%s reg=%s ads=%d deals=%d sent=%d", cat_id, reg, len(ads), len(deals), sent_count)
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


def send_top(chat_id, user_id, cat_id):
    sub = db.get_sub(user_id, cat_id)
    reg = (sub or {}).get("region") or 0
    name = kufar.CATEGORIES.get(cat_id, ("Категория", ""))[0]
    try:
        raw = kufar.fetch_ads(cat_id, size=SIZE, region=reg or None)
        ads = [kufar.normalize(a, cat_id) for a in raw]
        deals = kufar.find_deals(ads, min_group=MIN_GROUP, min_discount=0.10)
    except Exception as e:
        send_message(chat_id, f"⚠️ Не смог получить данные Kufar: {html.escape(str(e))}")
        return
    if sub:
        deals = [d for d in deals if _passes_filters(d, sub)]
    if not deals:
        send_message(chat_id, f"🤷 Сейчас в «{html.escape(name)}» явных выгод не видно. "
                              "Попробуй позже или другую категорию.")
        return
    where = f" · {kufar.REGIONS.get(reg)}" if reg else ""
    send_message(chat_id, f"🔎 <b>Топ выгод: «{html.escape(name)}»{html.escape(where)}</b>\n"
                          f"Из {len(ads)} свежих объявлений")
    for d in deals[:5]:
        send_deal(chat_id, d)
        time.sleep(0.1)


# --------------------------------------------------------------------------- обработка сообщений
def handle_message(msg):
    chat = msg.get("chat") or {}
    user = msg.get("from") or {}
    chat_id = chat.get("id")
    user_id = user.get("id")
    if not chat_id or not user_id:
        return
    db.ensure_user(user_id, chat_id, DEFAULT_THRESHOLD)
    text = (msg.get("text") or "").strip()
    is_cmd = text.startswith("/")
    cmd = text.split()[0].split("@")[0].lower() if is_cmd else ""

    if is_cmd:
        PENDING.pop(user_id, None)

    if cmd == "/start":
        send_message(chat_id, title_text(user_id), kb_title())
        return

    if cmd == "/menu":
        send_message(chat_id, MENU_TEXT.format(mins=max(1, POLL_SECONDS // 60)), kb_main())
        return

    if cmd == "/help":
        u = db.get_user(user_id) or {}
        send_message(chat_id, HELP.format(pct=int(round((u.get("threshold") or DEFAULT_THRESHOLD) * 100))),
                     kb_title())
        return

    if cmd in ("/find", "/search"):
        parts = text.split(None, 1)
        if len(parts) > 1 and _clean_query(parts[1]):
            q = _clean_query(parts[1])
            threading.Thread(target=send_find, args=(chat_id, user_id, q), daemon=True).start()
        else:
            PENDING[user_id] = {"cat": 0, "field": "find", "ts": time.time()}
            send_message(chat_id, FIND_PROMPT)
        return

    if cmd == "/cancel":
        send_message(chat_id, "Отменено. /start — меню.")
        return

    if cmd == "/my":
        send_message(chat_id, my_text(user_id), kb_main())
        return

    if cmd == "/top":
        send_message(chat_id, "🔎 <b>Топ выгод</b>\nВыбери раздел:", kb_groups_top())
        return

    if cmd == "/threshold":
        parts = text.split()
        if len(parts) < 2:
            u = db.get_user(user_id) or {}
            send_message(chat_id, f"Общий порог сейчас: −{int(round((u.get('threshold') or DEFAULT_THRESHOLD) * 100))}%.\n"
                                  "Изменить: <code>/threshold 25</code> (сразу для всех категорий).\n"
                                  "Порог отдельной категории — /start → раздел → ⚙️.")
            return
        val = parse_pct(parts[1])
        if val is None:
            send_message(chat_id, "Не понял число. Пример: <code>/threshold 25</code> (от 5 до 85).")
            return
        db.set_threshold(user_id, val)
        send_message(chat_id, f"✅ Общий порог: −{int(round(val * 100))}% — применил ко всем твоим категориям.")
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

    # не команда — возможно, ввод значения для настроек категории
    p = PENDING.get(user_id)
    if p:
        if time.time() - p["ts"] <= PENDING_TTL:
            apply_pending(user_id, chat_id, p, text)
            return
        PENDING.pop(user_id, None)

    if text:
        # Любой текст не командой — это поисковый запрос: «gtx 1050 ti», «диван угловой»...
        q = _clean_query(text)
        if len(q) < 2:
            send_message(chat_id, "Напиши, что искать, например: <code>gtx 1050 ti</code>.\n"
                                  "/start — меню, /help — команды.")
            return
        threading.Thread(target=send_find, args=(chat_id, user_id, q), daemon=True).start()


def handle_callback(cb):
    data = cb.get("data") or ""
    user = cb.get("from") or {}
    msg = cb.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    msg_id = msg.get("message_id")
    user_id = user.get("id")
    if not chat_id or not user_id:
        return
    db.ensure_user(user_id, chat_id, DEFAULT_THRESHOLD)

    def answer(text=None):
        payload = {"callback_query_id": cb["id"]}
        if text:
            payload["text"] = text
        tg("answerCallbackQuery", payload)

    if data == "menu":
        answer()
        edit_message(chat_id, msg_id, MENU_TEXT.format(mins=max(1, POLL_SECONDS // 60)), kb_main())
        return

    if data == "my":
        answer()
        send_message(chat_id, my_text(user_id), kb_main())
        return

    if data == "topmenu":
        answer()
        edit_message(chat_id, msg_id, "🔎 <b>Топ выгод</b>\nВыбери раздел:", kb_groups_top())
        return

    if data == "about":
        answer()
        edit_message(chat_id, msg_id, title_text(user_id), kb_title())
        return

    if data == "help":
        answer()
        u = db.get_user(user_id) or {}
        edit_message(chat_id, msg_id,
                     HELP.format(pct=int(round((u.get("threshold") or DEFAULT_THRESHOLD) * 100))),
                     kb_title())
        return

    if data == "find":
        answer()
        PENDING[user_id] = {"cat": 0, "field": "find", "ts": time.time()}
        send_message(chat_id, FIND_PROMPT)
        return

    if data == "frepeat":
        q = LAST_QUERY.get(user_id)
        if not q:
            answer("Сначала напиши запрос, например: gtx 1050 ti")
            send_message(chat_id, FIND_PROMPT)
            return
        answer("Обновляю…")
        threading.Thread(target=send_find, args=(chat_id, user_id, q), daemon=True).start()
        return

    if data == "stopall":
        db.remove_all_subs(user_id)
        answer("Все категории отключены")
        edit_message(chat_id, msg_id, MENU_TEXT.format(mins=max(1, POLL_SECONDS // 60)), kb_main())
        return

    if data.startswith("g:"):
        key = data[2:]
        if key in kufar.GROUPS:
            answer()
            title = kufar.GROUPS[key][0]
            edit_message(chat_id, msg_id, GROUP_TEXT.format(title=title), kb_group(user_id, key))
        else:
            answer()
        return

    if data.startswith("tg:"):
        key = data[3:]
        if key in kufar.GROUPS:
            answer()
            title = kufar.GROUPS[key][0]
            edit_message(chat_id, msg_id, GROUP_TOP_TEXT.format(title=title), kb_group(user_id, key, mode="top"))
        else:
            answer()
        return

    if data.startswith("t:"):
        cat = int(data[2:])
        name, emoji = kufar.CATEGORIES.get(cat, (str(cat), "•"))
        if db.get_sub(user_id, cat):
            db.remove_sub(user_id, cat)
            answer(f"Отписался: {name}")
        else:
            u = db.get_user(user_id) or {}
            db.add_sub(user_id, cat, u.get("threshold") or DEFAULT_THRESHOLD)
            answer(f"Подписался: {name}. Пришлю, когда появится выгода.")
        key = kufar.CAT_GROUP.get(cat)
        if key:
            edit_message(chat_id, msg_id, GROUP_TEXT.format(title=kufar.GROUPS[key][0]), kb_group(user_id, key))
        return

    if data.startswith("s:"):
        cat = int(data[2:])
        sub = db.get_sub(user_id, cat)
        answer()
        if sub:
            edit_message(chat_id, msg_id, settings_text(sub, cat), kb_settings(sub, cat))
        else:
            send_message(chat_id, "Эта категория сейчас не отслеживается — включи её в /start.")
        return

    if data.split(":", 1)[0] in ("th", "pr", "kw", "ex"):
        kind, cat_s = data.split(":", 1)
        cat = int(cat_s)
        sub = db.get_sub(user_id, cat)
        if not sub:
            answer("Сначала включи категорию")
            return
        answer()
        name = kufar.CATEGORIES.get(cat, (str(cat), "•"))[0]
        PENDING[user_id] = {"cat": cat, "field": kind, "ts": time.time()}
        prompts = {
            "th": f"🎯 Пришли новый порог скидки для «{html.escape(name)}» в процентах, например <code>20</code> — "
                  f"присылать, если цена ниже медианы на 20% и больше (сейчас {thr_text(sub)}).",
            "pr": f"💵 Пришли диапазон цен для «{html.escape(name)}» в BYN:\n"
                  "<code>1500-2500</code> — от и до\n<code>от 1000</code> — только минимум\n"
                  "<code>до 500</code> — только максимум\n<code>любая</code> — снять ограничение",
            "kw": f"➕ Пришли слова через запятую для «{html.escape(name)}» — пришлю, только если хотя бы одно "
                  "есть в названии (например: <code>m1, 16gb</code>).\n<code>-</code> — очистить.",
            "ex": f"🚫 Пришли слова через запятую для «{html.escape(name)}», которых не должно быть в названии "
                  "(например: <code>реплика, копия</code>).\n<code>-</code> — очистить.",
        }
        send_message(chat_id, prompts[kind] + "\n\n/cancel — отмена")
        return

    if data.startswith("rg:"):
        cat = int(data[3:])
        sub = db.get_sub(user_id, cat)
        answer()
        if sub:
            name = kufar.CATEGORIES.get(cat, (str(cat), "•"))[0]
            edit_message(chat_id, msg_id,
                         f"📍 <b>Регион для «{html.escape(name)}»</b>\n"
                         "Медиана и аналоги будут считаться только по объявлениям из выбранного региона.",
                         kb_region(cat, sub.get("region") or 0))
        return

    if data.startswith("rgset:"):
        _, cat_s, code_s = data.split(":")
        cat, code = int(cat_s), int(code_s)
        db.update_sub(user_id, cat, region=code)
        answer(f"Регион: {kufar.REGIONS.get(code, '?')}")
        sub = db.get_sub(user_id, cat)
        if sub:
            edit_message(chat_id, msg_id, settings_text(sub, cat), kb_settings(sub, cat))
        return

    if data.startswith("co:"):
        cat = int(data[3:])
        sub = db.get_sub(user_id, cat)
        if sub:
            newv = 0 if sub.get("exclude_company") else 1
            db.update_sub(user_id, cat, exclude_company=newv)
            answer("Компании скрыты" if newv else "Компании показываются")
            sub = db.get_sub(user_id, cat)
            edit_message(chat_id, msg_id, settings_text(sub, cat), kb_settings(sub, cat))
        else:
            answer()
        return

    if data.startswith("rs:"):
        cat = int(data[3:])
        u = db.get_user(user_id) or {}
        db.reset_sub(user_id, cat, u.get("threshold") or DEFAULT_THRESHOLD)
        answer("Настройки сброшены")
        sub = db.get_sub(user_id, cat)
        if sub:
            edit_message(chat_id, msg_id, settings_text(sub, cat), kb_settings(sub, cat))
        return

    if data.startswith("top:"):
        cat = int(data[4:])
        answer("Ищу выгоды…")
        threading.Thread(target=send_top, args=(chat_id, user_id, cat), daemon=True).start()
        return

    answer()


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
