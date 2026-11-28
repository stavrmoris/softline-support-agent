"""Semantic result shared by the sales agent and the application."""
import json
from functools import lru_cache
from pathlib import Path
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

Intent = Literal["exact_product", "compare", "solution_search", "bundle", "availability", "renewal",
                 "compatibility", "knowledge", "order_status", "operator", "quote"]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
OfferId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Units = Annotated[int, Field(strict=True, ge=1, le=100000)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OfferGroup(Contract):
    role: Short
    relation: Literal["single", "alternatives", "candidate"]
    offer_ids: list[OfferId] = Field(min_length=1, max_length=6)
    quantity: Units | None = None
    recommended_id: OfferId | None = None

    @model_validator(mode="after")
    def check_relation(self):
        if self.relation == "single" and len(set(self.offer_ids)) != 1:
            raise ValueError("single requires exactly one position")
        if self.recommended_id and self.recommended_id not in self.offer_ids:
            raise ValueError("recommended_id must belong to the group")
        return self


class FollowUp(Contract):
    text: Short
    options: list[Short] = Field(default_factory=list, max_length=5)


class Consultation(Contract):
    intent: Intent
    status: Literal["ready", "provisional", "needs_clarification", "needs_operator"]
    summary: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2400)]
    requirements: dict[Short, str | int | bool | None | list[Short]] = Field(default_factory=dict, max_length=20)
    groups: list[OfferGroup] = Field(default_factory=list, max_length=8)
    issues: list[Short] = Field(default_factory=list, max_length=8)
    next_question: FollowUp | None = None
    next_action: Literal["none", "clarify", "offer_operator", "request_operator", "offer_quote", "show_quote"] = "none"


SUBMIT = {"type": "function", "function": {
    "name": "submit_answer",
    "description": "Завершить консультацию: передать проверенные offer_id и смысл ответа. Без разметки UI.",
    "parameters": Consultation.model_json_schema(),
}}

PROMPT = """
Верни смысл консультации через submit_answer после поиска. Если инструмент недоступен, верни один JSON
с полями intent, status, summary, requirements, groups, issues, next_question, next_action.
summary — короткий совет клиенту, без HTML, меню, таблиц, расчётов и внутренних ID.
Начинай с фактического ответа на последний вопрос. Сохраняй уже известные условия, не проси их повторять.
«Ещё N» означает прибавить N к текущему числу, если оно известно. Для расширения уточняй правила или срок
действующей подписки, если это влияет на выбор. Если ОС входит в закупку, подбери ОС с учётом совместимости
и бюджета либо спроси про нужные приложения и оборудование; не проси клиента выбрать ОС за тебя.
Если точный артикул отсутствует, прямо скажи об этом. Поиск по похожему названию не подтверждает совпадение.
Если клиент назвал продукт, поиск по названию должен учитывать недоступные карточки. Сначала ищи строго
по короткому названию с intent=product. Для позиций с известной ценой с неподтверждённой поставкой разрешены
расчёт и КП с предупреждением. Отсутствие цены, отсутствие позиции и неподтверждённая поставка — разные случаи.
Если проверка не прошла, сообщи конкретную причину. Перед эскалацией проверь варианты того же семейства,
справку или подтверждённую карточку с сайта. Не ослабляй обязательные ограничения.
При нехватке данных назови конкретный пробел и задай один вопрос, который меняет выбор.
При прямой просьбе об операторе сразу верни next_action=request_operator. Для неизвестного статуса
конкретного заказа или заявки объясни предел доступа и дай подтверждённый канал, без догадок о сроке.
В groups: role, relation (single/alternatives/candidate), offer_ids, quantity, recommended_id.
Укажи все существенные подтверждённые варианты, которые обсуждаешь. Не повторяй их карточки в summary.
Одна группа alternatives — заменяющие друг друга варианты; разные роли закупки — отдельные группы.
Для комплектации представь каждую запрошенную роль, укажи в issues роли без подтверждённых вариантов. Отбирай по назначению, типу клиента и платформе.
Если назначение не задано, не выбирай за клиента узкую или специальную лицензию. Спроси о назначении.
Бери идентификаторы только из инструментов этого диалога. quantity — единицы продажи, не количество устройств,
если лицензия покрывает пакет. Для суммы вызови calculate_price. При изменении числа устройств заново
проверь SKU и диапазон, поиск вариантов делай с нужным количеством. При отсутствии сведений совместимость неизвестна.
next_question: text и options. Не утверждай, что
оператор подключён или КП отправлено, пока действие не подтверждено инструментом. При вопросе о покупке
показывай цену только через инструменты. Не ссылайся на учебные примеры как на каталог.
"""

FIXTURES = Path(__file__).resolve().parents[1] / "softline_few_shot_examples.json"
SIGNALS = {
    "operator": r"оператор|человек|менеджер",
    "quote": r"\bкп\b|коммерческ|скидк",
    "order_status": r"статус заказа|доставили|где заказ",
    "renewal": r"продлен|расшир[иь]|добавить",
    "compatibility": r"совместим|запуст|поддержива|планшет",
    "knowledge": r"документ|оплат|пробн|доставк|активац|ключ|возврат",
    "compare": r"сравн|вариант|редакци|разниц",
    "bundle": r"комплект|закупк|нов\w+ офис|бюджет",
    "exact_product": r"артикул|sku|сколько сто",
    "availability": r"наличи|доступен",
}


@lru_cache(maxsize=1)
def dialogue_examples():
    raw = json.loads(FIXTURES.read_text(encoding="utf-8"))["cases"]
    return tuple({key: case[key] for key in ("user_message", "context", "evidence", "expected_result")} for case in raw)


def few_shot(question, previous=""):
    query = (question + " " + previous).casefold().replace("ё", "е")
    words = lambda text: {word[:5] for word in re.findall(r"[^\W_]+", text.casefold()) if len(word) > 3}
    tokens = words(query)
    intents = {intent for intent, pattern in SIGNALS.items() if re.search(pattern, query)}
    examples = dialogue_examples()
    # Hold the exact request out: a fixture illustrates reasoning but never supplies its answer.
    normalized = lambda value: " ".join(re.findall(r"[^\W_]+", value.casefold().replace("ё", "е")))
    ranked = sorted((case for case in examples if normalized(case["user_message"]) != normalized(question)), key=lambda case: (
        5 * (case["expected_result"]["intent"] in intents)
        + len(tokens & words(case["user_message"])),
        bool(previous and case["context"]),
    ), reverse=True)
    serialized = json.dumps(ranked[:2], ensure_ascii=False, separators=(",", ":"))
    return "\nУчебные примеры формата. Все товары, суммы и ID в примерах условные.\n" + serialized


def parse_result(content):
    """Return typed semantics, plain prose, or a malformed-result marker."""
    if isinstance(content, dict):
        try:
            result = Consultation.model_validate(content)
        except ValidationError:
            return None, "", True
        return result, result.summary, False
    if not isinstance(content, str):
        return None, content, False
    value = content.strip()
    if not value.startswith(("{", "[", "```")):
        return (None, "", True) if "```" in value else (None, value, False)
    if value.startswith("```"):
        value = re.sub(r"^```(?:json|store-ui)?\s*|\s*```$", "", value)
    try:
        result = Consultation.model_validate_json(value)
    except ValidationError:
        return None, "", True
    return result, result.summary, False
