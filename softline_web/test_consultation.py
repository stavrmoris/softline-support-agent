"""Contract and composer acceptance tests based on the supplied development fixtures."""
import json
from pathlib import Path
import sqlite3
import unittest
from types import SimpleNamespace

from softline_agent.agent import SupportAgent
from softline_agent.consultation import Consultation, SUBMIT, dialogue_examples, few_shot, parse_result
from softline_agent.licensing import individually_licensed
from softline_agent.test_agent import TestModel, TestTools, call
from softline_web.answer_blocks import compose, customer_summary
from softline_web.recommendations import exact_catalog_question, missing_skus, quantity_followup, requested_budget, user_quantities

CASES = json.loads((Path(__file__).resolve().parents[1] / "softline_few_shot_examples.json").read_text())["cases"]


def fixtures(case):
    result = Consultation.model_validate(case["expected_result"])
    evidence = case["evidence"]
    groups = {key: group.role for group in result.groups for key in group.offer_ids}
    offers = {row["offer_id"]: {"sku": None, **row, "category_id": groups.get(row["offer_id"]),
                                "group_id": "editions" if case["id"] == "02_editions" else None}
              for row in evidence.get("offers", [])}
    estimates = {row["offer_id"]: row for row in evidence.get("estimates", [])}
    checks = {row["offer_id"]: {row["status"]} for row in evidence.get("checks", []) if row.get("offer_id")}
    sources = {row["url"]: row["title"] for row in evidence.get("sources", [])}
    return result, offers, estimates, checks, sources


