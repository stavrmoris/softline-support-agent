import json
import unittest

from softline_agent.knowledge import KnowledgeBase
from softline_web.advice import advise, short_name


class Model:
    def __init__(self, output):
        self.output = output

    def complete(self, messages, tools):
        return {"content": json.dumps(self.output)}


class AdviceTests(unittest.TestCase):
    def setUp(self):
        self.knowledge = KnowledgeBase()
        self.addCleanup(self.knowledge.close)
        self.products = {
            "a": {"name": "Программа Basic лицензия на 1 год", "params": {"Центр управления": ["Нет"]}, "available": True},
            "b": {"name": "Программа Pro на 1 год на 12 ПК", "params": {"Центр управления": ["Да"]}, "available": True},
            "c": {"name": "Программа Enterprise", "params": {"Срок действия": ["12 мес."]}, "available": True},
        }

    def test_short_name_keeps_edition(self):
        self.assertEqual([short_name(row["name"]) for row in self.products.values()],
                         ["Программа Basic", "Программа Pro", "Программа Enterprise"])

    def test_row_restores_known_negative_leaves_missing_unknown_and_recommends(self):
        chosen = {"rows": [{"label": "Администрирование", "cells": {"b": 0, "c": 3, "invented": 0}}],
                  "recommendation": {"offer_id": "b", "row": 0, "requirement": "Центр управления"}}
        rows, recommendation, question = advise(Model(chosen), self.knowledge,
                                                "Нужен Центр управления", [], self.products)
        self.assertEqual(rows[0]["label"], "Центр управления")
        self.assertEqual({key: fact["value"] for key, fact in rows[0]["cells"].items()}, {"a": "Нет", "b": "Да"})
        self.assertEqual(recommendation["offer_id"], "b")
        self.assertIsNone(question)

    def test_missing_evidence_does_not_become_a_feature_or_a_recommendation(self):
        bad = {"rows": [{"label": "Шифрование", "cells": {"c": 0}}],
               "recommendation": {"offer_id": "c", "row": 0, "requirement": "Нужно шифрование"}}
        rows, recommendation, _ = advise(Model(bad), self.knowledge, "Нужно шифрование", [], self.products)
        self.assertEqual([row["label"] for row in rows], ["Центр управления"])
        self.assertIsNone(recommendation)

    def test_docs_are_scoped_to_exact_edition(self):
        family = "Kaspersky Endpoint Security для бизнеса"
        advanced, = self.knowledge.product_details(f"{family} Расширенный")
        plus, = self.knowledge.product_details(f"{family} Расширенный Плюс")
        self.assertEqual(advanced["facts"][-1]["supported"], False)
        self.assertEqual(plus["facts"][-1]["supported"], True)
        self.assertFalse(self.knowledge.product_details(f"{family} Total"))
