"""Commercial calculations over trusted catalog amounts in kopecks."""
from decimal import Decimal
import re

MAX_DISCOUNT_BPS = 500
DISCOUNT = re.compile(r"скидк\w*|\bуступ\w*|сниз\w+ цен", re.I)
PERCENT = re.compile(r"(?<!\d)(\d{1,5}(?:[.,]\d{1,2})?)\s*%")
INN = re.compile(r"\bинн\s*[:=]?\s*(\d{10}|\d{12})\b", re.I)
KPP = re.compile(r"\bкпп\s*[:=]?\s*(\d{9}|не применим\w*|нет)\b", re.I)


def discount_request(message):
    if re.search(r"\b(?:без скидки|отмени\w* скидку|не применяй\w* скидку)\b", message, re.I):
        return 0
    if not DISCOUNT.search(message) or not re.search(
            r"\b(?:скидк\w*|дай\w*|сделай\w*|можно|предложи\w*|сниз\w*|уступ\w*|нужн\w*)\b",
            message, re.I):
        return None
    match = PERCENT.search(message)
    return max(0, int(Decimal(match[1].replace(",", ".")) * 100)) if match else MAX_DISCOUNT_BPS


def apply_discount(estimate, bps):
    if type(bps) is not int or not 0 <= bps <= MAX_DISCOUNT_BPS:
        raise ValueError("Invalid automatic discount")
    original = estimate["unit_price_minor"]
    if not bps:
        return dict(estimate)
    unit = (original * (10_000 - bps) + 5000) // 10_000
    return {**estimate, "catalog_unit_price_minor": original, "discount_bps": bps,
            "unit_price_minor": unit, "total_minor": unit * estimate["quantity"]}
