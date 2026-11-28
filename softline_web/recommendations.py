"""Generic exact SKU and literal catalog lookup."""
import re
from urllib.parse import unquote, urlsplit

from softline_agent.consultation import Consultation, FollowUp, OfferGroup
from softline_catalog.catalog import normalize
from softline_catalog.licensing import (
    COUNT, covers, estimate_for, included_component, package_capacity, position_kind, requested_quantities, sale_units_for,
)
from softline_catalog.search_engine import SPECIAL_LICENSE
from softline_web.license_selection import TERM, YEAR, shortlist

SKU_TOKEN = re.compile(r"(?<![\w-])[A-ZА-Я0-9][A-ZА-Я0-9._/-]{3,39}(?![\w-])", re.I)


def sku_tokens(message):
    """Return code-shaped tokens in order, excluding plain numbers and versions."""
    return list(dict.fromkeys(
        token for match in SKU_TOKEN.finditer(URL.sub(" ", message))
        if re.search(r"[A-Za-zА-Яа-я]", token := match[0].rstrip("./"))
        and re.search(r"\d", token)
    ))


URL = re.compile(r"https?://[^\s<>\])\x22\x27]+", re.I)
DIRECT = re.compile(
    r"(?:(?:артикул|sku)\s*:?\s*)?ITEM|"
    r"(?:что (?:это|за)|покажи(?:те)?|найди(?:те)?)\s+(?:артикул\s+|товар\s+)?ITEM|"
    r"(?:сколько\s+сто(?:ит|ят)|(?:какая\s+)?цена(?:\s+на)?)\s+"
    r"(?:(?:[0-9]+|одна|одну|две|два|три|четыре|пять|десять)\s+(?:лицензи\w*|штук\w*|шт\.?|единиц\w*)\s+)?"
    r"(?:[а-я-]+\s+)?ITEM|ITEM\s*[,–—-]?\s*(?:сколько стоит|цена)",
    re.I,
)


def direct_lookup(message):
    tokens = sku_tokens(message)
    if len(tokens) != 1:
        return False
    query = re.sub(re.escape(tokens[0]), "ITEM", message, flags=re.I)
    query = re.sub(r"^\s*(?:подскажи(?:те)?[,]?\s*|пожалуйста[,]?\s*)+", "", query, flags=re.I)
    return bool(DIRECT.fullmatch(query.strip().rstrip(" .?!")))


def linked_offers(catalog, message):
    """Resolve catalog IDs from first-party links, never from the URL slug."""
    records = {}
    for match in URL.finditer(message):
        raw = match[0].rstrip(".,;!?")
        if not re.match(r"https?://store\.softline\.ru/", raw, re.I):
            continue
        link = urlsplit(raw)
        if link.netloc.casefold() != "store.softline.ru":
            continue
        path = unquote(link.path).rstrip("/")
        if key := re.search(r"-(\d+)$", path):
            row = catalog.get_offer(key[1])
            if row and urlsplit(row.get("url") or "").path.rstrip("/") == path:
                records[row["offer_id"]] = row
    return list(records.values())


def exact_catalog_question(catalog, message):
    """Fast path for a single direct article lookup or sale-unit price request."""
    if not direct_lookup(message):
        return [], None, False
    query = message.casefold()
    compare = False
    asking_price = bool(re.search(r"стои[тм]|стоят|цен[ауеы]", query))
    matches = {}
    tokens = sku_tokens(message)
    if len(tokens) > 12:
        return [], None, False
    for token in tokens:
        if token.isdecimal():
            continue
        rows = catalog.db.execute("SELECT offer_id FROM offers WHERE sku_key = normalize(?) "
                                  "ORDER BY available DESC, offer_id LIMIT 2", (token,)).fetchall()
        # A shared SKU can denote multiple listings. Let the normal agent resolve ambiguities.
        if len(rows) == 1:
            record = catalog.get_offer(rows[0][0])
            matches[record["offer_id"]] = record
    records = list(matches.values())
    if len(records) != 1:
        return [], None, False
    units = user_quantities(query, sale_units_only=True) if asking_price else set()
    quantity = next(iter(units)) if len(units) == 1 else None
    return records, quantity, False


def missing_skus(catalog, message):
    tokens = sku_tokens(message)
    # SKU punctuation is a strong signal. Short product names like Office365 or 1C
    # still use normal product search unless expressly identified as an article.
    explicit = re.search(r"\b(?:артикул\w*|sku)\b", message, re.I)
    return [token for token in tokens[:12]
            if (explicit or re.fullmatch(r"[A-Z][A-Z0-9]*(?:[-_/][A-Z0-9]+){2,}", token, re.I))
            and not catalog.db.execute("SELECT 1 FROM offers WHERE sku_key = normalize(?) LIMIT 1", (token,)).fetchone()]


def quantity_followup(message):
    """Recognize a quantity-only follow-up without swallowing new requirements."""
    text = re.sub(
        r"^\s*(?:(?:а\s+)?(?:если|теперь)\s+|пересчитай(?:те)?\s+)?(?:только\s+)?(?:на\s+)?",
        "", message, flags=re.I,
    )
    return bool(COUNT.fullmatch(text.strip().rstrip(".!?")))


