# -*- coding: utf-8 -*-
"""Клиент поиска Kufar + поиск выгодных предложений (нулевые зависимости, только stdlib)."""
import json
import re
import statistics
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone, timedelta

API_URL = "https://api.kufar.by/search-api/v2/search/rendered-paginated"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
MSK = timezone(timedelta(hours=3))  # Минск = UTC+3 круглый год

# Категории Kufar (id: (название, эмодзи))
CATEGORIES = {
    17010: ("Мобильные телефоны", "📱"),
    16040: ("Ноутбуки", "💻"),
    16020: ("Компьютеры / системные блоки", "🖥"),
    16030: ("Мониторы", "🖥"),
    16010: ("Комплектующие", "🔧"),
    16050: ("Оргтехника", "🖨"),
    16060: ("Периферия и аксессуары", "⌨️"),
    16070: ("Сетевое оборудование", "📶"),
    5020: ("Аудиотехника", "🔊"),
    5040: ("Игры и приставки", "🎮"),
    5060: ("ТВ и видеотехника", "📺"),
    5070: ("Фототехника и оптика", "📷"),
    5100: ("Наушники", "🎧"),
    17050: ("Планшеты", "📲"),
    17070: ("Электронные книги", "📖"),
    2010: ("Легковые авто", "🚗"),
    2030: ("Мототехника", "🏍"),
    4050: ("Велоспорт", "🚲"),
    4020: ("Спорттовары", "🏋️"),
    2070: ("Инструмент, оборудование", "🛠"),
    3060: ("Предметы интерьера", "🛋"),
    3100: ("Посуда и кухня", "🍳"),
    3110: ("Хозяйственные товары", "🧹"),
    4070: ("Музыкальные инструменты", "🎸"),
    4090: ("Туристические товары", "⛺"),
    4080: ("Рукоделие", "🧶"),
    4030: ("Антиквариат", "🏺"),
    4040: ("Книги и журналы", "📚"),
    1010: ("Квартиры", "🏠"),
    1020: ("Дома, коттеджи", "🏡"),
    1040: ("Комнаты", "🛏"),
    1030: ("Гаражи и стоянки", "🏚"),
    1080: ("Участки", "🌳"),
    1050: ("Коммерческая недвижимость", "🏢"),
}
REALTY_CATS = {1010, 1020, 1030, 1040, 1050, 1080, 1120}

# Слова, которые не несут модели/сути товара — выкидываем из ключа сравнения
GENERIC = {
    "продам", "продаю", "продается", "продаётся", "новый", "новая", "новое", "новые", "новых",
    "б/у", "бу", "торг", "срочно", "недорого", "дешево", "дёшево", "обмен", "доставка", "гарантия",
    "состояние", "отличное", "идеальное", "рабочий", "рабочая", "исправен", "исправный", "оригинал",
    "комплект", "полный", "коробка", "чехол", "квартиру", "квартира", "комнат", "комн", "комнатная",
    "этаж", "район", "улица", "ул", "минск", "беларусь", "город", "телефон", "смартфон", "ноутбук",
    "компьютер", "монитор", "телевизор", "наушники", "велосипед", "авто", "автомобиль", "машина",
    "купить", "куплю", "цена", "руб", "byn", "usd", "для", "без", "или", "как", "что", "это",
    "черный", "чёрный", "белый", "серый", "синий", "красный", "зеленый", "зелёный", "золотой",
    "серебристый", "цвет", "цвета", "новом", "состоянии", "пользовались", "мало", "акб", "батарея",
    "емкость", "ёмкость", "память", "гб", "тб", "мб", "все", "всё", "комплекте", "документы",
    "шт", "штук", "рублей", "рубль", "договорная", "возможен", "рассрочка", "кредит", "звоните",
    "пишите", "фото", "фотографии", "реальному", "покупателю", "быстрая", "отправка", "бесплатно",
}
STORAGE_RE = re.compile(r"^\d+(gb|гб|tb|тб|mb|мб|g|г)$")
TOKEN_RE = re.compile(r"[a-zа-яё0-9]+")
BUY_RE = re.compile(r"^(куплю|сниму|снимаю|ищу|разыскиваю|приму|приобрету)\b", re.I)
YEAR_RE = re.compile(r"^(19|20)\d{2}$")
# Явный неликвид / «на запчасти» / замануха — такие «скидки» не считаем выгодой
BAD_RE = re.compile(
    r"(на запчаст|не работает|нерабоч|не рабоч|под восстановлен|заблокирован|icloud|на донора|"
    r"под ремонт|битый|разбит|трещин|читаем описание|в описании|под заказ|предзаказ|"
    r"нерабочая|не включается|не заряжается|нет изображения|полосы на экране|"
    r"обмен на|меняю на|отдам даром|розыгрыш|"
    r"в кредит|лизинг|без первого взноса|первый взнос|трейд-?ин|trade-?in|рассрочк|"
    r"только сегодня|успей|скидка \d|акция|распродажа)",
    re.I,
)


