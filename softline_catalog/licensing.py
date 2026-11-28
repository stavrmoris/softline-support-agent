"""Check sale quantities and trusted prices shared by search, estimates and quotes."""
import re

NUMBER = r"\d+(?:[ \u00a0\u202f]\d{3})*"
RANGE = re.compile(rf"(?:от\s+)?({NUMBER})\s*(?:до|[-–—])\s*({NUMBER})", re.I)
LOWER = re.compile(rf"(?:от\s+|не менее\s+)({NUMBER})", re.I)
UPPER = re.compile(rf"(?:до\s+|не более\s+)({NUMBER})", re.I)
NODE_TEXT = re.compile(r"(?:к-во|количество)\s+(?:узлов|устройств)\s*:?\s*([^•;]+)", re.I)
SALE_TEXT = re.compile(r"минимальная покупка\s*:\s*([^•;]+)", re.I)
PACKAGE = re.compile(rf"(?:\bна\s+|\bпакет(?:\s+на)?\s+|\b(?:год\w*|мес\w*)\s+и\s+)(?:до\s+)?({NUMBER})\s*"
                     r"(пк\b|компьютер\w*|устройств\w*|узл\w*|пользовател\w*|сотрудник\w*|рабоч\w+\s+мест\w*)", re.I)
PER_UNIT = re.compile(r"по\s+количеству\s+(?:узлов|устройств|пользователей)|"
                      r"(?:за|на)\s+(?:1|одно|одного)\s+(?:пк|устройств|рабоч|пользовател|сотрудник)", re.I)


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
    match = PACKAGE.search(product.get("name") or "")
    if not match or PER_UNIT.search(product.get("name") or ""):
        return None
    is_users = match[2].casefold().startswith(("пользовател", "сотрудник"))
    return number(match[1]) if is_users == (dimension == "users") else None


def coverage_intervals(product, dimension="nodes"):
    if dimension == "nodes" and ("min_qty" in product or "max_qty" in product):
        return [(product.get("min_qty") or 1, product.get("max_qty"))]
    params = product.get("params") or {}
    field = "К-во узлов" if dimension == "nodes" else "К-во пользователей до"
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
    return [(1, None)] if PER_UNIT.search(text) and re.search(
        r"пользовател|сотрудник" if dimension == "users" else r"пк\b|устройств|узл|рабоч", text, re.I) else []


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
    if dimension == "nodes" or PER_UNIT.search(f"{product.get('name') or ''} {product.get('description') or ''}"):
        return requested
    return None


def quantity_limits(product):
    # These are sale units. A device pack has a coverage limit, not a minimum purchase of N packs.
    if any(package_capacity(product, dimension) for dimension in ("nodes", "users")):
        return sale_range(product) or (1, None)
    ranges = coverage_intervals(product)
    if not ranges:
        return sale_range(product) or (1, None)
    low = min(start for start, _ in ranges)
    high = None if any(end is None for _, end in ranges) else max(end for _, end in ranges)
    return low, high


def valid_quantity(product, quantity):
    if (bounds := sale_range(product)) and (quantity < bounds[0] or bounds[1] is not None and quantity > bounds[1]):
        return False
    if any(package_capacity(product, dimension) for dimension in ("nodes", "users")):
        return quantity >= 1
    return covers(product, quantity) if coverage_intervals(product) else quantity >= 1


def individually_licensed(product):
    return sale_units_for(product, quantity_limits(product)[0]) is not None and not package_capacity(product)


def estimate_for(product, quantity):
    price = product.get("price_minor")
    if (type(quantity) is not int or quantity < 1
            or product.get("currency") != "RUB" or type(price) is not int or price < 0
            or not valid_quantity(product, quantity)):
        return None
    return {"quantity": quantity, "unit_price_minor": price, "total_minor": price * quantity}
