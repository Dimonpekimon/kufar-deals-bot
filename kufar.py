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

# Каталог Kufar: раздел → список категорий (id, название, эмодзи).
# id проверены запросами к api.kufar.by (декабрь 2026).
GROUPS_RAW = [
    ("tech", "📱 Электроника", [
        (17010, "Мобильные телефоны", "📱"),
        (16040, "Ноутбуки", "💻"),
        (16020, "Компьютеры и системники", "🖥"),
        (16030, "Мониторы", "🖥"),
        (16010, "Комплектующие", "🔧"),
        (16060, "Периферия и аксессуары", "⌨️"),
        (16070, "Сетевое оборудование", "📶"),
        (16050, "Оргтехника", "🖨"),
        (16080, "Прочие компьютерные товары", "💾"),
        (5020, "Аудиотехника", "🔊"),
        (5040, "Игры и приставки", "🎮"),
        (5060, "ТВ и видеотехника", "📺"),
        (5070, "Фототехника и оптика", "📷"),
        (5100, "Наушники", "🎧"),
        (5110, "Безопасность и умный дом", "🛡"),
        (17050, "Планшеты", "📲"),
        (17090, "Умные часы и фитнес-браслеты", "⌚️"),
        (17070, "Электронные книги", "📖"),
        (17060, "Графические планшеты", "✏️"),
        (17030, "Аксессуары для телефонов", "🔌"),
        (17020, "Комплектующие для телефонов", "🧩"),
        (17040, "Телефония и связь", "☎️"),
        (17080, "Аксессуары для планшетов и часов", "🔗"),
        (17120, "Комплектующие для планшетов", "🧩"),
    ]),
    ("appl", "🧺 Бытовая техника", [
        (15010, "Техника для кухни", "🍳"),
        (15020, "Крупная техника для кухни", "🧊"),
        (15030, "Техника для уборки", "🧹"),
        (15040, "Стирка и уход за одеждой", "🧺"),
        (15050, "Климатическая техника", "❄️"),
        (15060, "Техника для красоты и здоровья", "💆"),
    ]),
    ("home", "🛋 Дом и мебель", [
        (21040, "Кровати, матрасы", "🛏"),
        (21070, "Мягкая мебель", "🛋"),
        (21050, "Кухни", "🍽"),
        (21120, "Столы и обеденные группы", "🪑"),
        (21130, "Стулья", "🪑"),
        (21150, "Шкафы", "🚪"),
        (21090, "Полки, стеллажи, шкафчики", "🗄"),
        (21180, "Детская мебель", "🧸"),
        (21030, "Комоды", "🗃"),
        (21010, "Банкетки, пуфики", "🪑"),
        (21020, "Вешалки, прихожие", "🧥"),
        (21060, "Кухонные уголки", "🍽"),
        (21100, "Спальные гарнитуры", "🛏"),
        (21110, "Стенки, секции, модули", "📦"),
        (21140, "Тумбы, буфеты", "🗄"),
        (21160, "Мебельная фурнитура", "🔩"),
        (21170, "Прочая мебель", "🪑"),
        (3060, "Предметы интерьера, зеркала", "🖼"),
        (3170, "Освещение", "💡"),
        (3160, "Текстиль и ковры", "🧶"),
        (3150, "Шторы, жалюзи, карнизы", "🪟"),
        (3100, "Посуда и кухня", "🍳"),
        (3110, "Хозяйственные товары", "🧹"),
        (3120, "Комнатные растения", "🪴"),
    ]),
    ("auto", "🚗 Авто", [
        (2010, "Легковые авто", "🚗"),
        (2030, "Мототехника", "🏍"),
        (2040, "Запчасти", "⚙️"),
        (2120, "Автохимия и автомасла", "🛢"),
        (2020, "Прицепы", "🚛"),
        (2050, "Водный транспорт", "🛥"),
        (2060, "Грузовики и автобусы", "🚚"),
        (2080, "Сельхозтехника", "🚜"),
        (2090, "Спецтехника", "🏗"),
        (2070, "Инструмент, оборудование", "🛠"),
    ]),
    ("realty", "🏠 Недвижимость", [
        (1010, "Квартиры", "🏠"),
        (1020, "Дома, коттеджи", "🏡"),
        (1040, "Комнаты", "🛏"),
        (1080, "Участки", "🌳"),
        (1030, "Гаражи и стоянки", "🏚"),
        (1050, "Коммерческая недвижимость", "🏢"),
        (1120, "Новостройки", "🏗"),
    ]),
    ("hobby", "🎮 Хобби, спорт, туризм", [
        (4020, "Спорттовары", "🏋️"),
        (4050, "Велоспорт", "🚲"),
        (4160, "Электротранспорт", "🛴"),
        (4090, "Туристические товары", "⛺"),
        (4060, "Охота и рыбалка", "🎣"),
        (4070, "Музыкальные инструменты", "🎸"),
        (4140, "Настольные игры и пазлы", "🎲"),
        (4030, "Антиквариат", "🏺"),
        (4170, "Коллекционирование", "🪙"),
        (4040, "Книги и журналы", "📚"),
        (4080, "Рукоделие", "🧶"),
        (4100, "Прочее (хобби)", "🎯"),
        (4130, "Металлоискатели", "🪙"),
        (4150, "Радиоуправляемые модели", "🚁"),
        (4120, "Билеты", "🎫"),
        (4010, "CD, DVD, пластинки", "💿"),
    ]),
    ("kids", "🧸 Детям", [
        (12050, "Коляски", "👶"),
        (12060, "Автокресла и бустеры", "🚗"),
        (12040, "Ходунки, шезлонги, качели", "🪑"),
        (12070, "Кормление и уход", "🍼"),
        (12010, "Одежда до 1 года", "👕"),
        (12020, "Детская обувь", "👟"),
    ]),
    ("women", "👗 Женский гардероб", [
        (8080, "Женская одежда", "👗"),
        (8100, "Женская обувь", "👠"),
        (8020, "Женские аксессуары", "👜"),
        (8110, "Премиум одежда", "✨"),
    ]),
    ("men", "👔 Мужской гардероб", [
        (19010, "Мужская одежда", "👔"),
        (19020, "Мужская обувь", "👞"),
        (19030, "Мужские аксессуары", "⌚️"),
    ]),
    ("beauty", "💄 Красота и здоровье", [
        (18030, "Парфюмерия", "🌸"),
        (18020, "Уходовая косметика", "🧴"),
        (18010, "Декоративная косметика", "💄"),
        (18050, "Средства для волос", "💇"),
        (18040, "Маникюр и педикюр", "💅"),
        (18060, "Гигиена и депиляция", "🪒"),
        (18070, "Ресницы, брови, татуаж", "👁"),
        (18080, "Медицинские товары", "🩺"),
        (18090, "Косметические аксессуары", "🧽"),
    ]),
    ("garden", "🌿 Сад и огород", [
        (10030, "Садовая техника", "🚜"),
        (10010, "Садовая мебель и бассейны", "🏊"),
        (10020, "Растения, рассада и семена", "🌱"),
        (10050, "Садовый инвентарь", "🪏"),
        (10100, "Мангалы, аксессуары, топливо", "🔥"),
        (10090, "Бани, хозблоки, санузлы", "🧖"),
        (10040, "Теплицы и парники", "🏕"),
        (10110, "Мотоблоки и культиваторы", "🚜"),
        (10060, "Удобрения и агрохимия", "🧪"),
        (10070, "Всё для пчеловода", "🐝"),
        (10080, "Прочее для сада", "🧰"),
    ]),
    ("pets", "🐾 Животные", [
        (11010, "Домашние питомцы", "🐶"),
        (11030, "Товары для животных", "🦴"),
        (11060, "Питомцы в дар", "🎁"),
        (11020, "Сельхоз животные", "🐄"),
        (11050, "Вязка животных", "🐾"),
    ]),
    ("misc", "🎁 Разное", [
        (9010, "Подарки и праздничные товары", "🎁"),
        (9070, "Карнавальные костюмы", "🎭"),
        (9020, "Свадебные платья", "👰"),
        (9050, "Свадебные аксессуары", "💍"),
        (9040, "Свадебная обувь", "👠"),
        (9030, "Свадебные костюмы", "🤵"),
        (20020, "Оборудование для бизнеса", "🏭"),
        (20010, "Готовый бизнес", "💼"),
        (7020, "Продукты питания", "🍎"),
        (7060, "Канцтовары", "✏️"),
        (7070, "Кальяны", "💨"),
        (7080, "Электронные парогенераторы", "💨"),
        (7090, "Ритуальные товары", "🕯"),
        (7010, "Всё остальное", "📦"),
        (7030, "Бюро находок", "🔍"),
        (7040, "Спрос", "📢"),
        (25010, "Путешествия", "✈️"),
    ]),
]