def _get_json(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_ads(cat_id, size=200, query=None, sort="lst.d", timeout=25):
    """Последние объявления категории (сырые dict из API)."""
    params = {"cat": cat_id, "size": size, "sort": sort, "lang": "ru"}
    if query:
        params["query"] = query
    url = API_URL + "?" + urllib.parse.urlencode(params)
    data = _get_json(url, timeout=timeout)
    return data.get("ads") or []


def _param(ad, name, key="vl"):
    for p in ad.get("ad_parameters") or []:
        if p.get("p") == name:
            return p.get(key)
    return None


def _parse_time(s):
    if not s:
        return 0
    try:
        return int(datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())
    except Exception:
        return 0


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def normalize(ad, cat_id):
    """Сырое объявление Kufar -> компактный dict. Цены в BYN (в API они в копейках)."""
    ad_id = ad.get("ad_id") or ad.get("list_id")
    title = (ad.get("subject") or "").strip()
    price_byn = _num(ad.get("price_byn")) / 100.0
    price_usd = _num(ad.get("price_usd")) / 100.0
    images = ad.get("images") or []
    img = ""
    if images:
        im = images[0]
        storage = im.get("media_storage") or "rms"
        path = im.get("path") or ""
        if path:
            img = f"https://{storage}.kufar.by/v1/{path}"
    acct = {p.get("p"): p.get("vl") for p in ad.get("account_parameters") or []}
    return {
        "ad_id": int(ad_id) if ad_id else 0,
        "title": title,
        "price_byn": price_byn,
        "price_usd": price_usd,
        "url": f"https://www.kufar.by/item/{ad_id}" if ad_id else (ad.get("ad_link") or ""),
        "image": img,
        "list_time": _parse_time(ad.get("list_time")),
        "category": cat_id,
        "cat_label": _param(ad, "category") or CATEGORIES.get(cat_id, ("", ""))[0],
        "type": _param(ad, "type", "v") or "",
        "rooms": _param(ad, "rooms", "v"),
        "area": _param(ad, "area") or "",
        "region": _param(ad, "region") or "",
        "company": bool(ad.get("company_ad")),
        "seller": acct.get("name") or "",
    }


def _tokens(title):
    t = title.lower().replace("ё", "е")
    out = []
    for tok in TOKEN_RE.findall(t):
        if tok in GENERIC or STORAGE_RE.match(tok):
            continue
        if len(tok) < 2 and not tok.isdigit():
            continue
        out.append(tok)
    return out


def _is_buy_ad(ad):
    if ad["price_byn"] <= 0:
        return True
    if BUY_RE.match(ad["title"] or ""):
        return True
    if BAD_RE.search(ad["title"] or ""):
        return True
    if (ad["type"] or "").lower() in ("buy", "wanted"):
        return True
    return False


def _keys(ad):
    """(точный ключ, грубый ключ) для сравнения цен."""
    if ad["category"] in REALTY_CATS:
        place = (ad["area"] or ad["region"] or "").strip().lower()
        if ad["rooms"]:
            return f"{ad['category']}:{place}:{ad['rooms']}к", f"{ad['category']}:{place}"
        return f"{ad['category']}:{place}", None
    toks = _tokens(ad["title"])
    if not toks:
        return None, None
    head = toks[:4]
    # Год выпуска (2010, 2021...) сильно влияет на цену — добавляем его в точный ключ
    for t in toks[4:7]:
        if YEAR_RE.match(t):
            head = head + [t]
            break
    strict = f"{ad['category']}:" + " ".join(head)
    loose = f"{ad['category']}:" + " ".join(toks[:3]) if len(toks) > 3 else None
    return strict, loose


def find_deals(ads, min_group=5, min_discount=0.01, max_discount=0.90, min_price=10.0):
    """Ищет объявления, цена которых заметно ниже медианы по группе похожих.

    Для каждого объявления берётся самый точный ключ (модель), по которому
    набралось >= min_group аналогов; иначе — более грубый ключ.
    """
    items = []
    for ad in ads:
        if _is_buy_ad(ad):
            continue
        strict, loose = _keys(ad)
        if not strict:
            continue
        ad = dict(ad)
        ad["_strict"], ad["_loose"] = strict, loose
        items.append(ad)

    groups = defaultdict(list)
    for ad in items:
        groups[ad["_strict"]].append(ad)
        if ad["_loose"]:
            groups[ad["_loose"]].append(ad)

    stats = {}
    for k, g in groups.items():
        if len(g) >= min_group:
            prices = sorted(x["price_byn"] for x in g)
            stats[k] = (statistics.median(prices), len(prices))

    deals = []
    for ad in items:
        key = None
        for k in (ad["_strict"], ad["_loose"]):
            if k and k in stats:
                key = k
                break
        if not key:
            continue
        median, n = stats[key]
        price = ad["price_byn"]
        if price < min_price or median <= 0:
            continue
        discount = 1.0 - price / median
        if discount < min_discount or discount > max_discount:
            continue
        ad = dict(ad)
        ad.pop("_strict", None)
        ad.pop("_loose", None)
        ad.update({"median": median, "group_size": n, "discount": discount, "key": key})
        deals.append(ad)

    deals.sort(key=lambda d: d["discount"], reverse=True)
    return deals


def fmt_price(p):
    return f"{p:,.0f}".replace(",", " ") + " BYN"


def fmt_time(ts):
    if not ts:
        return ""
    dt = datetime.fromtimestamp(ts, MSK)
    months = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
    return f"{dt.day} {months[dt.month - 1]}, {dt:%H:%M}"


if __name__ == "__main__":
    import sys
    cat = int(sys.argv[1]) if len(sys.argv) > 1 else 16040
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 10
    raw = fetch_ads(cat, size=200)
    ads = [normalize(a, cat) for a in raw]
    print(f"Категория: {CATEGORIES.get(cat, ('?', ''))[0]} — получено {len(ads)} объявлений")
    deals = find_deals(ads)
    print(f"Найдено выгодных: {len(deals)}")
    for d in deals[:n]:
        print(f"  -{d['discount']*100:4.0f}%  {fmt_price(d['price_byn']):>12} (медиана {fmt_price(d['median'])}, n={d['group_size']})  {d['title'][:60]}  {d['url']}")
