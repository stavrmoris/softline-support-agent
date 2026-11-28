"""Check sale quantities and trusted prices shared by search, estimates and quotes."""
import re

NUMBER = r"\d+(?:[ \u00a0\u202f]\d{3})*"
RANGE = re.compile(rf"(?:от\s+)?({NUMBER})\s*(?:до|[-–—])\s*({NUMBER})", re.I)
LOWER = re.compile(rf"(?:от\s+|не менее\s+)({NUMBER})", re.I)
UPPER = re.compile(rf"(?:до\s+|не более\s+)({NUMBER})", re.I)
NODE_TEXT = re.compile(r"(?:к-во|количество)\s+(?:узлов|устройств)\s*:?\s*([^•;]+)", re.I)
SALE_TEXT = re.compile(r"минимальная покупка\s*:\s*([^•;]+)", re.I)
OBJECTS = {
    "sale": r"шт\b|штук\w*|лицензи\w*|единиц\w*",
    "nodes": r"пк\b|компьютер\w*|устройств\w*|узл\w*|рабоч\w+\s+мест\w*",
    "users": r"пользовател\w*|сотрудник\w*",
    "mailboxes": r"почтов\w+\s+адрес\w*|(?:почтов\w+\s+)?ящик\w*",
    "servers": r"сервер\w*",
    "installs": r"установ\w*|инсталляци\w*",
    "assets": r"актив\w*",
    "ip_addresses": r"ip[\s-]*адрес\w*|ip\b",
    "vms": r"виртуальн\w+\s+машин\w*|вм\b|vm\b",
}
COVERAGE_FIELDS = {f"min_{kind}": kind for kind in OBJECTS if kind != "sale"}
WORDS = {"одна": 1, "одну": 1, "одно": 1, "один": 1, "два": 2, "две": 2,
         "три": 3, "четыре": 4, "пять": 5, "десять": 10}
COUNT = re.compile(
    rf"(?<![\w.-])({NUMBER}|{'|'.join(WORDS)})\s+"
    + "(?:" + "|".join(f"(?P<{kind}>{objects})" for kind, objects in OBJECTS.items()) + r")(?!\w)",
    re.I,
)
NOTE_RANGE = re.compile(r"(?:кол\.?\s*-?\s*во|количество)\s*:?\s*([^•;\n]+)", re.I)


def requested_quantities(text):
    return [(kind, int("".join(value.split())) if value[0].isdigit() else WORDS[value.casefold()])
            for match in COUNT.finditer(text) if (value := match[1])
            for kind in OBJECTS if match[kind]]


def package_match(product, dimension):
    objects = OBJECTS[dimension]
    return re.search(rf"(?:\bна|\bпакет(?:\s+на)?|\b(?:год\w*|мес\w*)\s+и)\s+"
                     rf"(?:до\s+)?({NUMBER})\s+(?:{objects})(?!\w)", product.get("name") or "", re.I)


def per_unit(text, dimension):
    return re.search(rf"(?:по\s+количеству|(?:за|на)\s+(?:1|одно|одного))\s+(?:{OBJECTS[dimension]})(?!\w)", text, re.I)


def number(value):
    return int("".join(value.split()))


def interval(value, *, capacity=False):
    if match := RANGE.search(value):
        low, high = map(number, match.groups())
        return (low, high) if 0 < low <= high else None
    if match := LOWER.search(value):
        return number(match[1]), None
    if match := UPPER.search(value):
        return 1, number(match[1])
    if re.fullmatch(NUMBER, value.strip()):
        count = number(value)
        return (1 if capacity else count), count
    return None


def joined_ranges(bounds):
    result = []
    for low, high in sorted(bounds, key=lambda bound: bound[0]):
        previous = result[-1] if result else None
        if previous and previous[1] is None:
            break
        if previous and low <= previous[1] + 1:
            result[-1] = (previous[0], None if high is None else max(previous[1], high))
        else:
            result.append((low, high))
    return result


def package_capacity(product, dimension="nodes"):
    title = product.get("name") or ""
    match = package_match(product, dimension)
    return number(match[1]) if match and not per_unit(title, dimension) else None


