import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import crawl_all_products as c


class Page:
    def __init__(self): self.closed = False
    def close(self): self.closed = True


class Ctx:
    def __init__(self): self.pages = []
    def new_page(self):
        self.pages.append(Page()); return self.pages[-1]


class RetryTest(unittest.TestCase):
    def setUp(self):
        self.orig = (c.scrape_category, c.log)
        c.log = lambda m: None

    def tearDown(self):
        c.scrape_category, c.log = self.orig

    def test_retry_uses_fresh_page(self):
        calls = []
        def fake(page, *a):
            calls.append(page)
            if len(calls) == 1:
                raise c.PWError("Navigation is interrupted by another navigation")
            return [1]
        c.scrape_category = fake
        ctx = Ctx()
        self.assertEqual(c.scrape_with_retry(ctx, "u", "n", "m"), ([1], None))
        self.assertIsNot(calls[0], calls[1])
        self.assertTrue(all(p.closed for p in ctx.pages))

    def test_gives_up_without_raising(self):
        def fake(page, *a): raise c.PWTimeout("Page.goto: Timeout 20000ms exceeded")
        c.scrape_category = fake
        products, err = c.scrape_with_retry(Ctx(), "u", "n", "m")
        self.assertIsNone(products)
        self.assertIsNotNone(err)


if __name__ == "__main__":
    unittest.main()
