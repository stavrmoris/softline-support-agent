"""Verify the consultation against observed evidence, then compose the UI."""
from collections import Counter
import re

from softline_web.commercial import apply_discount
from softline_agent.consultation import Consultation
from softline_agent.licensing import estimate_for, quantity_limits, valid_quantity

MONEY_STATEMENT = re.compile(r"\d[\d\s.,]*\s*(?:(?:тыс|млн|млрд)\.?\s*)?(?:₽|руб(?:л\w*)?\b)", re.I)
SENTENCE_END = re.compile(r"(?<!тыс\.)(?<!млн\.)(?<!млрд\.)(?<=[.!?])\s+", re.I)
INTERNAL = re.compile(r"\b(?:offer_id\s*[:=]\s*\w+|fx\d+[a-z]?)\b|\(фикстура\)", re.I)
OPERATOR = re.compile(
    r"(?:оператор|специалист|менеджер).{0,30}(?:подключ[её]н|получил|уже в чат)|"
    r"передал(?:и)? (?:ваш[еу]? )?(?:обращение|запрос|диалог)|"
    r"(?:запрос|обращение|диалог).{0,75}(?:передан[оа]?|направлен[оа]?)", re.I)
QUOTE_DONE = re.compile(r"(?:кп|pdf|коммерческое предложение).{0,25}(?:отправлен|приложен|готов|сформирован)|приложил|отправил КП", re.I)
QUOTE_ONLY_OPERATOR = re.compile(
    r"(?:\bкп\b|коммерческ\w+\s+предложени\w+).{0,80}"
    r"(?:только (?:через |у )?(?:специалист|менеджер)|оформля\w* (?:только )?специалист)", re.I)
UNCONFIRMED_TOTAL = re.compile(
    r"^итогов\w* (?:сумма|стоимость).{0,80}(?:не подтвержден\w*|не рассчитан\w*)", re.I)


def customer_text(text, quote=None):
    text = re.sub(r"<[^>]*>", "", text)
    lines = []
    for line in text.splitlines():
        if QUOTE_ONLY_OPERATOR.search(line):
            line = " ".join(sentence for sentence in SENTENCE_END.split(line)
                            if not QUOTE_ONLY_OPERATOR.search(sentence))
        if INTERNAL.search(line) or OPERATOR.search(line) or (not quote and QUOTE_DONE.search(line)):
            continue
        if MONEY_STATEMENT.search(line):
            # A price in one sentence should not erase the rest of the answer.
            line = " ".join(sentence for sentence in SENTENCE_END.split(line)
                            if not MONEY_STATEMENT.search(sentence))
        lines.append(line)
    return "\n".join(lines).strip()


def customer_summary(text, quote=None):
    return customer_text(text, quote) or "Уточним детали, чтобы подобрать подходящий вариант."


