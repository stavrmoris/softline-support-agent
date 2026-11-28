import unittest

from softline_agent.product_page import ProductPages
from softline_catalog.licensing import estimate_for
from softline_web.commercial import apply_discount, discount_request
from softline_web.server import QuoteTools
from softline_web.quote_pdf import render_quote


class Catalog:
    def __init__(self, offer):
        self.offer = offer

    def run(self, name, arguments):
        return {"status": "found", **self.offer}


class CommercialTests(unittest.TestCase):
    def setUp(self):
        self.product = {"offer_id": "example", "sku": "TEST-100", "name": "Пакет на 25 ПК",
                        "price_minor": 10000, "currency": "RUB", "available": False, "params": {}}
        self.request = {"items": [{"offer_id": "example", "quantity": 2}], "customer": "Тестовая организация",
                        "inn": "1234567894", "kpp": "123456789"}

    def test_priced_offer_without_stock_and_market_price_validation(self):
        tools = QuoteTools(Catalog(self.product))
        self.assertEqual(estimate_for(self.product, 2)["total_minor"], 20000)
        draft = tools.run("prepare_quote", self.request, discount_bps=500)
        item = draft["items"][0]
        self.assertTrue(item["supply_unconfirmed"])
        self.assertEqual(item["total_minor"], 19000)
        pdf = render_quote(draft)
        import pymupdf
        with pymupdf.open(stream=pdf, filetype="pdf") as doc:
            contents = doc[0].get_text()
            self.assertIn("Поставку подтверждает менеджер", contents)
            self.assertIn("1234567894", contents)
            self.assertIn("190,00", contents)
        self.product["price_minor"] = None
        self.assertEqual(tools.run("prepare_quote", self.request)["error"], "price_unknown")

    def test_draft_rejects_malformed_requisites(self):
        tools = QuoteTools(Catalog(self.product))
        for field, value, error in (("inn", "1234567890", "invalid_inn"),
                                    ("kpp", "000000000", "invalid_kpp"),
                                    ("customer", "  «»  ", "invalid_customer")):
            self.assertEqual(tools.run("prepare_quote", {**self.request, field: value})["error"], error)

    def test_discount_is_bounded_and_uses_catalog_amount_each_time(self):
        original = estimate_for(self.product, 2)
        self.assertEqual(discount_request("Скидка 8,5%"), 850)
        self.assertIsNone(discount_request("Как купить программу?"))
        self.assertEqual(apply_discount(original, 500), apply_discount(original, 500))
        for value in (-1, 501, True):
            with self.assertRaises(ValueError):
                apply_discount(original, value)

    def test_allowlist_rejects_wrong_domains_and_untrusted_url_formats(self):
        pages = ProductPages()
        for url in ("https://store.softline.ru.evil.example/a/b/", "http://store.softline.ru/a/b/",
                    "https://store.softline.ru@localhost/a/b/", "https://store.softline.ru/"):
            self.assertEqual(pages.read({"url": url})["status"], "unapproved_url")