def recover_named_products(catalog, question):
    """Find a literal product phrase when the model fails to produce a usable answer."""
    from softline_catalog.catalog import normalize

    # Require a phrase also present verbatim in a title; never fall back to unrelated semantic hits.
    query = normalize(question)
    tokens = re.findall(r"[^\W_]+", query)[:18]
    workstation = re.search(r"рабоч\w* станци", query)
    maintenance = re.search(r"поддержк|продлен|обновлен", query)
    for start in range(min(len(tokens), 8)):
        for size in range(min(len(tokens) - start, 6), 1, -1):
            terms = tokens[start:start + size]
            if all(term.isdecimal() for term in terms):
                continue
            phrase = " ".join(terms)
            rows = catalog.lexical_candidates(phrase, terms, "", [], 240, title_only=True)
            matched = []
            for row in rows:
                title = normalize(row["name"])
                if phrase not in title:
                    continue
                if not maintenance and (title.startswith("сертификат") or re.search(r"продлен|техподдержк", title)):
                    continue
                if workstation and re.search(r"сервер|эльбрус", title):
                    continue
                matched.append(row)
            if matched:
                # Collapse fulfillment variants while keeping distinct titles and editions.
                distinct = {}
                for row in matched:
                    title = normalize(row["name"]).split(", способ передачи", 1)[0]
                    distinct.setdefault(title, row)
                return list(distinct.values())[:4]
    return []


COMPONENT = re.compile(r"включа\w*\s+(?:в себя\s+)?компонент\w*\s+[«\"']?([\w-]+)", re.I)
MEDIA = re.compile(r"дистрибутив|(?:инсталляционн|установочн)\w+\s+(?:комплект|пакет)", re.I)


def purchase_clauses(text):
    """Split a purchase only when two independently named fragments have sale quantities."""
    if re.search(r"сравни|сравнен|сопостав|\bили\b|альтернатив", text, re.I):
        return []
    parts = []
    start = 0
    for match in COUNT.finditer(text):
        prefix = text[start:match.start()]
        if not match["sale"] or not re.search(r"[а-яa-z]{3}", prefix, re.I):
            continue
        parts.append((prefix.strip(" .,;—–-\n"), requested_quantities(match[0])[0][1]))
        start = match.end()
    return parts if 2 <= len(parts) <= 4 else []


def named_candidates(catalog, text, *, quantity=None, kind=None):
    """Search a literal product phrase with the requirements of this line only."""
    query = normalize(text)
    words = re.findall(r"[^\W_]+", query)[:24]
    component = COMPONENT.search(query)
    identifiers = [token for token in sku_tokens(query) if "." in token or "-" in token]
    editions = re.findall(r"\b(?:standalone|concurrent|per seat|enterprise|standard|professional|academic)\b", query)
    dimensions = {dimension: count for dimension, count in requested_quantities(text) if dimension != "sale"}
    term = TERM.search(query)
    months = (int(term[1]) * (1 if term[2].startswith("мес") else 12)
              if term else 12 if YEAR.search(query) else None)
    if kind is None and re.search(r"покуп|приобр|лицензи", query):
        kind = "license"
    if re.search(r"продлен|\brenewal\b", query):
        kind = "renewal"
    # Match longer phrases first. A single letter or a numeric identifier cannot anchor a search.
    for size in range(min(7, len(words)), 1, -1):
        for start in range(min(12, len(words) - size + 1)):
            tokens = words[start:start + size]
            if not any(len(token) >= 3 and not token.isdecimal() for token in tokens):
                continue
            phrase = " ".join(tokens)
            terms = list(dict.fromkeys([*tokens, *([component[1]] if component else [])]))
            rows = catalog.lexical_candidates(phrase, terms, "", [], 220, title_only=True)
            matches = []
            for row in rows:
                title = " ".join(re.findall(r"[^\W_]+", normalize(row["name"])))
                if f" {phrase} " not in f" {title} ":
                    continue
                if kind and position_kind(row) != kind:
                    continue
                if identifiers and not all(code in normalize(row["name"]) or code == normalize(row.get("sku") or "")
                                           for code in identifiers):
                    continue
                if any(edition not in title for edition in editions):
                    continue
                if component and not included_component(row, component[1]):
                    continue
                if any(not covers(row, count, dimension)
                       or (package_capacity(row, dimension) not in (None, count) and component)
                       for dimension, count in dimensions.items()):
                    continue
                if months and f"{months} мес." not in row.get("params", {}).get("Срок действия", []):
                    continue
                if re.search(r"бессрочн|perpetual", query) and "бессроч" not in title:
                    if "бессрочная" not in row.get("params", {}).get("Срок действия", []):
                        continue
                if quantity and not estimate_for(row, quantity):
                    continue
                matches.append(row)
            if matches:
                matches.sort(key=lambda row: (row.get("available") is not True, row.get("price_minor") is None,
                                               not row.get("sku")))
                return matches[:3]
    return []