def compose(result: Consultation, *, offers, estimates=None, checks=None, sources=None,
            quote=None, budget_minor=None, discount_bps=0):
    """ offers contains only verified rows selected from observed catalog data."""
    estimates = estimates or {}
    checks = checks or {}
    sources = sources or {}
    blocks = [{"type": "answer"}]
    if quote and quote.get("status") == "draft_ready" and quote.get("pdf_url"):
        blocks.append({"type": "quote_attachment"})
        return blocks, {}

    groups, products = [], {}
    issues = [value for issue in result.issues if (value := customer_text(issue))]
    purchase_groups = []
    wants_operator = result.next_action in ("offer_operator", "request_operator") or result.status == "needs_operator"
    for group in result.groups:
        ids = list(dict.fromkeys(key for key in group.offer_ids if key in offers))
        rows, priced = [], []
        for key in ids:
            original = offers[key]
            row = {**original}
            quantity = group.quantity
            observation = estimates.get(key)
            if quantity is not None and quantity != (observation or {}).get("quantity"):
                observation = None
            qty = (observation or {}).get("quantity")
            estimate = estimate_for(row, qty)
            if estimate and estimate["total_minor"] != observation.get("total_minor"):
                estimate = None
            if group.relation == "candidate" or "mismatch" in checks.get(key, ()):
                estimate = None
            if quantity is not None and not valid_quantity(row, quantity):
                low, high = quantity_limits(row)
                bound = f"{low}–{high}" if high is not None else f"от {low}"
                issues.append(f"Позиция «{row['sku'] or row['name']}» доступна для количества {bound}; нужно подобрать другой диапазон.")
            row.pop("estimate", None)
            if estimate:
                row["estimate"] = apply_discount(estimate, discount_bps)
                row["limits"] = quantity_limits(row)
                priced.append(key)
            if row.get("available") is not True and row.get("price_minor") is not None:
                row["status_label"] = "Поставка требует подтверждения"
            if row.get("price_minor") is None or row.get("currency") != "RUB":
                wants_operator = True
            if "mismatch" in checks.get(key, ()):
                row["status_label"] = "Есть несовпадение с требованиями"
            if "unknown_units" in checks.get(key, ()) and quantity is not None:
                issues.append(f"Для «{row['sku'] or row['name']}» нужно уточнить, сколько устройств покрывает одна единица продажи.")
            row["quote_eligible"] = (result.status == "ready" and bool(estimate) and not result.issues
                                     and "unknown" not in checks.get(key, ()) and result.next_action == "offer_quote")
            products[key] = row
            rows.append(key)
        if not rows:
            continue
        groups.append({"role": customer_text(group.role) or "Предложения", "ids": rows, "relation": group.relation,
                       "recommended_id": group.recommended_id if group.recommended_id in rows and group.relation != "candidate"
                       and "mismatch" not in checks.get(group.recommended_id, ())
                       and offers[group.recommended_id].get("price_minor") is not None else None})
        categories = {offers[key].get("category_id") or offers[key].get("category") for key in rows}
        families = {offers[key].get("group_id") for key in rows}
        comparable = (len(categories) == 1 and None not in categories) or (len(families) == 1 and None not in families)
        groups[-1]["compare"] = group.relation == "alternatives" and len(rows) > 1 and comparable
        groups[-1]["editions"] = groups[-1]["compare"] and len(families) == 1 and None not in families
        groups[-1]["priced"] = priced
        if group.relation == "single" and len(rows) == 1 and rows[0] in priced:
            purchase_groups.append((groups[-1]["role"], rows[0]))

    if len(groups) == 1:
        group = groups[0]
        if len(group["priced"]) == len(group["ids"]):
            issues = [issue for issue in issues if not UNCONFIRMED_TOTAL.search(issue)]
        blocks.append({"type": "products", "ids": group["ids"], "recommended_id": group["recommended_id"],
                       "candidate": group["relation"] == "candidate"})
        if group["compare"]:
            blocks.append({"type": "comparison", "ids": group["ids"], "editions": group["editions"]})
        if group["priced"]:
            blocks.append({"type": "estimate", "ids": group["priced"], "alternative": group["relation"] == "alternatives",
                           "recommended_id": group["recommended_id"]})
    elif groups:
        blocks.append({"type": "products_by_group", "groups": groups})
        selected = [key for _, key in purchase_groups]
        counts = Counter(selected)
        if len(selected) != len(counts):
            issues.append("Одна позиция встречается в нескольких группах. Уточните состав, чтобы избежать двойного расчёта.")
        elif result.intent == "bundle" and len(purchase_groups) >= 2:
            lines = [{"role": role, "offer_id": key, **products[key]["estimate"]} for role, key in purchase_groups]
            total = sum(line["total_minor"] for line in lines)
            provisional = (result.status != "ready" or bool(issues) or len(purchase_groups) != len(groups)
                           or any("unknown" in checks.get(key, ()) for key in selected))
            blocks.append({"type": "bundle", "lines": lines, "total_minor": total, "provisional": provisional})
            if type(budget_minor) is int and budget_minor > 0:
                blocks.append({"type": "budget", "budget_minor": budget_minor,
                               "total_minor": total, "remaining_minor": budget_minor - total,
                               "lines": lines, "provisional": provisional})

    if issues:
        blocks.append({"type": "issues", "items": list(dict.fromkeys(issues))[:8]})
    if result.next_question:
        question = result.next_question
        title = customer_text(question.text)
        options = [item for option in question.options if (item := customer_text(option))]
        if title:
            blocks.append({"type": "choices" if options else "question", "title": title, "items": options})
    if sources:
        blocks.append({"type": "sources", "items": list(sources.items())[:5]})
    if wants_operator:
        blocks.append({"type": "operator_action", "available": False, "email": "store@softline.com"})
    return blocks, products
