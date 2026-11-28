"""Read-only access to the local Softline product snapshot."""
import argparse
from functools import cached_property
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
import zlib

from .images import image_database
from .licensing import COVERAGE_FIELDS, covers

DATABASE = Path(__file__).with_name("catalog.sqlite3")
SUMMARY = "offer_id, sku, group_id, name, vendor, category_id, url, price_minor, currency, available, params"
SEARCH_PARAMS = {
    "Версия", "Тип лицензии", "Срок действия", "Совместимая архитектура/платформа",
    "К-во пользователей до", "К-во узлов", "Тип организации", "Тип поставки", "Компоненты пакетов",
}


def normalize(value):
    return unicodedata.normalize("NFKC", value).casefold().replace("ё", "е").strip()


def offer_data(row, *, detail=False):
    data = dict(row)
    params = json.loads(data["params"])
    data["params"] = params if detail else {k: v for k, v in params.items() if k in SEARCH_PARAMS}
    data["available"] = None if data["available"] is None else bool(data["available"])
    if detail and data["description"]:
        data["description"] = zlib.decompress(data["description"]).decode("utf-8")
    return data


class Catalog:
    def __init__(self, database=DATABASE):
        self.database = Path(database).resolve()
        uri = self.database.as_uri() + "?mode=ro"
        self.db = sqlite3.connect(uri, uri=True)
        self.db.row_factory = sqlite3.Row
        self.db.create_function("normalize", 1, lambda value: normalize(value or ""), deterministic=True)
        self.db.create_function("license_covers", 7, self._license_covers)
        self.quantity_rejections = None
        self.images = None
        images_path = image_database(self.database)
        if images_path.is_file():
            images = sqlite3.connect(images_path.as_uri() + "?mode=ro", uri=True)
            try:
                feed = images.execute("SELECT feed_date FROM info").fetchone()
                if feed and feed[0] == self.metadata().get("feed_date"):
                    self.images = images
            finally:
                if self.images is None:
                    images.close()

    def close(self):
        if self.images is not None:
            self.images.close()
        self.db.close()

    def metadata(self):
        return dict(self.db.execute("SELECT key, value FROM metadata"))

    def _license_covers(self, offer_id, name, params, description, sales_notes, quantity, dimension):
        product = {"name": name, "params": json.loads(params), "sales_notes": sales_notes,
                   "description": zlib.decompress(description).decode("utf-8") if description else ""}
        matched = covers(product, quantity, dimension)
        if not matched and self.quantity_rejections is not None and len(self.quantity_rejections) < 100:
            self.quantity_rejections[str(offer_id)] = {"quantity": quantity, "dimension": dimension}
        return matched

    @cached_property
    def parameter_values(self):
        values = {}
        for key, value in self.db.execute(
            "SELECT DISTINCT param.key, item.value "
            "FROM offers o, json_each(o.params_norm) param, json_each(param.value) item"
        ):
            values.setdefault(key, set()).add(value)
        return values

    def search(self, query, *, vendor=None, category_id=None, available=None,
               max_price_minor=None, currency="RUB", filters=None, limit=8, **coverage):
        """All terms must match. Filters are exact normalized parameter values."""
        limit = max(1, min(limit, 50))
        normalized = normalize(query)
        terms = list(dict.fromkeys(re.findall(r"[^\W_]+", normalized)))[:16]
        where, args = self.filter_sql(vendor=vendor, category_id=category_id, available=available,
                                      max_price_minor=max_price_minor, currency=currency, filters=filters,
                                      **coverage)
        columns = ", ".join("o." + col for col in SUMMARY.split(", "))
        if normalized:
            exact = self.db.execute(
                f"SELECT {columns} FROM offers o WHERE (offer_id = ? OR sku_key = ?)"
                f"{where} ORDER BY available DESC, offer_id LIMIT ?",
                (query.strip(), normalized, *args, limit),
            ).fetchall()
            if exact:
                return [offer_data(row) for row in exact]
            if where and self.db.execute(
                "SELECT 1 FROM offers WHERE offer_id = ? OR sku_key = ? LIMIT 1",
                (query.strip(), normalized),
            ).fetchone():
                return []
        if terms:
            return self.lexical_candidates(normalized, terms, where, args, limit)
        if where and not normalized:
            rows = self.db.execute(
                f"SELECT {columns} FROM offers o WHERE 1=1{where} "
                "ORDER BY available DESC, offer_id LIMIT ?", (*args, limit),
            )
            return [offer_data(row) for row in rows]
        return []

    @staticmethod
    def filter_sql(*, vendor=None, category_id=None, category_ids=None, available=None,
                   max_price_minor=None, currency="RUB", filters=None, **coverage):
        conditions, args = [], []
        for column, value in (("vendor_key", None if vendor is None else normalize(vendor)),
                              ("category_id", category_id), ("available", available)):
            if value is not None:
                conditions.append(f"o.{column} = ?")
                args.append(value)
        if category_ids:
            conditions.append("o.category_id IN (SELECT value FROM json_each(?))")
            args.append(json.dumps(sorted(category_ids)))
        if max_price_minor is not None:
            conditions.extend(("o.price_minor <= ?", "o.currency = ?"))
            args.extend((max_price_minor, currency.upper()))
        for key, value in (filters or {}).items():
            conditions.append(
                "EXISTS (SELECT 1 FROM json_each(o.params_norm, ?) WHERE value = ?)"
            )
            args.extend(("$." + json.dumps(normalize(key), ensure_ascii=False), normalize(value)))
        for key, requested in coverage.items():
            if key not in COVERAGE_FIELDS:
                raise ValueError(f"Unknown coverage filter: {key}")
            dimension = COVERAGE_FIELDS[key]
            if requested is None:
                continue
            if type(requested) is not int or requested < 1:
                raise ValueError(f"Requested {dimension} must be a positive integer")
            conditions.append("license_covers(o.offer_id, o.name, o.params, o.description, o.sales_notes, ?, ?)")
            args.extend((requested, dimension))
        return "".join(" AND " + condition for condition in conditions), args

    def lexical_candidates(self, normalized, terms, where, args, limit, *, title_only=False):
        columns = ", ".join("o." + col for col in SUMMARY.split(", "))
        match = " AND ".join('"' + term + '"' for term in terms)
        if title_only:
            match = "{name vendor} : (" + match + ")"
        rows = self.db.execute(
            f"SELECT {columns} FROM offer_search JOIN offers o ON o.rowid = offer_search.rowid "
            "LEFT JOIN categories c ON c.id = o.category_id "
            f"WHERE offer_search MATCH ?{where} "
            "ORDER BY CASE WHEN normalize(o.name) = ? THEN -1 "
            "WHEN normalize(c.name) = ? THEN 0 "
            "WHEN instr(normalize(c.name), ?) = 1 THEN 1 "
            "WHEN instr(normalize(o.name), ?) = 1 "
            "OR instr(normalize(o.name), normalize(o.vendor) || ' ' || ?) = 1 THEN 2 "
            "WHEN instr(normalize(o.name), ?) > 0 THEN 3 ELSE 4 END, "
            "bm25(offer_search, 12.0, 5.0, 8.0, 2.0, 0.7), o.available DESC, o.offer_id LIMIT ?",
            (match, *args, normalized, normalized, normalized + " ", normalized,
             normalized, normalized, limit),
        )
        return [offer_data(row) for row in rows]

    def get_offer(self, offer_id):
        row = self.db.execute(
            f"SELECT {SUMMARY}, description, sales_notes, delivery, pickup "
            "FROM offers WHERE offer_id = ?", (str(offer_id),),
        ).fetchone()
        if row is None:
            return None
        record = offer_data(row, detail=True)
        image = self.images.execute(
            "SELECT url FROM images JOIN urls ON urls.id = images.url_id WHERE offer_id = ?",
            (record["offer_id"],),
        ).fetchone() if self.images is not None else None
        record["image"] = image[0] if image else None
        return record

    def list_variants(self, group_id, *, limit=20, offset=0, **requirements):
        where, args = self.filter_sql(**requirements)
        rows = self.db.execute(
            f"SELECT {SUMMARY} FROM offers o WHERE group_id = ?{where} "
            "ORDER BY available DESC, offer_id LIMIT ? OFFSET ?",
            (str(group_id), *args, max(1, min(limit, 50)), max(0, offset)),
        )
        return [offer_data(row) for row in rows]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("search")
    search.add_argument("query")
    search.add_argument("--vendor")
    search.add_argument("--category-id")
    search.add_argument("--available-only", action="store_true")
    search.add_argument("--max-price-minor", type=int)
    search.add_argument("--limit", type=int, default=8)
    search.add_argument("--param", nargs=2, action="append", default=[], metavar=("NAME", "VALUE"))
    get = commands.add_parser("get")
    get.add_argument("offer_id")
    variants = commands.add_parser("variants")
    variants.add_argument("group_id")
    variants.add_argument("--limit", type=int, default=20)
    variants.add_argument("--offset", type=int, default=0)
    variants.add_argument("--available-only", action="store_true")
    commands.add_parser("metadata")
    args = parser.parse_args()
    catalog = Catalog(args.db)
    try:
        if args.command == "search":
            result = catalog.search(
                args.query, vendor=args.vendor, category_id=args.category_id,
                available=True if args.available_only else None,
                max_price_minor=args.max_price_minor, limit=args.limit, filters=dict(args.param),
            )
        elif args.command == "get":
            result = catalog.get_offer(args.offer_id)
        elif args.command == "variants":
            result = catalog.list_variants(
                args.group_id, limit=args.limit, offset=args.offset,
                available=True if args.available_only else None,
            )
        else:
            result = catalog.metadata()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        catalog.close()


if __name__ == "__main__":
    main()