class ConsultationTests(unittest.TestCase):
    def test_all_examples(self):
        for case in CASES:
            with self.subTest(case=case["id"]):
                result, offers, estimates, checks, sources = fixtures(case)
                blocks, products = compose(result, offers=offers, estimates=estimates, checks=checks, sources=sources,
                                           quote=case["evidence"].get("quote_result"),
                                           budget_minor=result.requirements.get("budget_minor"))
                types = [b["type"] for b in blocks]
                for required in case["expected_ui"]:
                    if required == "products_optional":
                        continue
                    if required == "choices_or_text":
                        self.assertTrue("choices" in types or "question" in types)
                    else:
                        self.assertIn(required, types)
                if len(result.groups) < 2:
                    self.assertNotIn("bundle", types)
                for row in products.values():
                    self.assertIn(row["offer_id"], offers)
                    if row.get("estimate"):
                        estimate = row["estimate"]
                        self.assertEqual(estimate["total_minor"], row["price_minor"] * estimate["quantity"])
                        if not row["available"]:
                            self.assertEqual(row["status_label"], "Поставка требует подтверждения")
                            self.assertTrue(row["quote_eligible"])
                self.assertFalse(any(b.get("available") for b in blocks if b["type"] == "operator_action"))
                if case["id"] == "05_bundle":
                    budget = next(b for b in blocks if b["type"] == "budget")
                    self.assertEqual(budget["total_minor"], 22000000)
                    self.assertEqual(budget["remaining_minor"], 3000000)
                    self.assertTrue(budget["provisional"])
                if case["id"] in ("06_price_unknown", "09_compatibility"):
                    self.assertFalse(any("estimate" in row for row in products.values()))
                if case["id"] == "14_quote_confirmed":
                    self.assertEqual(types, ["answer", "quote_attachment"])

    def test_foreign_vendor_options_are_verified_and_never_summed(self):
        result, offers, prices, _, _ = fixtures(CASES[1])
        result.groups[0].offer_ids.append("fabricated")
        ids = list(offers)
        offers[ids[1]]["category_id"] = "different-category"
        offers[ids[1]]["group_id"] = "different-family"
        prices[ids[0]]["total_minor"] += 1
        blocks, rows = compose(result, offers=offers, estimates=prices)
        self.assertNotIn("fabricated", rows)
        self.assertNotIn("estimate", rows[ids[0]])
        self.assertEqual(rows[ids[1]]["estimate"]["total_minor"], 19500000)
        self.assertFalse({"comparison", "bundle", "budget"} & {block["type"] for block in blocks})

    def test_tier_boundaries_and_wrong_prices(self):
        result, offers, prices, checks, _ = fixtures(next(case for case in CASES if case["id"] == "15_followup_tier"))
        result.groups[0].offer_ids = ["fx15a"]
        prices["fx15a"] = {"quantity": 10, "total_minor": 2700000}
        blocks, rows = compose(result, offers=offers, estimates=prices, checks=checks)
        self.assertNotIn("estimate", rows["fx15a"])
        self.assertIn("issues", {block["type"] for block in blocks})

    def test_unknown_or_mismatched_parts_never_become_order_ready(self):
        result, offers, prices, _, _ = fixtures(CASES[4])
        result.status, result.next_action = "ready", "offer_quote"
        result.issues = []
        blocks, _ = compose(result, offers=offers, estimates=prices, checks={"fx05c": {"unknown"}})
        bundle = next(b for b in blocks if b["type"] == "bundle")
        self.assertTrue(bundle["provisional"])

    def test_few_shot_uses_only_two_examples_and_no_ui_rules(self):
        prompt = few_shot("Как оформить пробную лицензию?")
        data = json.loads(prompt.splitlines()[-1])
        self.assertEqual(len(dialogue_examples()), len(CASES))
        self.assertEqual(len(data), 2)
        self.assertEqual(set(data[0]), {"user_message", "context", "evidence", "expected_result"})
        self.assertEqual(data[0]["expected_result"]["intent"], "knowledge")

    def test_bad_structured_result_can_be_repaired_without_leaking_json(self):
        model = TestModel({"content": '{"intent":'}, {"content": "Уточните тип лицензии."})
        agent = SupportAgent(model, TestTools(), semantic_mode=True, tool_specs=[SUBMIT])
        self.assertEqual(agent.ask("Какую лицензию для новой компании выбрать?"), "Уточните тип лицензии.")
        self.assertIsNone(agent.semantic_result)
        self.assertTrue(parse_result('{"intent":')[2])

    def test_submit_tool_transports_the_contract_not_ui(self):
        result, *_ = fixtures(CASES[0])
        model = TestModel(call("submit", "submit_answer", result.model_dump_json()))
        agent = SupportAgent(model, TestTools(), semantic_mode=True, tool_specs=[SUBMIT])
        self.assertEqual(agent.ask("Сколько стоят две лицензии драйвера?"), result.summary)
        self.assertEqual(agent.semantic_result, result)

    def test_plain_answer_can_be_completed_as_semantics(self):
        result, *_ = fixtures(CASES[1])
        model = TestModel({"content": "Есть несколько редакций."}, {"content": result.model_dump_json()})
        agent = SupportAgent(model, TestTools(), semantic_mode=True, tool_specs=[SUBMIT])
        self.assertEqual(agent.ask("Какая редакция лучше для офиса?"), result.summary)
        self.assertEqual(agent.semantic_result, result)

    def test_no_pdf_or_operator_claim_without_evidence(self):
        result, offers, estimates, _, _ = fixtures(CASES[13])
        blocks, _ = compose(result, offers=offers, estimates=estimates)
        self.assertNotIn("quote_attachment", {b["type"] for b in blocks})
        for claim in ("PDF сформирован", "Оператор подключён", "Запрос на подключение оператора передан.",
                      "Цена 5 000 ₽", "Продукт fx14"):
            self.assertNotEqual(customer_summary(claim), claim)
        self.assertEqual(customer_summary("Подходит для рабочих станций. Стоит 135,8 тыс. ₽."),
                         "Подходит для рабочих станций.")

    def test_changed_quantity_and_budget_are_separate(self):
        self.assertEqual(user_quantities("А если 10 устройств до 250 000 рублей?"), {10})
        self.assertEqual(requested_budget("бюджет — 250 000 ₽"), 25000000)
        self.assertIsNone(requested_budget("до 20 сотрудников"))
        self.assertEqual(user_quantities("Для 20 сотрудников нужно две лицензии", sale_units_only=True), {2})
        self.assertFalse(individually_licensed({"name": "Лицензия на 5 ПК"}))
        self.assertTrue(individually_licensed({"name": "Лицензия на 1 ПК"}))

    def test_identifier_absence_and_written_quantity(self):
        with sqlite3.connect(":memory:") as db:
            db.create_function("normalize", 1, str.lower)
            db.execute("CREATE TABLE offers (offer_id, sku_key, available)")
            db.execute("INSERT INTO offers VALUES ('new-offer', 'new-app-17', 1)")
            catalog = SimpleNamespace(db=db, get_offer=lambda key: {"offer_id": key, "sku": "NEW-APP-17"})
            rows, quantity, compare = exact_catalog_question(catalog, "Сколько стоят две лицензии NEW-APP-17?")
            self.assertEqual((rows[0]["offer_id"], quantity, compare), ("new-offer", 2, False))
            self.assertEqual(missing_skus(catalog, "Сколько стоят две лицензии OLD-APP-18?"), ["OLD-APP-18"])
            self.assertEqual(missing_skus(catalog, "Есть ли версии x86-64?"), [])

    def test_followup_only_reprices_when_other_requirements_are_unchanged(self):
        self.assertTrue(quantity_followup("А если только 10 компьютеров?"))
        self.assertTrue(quantity_followup("А теперь на 10 устройств"))
        self.assertFalse(quantity_followup("А если только 10 компьютеров и теперь нужна версия для Linux?"))

    def test_few_shot_holds_out_the_exact_reference_request(self):
        question = CASES[0]["user_message"]
        payload = json.loads(few_shot(question).splitlines()[-1])
        self.assertNotIn(question, [example["user_message"] for example in payload])

    def test_repeated_read_does_not_report_another_search_or_waste_the_turn(self):
        result, *_ = fixtures(CASES[1])
        name = "search_products"
        raw = '{"query":"Решение","intent":"product"}'
        model = TestModel(call("first", name, raw), call("repeat", name, raw),
                          call("done", "submit_answer", result.model_dump_json()))
        tools = [{"function": {"name": name}}, SUBMIT]
        starts = []
        agent = SupportAgent(model, TestTools(), semantic_mode=True, tool_specs=tools,
                             observer=lambda stage, tool, *_: starts.append(tool) if stage == "start" else None)
        self.assertEqual(agent.ask("Какая редакция лучше для офиса?"), result.summary)
        self.assertEqual(starts, [name])
