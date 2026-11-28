"""Find a manufacturer named in free-form Russian catalog questions."""
from collections import defaultdict
from functools import cached_property
import re

from .catalog import SUMMARY, normalize, offer_data
from .search_engine import SPECIAL_LICENSE

WORD = re.compile(r"[^\W_]+")
ADJECTIVE_ENDING = re.compile(r"(?<=[а-я]{5})(?:ского|скому|скими|ским|ском|ский|ская|ской|скую|ские|ских)$")
GENERIC = {"группа", "лаборатория", "компания", "системы", "технологии", "решения", "software", "systems",
           "лаборатор", "компан", "продукт", "антивирус", "система", "стандарт", "профессиональный"}
DISCOVERY = re.compile(r"\b(?:какие|какой|виды|версии|редакци\w*|варианты|выбрать|совету\w*|посовету\w*|подбери\w*)\b")
SPECIFIC = re.compile(r"\d|совместим|продлен|переход|миграц|бюджет|стоимост|\bцен[ауеы]\b|артикул|"
                      r"windows|linux|macos|android|\bios\b|сервер|почт|устройств|организац|"
                      r"\bдля (?:дома|бизнеса|компании|работы)\b|шифрован|сертифик|фстэк|"
                      r"установить на|поставить на|сравни")


def vendor_token(word):
    return ADJECTIVE_ENDING.sub("ск", word)


class ManufacturerDiscovery:
    def __init__(self, catalog):
        self.catalog = catalog

    @cached_property
    def naming(self):
        names = defaultdict(set)
        for vendor, url in self.catalog.db.execute("SELECT vendor, url FROM offers WHERE vendor IS NOT NULL"):
            names[normalize(vendor).strip("«»")].add(vendor)
            match = re.match(r"https?://store\.softline\.ru/([^/]+)/", url or "")
            if match and len(match[1]) >= 4:
                names[normalize(match[1]).replace("-", "")].add(vendor)
        return {alias: next(iter(vendors)) for alias, vendors in names.items()
                if len(vendors) == 1 and len(alias) >= 4 and alias not in GENERIC}

    def named_vendors(self, question):
        query = normalize(question)
        flattened = re.sub(r"(?<=\w)[.\-](?=\w)", "", query)
        found = {vendor for alias, vendor in self.naming.items()
                 if re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", flattened if " " not in alias else query)}
        for word in WORD.findall(query):
            vendors = self.aliases.get(vendor_token(word), ())
            if len(vendors) == 1:
                key = next(iter(vendors))
                found.update(self.naming[alias] for alias in [key.strip("«»")] if alias in self.naming)
        return found

    @cached_property
    def aliases(self):
        aliases = defaultdict(set)
        for (vendor,) in self.catalog.db.execute("SELECT DISTINCT vendor_key FROM offers WHERE vendor_key IS NOT NULL"):
            for word in WORD.findall(vendor):
                if len(word) >= 5 and word not in GENERIC and not re.fullmatch(r"программ[а-я]*|лицензи[а-я]*", word):
                    aliases[vendor_token(word)].add(vendor)
        return aliases

    def find(self, question, *, limit=6):
        query = normalize(question)
        if not DISCOVERY.search(query) or SPECIFIC.search(query):
            return []
        matches = set()
        for word in WORD.findall(query):
            vendors = self.aliases.get(vendor_token(word), ())
            if not vendors and len(word) >= 6 and re.fullmatch(r"[а-я]+[аяуы]", word):
                vendors = self.aliases.get(word[:-1], ())
            if len(vendors) == 1:
                matches.update(vendors)
        if len(matches) != 1:
            return []
        vendor = next(iter(matches))
        columns = ", ".join(f"o.{column}" for column in SUMMARY.split(", "))
        rows = self.catalog.db.execute(f"""
            SELECT {columns}, c.name AS category
            FROM offers o LEFT JOIN categories c ON c.id = o.category_id
            WHERE o.vendor_key = ? AND o.available = 1 AND o.sku IS NOT NULL
              AND o.currency = 'RUB' AND o.price_minor > 0
            ORDER BY o.category_id, o.group_id, o.price_minor, o.offer_id
        """, (vendor,))
        groups = set()
        by_category = defaultdict(list)
        for row in rows:
            name = normalize(row["name"])
            if (SPECIAL_LICENSE.search(name) or re.search(r"сертификат|академическ|\bmedia pack\b|"
                                                           r"установочный комплект|\bnfr\b|\bacademic\b|льгот", name)):
                continue
            group = row["group_id"] or name.split(",", 1)[0]
            if group not in groups:
                groups.add(group)
                by_category[row["category"]].append(offer_data(row))
        # Cover different categories before adding more families from the same category.
        buckets = sorted(by_category.values(), key=len, reverse=True)
        return [items[index] for index in range(limit) for items in buckets if index < len(items)][:limit]
