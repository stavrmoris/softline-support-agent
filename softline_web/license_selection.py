"""Build a verified catalog shortlist for sizing a named vendor's desktop licenses."""
from collections import Counter
import re

from softline_catalog.catalog import normalize
from softline_catalog.licensing import coverage_intervals, estimate_for, package_capacity, sale_units_for
from softline_catalog.search_engine import SPECIAL_LICENSE

DEVICE_COUNT = re.compile(r"(?<!\d)(\d{1,5})\s*(?:пк\b|компьютер\w*|узл\w*|устройств\w*|рабоч\w+\s+мест\w*)", re.I)
USER_COUNT = re.compile(r"(?<!\d)(\d{1,5})\s*(?:пользовател\w*|сотрудник\w*)", re.I)
TERM = re.compile(r"\b(\d{1,3})\s*(мес\w*|год\w*|лет)\b")
YEAR = re.compile(r"\b(?:на|сроком на)\s+(?:один\s+)?год\b")
OTHER_SCOPE = re.compile(r"шлюз|gateway|почт|mail\b|сервер|server\b|мобильн|\bmobile\b|детск|kids\b|"
                         r"виртуаль|virtual|\bvdi\b|embedded|\bddos\b|систем хранения", re.I)
UNSUPPORTED_REQUEST = re.compile(r"замен|аналог|друг\w* вендор|миграц|продлен|обновлен|академ|госучрежд|"
                                 r"совместим|macos|linux|windows|\bandroid\b|\bios\b|бюджет|дешевле|до\s+\d+\s*(?:руб|₽)|"
                                 r"шифрован|файрвол|централизован|консол|контрол\w* устройств|"
                                 r"только|исключ|стандартн|расширенн|\bstandard\b|\badvanced\b")
DESKTOP = re.compile(r"endpoint|desktop|workstation|рабоч\w+ станци|защит\w+ (?:рабочих станций|компьютеров)|"
                     r"office security|комплексная защита", re.I)
COMMERCIAL = re.compile(r"компани|организаци|бизнес|офис|юрлиц", re.I)


def requested_scope(message):
    query = normalize(message)
    counts = [(dimension, int(match[1])) for dimension, pattern in (("nodes", DEVICE_COUNT), ("users", USER_COUNT))
              for match in pattern.finditer(query)]
    if len(counts) != 1 or not counts[0][1] or UNSUPPORTED_REQUEST.search(query) or OTHER_SCOPE.search(query):
        return None
    duration = TERM.search(query)
    months = int(duration[1]) * (1 if duration[2].startswith("мес") else 12) if duration else 12 if YEAR.search(query) else None
    return (*counts[0], months, bool(COMMERCIAL.search(query))) if months else None


def shortlist(catalog, vendor, scope, *, trace=None, question=""):
    dimension, requested, months, company = scope
    where, args = catalog.filter_sql(vendor=vendor, filters={"Срок действия": f"{months} мес."})
    keys = catalog.db.execute("SELECT offer_id FROM offers o WHERE 1=1" + where + " ORDER BY offer_id", args).fetchall()
    matches, rejected = [], Counter()
    excluded = []
    for (key,) in keys:
        product = catalog.get_offer(key)
        name = normalize(product["name"])
        conditions = product["params"]
        units = sale_units_for(product, requested, dimension)
        reason = None
        if units is None:
            reason = "quantity_or_sale_unit"
        elif SPECIAL_LICENSE.search(name) or re.search(r"миграц|академ|\bmedia pack\b|установочный комплект", name):
            reason = "purchase_type"
        elif company and any(normalize(x) in {"для дома", "некоммерческая", "образовательная", "государственная"}
                             for x in conditions.get("Тип организации", [])):
            reason = "organization"
        elif OTHER_SCOPE.search(name) and not re.search(r"endpoint|рабоч\w+ станци", name):
            reason = "different_product_scope"
        elif not DESKTOP.search(name):
            reason = "desktop_scope_not_confirmed"
        estimate = estimate_for(product, units) if reason is None else None
        if not estimate:
            reason = reason or "price_unconfirmed"
            rejected[reason] += 1
            if trace and len(excluded) < 100:
                excluded.append({"offer_id": key, "sku": product["sku"], "reason": reason,
                                 "ranges": coverage_intervals(product, dimension)})
            continue
        bounds = coverage_intervals(product, dimension)
        # Group equivalent tiers, keeping separate base editions/configurations in the same catalog group.
        family = re.split(r"\b(?:базовая лицензия|лицензия|версия на|на \d+ (?:год|мес))", name, maxsplit=1)[0].strip(" ,.")
        family = re.sub(r"\s+", " ", family)
        package = package_capacity(product, dimension)
        cluster = " ".join(re.findall(r"[^\W_]+", family)[:3])
        matches.append((cluster, family, product, estimate, bounds, package))
    best = {}
    for cluster, family, row, estimate, bounds, package in matches:
        ident = (row["group_id"], family)
        rank = (row.get("available") is not True, package is not None, (package or requested) - requested, estimate["total_minor"], row["offer_id"])
        if ident not in best or rank < best[ident][0]:
            best[ident] = rank, (cluster, row, estimate, bounds, package)
    ranked = [value for _, value in sorted(best.values(), key=lambda entry: entry[0])]
    # Respect explicitly named editions/families before choosing a common family for a broad vendor request.
    words = set(re.findall(r"[^\W_]+", normalize(question)))
    explicit = [value for value in ranked
                if len(set(value[0].split()) & words) >= 2 and set(value[0].split()) <= words]
    if explicit:
        ranked = explicit
    clusters = Counter(value[0] for value in ranked)
    if ranked:
        preferred = max(clusters, key=clusters.get)
        ranked = [value for value in ranked if value[0] == preferred]
    selected = ranked[:3]
    if trace:
        trace("license_shortlist", query=question, vendor=vendor, dimension=dimension, requested=requested, months=months,
              examined=len(keys), rejected=dict(rejected), excluded=excluded,
              matched=[value[2]["sku"] for value in matches], selected=[value[1]["sku"] for value in selected])
    return [({**row, "license_coverage": {"dimension": dimension, "ranges": bounds, "package": package,
                                         "requested": requested}}, estimate)
            for _, row, estimate, bounds, package in selected]
