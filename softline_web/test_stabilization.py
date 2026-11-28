import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from softline_agent.agent import tool_result_for_model
from softline_agent.telemetry import measurement, model_context
from softline_catalog.discovery import ManufacturerDiscovery
from softline_catalog.licensing import coverage_intervals, estimate_for, position_kind, requested_quantities, sale_units_for
from softline_web.commercial import discount_request
from softline_web.export_metrics import export
from softline_web.operator_store import OperationsStore
from softline_web.quote_intent import invoice_requested, quote_lines, quote_requested
from softline_web.recommendations import direct_lookup, linked_offers, named_candidates, purchase_clauses, sku_tokens
from softline_web.server import Runtime, operator_requested


class StabilizationTests(unittest.TestCase):
    def test_named_configuration_excludes_renewals_and_other_capacity(self):
        def row(sku, name):
            return {"sku": sku, "name": name, "params": {"Срок действия": ["12 мес."]},
                    "price_minor": 10000, "currency": "RUB", "available": True}

        choices = [
            row("renewal", "Анализатор Orion 7, продление включает компонент Monitor, на 40 IP"),
            row("larger", "Анализатор Orion 7, лицензия включает компонент Monitor, на 400 IP"),
            row("base", "Анализатор Orion 7, лицензия без компонента Monitor, на 40 IP"),
            row("wanted", "Анализатор Orion 7, лицензия включает компонент Monitor, на 40 IP"),
        ]
        catalog = SimpleNamespace(lexical_candidates=lambda *_args, **_kwargs: choices)
        rows = named_candidates(catalog, "Анализатор Orion 7, лицензия включает компонент Monitor на 1 год, на 40 IP")
        self.assertEqual([entry["sku"] for entry in rows], ["wanted"])
        self.assertEqual(position_kind({"name": "Установочный комплект бессрочный"}), "media")
        self.assertEqual(position_kind({"name": "Программа", "params": {"Тип лицензии": ["Подписка"]}}), "license")

    def test_sale_requirements_and_tool_payload(self):
        self.assertTrue(invoice_requested("Можете прислать счёт на Orion Studio?"))
        self.assertTrue(quote_requested("Можете прислать КП на Orion Studio?"))
        parts = purchase_clauses("Отправьте КП на Orion Studio на 1 год — 2 шт., Nova Office бессрочная — 7 шт.")
        self.assertEqual(parts, [("Отправьте КП на Orion Studio на 1 год", 2), ("Nova Office бессрочная", 7)])
        self.assertEqual(purchase_clauses("Нужно 10 лицензий Orion Studio. По 10 шт. годовой и бессрочной для сравнения?"), [])
        payload = tool_result_for_model({"offer_id": "1", "price_minor": 100, "match_signals": {"title": 1},
                                         "params": {"Версия": ["Не определено"], "Срок действия": ["12 мес."]}})
        self.assertEqual(payload, {"offer_id": "1", "price_rub": "1.00", "params": {"Срок действия": ["12 мес."]}})

    def test_url_is_a_catalog_identity_not_an_article(self):
        url = "https://store.softline.ru/vendor/edition-9001/"
        row = {"offer_id": "9001", "url": url, "sku": "APP-25"}
        catalog = SimpleNamespace(get_offer={"9001": row}.get)
        message = f"Проверьте {url}#description на совместимость с APP-25"
        self.assertEqual(sku_tokens(message), ["APP-25"])
        self.assertEqual(linked_offers(catalog, message), [row])
        self.assertEqual(linked_offers(catalog, url.replace("/vendor/", "/other/")), [])
        self.assertFalse(direct_lookup(message))
        self.assertTrue(direct_lookup("Сколько стоят две лицензии APP-25?"))
        self.assertFalse(direct_lookup("Сколько стоят две лицензии APP-25 и как их продлить?"))

    def test_generic_vendor_word_is_not_a_requirement(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE offers (vendor, vendor_key, url)")
            db.execute("INSERT INTO offers VALUES (?, ?, ?)", (
                "Acme Professional", "acme professional", "https://store.softline.ru/acme/app-80/"))
            discovery = ManufacturerDiscovery(SimpleNamespace(db=db))
            self.assertEqual(discovery.named_vendors("Нужен Sketch Professional"), set())
            self.assertEqual(discovery.named_vendors("Только Acme"), {"Acme Professional"})

    def test_quantities_keep_their_dimensions_and_article_bindings(self):
        mail = {"offer_id": "mail", "sku": "MAIL-150", "name": "Шлюз по количеству почтовых адресов",
                "sales_notes": "Кол-во от 150 до 249 шт.", "currency": "RUB", "price_minor": 2200}
        server = {"offer_id": "server", "sku": "SERV-5", "name": "Пакет на 5 серверов"}
        self.assertEqual(coverage_intervals(mail, "mailboxes"), [(150, 249)])
        self.assertEqual(coverage_intervals(mail, "nodes"), [])
        self.assertEqual(requested_quantities("Нужно 150 ящиков"), [("mailboxes", 150)])
        self.assertEqual(estimate_for(mail, 150)["total_minor"], 330000)
        self.assertIsNone(estimate_for(mail, 149))
        self.assertEqual(sale_units_for(server, 3, "servers"), 1)
        self.assertIsNone(sale_units_for(server, 3, "installs"))
        self.assertEqual(requested_quantities("два узла, 150 почтовых ящиков и 1 000 виртуальных машин"),
                         [("nodes", 2), ("mailboxes", 150), ("vms", 1000)])
        lines = quote_lines([mail, server], "КП на MAIL-150 для 150 почтовых ящиков и SERV-5 для 3 серверов")
        self.assertEqual([(line["offer_id"], line["quantity"]) for line in lines], [("mail", 150), ("server", 1)])
        self.assertEqual(quote_lines([mail, server], "MAIL-150 для 3 серверов и SERV-5 для 150 почтовых ящиков"), [])

    def test_handoff_intent_and_discount_intent(self):
        self.assertTrue(operator_requested("Человек, оператор, оператор, оператор."))
        self.assertTrue(operator_requested("Как оформить закупку? Человек, оператор, оператор."))
        self.assertTrue(operator_requested("Спасибо. Теперь подключите оператора"))
        self.assertFalse(operator_requested("Не подключайте оператора"))
        self.assertFalse(operator_requested("Что сказал оператор?"))
        self.assertIsNone(discount_request("Скидки есть?"))
        self.assertEqual(discount_request("Не хочу скидку 5%"), 0)
        self.assertEqual(discount_request("Примени скидку 3%"), 300)

    def test_purchase_state_and_discount_scope_survive_new_store_instances(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "ops.sqlite3"
            store = OperationsStore(path)
            sid = "purchase"
            store.ensure_conversation(sid)
            state = {"consultation": {"budget": 50000, "requirements": "2 лицензии"},
                     "discount": {"bps": 500, "lines": [["a", 2, 12345]]},
                     "quote": {"pending": True, "rows": [{"offer_id": "a", "quantity": 2}]}}
            store.save_purchase_state(sid, state)
            runtime = Runtime.__new__(Runtime)
            runtime.operations = OperationsStore(path)
            prices = {"a": {"offer_id": "a", "price_minor": 12345}}
            runtime.engine = SimpleNamespace(get_offer=prices.get)
            self.assertEqual(runtime.operations.purchase_state(sid), state)
            self.assertEqual(runtime.discount_for(sid, [{"offer_id": "a", "quantity": 2}]), 500)
            self.assertEqual(runtime.discount_for(sid, [{"offer_id": "a", "quantity": 3}]), 0)
            self.assertEqual(runtime.discount_for("other", [{"offer_id": "a", "quantity": 2}]), 0)
            prices["a"]["price_minor"] += 1
            self.assertEqual(runtime.discount_for(sid, [{"offer_id": "a", "quantity": 2}]), 0)

    def test_metrics_keep_missing_usage_and_tariffs_distinct(self):
        env = {"SOFTLINE_LLM_TARIFF_CURRENCY": "RUB", "SOFTLINE_LLM_TARIFF_MODEL": "model",
               "SOFTLINE_LLM_INPUT_PER_MILLION": "2", "SOFTLINE_LLM_OUTPUT_PER_MILLION": "5"}
        with TemporaryDirectory() as folder, patch.dict(os.environ, env):
            store = OperationsStore(Path(folder) / "ops.sqlite3")
            with model_context(conversation_id="case", channel="client", purpose="dialogue"):
                store.log_model_call(measurement("model", {"prompt_tokens": 1000, "completion_tokens": 100,
                                                           "total_tokens": 1100}, 300, None))
                store.log_model_call(measurement("model", {}, 120, "unavailable"))
            with model_context(conversation_id="case", channel="copilot", purpose="handoff_summary"):
                store.log_model_call(measurement("other", {"prompt_tokens": 50, "completion_tokens": 41}, 100, None))
            data = export(store.path, "case")
            self.assertEqual(len(data["by_request"]), 2)
            self.assertEqual(data["total"]["total_tokens"], {"reported_total": 1100, "reported_calls": 1})
            self.assertEqual(data["total"]["reported_cost_by_currency"], {"RUB": "0.0025"})
            self.assertEqual(data["total"]["unknown_cost_calls"], 2)
            self.assertNotIn("prompt", json.dumps(data).replace("prompt_tokens", ""))


if __name__ == "__main__":
    unittest.main()