def requested_budget(question):
    match = re.search(r"(?:бюджет\s*[:—–-]?\s*(?:до\s*)?|до\s+)"
                      r"(\d{1,9}(?:[ \u00a0\u202f]\d{3})*)\s*(тыс(?:яч)?\.?|[кk])?\s*(?:руб\w*|₽)?",
                      question.casefold())
    if not match:
        return None
    # "до 10 сотрудников" is not a budget.
    if not (re.search(r"бюджет|руб|₽", match[0]) or match[2]):
        return None
    return int(re.sub(r"\s", "", match[1])) * (100000 if match[2] else 100)


def user_quantities(question, *, sale_units_only=False):
    values = {quantity for kind, quantity in requested_quantities(question)
              if not sale_units_only or kind == "sale"}
    if question.strip().isdecimal() and len(question.strip()) <= 5:
        values.add(int(question.strip()))
    return values


def electronic_order_documents(question):
    """Answer the Store FAQ for business orders with electronic delivery."""
    query = normalize(question)
    return bool(
        re.search(r"\b(?:юр\s*лиц\w*|юридическ\w+ лиц\w*)\b", query)
        and re.search(r"\b(?:бухгалтерск\w+|закрывающ\w+) документ\w*\b", query)
        and re.search(r"электронн\w+ (?:доставк|ключ|лицензи)", query)
        and re.search(r"\bкак\b", query)
        and not re.search(r"подписк|акт сверки|не пришл|не получили|номер заказ|сколько стоит|[№#]|\d", query)
    )


def office_bundle_followup(question):
    query = normalize(question)
    if not all(re.search(pattern, query) for pattern in (
        r"нов\w+ офис", r"операционн\w+ систем", r"офисн\w+ программ", r"антивирус",
    )):
        return None
    count = next((count for kind, count in requested_quantities(query) if kind == "users"), None)
    summary = (
        f"Задача — подобрать ОС, офисные программы и антивирус для {count} сотрудников в пределах общего бюджета."
        if count else "Для нового офиса нужно подобрать совместимые ОС, офисные программы и антивирус."
    )
    return Consultation(
        intent="bundle", status="needs_clarification", summary=summary, next_action="clarify",
        next_question=FollowUp(
            text="На компьютерах уже есть лицензии Windows? Если ОС покупаете с нуля, какие обязательные программы или устройства должны с ней работать?",
        ),
    )


def starter_office_estimate(catalog, question, budget):
    """Price two independent components pending the choice of OS for a new office."""
    query = normalize(question)
    followup = office_bundle_followup(question)
    quantities = requested_quantities(query)
    if (not followup or not budget or len(quantities) != 1 or quantities[0][0] != "users"
            or re.search(r"windows|linux|macos|совместим|продлен|обновлен|сравни|миграц|"
                         r"касперск|kaspersky|майкрософт|microsoft|мойофис|\bр7\b|"
                         r"\b(?:\d+\s*(?:мес\w*|лет|год\w*)|сервер\w*)\b", query)):
        return None
    _, seats = quantities[0]
    if not 1 <= seats <= 100000:
        return None

    office_search = catalog.search("МойОфис Настольный офис", limit=20, max_price_minor=budget,
                                   filters={"Тип лицензии": "Полная версия", "Тип организации": "Коммерческая",
                                            "Срок действия": "12 мес."})
    office = []
    for hit in office_search:
        name = normalize(hit["name"])
        if not name.startswith("мойофис настольный офис") or SPECIAL_LICENSE.search(name):
            continue
        row = catalog.get_offer(hit["offer_id"])
        if not row or not (units := sale_units_for(row, seats, "users")):
            continue
        if estimate := estimate_for(row, units):
            office.append((row, estimate))
    antivirus = shortlist(catalog, "«Лаборатория Касперского»", ("nodes", seats, 12, True),
                          question="Kaspersky Endpoint Security")
    remaining = budget
    groups = []
    picks = []
    for role, candidates in (("Офисные программы", office), ("Антивирус", antivirus)):
        options = [(row, price) for row, price in candidates if price["total_minor"] <= remaining]
        if not options:
            continue
        row, price = min(options, key=lambda pair: (pair[0].get("available") is not True, pair[1]["total_minor"]))
        groups.append(OfferGroup(role=role, relation="single", offer_ids=[row["offer_id"]]))
        picks.append((row, price))
        remaining -= price["total_minor"]
    if not picks:
        return None
    issues = ["ОС и совместимость компонентов ещё нужно подтвердить. Итоговая стоимость комплекта пока неизвестна."]
    if len(picks) == 1:
        issues.append("В расчёте подтверждена цена только одной позиции.")
    return followup.model_copy(update={
        "status": "provisional",
        "summary": (
            f"Ниже предварительный расчёт на год для офиса на {seats} сотрудников. "
            "Для оценки считаю по одному рабочему компьютеру на сотрудника."
        ),
        "groups": groups,
        "issues": issues,
    }), picks
