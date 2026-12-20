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
        self.db.mark_seen([(10, 1000), (11, 1000)])
        self.assertEqual(self.db.seen_ids([10, 11, 12]), {10, 11})

        self.assertFalse(self.db.was_sent(1, 10))
        self.db.mark_sent(1, 10)
        self.db.mark_sent(1, 10)  # повтор не ломает вставку
        self.assertTrue(self.db.was_sent(1, 10))
        self.assertFalse(self.db.was_sent(2, 10))

    def test_prune_removes_old_rows(self):
        now = int(time.time())
        old = now - 30 * 86400
        self.db.mark_seen([(1, old), (2, now)])
        self.db.mark_sent(1, 1)
        self.db._conn.execute("UPDATE sent SET ts=? WHERE ad_id=1", (old,))
        self.db._conn.commit()
        self.db.prune(14)
        self.assertEqual(self.db.seen_ids([1, 2]), {2})
        self.assertFalse(self.db.was_sent(1, 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
