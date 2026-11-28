"""Regression checks for the model-facing conversation protocol."""
import json
import unittest

from .agent import AgentError, SupportAgent, tool_result_for_model
from .tools import checks_for, SCHEMAS, validate


def call(identifier, name, arguments):
    return {"content": None, "tool_calls": [{
        "id": identifier, "type": "function",
        "function": {"name": name, "arguments": arguments},
    }]}


class TestModel:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    def complete(self, messages, tools):
        self.requests.append(messages)
        return next(self.responses)


class TestTools:
    def run(self, name, arguments):
        return {"name": name, **arguments}


class AgentTests(unittest.TestCase):
    def test_tool_parameters_in_plain_text_trigger_a_retry(self):
        leaked = 'intent=product\nkeyword=Astra Linux Special Edition\nevidence_terms=["рабочие станции"]'
        model = TestModel(
            {"content": leaked},
            call("retry-search", "search_products", '{"query":"Astra Linux Special Edition","intent":"product"}'),
            {"content": "Уточните редакцию Astra Linux."},
        )
        agent = SupportAgent(model, TestTools())
        self.assertEqual(agent.ask("Какие редакции Astra Linux есть?"), "Уточните редакцию Astra Linux.")
        self.assertEqual(model.requests[2][-1]["role"], "tool")
        self.assertNotIn(leaked, json.dumps(list(agent.history), ensure_ascii=False))

    def test_repeated_tool_text_is_replaced_with_customer_message(self):
        model = TestModel({"content": "intent=product"},
                          {"content": '<tool_call>{"name":"search_products"}</tool_call>'})
        self.assertIn("Не получилось завершить подбор", SupportAgent(model, TestTools()).ask("Нужна Astra"))

    def test_catalog_link_must_come_from_a_tool(self):
        invented = "Есть редакция [3.0](https://store.softline.ru/product/AL-SE-3.0)"
        model = TestModel({"content": invented},
                          call("catalog", "search_products", '{"source_url":"https://store.softline.ru/astra/123/"}'),
                          {"content": "Нашёл [редакцию](https://store.softline.ru/astra/123/)."})
        result = SupportAgent(model, TestTools()).ask("Какие редакции Astra Linux есть?")
        self.assertIn("https://store.softline.ru/astra/123/", result)
        self.assertNotIn("AL-SE-3.0", result)

    def test_tool_protocol_and_follow_up(self):
        model = TestModel(
            call("search-1", "search_products", '{"query":"Astra","intent":"product"}'),
            {"content": "Сколько лицензий нужно?"},
            {"content": "Понял, две."},
        )
        agent = SupportAgent(model, TestTools())
        self.assertEqual(agent.ask("Нужна Astra"), "Сколько лицензий нужно?")
        self.assertEqual(agent.ask("Две"), "Понял, две.")
        tool_result = model.requests[1][-1]
        self.assertEqual(tool_result["tool_call_id"], "search-1")
        self.assertEqual(json.loads(tool_result["content"])["query"], "Astra")
        self.assertIn("Сколько лицензий нужно?", [m["content"] for m in model.requests[2]])

    def test_malformed_arguments_return_tool_error(self):
        model = TestModel(call("bad-1", "get_product", "{"), {"content": "Уточните артикул."})
        SupportAgent(model, TestTools()).ask("Подбери лицензию")
        result = model.requests[1][-1]
        self.assertEqual(json.loads(result["content"]), {"error": "invalid_json_arguments"})

    def test_repeated_tool_id_does_not_commit_partial_history(self):
        repeated = call("same", "get_product", '{"offer_id":"1"}')
        agent = SupportAgent(TestModel(repeated, repeated), TestTools())
        with self.assertRaises(AgentError):
            agent.ask("Нужен товар")
        self.assertFalse(agent.history)

    def test_no_evidence_cannot_be_turned_into_a_recommendation(self):
        class NoEvidence:
            def run(self, name, arguments):
                return {"status": "evidence_not_found_in_shortlist", "required_evidence_terms": ["Exchange"],
                        "results": []}

        model = TestModel(call("search", "search_products", '{}'), {"content": "Этот товар подходит."})
        response = SupportAgent(model, NoEvidence()).ask("Нужна поддержка Exchange")
        self.assertIn("Среди проверенных карточек", response)
        self.assertNotIn("Этот товар подходит", response)

    def test_missing_compatibility_cannot_be_reported_as_incompatible(self):
        claim = "В каталоге нет данных, поэтому 1С не поддерживается на этой ОС."
        model = TestModel({"content": claim}, {"content": claim})
        answer = SupportAgent(model, TestTools()).ask("Совместима ли 1С с этой ОС?")
        self.assertIn("подтвердить не удалось", answer)
        self.assertNotIn("не поддерживается", answer)

    def test_unknown_compatibility_can_be_reported_with_next_step(self):
        answer = "Совместимость не подтверждена. Проверьте точные версии ОС и программы."
        model = TestModel({"content": answer})
        self.assertEqual(SupportAgent(model, TestTools()).ask("Совместима ли программа с Debian?"), answer)

    def test_model_cannot_invent_hard_requirements_for_a_broad_search(self):
        class BroadSearch:
            def run(self, name, arguments):
                if arguments["evidence_terms"]:
                    raise AssertionError("Unexpected hard evidence filters")
                return {"status": "candidates", "results": [{"name": "Антивирус"}]}

        search = call("search", "search_products",
                      '{"query":"антивирус","intent":"need","evidence_terms":["Windows","антивирус"]}')
        answer = "Для дома или для компании?"
        agent = SupportAgent(TestModel(search, {"content": answer}), BroadSearch())
        self.assertEqual(agent.ask("Посоветуй антивирус"), answer)

    def test_open_software_request_does_not_infer_a_product(self):
        class NoTools:
            def run(self, name, arguments):
                raise AssertionError("The request has no use case to search")

        model = TestModel(call("guess", "search_products", '{"query":"антивирус","intent":"need"}'))
        agent = SupportAgent(model, NoTools())
        answer = agent.ask("Какой софт подберёшь для нового ноутбука?")
        self.assertIn("Для чего", answer)
        self.assertNotIn("антивирус", answer)

    def test_home_search_excludes_commercial_license_from_tool_results(self):
        class MixedLicenses:
            def run(self, name, arguments):
                return {"status": "candidates", "results": [
                    {"name":"Лицензия для бизнеса","params":{"Тип организации":["Коммерческая"]}},
                    {"name":"Домашняя лицензия","params":{"Тип организации":["Для дома"]}},
                ]}

        model = TestModel(call("search", "search_products", '{"query":"видеоредактор","intent":"need"}'),
                          {"content":"Найдена домашняя лицензия."})
        SupportAgent(model, MixedLicenses()).ask("Подбери видеоредактор для домашнего компьютера")
        rows = json.loads(model.requests[-1][-1]["content"])["results"]
        self.assertEqual([row["name"] for row in rows], ["Домашняя лицензия"])

    def test_unfinished_work_notes_trigger_a_final_answer_repair(self):
        model = TestModel({"content":"Нашёл варианты.\nПроверю, есть ли варианты для дома."},
                          {"content":"Какая операционная система у вас установлена?"})
        self.assertEqual(SupportAgent(model, TestTools()).ask("Посоветуй видеоредактор"),
                         "Какая операционная система у вас установлена?")

    def test_call_limit_forces_answer_without_tools(self):
        model = TestModel(
            call("a", "get_product", '{"offer_id":"1"}'),
            call("b", "get_product", '{"offer_id":"2"}'),
            {"content": "Ответ по собранным данным."},
        )
        agent = SupportAgent(model, TestTools(), max_calls=1)
        self.assertEqual(agent.ask("Подбери"), "Ответ по собранным данным.")
        self.assertIn("лимит вызовов", model.requests[-1][-1]["content"])
        self.assertEqual(len(agent.history), 1)

    def test_large_tool_results_do_not_drop_history(self):
        huge = {"content": None, "tool_calls": [{"id": "x", "type": "function", "function": {
            "name": "get_product", "arguments": '{"offer_id":"%s"}' % ("1" * 3000)}}]}
        class BigTools:
            def run(self, name, arguments):
                return {"blob": "я" * 50_000}
        model = TestModel(huge, {"content": "Вариант А."}, {"content": "Аналог есть."})
        agent = SupportAgent(model, BigTools())
        agent.ask("Защитить почту")
        agent.ask("А российский аналог?")
        contents = [m.get("content") for m in model.requests[-1]]
        self.assertIn("Защитить почту", contents)
        self.assertIn("Вариант А.", contents)

    def test_price_quantity_rejects_boolean(self):
        with self.assertRaises(ValueError):
            validate({"offer_id": "1", "quantity": True}, SCHEMAS["calculate_price"])

    def test_model_receives_rubles_without_minor_units(self):
        value = {"price_minor": None, "totals": {"unit_price_minor": 1400050, "total_minor": 2800100},
                 "checks": [{"requirement": "max_price_minor", "actual": 1400050, "expected": 1500000}]}
        self.assertEqual(tool_result_for_model(value), {
            "price_rub": None, "totals": {"unit_price_rub": "14000.50", "total_rub": "28001.00"},
            "checks": [{"requirement": "max_price_rub", "actual": "14000.50", "expected": "15000.00"}],
        })

    def test_validation_distinguishes_missing_facts_and_mismatch(self):
        record = {
            "vendor": "Example", "category_id": "2", "available": False,
            "price_minor": None, "currency": "RUB", "params": {"Версия": ["не определено"]},
        }
        status, checks = checks_for(record, {
            "available": True, "max_price_minor": 5000, "filters": {"Версия": "Standard"},
        })
        self.assertEqual(status, "mismatch")
        self.assertEqual({item["requirement"]: item["status"] for item in checks}, {
            "available": "mismatch", "currency": "match", "max_price_minor": "unknown", "Версия": "unknown",
        })

    def test_text_mention_does_not_confirm_compatibility(self):
        record = {"params": {}, "description": "Не поддерживает Exchange Server."}
        status, checks = checks_for(record, {"evidence_terms": ["Exchange", "фишинг"]})
        self.assertEqual(status, "unknown")
        self.assertEqual([check["status"] for check in checks], ["mentioned", "unknown"])
        self.assertIn("Не поддерживает", checks[0]["actual"])


if __name__ == "__main__":
    unittest.main()
