"""Resolve explicit requests for draft offers without guessing an edition or quantity."""
import re

from softline_agent.licensing import individually_licensed
from softline_catalog.catalog import normalize
from softline_web.recommendations import user_quantities

QUOTE = re.compile(r"\bкп\b|коммерческ\w+\s+предложени\w+")
ACTION = re.compile(r"сдела|сформир|подготов|пришл|пришли|отправ|сгенер|оформ|состав|хочу|нужн|можно|дай")
QUANTITY = re.compile(r"\b(\d{1,6})\s*(?:шт\b|штук\w*|лицензи\w*|устройств\w*|компьютер\w*|пк\b|рабоч\w+\s+мест|пользовател\w*)")


def quote_requested(text):
    query = normalize(text)
    return bool(QUOTE.search(query) and (ACTION.search(query) or len(query.split()) <= 2)
                and not re.search(r"не\s+(?:нужно|нужен|надо|отправляй|формируй)|что такое|как (?:получить|выглядит|сделать)", query))


def quote_quantity(text):
    matches = QUANTITY.findall(normalize(text))
    return int(matches[0]) if len(matches) == 1 else None


def quote_selection(options, text):
    query = normalize(text)
    matches = []
    for item in options:
        keys = [normalize(key) for key in (item.get("sku"), item.get("label"), item.get("name")) if key]
        for key in keys:
            possible = [key]
            if re.fullmatch(r"[а-я ]+(?:ный|ной)", key):
                stem = key[:-2]
                possible.extend(stem + ending for ending in ("ого", "ому", "ым", "ом"))
            for variant in possible:
                matches.extend((m.start(), m.end(), item) for m in re.finditer(
                    r"(?<!\w)" + re.escape(variant) + r"(?!\w)", query))
    if matches:
        selected = {item["offer_id"]: item for start, end, item in matches
                    if not any(a <= start and end <= b and (a, b) != (start, end) for a, b, _ in matches)}
        return next(iter(selected.values())) if len(selected) == 1 else None
    if re.search(r"рекомендованн|котор\w+ совету", query):
        return next((item for item in options if item.get("recommended")), None)
    return options[0] if len(options) == 1 else None



def quote_lines(records, message):
    """Match one explicitly stated quantity to each exact SKU in separate clauses."""
    if len(records) > 10:
        return []
    lines = []
    clauses = re.split(r"\s+и\s+|[;\n,]", normalize(message))
    for record in records:
        sku = normalize(record["sku"])
        matches = [fragment for fragment in clauses if re.search(
            r"(?<![\w-])" + re.escape(sku) + r"(?![\w-])", fragment)]
        quantity = quote_quantity(matches[0]) if len(matches) == 1 else None
        if not quantity or quantity > 100000:
            return []
        if quantity not in user_quantities(matches[0], sale_units_only=True) and not individually_licensed(record):
            return []
        lines.append({**record, "quantity": quantity})
    return lines
