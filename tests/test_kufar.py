# -*- coding: utf-8 -*-
"""Офлайн-тесты логики: без сети, без токена, только стандартная библиотека."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import kufar  # noqa: E402
from storage import Storage  # noqa: E402


def make_ad(ad_id, title, price_byn, cat_id=17010, **extra):
    """Собирает объявление в том виде, в каком его отдаёт kufar.normalize()."""
    ad = {
        "ad_id": ad_id,
        "title": title,
        "price_byn": float(price_byn),
        "price_usd": float(price_byn) / 3.0,
        "url": f"https://www.kufar.by/item/{ad_id}",
        "image": "",
        "list_time": 1700000000,
        "category": cat_id,
        "cat_label": "",
        "type": "",
        "rooms": None,
        "area": "",
        "region": "",
        "company": False,
        "seller": "",
        "kind": "",
        "kind_labels": [],
    }
    ad.update(extra)
    return ad


class TestNormalize(unittest.TestCase):
    def test_prices_from_cents_and_links(self):
        raw = {
            "ad_id": 123456,
            "subject": "  iPhone 13 128GB  ",
            "price_byn": "200000",
            "price_usd": "65000",
            "list_time": "2024-05-01T10:20:30Z",
            "images": [{"media_storage": "rms", "path": "ad/123456/1.jpg"}],
            "account_parameters": [{"p": "name", "vl": "Иван"}],
            "company_ad": True,
        }
        ad = kufar.normalize(raw, 17010)
        self.assertEqual(ad["ad_id"], 123456)
        self.assertEqual(ad["title"], "iPhone 13 128GB")
        self.assertAlmostEqual(ad["price_byn"], 2000.0)
        self.assertAlmostEqual(ad["price_usd"], 650.0)
        self.assertEqual(ad["url"], "https://www.kufar.by/item/123456")
        self.assertEqual(ad["image"], "https://rms.kufar.by/v1/ad/123456/1.jpg")
        self.assertEqual(ad["seller"], "Иван")
        self.assertTrue(ad["company"])
        self.assertGreater(ad["list_time"], 0)

    def test_fmt_price(self):
        self.assertEqual(kufar.fmt_price(1234.6), "1 235 BYN")
        self.assertEqual(kufar.fmt_price(999), "999 BYN")

    def test_kind_from_type_parameters(self):
        raw = {
            "ad_id": 1,
            "subject": "Sony PlayStation 5",
            "price_byn": "200000",
            "price_usd": "65000",
            "ad_parameters": [
                {"p": "category", "v": 5040, "vl": "Игры и приставки"},
                {"p": "consoles_type", "v": 1, "vl": "Приставки"},
                {"p": "house_type", "v": 10, "vl": "Каркасно-блочный"},  # слишком дробный — игнор
                {"p": "condition", "v": 1, "vl": "Б/у"},
            ],
        }
        ad = kufar.normalize(raw, 5040)
        self.assertEqual(ad["kind"], "consoles_type=1")
        self.assertEqual(ad["kind_labels"], ["Приставки"])

    def test_search_url(self):
        self.assertEqual(kufar.search_url("gtx 1050 ti"), "https://www.kufar.by/l?query=gtx%201050%20ti")


class TestFindDeals(unittest.TestCase):
    def test_finds_cheap_item_against_median(self):
        ads = [make_ad(i, "iPhone 13 128GB отличное состояние", 2000 + i * 50) for i in range(1, 10)]
        ads.append(make_ad(99, "iPhone 13 128GB срочно", 1400))
        deals = kufar.find_deals(ads, min_group=5, min_discount=0.10)
        ids = [d["ad_id"] for d in deals]
        self.assertEqual(ids, [99])
        d = deals[0]
        self.assertAlmostEqual(d["median"], 2225.0)  # медиана цен 1400 и 2050..2450
        self.assertAlmostEqual(d["discount"], 1 - 1400 / 2225)
        self.assertEqual(d["group_size"], 10)

    def test_small_group_is_ignored(self):
        ads = [make_ad(i, "MacBook Air M1 256GB", 2000) for i in range(1, 4)]
        ads.append(make_ad(99, "MacBook Air M1 256GB", 900))
        self.assertEqual(kufar.find_deals(ads, min_group=5), [])

    def test_junk_and_wanted_ads_are_filtered(self):
        ads = [make_ad(i, "Samsung Galaxy S21 128GB", 1500) for i in range(1, 8)]
        ads.append(make_ad(90, "Samsung Galaxy S21 128GB на запчасти", 300))
        ads.append(make_ad(91, "Куплю Samsung Galaxy S21 128GB", 400))
        ads.append(make_ad(92, "Samsung Galaxy S21 128GB в кредит", 500))
        ads.append(make_ad(93, "Samsung Galaxy S21 128GB", 5))  # дешевле 10 BYN
        ids = [d["ad_id"] for d in kufar.find_deals(ads, min_group=5)]
        self.assertNotIn(90, ids)
        self.assertNotIn(91, ids)
        self.assertNotIn(92, ids)
        self.assertNotIn(93, ids)

    def test_year_is_part_of_the_key(self):
        ads = [make_ad(i, "Volkswagen Passat 2015 2.0 TDI", 12000) for i in range(1, 7)]
        ads += [make_ad(i, "Volkswagen Passat 2010 2.0 TDI", 5000) for i in range(7, 13)]
        deals = kufar.find_deals(ads, min_group=5, min_discount=0.10)
        # Группы 2015 и 2010 считаются раздельно, «скидки» между годами нет.
        self.assertEqual(deals, [])

    def test_realty_groups_by_city_and_rooms(self):
        ads = [make_ad(i, "2-комнатная квартира, Минск", 100000, cat_id=1010,
                       area="Минск", rooms="2") for i in range(1, 7)]
        ads.append(make_ad(99, "2-комнатная квартира, Минск", 70000, cat_id=1010,
                           area="Минск", rooms="2"))
        ads.append(make_ad(98, "2-комнатная квартира, Гомель", 30000, cat_id=1010,
                           area="Гомель", rooms="2"))
        deals = kufar.find_deals(ads, min_group=5, min_discount=0.10)
        ids = [d["ad_id"] for d in deals]
        self.assertEqual(ids, [99])
        self.assertEqual(deals[0]["key"], "1010:минск:2к")


class TestQueryDeals(unittest.TestCase):
    """Поиск выгод по ключевым словам (find_query_deals)."""

    def test_consoles_are_compared_with_consoles_not_games(self):
        ads = [make_ad(i, "Sony PlayStation 5", 2200 + i * 100, cat_id=5040,
                       kind="consoles_type=1", kind_labels=["Приставки"]) for i in range(1, 7)]
        ads.append(make_ad(99, "Sony PlayStation 5", 1800, cat_id=5040,
                           kind="consoles_type=1", kind_labels=["Приставки"]))
        ads += [make_ad(100 + i, "Игра для PlayStation 5", 50 + i * 5, cat_id=5040,
                        kind="consoles_type=2",
                        kind_labels=["Игры для приставок, подписки, коды"]) for i in range(1, 8)]
        deals, stats = kufar.find_query_deals(ads, query="playstation 5", min_group=5)
        self.assertEqual([d["ad_id"] for d in deals], [99])
        self.assertAlmostEqual(deals[0]["median"], 2500.0)
        self.assertEqual(deals[0]["group_name"], "Игры и приставки · Приставки")
        self.assertEqual(stats["main_cat"], 5040)

    def test_accessory_query_keeps_only_accessories(self):
        ads = [make_ad(i, "Чехол для iPhone 13", 20 + i, cat_id=17030) for i in range(1, 7)]
        ads.append(make_ad(99, "Чехол для iPhone 13 силиконовый", 10, cat_id=17030))
        ads += [make_ad(100 + i, "iPhone 13 128GB", 1500 + i * 100, cat_id=17010) for i in range(1, 7)]
        deals, stats = kufar.find_query_deals(ads, query="чехол iphone 13", min_group=5)
        self.assertEqual([d["ad_id"] for d in deals], [99])
        self.assertEqual(stats["groups"][0]["name"], "Аксессуары для телефонов")

    def test_services_and_wanted_are_skipped(self):
        ads = [make_ad(i, "Ремонт квартир", 100 + i * 10, cat_id=13190,
                       kind_labels=["Исполнителя"]) for i in range(1, 7)]
        ads.append(make_ad(99, "Ремонт квартир", 30, cat_id=13190, kind_labels=["Исполнителя"]))
        ads += [make_ad(200 + i, "Квартира у метро", 50000, cat_id=7040) for i in range(1, 7)]
        deals, stats = kufar.find_query_deals(ads, query="квартира", min_group=5)
        self.assertEqual(deals, [])
        self.assertEqual(stats["total"], 0)

    def test_no_deals_returns_cheapest(self):
        ads = [make_ad(i, "Холодильник Атлант", 300 + i * 5, cat_id=15020) for i in range(1, 7)]
        deals, stats = kufar.find_query_deals(ads, query="холодильник", min_group=5)
        self.assertEqual(deals, [])
        self.assertEqual([a["ad_id"] for a in stats["cheapest"]], [1, 2, 3])

    def test_junk_is_filtered_in_query(self):
        ads = [make_ad(i, "iPhone 13 128GB", 1500 + i * 50, cat_id=17010) for i in range(1, 7)]
        ads.append(make_ad(90, "iPhone 13 128GB неисправен", 300, cat_id=17010))
        ads.append(make_ad(91, "iPhone 13 реплика", 200, cat_id=17010))
        ads.append(make_ad(92, "iPhone 13 128GB", 5, cat_id=17010))  # дешевле 10 BYN
        deals, _ = kufar.find_query_deals(ads, query="iphone 13", min_group=5)
        ids = [d["ad_id"] for d in deals]
        for junk in (90, 91, 92):
            self.assertNotIn(junk, ids)


class TestStorage(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.db = Storage(self.path)

    def tearDown(self):
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.path + suffix)
            except OSError:
                pass

    def test_user_and_subs_lifecycle(self):
        self.db.ensure_user(1, 100, 0.30)
        self.db.add_sub(1, 17010, 0.30)
        self.db.add_sub(1, 16040, 0.30)
        self.assertEqual([s["cat_id"] for s in self.db.subs(1)], [16040, 17010])

        self.db.set_threshold(1, 0.25)
        self.assertEqual(self.db.get_user(1)["threshold"], 0.25)
        self.assertTrue(all(s["threshold"] == 0.25 for s in self.db.subs(1)))

        active = self.db.active_subs()
        self.assertEqual(len(active), 2)
        self.assertEqual(active[0]["chat_id"], 100)

        self.db.set_paused(1, True)
        self.assertTrue(all(s["paused"] for s in self.db.active_subs()))
        self.db.set_paused(1, False)
        self.assertFalse(any(s["paused"] for s in self.db.active_subs()))

        self.db.remove_sub(1, 17010)
        self.assertEqual([s["cat_id"] for s in self.db.subs(1)], [16040])
        self.db.remove_all_subs(1)
        self.assertEqual(self.db.subs(1), [])

    def test_seen_and_sent_deduplication(self):
        self.db.mark_seen([(10, "17010:0", 1000), (11, "17010:0", 1000)])
        self.assertEqual(self.db.seen_ids([10, 11, 12], "17010:0"), {10, 11})
        self.assertEqual(self.db.seen_ids([10, 11, 12], "17010:7"), set())  # другой регион — своя история

        self.assertFalse(self.db.was_sent(1, 10))
        self.db.mark_sent(1, 10)
        self.db.mark_sent(1, 10)  # повтор не ломает вставку
        self.assertTrue(self.db.was_sent(1, 10))
        self.assertFalse(self.db.was_sent(2, 10))

    def test_prune_removes_old_rows(self):
        now = int(time.time())
        old = now - 30 * 86400
        self.db.mark_seen([(1, "16040:0", old), (2, "16040:0", now)])
        self.db.mark_sent(1, 1)
        self.db._conn.execute("UPDATE sent SET ts=? WHERE ad_id=1", (old,))
        self.db._conn.commit()
        self.db.prune(14)
        self.assertEqual(self.db.seen_ids([1, 2], "16040:0"), {2})
        self.assertFalse(self.db.was_sent(1, 1))

    def test_per_category_settings_and_reset(self):
        self.db.ensure_user(1, 100, 0.30)
        self.db.add_sub(1, 16040, 0.30)
        self.db.update_sub(1, 16040, threshold=0.15, region=7, price_min=1000, price_max=2000,
                           exclude_company=1, include_words="m1,16gb", exclude_words="2015")
        s = self.db.get_sub(1, 16040)
        self.assertEqual((s["threshold"], s["region"], s["price_min"], s["price_max"],
                          s["exclude_company"], s["include_words"], s["exclude_words"]),
                         (0.15, 7, 1000.0, 2000.0, 1, "m1,16gb", "2015"))
        # настройки одной категории не трогают другую
        self.db.add_sub(1, 17010, 0.30)
        self.assertEqual(self.db.get_sub(1, 17010)["region"], 0)
        self.db.reset_sub(1, 16040, 0.30)
        s = self.db.get_sub(1, 16040)
        self.assertEqual((s["threshold"], s["region"], s["price_min"], s["price_max"],
                          s["exclude_company"], s["include_words"], s["exclude_words"]),
                         (0.30, 0, None, None, 0, "", ""))

    def test_migration_from_old_schema(self):
        import sqlite3
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE users(user_id INTEGER PRIMARY KEY, chat_id INTEGER,
                               threshold REAL DEFAULT 0.30, paused INTEGER DEFAULT 0, updated_at INTEGER DEFAULT 0);
            CREATE TABLE subs(user_id INTEGER, cat_id INTEGER, threshold REAL, created_at INTEGER,
                              PRIMARY KEY(user_id, cat_id));
            CREATE TABLE seen(ad_id INTEGER PRIMARY KEY, ts INTEGER);
            CREATE TABLE sent(user_id INTEGER, ad_id INTEGER, ts INTEGER, PRIMARY KEY(user_id, ad_id));
            INSERT INTO users VALUES(5, 5, 0.25, 0, 0);
            INSERT INTO subs VALUES(5, 17010, 0.25, 1700000000);
            INSERT INTO seen VALUES(1, 1700000000);
            """
        )
        conn.commit()
        conn.close()
        db = Storage(path)
        try:
            sub = db.get_sub(5, 17010)
            self.assertEqual(sub["threshold"], 0.25)  # старая подписка на месте
            self.assertEqual(sub["region"], 0)        # новые колонки добавились со значениями по умолчанию
            self.assertEqual(sub["include_words"], "")
            self.assertEqual(db.active_subs()[0]["chat_id"], 5)
            db.mark_seen([(42, "17010:7", 123)])
            self.assertEqual(db.seen_ids([42], "17010:7"), {42})
        finally:
            for suffix in ("", "-journal", "-wal", "-shm"):
                try:
                    os.remove(path + suffix)
                except OSError:
                    pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
