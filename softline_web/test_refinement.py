"""Regression tests for bounded post-selection recovery."""
import json
import unittest

from softline_agent.consultation import Consultation, OfferGroup
from softline_agent.test_agent import TestModel
from softline_web.refinement import MAX_CALLS, MAX_ITERATIONS, Refinement


def offer(key, *, category="endpoint", vendor="Example", name="Программа", price=100, nodes=None, platform=None):
    params = {}
    if nodes:
        params["К-во узлов"] = [nodes]
    return {"offer_id": key, "name": name, "category_id": category, "group_id": category, "vendor": vendor,
            "sku": key, "price_minor": price, "currency": "RUB", "available": True, "params": params,
            "description": f"Платформа: {platform}" if platform else ""}


def selection(*groups, intent="solution_search"):
    return Consultation(intent=intent, status="ready", summary="Все позиции подходят.", next_action="offer_quote",
                        groups=[OfferGroup(role=role, relation="single", offer_ids=[key]) for role, key in groups])


class Knowledge:
    def __init__(self, docs=None):
        self.docs = docs or {}
        self.queries = []

    def product_details(self, name, sku):
        self.queries.append(sku)
        return self.docs.get(sku, [])


class RefinementTests(unittest.TestCase):
    def start(self, offers, responses, *, question="Подбери программу", knowledge=None, model=None, **kwargs):
        self.calls, self.log = [], []
        self.lookup = {row["offer_id"]: row for row in offers}

        def call(name, arguments):
            self.calls.append((name, arguments))
            return {"status": "found", "results": [self.lookup[key] for key in responses(name, arguments)]}

        return Refinement(offer=self.lookup.get, tools=call, knowledge=knowledge or Knowledge(), question=question,
                          model=model or TestModel(), trace=lambda event, **data: self.log.append((event, data)), **kwargs)

    def test_tries_same_edition_before_another_family_and_checks_vendor(self):
        first = offer("old", name="Программа Базовая лицензия на 1 год", nodes="1–49")
        second = offer("target", name="Программа Базовая лицензия на 1 год", nodes="50–100")
        wrong = offer("different", name=second["name"], nodes="50–100", vendor="Other")
        refined = self.start([first, second, wrong], lambda name, _: ["different", "target"],
                             question="Нужно на 50 компьютеров", vendor="Example")
        result = refined.run(selection(("Защита ПК", "old")), {"old"})
        self.assertEqual(result.groups[0].offer_ids, ["target"])
        self.assertEqual(refined.estimates["target"]["quantity"], 50)
        self.assertEqual([name for name, _ in self.calls], ["get_license_variants"])
        self.assertEqual(self.calls[0][1]["min_nodes"], 50)
        self.assertTrue(any(event == "refine_validation" and data["offer_id"] == "old"
                            and data["status"] == "incompatible" for event, data in self.log))

    def test_uses_scoped_evidence_before_replacing_candidate(self):
        candidate = offer("app")
        knowledge = Knowledge({"app": [{"source_url": "https://example.com/docs", "title": "Документация",
                                        "facts": [{"label": "Windows 11", "value": "Поддерживается", "supported": True}]}]})
        refined = self.start([candidate], lambda *_: [], question="Подбери приложение на Windows 11", knowledge=knowledge)
        result = refined.run(selection(("Программа", "app")), {"app"})
        self.assertEqual(result.groups[0].offer_ids, ["app"])
        self.assertEqual(knowledge.queries, ["app"])
        self.assertFalse(self.calls)
        self.assertEqual(refined.used_sources["https://example.com/docs"], "Документация")

    def test_incompatible_bundle_member_is_replaced_and_other_roles_preserved(self):
        os = offer("os", name="Windows 11", category="os", price=100)
        bad = offer("bad", platform="Windows 10, кроме Windows 11", category="office")
        good = offer("good", platform="Windows 11", category="office")
        model = TestModel({"content": json.dumps({"queries": {"Офис": "Офисный пакет Windows 11"}})})
        refined = self.start([os, bad, good], lambda *_: ["bad", "good"], model=model)
        result = refined.run(selection(("ОС", "os"), ("Офис", "bad"), intent="bundle"), {"os", "bad"})
        self.assertEqual([group.offer_ids for group in result.groups], [["os"], ["good"]])
        self.assertIn("mismatch", model.requests[0][-1]["content"])
        self.assertEqual(self.calls[0][1]["category_id"], "office")

    def test_budget_changes_only_one_component_and_uses_total_cost(self):
        os = offer("os", category="os", price=10, nodes="1–20")
        expensive = offer("expensive", category="apps", price=100, nodes="1–20")
        cheaper = offer("cheaper", category="apps", price=35, nodes="1–20")
        refined = self.start([os, expensive, cheaper], lambda _, args: ["cheaper"] if args["category_id"] == "apps" else [],
                             question="Нужен комплект на 10 компьютеров", budget=500)
        result = refined.run(selection(("ОС", "os"), ("ПО", "expensive"), intent="bundle"), {"os", "expensive"})
        self.assertEqual([group.offer_ids for group in result.groups], [["os"], ["cheaper"]])
        self.assertEqual(sum(row["total_minor"] for row in refined.estimates.values()), 450)

    def test_bundle_uses_quantities_bound_to_each_sku(self):
        one = offer("APP-01", name="Редактор PDF", price=100)
        two = offer("APP-02", name="Почтовая программа", price=200)
        result = selection(("Редактор", "APP-01"), ("Почта", "APP-02"), intent="bundle")
        for group, wrong in zip(result.groups, (7, 2)):
            group.quantity = wrong
        refined = self.start([one, two], lambda *_: [], sale_quantities={2, 7},
                             question="APP-01 — 2 шт., APP-02 — 7 шт.")
        result = refined.run(result, {"APP-01", "APP-02"})
        self.assertEqual([group.quantity for group in result.groups], [2, 7])
        self.assertEqual([refined.estimates[key]["total_minor"] for key in ("APP-01", "APP-02")], [200, 1400])

    def test_confirming_the_contents_of_a_package_keeps_the_requested_capacity(self):
        one = offer("right", name="Анализатор на 40 IP-адресов")
        two = offer("larger", name="Анализатор на 400 IP-адресов")
        refined = self.start([one, two], lambda *_: ["right"],
                             question="В лицензии на 40 IP-адресов есть анализатор, я правильно понимаю?")
        result = refined.run(selection(("Анализатор", "larger")), {"larger"})
        self.assertEqual(result.groups[0].offer_ids, ["right"])
        self.assertEqual(refined.estimates["right"]["quantity"], 1)

    def test_catalog_category_prevents_antivirus_in_os_slot(self):
        bad = offer("bad", category="security")
        right = offer("right", category="operating-system")
        paths = {"security": ["антивирусы и безопасность"], "operating-system": ["операционные системы"]}
        refined = self.start([bad, right], lambda *_: ["bad", "right"], category_path=paths.get)
        result = refined.run(selection(("Операционная система", "bad"), intent="bundle"), {"bad"})
        self.assertEqual(result.groups[0].offer_ids, ["right"])
        self.assertTrue(any(event == "refine_validation" and data["offer_id"] == "bad"
                            and data["reasons"][0]["requirement"] == "category_id" for event, data in self.log))

    def test_retry_deadline_stops_search_even_with_iterations_left(self):
        first = offer("old", nodes="1–49")
        ticks = iter([0, 30, 60])
        refined = self.start([first], lambda *_: [], question="Нужно 50 компьютеров",
                             now=lambda: next(ticks))
        result = refined.run(selection(("Программа", "old")), {"old"})
        self.assertFalse(self.calls)
        self.assertEqual(result.status, "needs_clarification")

    def test_partial_result_keeps_good_component_and_reports_missing_one(self):
        good = offer("os", name="Windows 11", category="os")
        unknown = offer("unknown", category="office")
        refined = self.start([good, unknown], lambda *_: ["unknown"])
        result = refined.run(selection(("ОС", "os"), ("Офис", "unknown"), intent="bundle"), {"os", "unknown"})
        self.assertEqual([group.offer_ids for group in result.groups], [["os"]])
        self.assertEqual(result.status, "provisional")
        self.assertEqual(result.next_action, "offer_operator")
        self.assertIn("Windows 11", result.issues[0])
        self.assertLessEqual(sum(event == "refine_iteration" for event, _ in self.log), MAX_ITERATIONS)
        self.assertLessEqual(refined.calls, MAX_CALLS)
        self.assertEqual(len(self.calls), len({json.dumps(args, sort_keys=True) for _, args in self.calls}))
