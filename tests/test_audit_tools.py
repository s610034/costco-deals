import datetime, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import audit_site as a
import fix_product as f

CARD = '''<div class="card" id="p_1" data-cat="__x"><a href="https://www.costco.com.tw/x/p/1" class="card-link">
<div class="badge">-25.0%</div><p class="card-name">測試</p><p class="deal-period">📅 2026/11/30(一)-2026/12/20</p>
<span class="orig">$1,000</span><span class="sale">$750</span><p class="card-save">省 $250</p></a>
<button class="change-cat-btn" onclick="x()"></button></div>'''


class AuditTest(unittest.TestCase):
    def test_parse_and_local_checks(self):
        c = a.parse_cards(CARD)[0]
        self.assertEqual((c["orig"], c["sale"], c["save"], c["code"]), (1000, 750, 250, "1"))
        self.assertEqual(a.local_checks([c], datetime.date(2026, 12, 1)), [])
        kinds = {i["issue"] for i in a.local_checks([c], datetime.date(2026, 12, 21))}
        self.assertEqual(kinds, {"EXPIRED"})
        c["save"] = 200
        self.assertIn("ARITHMETIC", {i["issue"] for i in a.local_checks([c], datetime.date(2026, 12, 1))})

    def test_compare(self):
        c = a.parse_cards(CARD)[0]
        off = {"原價": 1000, "折扣金額": 250, "折扣後售價": 750, "原價來自標籤": True}
        self.assertEqual(a.compare_with_official(c, off)[0], "OK")
        off["原價"], off["折扣後售價"] = 1100, 850
        self.assertEqual(a.compare_with_official(c, off)[0], "MISMATCH")
        self.assertEqual(a.compare_with_official(c, {"原價": 1000, "原價來自標籤": False})[0], "AMBIGUOUS")
        self.assertEqual(a.compare_with_official(c, None)[0], "NOT_FOUND")


class FixToolTest(unittest.TestCase):
    def test_price_rules(self):
        ok = {"原價": 1599, "折扣金額": 340, "折扣後售價": 1259}
        e, _ = f.validate_price("1", ok, "https://www.costco.com.tw/p/1", None)
        self.assertEqual(e, [])
        e, _ = f.validate_price("1", dict(ok, 折扣後售價=999), "https://www.costco.com.tw/p/1", None)
        self.assertTrue(e)
        e, _ = f.validate_price("1", ok, "https://evil.example/p/1", None)
        self.assertTrue(e)
        e, _ = f.validate_price("1", ok, "https://www.costco.com.tw/p/2", None)
        self.assertTrue(e)
        e, _ = f.validate_price("1", {"原價": 5}, "https://www.costco.com.tw/p/1", None)
        self.assertTrue(e)

    def test_readonly(self):
        import sqlite3
        c = f.connect_readonly()
        with self.assertRaises(sqlite3.OperationalError):
            c.execute("update products_master set 原價=1 where 商品編號='0'")
        c.close()


if __name__ == "__main__":
    unittest.main()


class SightingOrigTest(unittest.TestCase):
    def test_sale_only_has_no_original(self):
        from generate_html import sighting_original_price as g
        self.assertIsNone(g({"特價": 299}))
        self.assertIsNone(g({"特價": 299, "折扣": None, "原價": None}))
        self.assertEqual(g({"特價": 299, "折扣": 100}), 399)
        self.assertEqual(g({"特價": 299, "原價": 450}), 450)


class FreshnessTest(unittest.TestCase):
    def test_period_end_dots(self):
        from generate_html import parse_period_end as pe
        self.assertEqual(pe("2026.12.07~2026.12.20"), datetime.date(2026, 12, 20))
        self.assertEqual(pe("2026/12/21(一)-2027/01/17"), datetime.date(2027, 1, 17))

    def test_sighting_fresh(self):
        from generate_html import sighting_deal_is_fresh as fr
        f = datetime.date(2026, 12, 21); t = datetime.date(2026, 12, 21)
        self.assertFalse(fr({"期限": "11/22"}, f, t))
        self.assertFalse(fr({"期限": "12/14"}, f, t))
        self.assertTrue(fr({"期限": "12/21"}, f, t))
        self.assertTrue(fr({"期限": "1/3"}, f, t))
        self.assertFalse(fr({"照片URL": "x/LINE_ALBUM_隱藏優惠_260921_25.jpg"}, f, t))
        self.assertTrue(fr({"照片URL": "x/LINE_ALBUM_隱藏優惠_261211_15.jpg"}, f, t))
        self.assertTrue(fr({}, f, t))

    def test_needs_price_check(self):
        from generate_html import needs_price_check as n
        self.assertTrue(n({"資料來源": "daybuy", "原價": 469, "折扣後售價": 33}))
        self.assertTrue(n({"資料來源": "daybuy", "原價": 569, "折扣後售價": 90}))
        self.assertFalse(n({"資料來源": "official", "原價": 469, "折扣後售價": 33}))
        self.assertFalse(n({"資料來源": "daybuy", "原價": 1000, "折扣金額": 400, "折扣後售價": 600}))
        self.assertFalse(n({"資料來源": "daybuy", "原價": 1000, "折扣後售價": 700}))
