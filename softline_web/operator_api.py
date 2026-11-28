"""HTTP routes for conversation history and the operator workspace."""
import asyncio
import json
import sqlite3
from datetime import date, datetime, time, timezone

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from softline_agent.agent import AgentError
from softline_web.operator_store import validate_knowledge_text


class Login(BaseModel):
    login: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=300)


class Message(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    client_message_id: str | None = Field(default=None, max_length=100)


class KnowledgeText(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=1000)
    answer: str = Field(min_length=1, max_length=6000)
    scope: str = Field(min_length=1, max_length=500)
    review_at: date | None = None


class KnowledgePublication(KnowledgeText):
    confirmed: StrictBool


class KnowledgeEdit(KnowledgeText):
    version: int = Field(ge=1)


def knowledge_fields(body):
    values = tuple(value.strip() for value in (body.question, body.answer, body.scope))
    try:
        validate_knowledge_text(*values)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if body.review_at and body.review_at <= datetime.now(timezone.utc).date():
        raise HTTPException(422, "Дата пересмотра должна быть в будущем.")
    review_at = int(datetime.combine(body.review_at, time.min, tzinfo=timezone.utc).timestamp()) if body.review_at else None
    return (*values, review_at)


def routes(get_runtime, client_session, operator_session, login_cookie, logout_cookie):
    router = APIRouter(prefix="/api")

    def ticket(handoff_id, operator, waiting=False):
        row = get_runtime().operations.handoff(handoff_id)
        if not row or not (row["operator_id"] == operator["id"] or (waiting and row["status"] == "waiting")):
            raise HTTPException(404, "Обращение недоступно.")
        return row

    def snapshot(sid, after, through=None):
        db = get_runtime().operations
        conv = db.conversation(sid)
        handoff = db.current_handoff(sid)
        operator = db.operator(handoff["operator_id"]) if handoff and handoff["operator_id"] else None
        rows = db.messages(sid, max(0, after), through=through)
        result = []
        for row in rows:
            result.append({"id": row["id"], "role": row["author_role"], "text": row["content"],
                           "name": row["author_id"] if row["author_role"] == "operator" else None,
                           "created_at": row["created_at"], "answer": json.loads(row["public_blocks_json"] or "null")})
        return {"state": conv["state"], "version": conv["version"], "messages": result,
                "operator_name": operator["display_name"] if operator else None}

    @router.get("/conversations/{sid}")
    def history(sid: str, request: Request, after: int = 0):
        client_session(request, sid)
        return snapshot(sid, after)

    @router.post("/conversations/{sid}/handoff")
    def handoff(sid: str, request: Request):
        client_session(request, sid)
        runtime = get_runtime()
        rows = runtime.operations.messages(sid)
        last = next((json.loads(r["public_blocks_json"] or "{}") for r in reversed(rows)
                     if r["author_role"] == "assistant"), {})
        reason = (last or {}).get("handoff_reason")
        item, _ = runtime.create_handoff(sid, "insufficient_evidence" if reason else "customer_requested",
                                         reason or "Клиент запросил специалиста.")
        if not item:
            raise HTTPException(409, "Начните новый диалог.")
        return snapshot(sid, 0)

    @router.post("/conversations/{sid}/cancel-handoff")
    def cancel(sid: str, request: Request):
        client_session(request, sid)
        db = get_runtime().operations
        item = db.current_handoff(sid)
        if not item or not db.cancel_handoff(item["id"], sid):
            raise HTTPException(409, "Обращение уже не ожидает специалиста.")
        return snapshot(sid, 0)

    @router.post("/operator/login")
    def login(body: Login, request: Request, response: Response):
        operator = get_runtime().operations.record_operator(body.login, body.password)
        if not operator:
            raise HTTPException(401, "Неверный логин или пароль.")
        login_cookie(request, response, operator["id"])
        return {"name": operator["display_name"]}

    @router.post("/operator/logout")
    def logout(request: Request, response: Response):
        operator_session(request)
        logout_cookie(response)
        return {"ok": True}

    @router.get("/operator/me")
    def me(request: Request):
        return {"name": operator_session(request)["display_name"]}

    @router.get("/operator/queue")
    def queue(request: Request, status: str = "waiting", query: str = ""):
        operator = operator_session(request)
        db = get_runtime().operations
        return {"items": db.queue(operator["id"], status, query),
                "counts": {key: len(db.queue(operator["id"], key, query, limit=150))
                           for key in ("waiting", "mine", "resolved")}}

    @router.get("/operator/handoffs/{hid}")
    def detail(hid: str, request: Request):
        operator = operator_session(request)
        row = ticket(hid, operator, waiting=True)
        return {"ticket": row, **snapshot(row["conversation_id"], 0, row["last_public_id"])}

    @router.post("/operator/handoffs/{hid}/accept")
    def accept(hid: str, request: Request):
        operator = operator_session(request)
        row = get_runtime().operations.accept(hid, operator["id"])
        if not row:
            raise HTTPException(409, "Обращение уже принято или закрыто.")
        return row

    @router.post("/operator/handoffs/{hid}/messages")
    def send(hid: str, body: Message, request: Request):
        operator = operator_session(request)
        row = ticket(hid, operator)
        text = body.message.strip()
        if not text:
            raise HTTPException(422, "Введите сообщение.")
        key = f"operator:{body.client_message_id}" if body.client_message_id else None
        message_id = get_runtime().operations.append_message(
            row["conversation_id"], "operator", text, author_id=operator["display_name"],
            operator_id=operator["id"], handoff_id=hid, client_message_id=key)
        if message_id is None:
            raise HTTPException(409, "Обращение уже закрыто.")
        return {"id": message_id}

    @router.post("/operator/handoffs/{hid}/transition/{status}")
    def transition(hid: str, status: str, request: Request):
        operator = operator_session(request)
        if status not in {"resolved", "returned"}:
            raise HTTPException(422, "Неизвестный статус.")
        runtime = get_runtime()
        row = runtime.operations.transition_handoff(hid, operator["id"], status)
        if not row:
            raise HTTPException(409, "Обращение уже закрыто.")
        runtime.pool.submit(runtime.reset, row["conversation_id"])
        runtime.schedule_knowledge(hid)
        return row

    @router.get("/operator/handoffs/{hid}/copilot")
    def copilot(hid: str, request: Request):
        operator = operator_session(request)
        ticket(hid, operator, waiting=True)
        return get_runtime().copilot_history(hid, operator["id"])

    @router.post("/operator/handoffs/{hid}/copilot")
    async def ask(hid: str, body: Message, request: Request):
        operator = operator_session(request)
        ticket(hid, operator)
        runtime = get_runtime()
        try:
            return await asyncio.get_running_loop().run_in_executor(
                runtime.pool, runtime.ask_copilot, hid, operator["id"], body.message)
        except (AgentError, ValueError) as error:
            raise HTTPException(503, "Copilot недоступен. Повторите запрос.") from error

    def knowledge_ticket(request, hid):
        operator = operator_session(request)
        row = ticket(hid, operator)
        if row["status"] not in {"resolved", "returned"}:
            raise HTTPException(409, "Извлечение доступно после завершения консультации.")
        return operator

    @router.get("/operator/handoffs/{hid}/knowledge")
    def suggestion(hid: str, request: Request):
        knowledge_ticket(request, hid)
        runtime = get_runtime()
        item = runtime.operations.knowledge_suggestion(hid)
        if item and item["status"] == "pending":
            runtime.schedule_knowledge(hid)
        return item or {"status": "idle"}

    @router.post("/operator/handoffs/{hid}/knowledge/extract")
    def extract(hid: str, request: Request):
        knowledge_ticket(request, hid)
        runtime = get_runtime()
        runtime.schedule_knowledge(hid, retry=True)
        return runtime.operations.knowledge_suggestion(hid)

    @router.post("/operator/handoffs/{hid}/knowledge/dismiss")
    def dismiss(hid: str, request: Request):
        knowledge_ticket(request, hid)
        if not get_runtime().operations.dismiss_knowledge_suggestion(hid):
            raise HTTPException(409, "Предложение уже изменилось.")
        return {"status": "dismissed"}

    @router.post("/operator/handoffs/{hid}/knowledge/publish")
    def publish(hid: str, body: KnowledgePublication, request: Request):
        operator = knowledge_ticket(request, hid)
        if body.confirmed is not True:
            raise HTTPException(422, "Подтвердите проверку записи.")
        question, answer, scope, review_at = knowledge_fields(body)
        db = get_runtime().operations
        try:
            result = db.publish_knowledge_suggestion(hid, operator["id"], question, answer, scope, review_at)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except sqlite3.Error as error:
            raise HTTPException(503, "Не удалось сохранить запись в базе. Повторите попытку.") from error
        if not result:
            raise HTTPException(409, "Извлеките знание перед публикацией.")
        if result.get("duplicate"):
            raise HTTPException(409, {"message": "Похожая запись уже есть. Проверьте её перед обновлением.",
                                      "existing_id": result["existing_id"], "can_edit": result["can_edit"]})
        return {"status": "published", "entry_id": result["id"]}

    @router.get("/operator/knowledge")
    def entries(request: Request, query: str = ""):
        operator = operator_session(request)
        return [{"id": row["id"], "question": row["question"], "answer": row["answer"],
                 "scope": row["scope"], "product_refs": json.loads(row["product_refs_json"]),
                 "source_refs": json.loads(row["source_refs_json"]), "status": row["status"],
                 "created_at": row["created_at"], "review_at": row["review_at"], "version": row["version"],
                 "can_edit": row["author_id"] == operator["id"] and row["status"] == "active"}
                for row in get_runtime().operations.list_knowledge(query=query)]

    @router.post("/operator/knowledge/{kid}/edit")
    def edit(kid: str, body: KnowledgeEdit, request: Request):
        operator = operator_session(request)
        db = get_runtime().operations
        row = db.knowledge_entry(kid)
        if not row or row["author_id"] != operator["id"]:
            raise HTTPException(404, "Запись недоступна.")
        question, answer, scope, review_at = knowledge_fields(body)
        if not db.update_knowledge(kid, operator["id"], question, answer, scope, json.loads(row["product_refs_json"]),
                                   json.loads(row["source_refs_json"]), review_at, expected_version=body.version):
            raise HTTPException(409, "Запись изменена или архивирована. Откройте её заново.")
        return {"id": kid}

    @router.post("/operator/knowledge/{kid}/archive")
    def archive(kid: str, request: Request):
        operator = operator_session(request)
        if not get_runtime().operations.set_knowledge_status(kid, "archived", operator["id"]):
            raise HTTPException(404, "Запись недоступна.")
        return {"status": "archived"}

    return router