CATEGORIES = {}      # id -> (название, эмодзи)
CAT_GROUP = {}       # id -> ключ раздела
GROUPS = {}          # ключ -> (заголовок, [id, ...])
GROUP_ORDER = []     # порядок разделов
for _key, _title, _items in GROUPS_RAW:
    GROUPS[_key] = (_title, [c[0] for c in _items])
    GROUP_ORDER.append(_key)
    for _cid, _name, _emoji in _items:
        CATEGORIES[_cid] = (_name, _emoji)
        CAT_GROUP[_cid] = _key

# Регионы Kufar: код параметра rgn -> короткое название
REGIONS = {
    0: "Вся Беларусь",
    7: "Минск",
    5: "Минская обл.",
    1: "Брестская обл.",
    2: "Гомельская обл.",
    3: "Гродненская обл.",
    4: "Могилёвская обл.",
    6: "Витебская обл.",
}
REGION_ORDER = [0, 7, 5, 1, 2, 3, 4, 6]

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
    r"(на запчаст|не работает|нерабоч|не рабоч|неисправ|под восстановлен|заблокирован|icloud|на донора|"
    r"под ремонт|битый|разбит|трещин|читаем описание|в описании|под заказ|предзаказ|"
    r"нерабочая|не включается|не заряжается|нет изображения|полосы на экране|"
    r"реплик|подделк|перетяжк|"
    r"обмен на|на обмен|только обмен|меняю на|отдам даром|розыгрыш|"
    r"в кредит|лизинг|без первого взноса|первый взнос|трейд-?ин|trade-?in|рассрочк|"
    r"только сегодня|успей|скидка \d|акция|распродажа)",
    re.I,
)
# Аксессуары, игры, услуги — «не главный товар». Нужны, чтобы в поиске
# «nintendo switch» не сравнивать консоли с играми за 50 BYN, а «playstation 5» — с дисками.
ACCESSORY_RE = re.compile(
    r"(диск(и|ов|а|у|е|ам|ах|ом)?|игр(а|ы|у|е|и|ам|ах|ами)?|картридж\w*|подписк\w*|аккаунт\w*|"
    r"чехол\w*|кейс\w*|стекл\w*|пленк\w*|плёнк\w*|контроллер\w*|controller\w*|геймпад\w*|джойстик\w*|"
    r"joy|con|кабел\w*|зарядк\w*|переходник\w*|адаптер\w*|ремонт\w*|прокат\w*|аренд\w*|"
    r"запчаст\w*|панель|панели|панелей|панелям|крышк\w*|подставк\w*|держател\w*|сумк\w*|рюкзак\w*|"
    r"наклейк\w*|стикер\w*|мышк\w*|мышь|мыши|клавиатур\w*|колонк\w*|саундбар\w*|роутер\w*|модем\w*|"
    r"принтер\w*|grip|case|cover|glass|film|charger|cable|holder|stand|dualsense)"
)


