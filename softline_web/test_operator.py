"""Regression coverage for persistence, handoff races and verified knowledge."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from softline_agent.knowledge import KnowledgeBase
from softline_web.operator_store import OperationsStore, contains_sensitive_data
from softline_web.server import Runtime


class OperatorTests(TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.path = Path(workspace.name) / "test.sqlite3"
        self.store = OperationsStore(self.path)
        self.sid = "test-conversation"
        self.store.ensure_conversation(self.sid)

    def request_ticket(self):
        return self.store.create_handoff(self.sid, "customer_requested", "Запрос клиента")[0]

    def test_late_answer_is_rejected_even_after_return(self):
        self.store.append_message(self.sid, "user", "Вопрос")
        version = self.store.conversation(self.sid)["version"]
        ticket = self.request_ticket()
        self.assertIsNone(self.store.append_message(self.sid, "assistant", "Late", expected=version))
        self.store.accept(ticket["id"], "op")
        self.store.transition_handoff(ticket["id"], "op", "returned")
        self.assertIsNone(self.store.append_message(self.sid, "assistant", "Late", expected=version))
        self.assertNotIn("Late", [row["content"] for row in self.store.messages(self.sid)])

    def test_atomic_accept_and_public_message_ownership(self):
        ticket = self.request_ticket()
        self.assertEqual(ticket["id"], self.request_ticket()["id"])
        with ThreadPoolExecutor(max_workers=2) as pool:
            accepted = list(pool.map(lambda op: self.store.accept(ticket["id"], op), ["first", "second"]))
        winner, = [item["operator_id"] for item in accepted if item]
        loser = "first" if winner == "second" else "second"
        self.assertIsNone(self.store.append_message(self.sid, "operator", "Чужой ответ", operator_id=loser))
        self.assertTrue(self.store.append_message(self.sid, "operator", "Ответ", operator_id=winner, handoff_id=ticket["id"]))
        self.store.transition_handoff(ticket["id"], winner, "returned")
        new = self.request_ticket()
        self.assertNotEqual(new["id"], ticket["id"])
        self.store.accept(new["id"], winner)
        self.assertIsNone(self.store.append_message(self.sid, "operator", "Старое обращение", operator_id=winner, handoff_id=ticket["id"]))

    def test_public_and_private_history_survive_reopen(self):
        ticket = self.request_ticket()
        self.store.accept(ticket["id"], "op")
        self.assertTrue(self.store.append_message(self.sid, "user", "Публичное", client_message_id="unique"))
        self.assertEqual(0, self.store.append_message(self.sid, "user", "Публичное", client_message_id="unique"))
        self.store.add_copilot_message(ticket["id"], "op", "user", "Приватное")
        db = OperationsStore(self.path)
        self.assertEqual("OPERATOR_ACTIVE", db.conversation(self.sid)["state"])
        self.assertEqual(1, sum(row["content"] == "Публичное" for row in db.messages(self.sid)))
        self.assertNotIn("Приватное", [row["content"] for row in db.messages(self.sid)])
        self.assertEqual([], db.copilot_messages(ticket["id"], "other"))
        self.assertEqual("Приватное", db.copilot_messages(ticket["id"], "op")[0]["content"])

    def test_recall_uses_public_operator_message_only(self):
        ticket = self.request_ticket()
        self.store.accept(ticket["id"], "op")
        self.store.append_message(self.sid, "operator", "Уточните редакцию продукта.", operator_id="op")
        self.store.add_copilot_message(ticket["id"], "op", "user", "Внутренняя заметка")
        self.store.transition_handoff(ticket["id"], "op", "returned")
        runtime = Runtime.__new__(Runtime)
        runtime.operations, runtime.meta = self.store, {}
        runtime.reset = Mock()
        emit = Mock()
        runtime.run_turn(self.sid, "Что попросил уточнить специалист в последнем сообщении?", emit)
        payload = emit.call_args.args[1]
        self.assertIn("Уточните редакцию продукта.", payload["text"])
        self.assertNotIn("Внутренняя заметка", payload["text"])

    def test_summary_preserves_actual_handoff_reason_and_has_fallback(self):
        ticket = self.request_ticket()
        runtime = Runtime.__new__(Runtime)
        runtime.operations, runtime._summary_cache = self.store, {}
        runtime.client = Mock()
        runtime.client.complete.return_value = {"content": json.dumps({
            "summary": "Вопрос по лицензии", "attempts": ["Воображаемый поиск"],
            "escalation_reason": "Другая причина", "solution_status": "verified"})}
        runtime.prepare_copilot_summary(ticket["id"])
        summary = self.store.handoff_summary(ticket["id"])["summary"]
        self.assertEqual("Запрос клиента", summary["escalation_reason"])
        self.assertEqual([], summary["attempts"])
        self.assertNotEqual("verified", summary["solution_status"])
        runtime.client.complete.return_value = {"content": "broken"}
        runtime.prepare_copilot_summary(ticket["id"])
        self.assertIn("недоступно", self.store.handoff_summary(ticket["id"])["summary"]["summary"])

    def test_knowledge_is_available_in_existing_engine_and_archives(self):
        ticket = self.request_ticket()
        self.store.accept(ticket["id"], "op")
        self.store.transition_handoff(ticket["id"], "op", "resolved")
        kb = KnowledgeBase()
        self.addCleanup(kb.close)
        kb.operator_store = self.store
        query = "Как проверить контрольную сумму установщика?"
        self.assertFalse(any(row.get("operator_verified") for row in kb.search(query)))
        identifier = self.store.save_knowledge("Проверка контрольной суммы установщика",
            "Сверьте SHA-256 файла с хешем, который опубликовал вендор.", "Загруженные установщики",
            [], [], "op", ticket["id"])
        item, = [row for row in kb.search(query) if row.get("operator_verified")]
        self.assertNotIn(ticket["id"], str(item))
        self.assertIsNone(self.store.set_knowledge_status(identifier, "archived", "other"))
        self.store.set_knowledge_status(identifier, "archived", "op")
        self.assertFalse(any(row.get("operator_verified") for row in kb.search(query)))

    def test_knowledge_product_scope_expiry_and_edits(self):
        ticket = self.request_ticket()
        hid = ticket["id"]
        self.store.accept(hid, "op")
        self.store.transition_handoff(hid, "op", "resolved")
        self.store.request_knowledge_suggestion(hid)
        self.store.finish_knowledge_suggestion(hid, "ready", {"product_refs": ["100025"], "source_refs": []})
        question = "Как перенести лицензию Suite Pro на новый компьютер?"
        scope = "Suite Pro 2026 Windows"
        published = self.store.publish_knowledge_suggestion(hid, "op", question, "Старая инструкция", scope, None)
        lookup = lambda ref: {"name": "Suite Pro 2026", "sku": "SUITE-PRO"} if ref == "100025" else None
        query = "Перенос лицензии Suite Pro 2026 на другой компьютер Windows"
        self.assertEqual(["Старая инструкция"], [row["answer"] for row in self.store.search_knowledge(query, product_lookup=lookup)])
        self.assertFalse(self.store.search_knowledge(query.replace("2026", "2025"), product_lookup=lookup))
        self.assertFalse(self.store.search_knowledge(query.replace("Windows", "Linux"), product_lookup=lookup))
        kid = published["id"]
        self.assertTrue(self.store.update_knowledge(kid, "op", question, "Новая инструкция", scope,
                                                    ["100025"], [], None, expected_version=1))
        self.assertFalse(self.store.update_knowledge(kid, "op", question, "Конфликт", scope,
                                                     ["100025"], [], None, expected_version=1))
        self.assertEqual("Новая инструкция", self.store.search_knowledge(query, product_lookup=lookup)[0]["answer"])
        self.assertTrue(self.store.update_knowledge(kid, "op", question, "Просроченная инструкция", scope,
                                                    ["100025"], [], 1, expected_version=2))
        self.assertFalse(self.store.search_knowledge(query, product_lookup=lookup))

    def test_similar_knowledge_requires_explicit_update(self):
        question = "Как сверить контрольную сумму установщика?"
        results = []
        for number, scope in enumerate(("Терминал macOS", "Терминал macOS", "Терминал Linux")):
            sid = f"similar-{number}"
            hid = self.store.create_handoff(sid, "manual", "Нужна инструкция")[0]["id"]
            self.store.accept(hid, "op")
            self.store.transition_handoff(hid, "op", "resolved")
            self.store.finish_knowledge_suggestion(hid, "ready", {"product_refs": [], "source_refs": []})
            results.append(self.store.publish_knowledge_suggestion(hid, "op", question, f"Ответ {number}", scope, None))
            if number == 1:
                self.assertTrue(self.store.dismiss_knowledge_suggestion(hid))
        first_id = results[0]["id"]
        self.assertEqual({"duplicate": True, "existing_id": first_id, "can_edit": True}, results[1])
        self.assertIn("id", results[2])
        self.assertEqual("Ответ 0", self.store.knowledge_entry(first_id)["answer"])

    def test_no_operator_answer_means_no_knowledge(self):
        hid = self.request_ticket()["id"]
        self.store.accept(hid, "op")
        self.store.append_message(self.sid, "user", "Чем сверить контрольную сумму?")
        self.store.transition_handoff(hid, "op", "resolved")
        runtime = Runtime.__new__(Runtime)
        runtime.operations, runtime.client = self.store, Mock()
        self.assertIsNone(runtime.extract_operator_knowledge(hid))
        runtime.client.complete.assert_not_called()

    def test_private_fields_are_rejected_by_publication_filter(self):
        for text in ("Ключ активации ABCDE-FGHIJ-KLMNO-PQRST", "user@example.com",
                     "ИНН 1234567890", "заказ № 123456", "+7 (905) 123-45-67", "12 500 ₽", "скидка 12%"):
            with self.subTest(text=text):
                self.assertTrue(contains_sensitive_data(text))


class KnowledgeAcceptanceTests(TestCase):
    """Exercise the actual routes and persistence with deterministic model output."""

    def test_stage_four_end_to_end(self):
        import asyncio
        import os
        import threading
        from http.cookies import SimpleCookie
        from urllib.parse import urlsplit
        from unittest.mock import patch
        from softline_agent.agent import AgentError
        from softline_web import server

        async def scenario(folder):
            path = Path(folder) / "operations.sqlite3"
            credentials = {"SOFTLINE_OPERATOR_LOGIN": "specialist", "SOFTLINE_OPERATOR_PASSWORD": "local-test"}
            with patch.dict(os.environ, credentials):
                db = OperationsStore(path)
            with patch.dict(os.environ, {**credentials, "SOFTLINE_OPERATOR_LOGIN": "other"}):
                OperationsStore(path)
            runtime = Runtime.__new__(Runtime)
            runtime.operations, runtime.model_name, runtime.meta = db, "scripted", {}
            runtime._copilot_openings_lock = threading.Lock()
            runtime._knowledge_jobs = set()
            runtime._schedule_copilot_opening = Mock()
            runtime.client, runtime.reset = Mock(), Mock()
            runtime.tools, runtime.copilot_agents = Mock(), server.OrderedDict()
            runtime.client.complete.return_value = {"content": json.dumps({
                "eligible": True, "question": "Как проверить контрольную сумму установщика на macOS?",
                "answer": "Выполните shasum -a 256 и сравните результат с контрольной суммой от вендора.",
                "scope": "Проверка SHA-256 установщика в Терминале macOS",
                "reason": "Инструкция применима к другим установщикам macOS.",
                "product_specific": False, "product_refs": [], "source_refs": []
            })}
            customer, operator, other, next_customer = {}, {}, {}, {}
            request_path = "/api/operator/handoffs/"

            async def call(cookies, path, body=None):
                response = []
                disconnected = asyncio.Event()
                url = urlsplit(path)
                sent = False
                async def receive():
                    nonlocal sent
                    if not sent:
                        sent = True
                        return {"type": "http.request", "body": json.dumps(body).encode() if body is not None else b"",
                                "more_body": False}
                    await disconnected.wait()
                    return {"type": "http.disconnect"}
                async def send(value):
                    response.append(value)
                headers = [(b"host", b"localhost"), (b"content-type", b"application/json")]
                if cookies:
                    headers.append((b"cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()).encode()))
                scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
                         "http_version": "1.1", "method": "GET" if body is None else "POST",
                         "scheme": "http", "path": url.path, "query_string": url.query.encode(),
                         "root_path": "", "headers": headers, "client": ("127.0.0.1", 3456),
                         "server": ("localhost", 80)}
                await asyncio.wait_for(server.app(scope, receive, send), 10)
                status = response[0]["status"]
                for key, value in response[0]["headers"]:
                    if key == b"set-cookie":
                        parsed = SimpleCookie(); parsed.load(value.decode())
                        cookies.update({k: v.value for k, v in parsed.items()})
                payload = b"".join(item.get("body", b"") for item in response[1:])
                return status, json.loads(payload) if payload.startswith((b"{", b"[")) else payload.decode()

            def run_turn(sid, message, emit):
                kb = KnowledgeBase()
                try:
                    kb.operator_store = runtime.operations
                    found = [entry for entry in kb.search(message) if entry.get("operator_verified")]
                finally:
                    kb.close()
                answer = found[0]["text"] + " Источник: Проверенная консультация Softline." if found else "Могу подключить специалиста."
                emit("answer", {"text": answer, "handoff_reason": None if found else "Ответа нет"})

            async def wait_for_suggestion(path, state):
                for _ in range(100):
                    code, item = await call(operator, path)
                    self.assertEqual(200, code)
                    if item["status"] == state:
                        return item
                    await asyncio.sleep(.02)
                self.fail(f"Не дождались {state}: {item}")

            runtime.run_turn = run_turn
            with ThreadPoolExecutor(max_workers=1) as worker, ThreadPoolExecutor(max_workers=1) as background, \
                    patch.object(server, "runtime", runtime), patch.object(server, "SESSION_SECRET", "test-secret"):
                runtime.pool, runtime.summary_pool = worker, background
                _, meta = await call(customer, "/api/meta")
                sid = meta["session_id"]
                status, stream = await call(customer, "/api/chat", {"session_id": sid,
                    "message": "Как проверить контрольную сумму установщика на macOS?"})
                self.assertEqual(200, status)
                self.assertIn("подключить специалиста", stream)
                self.assertEqual(200, (await call(customer, f"/api/conversations/{sid}/handoff", {}))[0])
                self.assertEqual(200, (await call(operator, "/api/operator/login",
                    {"login": "specialist", "password": "local-test"}))[0])
                self.assertEqual(200, (await call(other, "/api/operator/login",
                    {"login": "other", "password": "local-test"}))[0])
                _, queue = await call(operator, "/api/operator/queue")
                hid = queue["items"][0]["id"]
                base = request_path + hid
                self.assertEqual(200, (await call(operator, base + "/accept", {}))[0])
                self.assertEqual(404, (await call(other, base + "/knowledge"))[0])
                db.save_purchase_state(sid, {"consultation": {"requirements": "PRIVATE_CART_MARKER"}})
                with patch.object(runtime.client, "complete", return_value={"content": "PRIVATE_COPILOT_NOTE"}) as model:
                    self.assertEqual(404, (await call(other, base + "/copilot", {"message": "Что проверить?"}))[0])
                    code, reply = await call(operator, base + "/copilot", {"message": "Что проверить?"})
                    self.assertEqual(200, code)
                    self.assertEqual("PRIVATE_COPILOT_NOTE", reply["answer"])
                    self.assertNotIn("PRIVATE_CART_MARKER", str(model.call_args))
                    runtime.copilot_agents.clear()
                    self.assertEqual(200, (await call(operator, base + "/copilot", {"message": "Что дальше?"}))[0])
                    self.assertIn("PRIVATE_COPILOT_NOTE", str(model.call_args))
                _, public = await call(customer, f"/api/conversations/{sid}")
                self.assertNotIn("PRIVATE_COPILOT_NOTE", str(public))
                self.assertEqual(200, (await call(operator, base + "/messages",
                    {"message": "Выполните shasum -a 256 в Терминале и сравните контрольную сумму с данными вендора."}))[0])
                self.assertEqual(200, (await call(operator, base + "/transition/resolved", {}))[0])
                draft = (await wait_for_suggestion(base + "/knowledge", "ready"))["draft"]
                self.assertNotIn("PRIVATE_COPILOT_NOTE", str(runtime.client.complete.call_args))
                publication = {key: draft[key] for key in ("question", "answer", "scope")}
                publication["confirmed"] = True
                publish = base + "/knowledge/publish"
                self.assertEqual(401, (await call(customer, publish, publication))[0])
                self.assertEqual(404, (await call(other, publish, publication))[0])
                self.assertEqual(422, (await call(operator, publish, {**publication, "confirmed": False}))[0])
                self.assertEqual(422, (await call(operator, publish, {**publication, "answer": "Заказ № 123456"}))[0])
                first, second = await asyncio.gather(call(operator, publish, publication), call(operator, publish, publication))
                self.assertEqual(200, first[0])
                self.assertEqual(first, second)
                kid = first[1]["entry_id"]
                self.assertEqual(1, len(db.list_knowledge()))
                self.assertEqual(404, (await call(other, f"/api/operator/knowledge/{kid}/archive", {}))[0])
                _, next_meta = await call(next_customer, "/api/meta")
                self.assertNotEqual(sid, next_meta["session_id"])
                question = {"session_id": next_meta["session_id"], "message": "Чем сверить контрольные суммы установщиков в macOS?"}
                _, answer = await call(next_customer, "/api/chat", question)
                self.assertIn("Проверенная консультация Softline", answer)
                self.assertNotIn(hid, answer)
                self.assertFalse(db.search_knowledge("Как проверить контрольную сумму установщика на Windows?"))
                runtime.operations = OperationsStore(path)
                self.assertEqual(1, len(runtime.operations.list_knowledge()))
                self.assertEqual(200, (await call(operator, f"/api/operator/knowledge/{kid}/archive", {}))[0])
                _, answer = await call(next_customer, "/api/chat", question)
                self.assertNotIn("shasum", answer)

                # A provider outage must leave the ticket closed and the extraction retryable.
                _, meta = await call({}, "/api/meta")
                sid2 = meta["session_id"]
                row, _ = runtime.operations.create_handoff(sid2, "manual", "Нужен специалист")
                base2 = request_path + row["id"]
                runtime.client.complete.side_effect = AgentError("offline")
                await call(operator, base2 + "/accept", {})
                await call(operator, base2 + "/messages", {"message": "Подтверждённая инструкция специалиста."})
                self.assertEqual(200, (await call(operator, base2 + "/transition/resolved", {}))[0])
                await wait_for_suggestion(base2 + "/knowledge", "error")
                self.assertEqual("resolved", runtime.operations.handoff(row["id"])["status"])

        with TemporaryDirectory() as folder:
            asyncio.run(scenario(folder))
