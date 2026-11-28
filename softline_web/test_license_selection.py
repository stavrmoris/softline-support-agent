"""Regression coverage for catalog sizing, independent of model output."""
import unittest

from softline_catalog.catalog import DATABASE
from softline_catalog.discovery import ManufacturerDiscovery
from softline_catalog.licensing import covers, sale_units_for, valid_quantity
from softline_catalog.search_engine import SearchEngine
from softline_web.license_selection import requested_scope, shortlist


class CoverageTests(unittest.TestCase):
    def test_discrete_values_ranges_and_open_bounds_use_membership(self):
        product = {"params": {"К-во узлов": ["10", "20–25", "от 100", "другое или отсутствует"]}}
        for count in (10, 20, 25, 100, 600):
            self.assertTrue(covers(product, count))
        for count in (9, 11, 19, 26, 50, 99):
            self.assertFalse(valid_quantity(product, count))
        self.assertTrue(covers({"description": "К-во узлов от 50 до 99 • Срок: 12 мес."}, 50))
        self.assertFalse(covers({"description": "Минимальная покупка: от 100 шт."}, 50))
        self.assertFalse(valid_quantity({"description": "Минимальная покупка: от 100 шт."}, 50))
        self.assertTrue(covers({"params": {"К-во узлов": ["от 50", "до 99"]}}, 50))
        self.assertFalse(covers({"params": {"К-во узлов": ["от 50", "до 99"]}}, 100))
        self.assertTrue(covers({"params": {"К-во узлов": ["до 25"]}}, 25))

    def test_package_is_not_priced_per_device_and_dimensions_do_not_mix(self):
        package = {"name": "Редакция на 1 год и 50 узлов", "params": {"К-во узлов": ["50"]}}
        self.assertEqual(sale_units_for(package, 50), 1)
        self.assertIsNone(sale_units_for(package, 51))
        self.assertIsNone(sale_units_for(package, 50, "users"))
        users = {"params": {"К-во пользователей до": ["30"]}}
        self.assertTrue(covers(users, 15, "users"))
        self.assertIsNone(sale_units_for(users, 15, "users"))


class LiveSnapshotTests(unittest.TestCase):
    def setUp(self):
        if not DATABASE.exists():
            self.skipTest("Catalog snapshot is required")
        self.engine = SearchEngine(semantic=False)
        self.addCleanup(self.engine.close)

    def test_vendor_group_and_limits_find_all_three_exact_tiers(self):
        question = "Мне нужен Kaspersky для 50 компьютеров компании на год. Какие варианты есть и сколько они стоят?"
        vendor, = ManufacturerDiscovery(self.engine.catalog).named_vendors(question)
        sized = shortlist(self.engine.catalog, vendor, requested_scope(question), question=question)
        self.assertEqual([(row["sku"], price["total_minor"]) for row, price in sized], [
            ("KL4863RAQFS", 13576500), ("KL4867RAQFS", 19701000), ("KL4210RAQFS", 30519000),
        ])
        group = sized[0][0]["group_id"]
        variants = self.engine.list_variants(group, limit=12, min_nodes=50, vendor=vendor,
            filters={"Срок действия": "12 мес.", "Тип лицензии": "Полная версия", "Тип организации": "Коммерческая"})
        skus = {row["sku"] for row in variants}
        self.assertIn("KL4863RAQFS", skus)
        self.assertNotIn("KL4863RARFS", skus)
        self.assertNotIn("KL4863RASFS", skus)
        result = self.engine.search("Kaspersky Endpoint Security для бизнеса Стандартный",
            intent="product", limit=1, variants_per_group=1, min_nodes=50, vendor=vendor, available=True,
            filters={"Срок действия": "12 мес.", "Тип лицензии": "Полная версия", "Тип организации": "Коммерческая"})
        self.assertEqual([row["sku"] for row in result["results"]], ["KL4863RAQFS"])

    def test_desktop_packages_from_other_vendors_have_one_sale_unit(self):
        discovery = ManufacturerDiscovery(self.engine.catalog)
        for brand in ("Dr.Web", "PRO32"):
            with self.subTest(brand=brand):
                question = f"Мне нужен {brand} для 50 компьютеров компании на год."
                vendor, = discovery.named_vendors(question)
                rows = shortlist(self.engine.catalog, vendor, requested_scope(question), question=question)
                self.assertTrue(rows)
                for row, estimate in rows:
                    self.assertEqual(row["vendor"], vendor)
                    self.assertEqual(row["license_coverage"]["package"], 50)
                    self.assertEqual(estimate["quantity"], 1)
                    self.assertEqual(estimate["total_minor"], row["price_minor"])