# Параметры-«типы», которые слишком дробят выборку (материал дома, тип диска) — не группируем по ним
KEY_TYPE_BLACKLIST = {"house_type", "computers_desktop_hdd_type", "computers_laptop_hdd_type", "remuneration_type"}


def _looks_accessory(title):
    """Похоже ли название на игру/аксессуар/услугу, а не на основной товар.

    Смотрим только первые 4 значимых слова: «Nintendo Switch OLED + игры» — это
    консоль, а «Игры для Nintendo Switch» — уже игра.
    """
    toks = [t for t in TOKEN_RE.findall((title or "").lower().replace("ё", "е"))
            if len(t) >= 2 or t.isdigit()]
    return any(ACCESSORY_RE.fullmatch(t) for t in toks[:4])


def _get_json(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_ads(cat_id, size=200, query=None, sort="lst.d", timeout=25, region=None):
    """Последние объявления категории (сырые dict из API). region — код из REGIONS (0/None = вся Беларусь)."""
    params = {"cat": cat_id, "size": size, "sort": sort, "lang": "ru"}
    if query:
        params["query"] = query
    if region:
        params["rgn"] = int(region)
    url = API_URL + "?" + urllib.parse.urlencode(params)
    data = _get_json(url, timeout=timeout)
    return data.get("ads") or []


def search_ads(query, size=100, region=None, sort="lst.d", timeout=25):
    """Поиск объявлений по ключевым словам по всему Kufar (без привязки к категории)."""
    params = {"query": query, "size": size, "sort": sort, "lang": "ru"}
    if region:
        params["rgn"] = int(region)
    url = API_URL + "?" + urllib.parse.urlencode(params)
    data = _get_json(url, timeout=timeout)
    return data.get("ads") or []


def search_url(query):
    """Ссылка на поиск Kufar по словам (для кнопки «Все результаты»)."""
    return "https://www.kufar.by/l?query=" + urllib.parse.quote((query or "").strip())


def ad_category(ad, default=0):
    """id категории из параметров объявления (в поиске по словам категория приходит в каждом ad)."""
    v = _param(ad, "category", "v")
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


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


def _kind(ad):
    """Тип товара из параметров Kufar: (код для группировки, человекочитаемые подписи).

    Kufar сам размечает товары: consoles_type = «Приставки» / «Игры для приставок…»,
    computers_component_type = «Видеокарты» / «Оперативная память», type = «Покупка» /
    «Долгосрочная аренда». По этим меткам удобно считать медиану внутри одного типа.
    """
    bits, labels = [], []
    for p in ad.get("ad_parameters") or []:
        n = p.get("p") or ""
        if n == "type" or (n.endswith("_type") and n not in KEY_TYPE_BLACKLIST):
            bits.append(f"{n}={p.get('v')}")
            lbl = p.get("vl")
            if isinstance(lbl, list):
                lbl = ", ".join(str(x) for x in lbl if x not in (None, ""))
            lbl = str(lbl or "").strip()
            if lbl and lbl not in labels:
                labels.append(lbl)
    return ",".join(sorted(bits)), labels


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
    kind, kind_labels = _kind(ad)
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
        "kind": kind,
        "kind_labels": kind_labels,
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


def _group_name(ad):
    """Название группы для заголовка: «Комплектующие · Видеокарты»."""
    base = CATEGORIES.get(ad["category"], (ad.get("cat_label") or str(ad["category"]), ""))[0]
    for lbl in ad.get("kind_labels") or []:
        lbl = lbl.strip()
        if lbl and lbl.lower() != base.lower() and len(lbl) <= 28:
            return f"{base} · {lbl}"
    return base


def find_query_deals(ads, query="", min_group=5, min_discount=0.10, max_discount=0.90, min_price=10.0):
    """Выгоды внутри результатов поиска по ключевым словам.

    Логика:
    - выбрасываем мусор («куплю», «на запчасти», «реплика»...), объявления без цены,
      неизвестные категории и «Спрос»;
    - если запрос про товар, а не про аксессуар/игру, отсеиваем аксессуары и игры
      (и наоборот: запрос «чехол iphone 13» оставляет только чехлы);
    - группируем по категории + типу товара из параметров Kufar (приставки отдельно
      от игр, видеокарты отдельно от памяти, продажа квартир отдельно от аренды);
    - медиана считается внутри группы; группы меньше max(min_group, 10% выдачи) — шум;
    - выгода = насколько цена ниже медианы; сортируем по экономии в рублях.

    Возвращает (deals, stats): total, groups (список групп с медианами),
    median/main_cat/main_cat_name (самая большая группа), cheapest (3 самых дешёвых).
    """
    items = []
    seen = set()
    for ad in ads:
        if ad["ad_id"]:
            if ad["ad_id"] in seen:
                continue
            seen.add(ad["ad_id"])
        if _is_buy_ad(ad) or ad["price_byn"] < min_price or not ad.get("category"):
            continue
        if ad["category"] == 7040:  # «Спрос» — там ищут, а не продают
            continue
        if any("исполнител" in str(x).lower() for x in (ad.get("kind_labels") or [])):
            continue  # услуги (клининг, ремонт, грузоперевозки) — не товар
        items.append(ad)

    stats = {"total": 0, "groups": [], "median": None, "main_cat": None,
             "main_cat_name": "", "cheapest": []}
    if not items:
        return [], stats

    # Отделяем «главный товар» от игр/аксессуаров/услуг — в обе стороны
    q_acc = _looks_accessory(query) if query else False
    flags = [_looks_accessory(a["title"]) for a in items]
    if any(flags) and any(not f for f in flags):
        items = [a for a, f in zip(items, flags) if f == q_acc]
    stats["total"] = len(items)
    if not items:
        return [], stats

    buckets = defaultdict(list)
    for a in items:
        buckets[(a["category"], a.get("kind") or "")].append(a)

    min_group_size = max(min_group, int(round(len(items) * 0.05)))
    groups = []
    for (cat, _kind_code), group in buckets.items():
        if len(group) < min_group_size:
            continue
        prices = sorted(x["price_byn"] for x in group)
        med = statistics.median(prices)
        if med <= 0:
            continue
        groups.append({"cat": cat, "name": _group_name(group[0]), "median": med,
                       "n": len(prices), "ads": group})
    if not groups:
        stats["cheapest"] = sorted(items, key=lambda a: a["price_byn"])[:3]
        return [], stats

    groups.sort(key=lambda g: g["n"], reverse=True)
    summary, seen_names = [], set()
    for g in groups:
        if g["name"] in seen_names:
            continue
        seen_names.add(g["name"])
        summary.append({"name": g["name"], "median": g["median"], "n": g["n"]})
        if len(summary) == 4:
            break
    stats["groups"] = summary
    main = groups[0]
    stats["main_cat"] = main["cat"]
    stats["main_cat_name"] = main["name"]
    stats["median"] = main["median"]

    deals = []
    for g in groups:
        med, n = g["median"], g["n"]
        for ad in g["ads"]:
            discount = 1.0 - ad["price_byn"] / med
            if discount < min_discount or discount > max_discount:
                continue
            d = dict(ad)
            d.update({"median": med, "group_size": n, "discount": discount,
                      "savings": med - ad["price_byn"], "group_name": g["name"],
                      "key": f"query:{g['cat']}"})
            deals.append(d)

    deals.sort(key=lambda d: d["savings"], reverse=True)
    stats["cheapest"] = sorted(items, key=lambda a: a["price_byn"])[:3]
    return deals, stats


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
