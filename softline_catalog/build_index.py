"""Build or refresh the SQLite index from a Softline XML feed or its ZIP."""
import argparse
from collections import Counter
from contextlib import ExitStack
from decimal import Decimal
from html.parser import HTMLParser
import json
from pathlib import Path
import sqlite3
import tempfile
from xml.etree.ElementTree import iterparse
from zipfile import ZipFile
import zlib

from .catalog import DATABASE, normalize

SCHEMA = """
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE categories (id TEXT PRIMARY KEY, parent_id TEXT, name TEXT NOT NULL);
CREATE TABLE offers (
    offer_id TEXT UNIQUE NOT NULL, sku TEXT, sku_key TEXT, group_id TEXT,
    name TEXT NOT NULL, vendor TEXT, vendor_key TEXT, category_id TEXT,
    url TEXT, price_minor INTEGER, currency TEXT, available INTEGER,
    params TEXT NOT NULL, params_norm TEXT NOT NULL, description BLOB,
    sales_notes TEXT, delivery TEXT, pickup TEXT
);
CREATE VIRTUAL TABLE offer_search USING fts5(
    name, vendor, category, attributes, description,
    content='', tokenize='unicode61 remove_diacritics 2'
);
"""
INDEXES = """
CREATE INDEX offers_sku ON offers(sku_key) WHERE sku_key IS NOT NULL;
CREATE INDEX offers_group ON offers(group_id, available DESC, offer_id);
CREATE INDEX offers_vendor ON offers(vendor_key);
CREATE INDEX offers_category ON offers(category_id);
CREATE INDEX offers_available ON offers(available, offer_id);
CREATE INDEX offers_currency_price ON offers(currency, price_minor);
"""


class DescriptionText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, text):
        self.parts.append(text)

    def handle_starttag(self, tag, attrs):
        if tag in {"br", "p", "li", "div", "tr", "h2", "h3", "td"}:
            self.parts.append(" ")


def description_text(value):
    if not value:
        return None
    parser = DescriptionText()
    parser.feed(value)
    parser.close()
    return " ".join("".join(parser.parts).split())


def field(element, tag):
    return (element.findtext(tag) or "").strip() or None


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def offer_rows(element, for_search):
    params, normalized = {}, {}
    for child in element.findall("param"):
        key, value = child.get("name"), (child.text or "").strip()
        if key and value:
            params.setdefault(key, []).append(value)
            normalized.setdefault(normalize(key), []).append(normalize(value))
    name, vendor = field(element, "name"), field(element, "vendor")
    category_id = field(element, "categoryId")
    sku = field(element, "vendorCode")
    currency = field(element, "currencyId")
    amount = Decimal(field(element, "price") or "0")
    if amount > 0 and amount * 100 != (amount * 100).to_integral_value():
        raise ValueError(f"Price precision exceeds minor units on offer {element.get('id')}")
    price = int(amount * 100) if amount > 0 else None
    description = description_text(field(element, "description"))
    data = (
        element.get("id"), sku, normalize(sku) if sku else None,
        element.get("group_id") or field(element, "group_id"), name, vendor,
        normalize(vendor) if vendor else None, category_id, field(element, "url"),
        price, "RUB" if currency == "RUR" else currency,
        {"true": 1, "false": 0}.get(element.get("available")),
        dump(params), dump(normalized), zlib.compress(description.encode(), level=1) if description else None,
        field(element, "sales_notes"), field(element, "delivery"), field(element, "pickup"),
    )
    searchable = " ".join(value for values in params.values() for value in values
                          if value not in {"другое или отсутствует", "не определено"})
    index = tuple(normalize(text or "") for text in (
        name, vendor, for_search.get(category_id), searchable, (description or "")[:2500],
    ))
    return data, index


def import_feed(connection, source):
    categories, names, totals = [], {}, Counter()
    events = iterparse(source, events=("start", "end"))
    _, root = next(events)
    totals["offers"] = 0
    offers, indexed = [], []
    for event, element in events:
        if event == "start" and element.tag in {"categories", "offers"}:
            container = element
        if event != "end":
            continue
        if element.tag == "category":
            cid, label = element.get("id"), (element.text or "").strip()
            categories.append((cid, element.get("parentId"), label))
            names[cid] = label
            container.remove(element)
        if element.tag == "offer":
            data, index = offer_rows(element, names)
            totals["offers"] += 1
            totals["available"] += data[11] == 1
            totals["priced"] += data[9] is not None
            offers.append(data)
            indexed.append((totals["offers"], *index))
            container.remove(element)
            if len(offers) == 500:
                insert(connection, offers, indexed)
                offers, indexed = [], []
    insert(connection, offers, indexed)
    if not totals["offers"]:
        raise ValueError("No offers found in XML")
    connection.executemany("INSERT INTO categories VALUES (?, ?, ?)", categories)
    return dict(totals, categories=len(categories), feed_date=root.get("date", ""))


def insert(connection, offers, indexed):
    connection.executemany("INSERT INTO offers VALUES (" + ",".join("?" * 18) + ")", offers)
    connection.executemany(
        "INSERT INTO offer_search(rowid,name,vendor,category,attributes,description) VALUES (?,?,?,?,?,?)",
        indexed,
    )


def build(source, output):
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp, ExitStack() as stack:
        database = Path(tmp) / output.name
        db = sqlite3.connect(database)
        stack.callback(db.close)
        if source.suffix.lower() == ".zip":
            archive = stack.enter_context(ZipFile(source))
            members = [name for name in archive.namelist() if name.lower().endswith(".xml")]
            if len(members) != 1:
                raise ValueError("Expected one XML feed in ZIP")
            feed = stack.enter_context(archive.open(members[0]))
        else:
            feed = stack.enter_context(source.open("rb"))
            members = [source.name]
        db.executescript(SCHEMA)
        metadata = import_feed(db, feed)
        metadata["source_file"] = members[0]
        db.executemany("INSERT INTO metadata VALUES (?,?)", ((k, str(v)) for k, v in metadata.items()))
        db.executescript(INDEXES)
        db.execute("INSERT INTO offer_search(offer_search) VALUES ('optimize')")
        db.execute("ANALYZE")
        db.commit()
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Index integrity check failed")
        db.close()
        database.replace(output)
    return metadata


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, default=DATABASE)
    args = parser.parse_args()
    print(dump(build(args.source, args.output)))
