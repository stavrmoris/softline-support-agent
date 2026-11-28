"""Generic exact SKU and literal catalog lookup."""
import re

SKU_TOKEN = re.compile(r"(?<![\w-])[A-ZА-Я0-9][A-ZА-Я0-9._/-]{3,39}(?![\w-])", re.I)


def sku_tokens(message):
    """Return code-shaped tokens in order, excluding plain numbers and versions."""
    return list(dict.fromkeys(
        token for match in SKU_TOKEN.finditer(message)
        if re.search(r"[A-Za-zА-Яа-я]", token := match[0].rstrip("./"))
        and re.search(r"\d", token)
    ))


def exact_catalog_question(catalog, message):
    """Resolve catalog SKUs for direct identification, price and comparison questions."""
    query = message.casefold()
    if re.search(r"совместим|поддержива|запуст|компьютер|устройств|пользовател|продлен|альтернатив|"
                 r"достав|документ|оформ|оплат|есть ли|замен|бюджет|гарант|скидк|почему|когда|функци", query):
        return [], None, False
    compare = bool(re.search(r"сравни|отлича|разниц", query))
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
    records = sorted(matches.values(), key=lambda record: query.find(record["sku"].casefold()))
    if compare:
        return (records, None, True) if 2 <= len(records) == len(tokens) <= 4 else ([], None, False)
    if len(records) != 1 or len(tokens) != 1:
        return [], None, False
    sku_only = message.strip().rstrip(" .?!").casefold() == records[0]["sku"].casefold()
    if not (asking_price or sku_only or re.search(r"что за|что это|какая (?:это )?(?:редакц|лицензи)|артикул|sku", query)):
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
    return bool(re.fullmatch(
        r"\s*(?:(?:а\s+)?(?:если|теперь)\s+|пересчитай(?:те)?\s+)?"
        r"(?:только\s+)?(?:на\s+)?\d{1,5}\s+"
        r"(?:компьютер\w*|устройств\w*|пользовател\w*|сотрудник\w*|пк|"
        r"лицензи\w*|штук\w*|единиц\w*|рабоч\w*\s+мест\w*)[.!?\s]*", message, re.I))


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
    query = question.casefold().replace("ё", "е")
    units = r"шт\b|штук\w*|лицензи\w*|единиц\w*"
    if not sale_units_only:
        units += r"|пк\b|компьютер\w*|устройств\w*|пользовател\w*|сотрудник\w*|рабоч\w+\s+мест"
    values = {int(match) for match in re.findall(rf"(?<![\d.-])(\d{{1,5}})\s*(?:{units})", query)}
    words = {"одну": 1, "одна": 1, "две": 2, "два": 2, "три": 3, "четыре": 4, "пять": 5, "десять": 10}
    for token in re.findall(rf"\b([а-я]+)\s+(?:{units})", query):
        if token in words:
            values.add(words[token])
    if query.strip().isdecimal() and len(query.strip()) <= 5:
        values.add(int(query))
    return values