def coverage_intervals(product, dimension="nodes"):
    if dimension == "nodes" and ("min_qty" in product or "max_qty" in product):
        return [(product.get("min_qty") or 1, product.get("max_qty"))]
    params = product.get("params") or {}
    field = {"nodes": "К-во узлов", "users": "К-во пользователей до"}.get(dimension)
    title = product.get("name") or ""
    if per_unit(title, dimension):
        note_ranges = [bound for match in NOTE_RANGE.finditer(product.get("sales_notes") or "")
                       if (bound := interval(match[1]))]
        if note_ranges and not params.get(field):
            return joined_ranges(note_ranges)
    if dimension == "nodes" and any(per_unit(title, key) for key in OBJECTS if key not in {"nodes", "sale"}):
        return []
    bounds = [bound for value in params.get(field, [])
              if (bound := interval(str(value), capacity=dimension == "users"))]
    package = package_capacity(product, dimension)
    if package:
        return [(1, package)]
    if bounds:
        values = [str(value) for value in params.get(field, []) if interval(str(value), capacity=dimension == "users")]
        if len(values) == 2:
            low = next((number(m[1]) for value in values if (m := LOWER.fullmatch(value.strip()))), None)
            high = next((number(m[1]) for value in values if (m := UPPER.fullmatch(value.strip()))), None)
            if low is not None and high is not None:
                return [(low, high)] if low <= high else []
        return joined_ranges(bounds)
    if dimension == "nodes":
        for match in NODE_TEXT.finditer(product.get("description") or ""):
            if bound := interval(match[1]):
                return [bound]
    text = f"{product.get('name') or ''} {product.get('description') or ''}"
    return [(1, None)] if per_unit(text, dimension) else []


def sale_range(product):
    match = SALE_TEXT.search(product.get("description") or "")
    return interval(match[1]) if match else None


def covers(product, requested, dimension="nodes"):
    return any(low <= requested and (high is None or requested <= high)
               for low, high in coverage_intervals(product, dimension))


def sale_units_for(product, requested, dimension="nodes"):
    if not covers(product, requested, dimension):
        return None
    if package_capacity(product, dimension):
        return 1
    if dimension == "nodes" or per_unit(f"{product.get('name') or ''} {product.get('description') or ''}", dimension):
        return requested
    return None


def billing_ranges(product):
    for dimension in OBJECTS:
        if dimension != "sale" and not package_capacity(product, dimension):
            if (dimension == "nodes" or per_unit(product.get("name") or "", dimension)) and (
                    ranges := coverage_intervals(product, dimension)):
                return ranges
    return []


def quantity_limits(product):
    ranges = billing_ranges(product)
    if not ranges:
        return sale_range(product) or (1, None)
    low = min(start for start, _ in ranges)
    high = None if any(end is None for _, end in ranges) else max(end for _, end in ranges)
    return low, high


def valid_quantity(product, quantity):
    if (bounds := sale_range(product)) and (quantity < bounds[0] or bounds[1] is not None and quantity > bounds[1]):
        return False
    return quantity >= 1 and (not (ranges := billing_ranges(product))
                              or any(low <= quantity and (high is None or quantity <= high) for low, high in ranges))


def individually_licensed(product):
    return bool(billing_ranges(product))


def position_kind(product):
    """Identify what the catalog sells using the license field and offer title."""
    name = (product.get("name") or "").casefold().replace("ё", "е")
    labels = " ".join((product.get("params") or {}).get("Тип лицензии", ())).casefold()
    if re.search(r"дистрибутив|инсталляционн\w+ (?:комплект|пакет)|установочн\w+ (?:комплект|пакет)|\bmedia pack\b", labels + " " + name):
        return "media"
    if re.search(r"продлен|\brenewal\b", labels) or re.search(
            r"\b(?:продлен\w*|renewal)\b(?!\s+(?:техподдерж|поддержк))", name):
        return "renewal"
    if re.search(r"сертификат.*поддерж|^(?:техподдержка|техническая поддержка|подписка на обновления)", name):
        return "support"
    if re.search(r"расширение лицензии|дополнительн\w+ модул|\badd.on\b", labels + " " + name):
        return "addon"
    if re.search(r"лицензи|подписк|\bfull\b|полная версия|\bsubscription\b", labels + " " + name):
        return "license"
    return "unknown"


def included_component(product, term):
    name = (product.get("name") or "").casefold().replace("ё", "е")
    term = re.escape(term.casefold().replace("ё", "е"))
    if re.search(r"(?:включа\w*|включен\w*|с)\s+(?:в себя\s+)?компонент\w*\s+[«\"']?" + term + r"(?!\w)", name):
        return True
    return any(re.search(r"(?<!\w)" + term + r"(?!\w)", value.casefold().replace("ё", "е"))
               for value in (product.get("params") or {}).get("Компоненты пакетов", ())
               if value.casefold() != "другое или отсутствует")


def estimate_for(product, quantity):
    price = product.get("price_minor")
    if (type(quantity) is not int or quantity < 1
            or product.get("currency") != "RUB" or type(price) is not int or price < 0
            or not valid_quantity(product, quantity)):
        return None
    return {"quantity": quantity, "unit_price_minor": price, "total_minor": price * quantity}
