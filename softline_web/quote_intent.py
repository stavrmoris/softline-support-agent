"""Resolve explicit requests for draft offers without guessing an edition or quantity."""
import re

from softline_catalog.licensing import requested_quantities, sale_units_for
from softline_catalog.catalog import normalize

QUOTE = re.compile(r"\bкп\b|коммерческ\w+\s+предложени\w+")
ACTION = re.compile(r"сдела|сформир|подготов|пришл|присл|отправ|сгенер|оформ|состав|хочу|нужн|можно|дай")


def quote_requested(text):
    query = normalize(text)
    return bool(QUOTE.search(query) and (ACTION.search(query) or len(query.split()) <= 2)
                and not re.search(r"не\s+(?:нужно|нужен|надо|отправляй|формируй)|что такое|как (?:получить|выглядит|сделать)", query))


def quote_quantity(text):
    counts = requested_quantities(text)
    return counts[0][1] if len(counts) == 1 else None


def quote_sale_units(record, text):
    counts = requested_quantities(text)
    if len(counts) != 1:
        return None
    dimension, quantity = counts[0]
    return quantity if dimension == "sale" else sale_units_for(record, quantity, dimension)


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



def quote_is_compound(text):
    return bool(re.search(r"совместим|поддержива|сравни|чем отлич|како[йея] диапазон|"
                          r"на сколько|какие (?:условия|ограничения)|подойд[её]т|"
                          r"выстав\w* сч[её]т|как (?:установ|оплат|получ)", text, re.I))


def invoice_requested(text):
    return bool(re.search(r"\b(?:выстав\w*|сформир\w*|оформ\w*|подготов\w*|пришл\w*|присл\w*|"
                          r"отправ\w*|нужен|дайте)\s+(?:мне\s+)?сч[её]т\b", text, re.I))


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
        quantity = quote_sale_units(record, matches[0]) if len(matches) == 1 else None
        if not quantity or quantity > 100000:
            return []
        lines.append({**record, "quantity": quantity})
    return lines
