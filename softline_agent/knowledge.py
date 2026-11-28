"""Search the prepared Softline help corpus by service."""
import json
from pathlib import Path
import re
import sqlite3

from softline_catalog.catalog import normalize

DEFAULT_KB = Path(__file__).resolve().parents[1] / "softline-knowledge-base" / "chunks.jsonl"
SERVICES = ("softline_store", "digital_asset", "softline_id", "softline_subscriptions")
STOP = set("как что где мне мы я для про из на от есть ли это можно нужна нужно хочу узнать".split())


class KnowledgeBase:
    def __init__(self, path=DEFAULT_KB):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute(
            "CREATE VIRTUAL TABLE docs USING fts5(id UNINDEXED, service UNINDEXED, "
            "title, section, body, source_url UNINDEXED)"
        )
        with Path(path).open(encoding="utf-8") as stream:
            records = [json.loads(line) for line in stream if line.strip()]
        self.original = {item["id"]: item for item in records}
        self.products = {}
        self.operator_store = None
        self.operator_product_lookup = None
        for item in records:
            for product in item.get("product_names", []) + item.get("skus", []):
                self.products.setdefault(normalize(product), []).append(item)
        self.db.executemany("INSERT INTO docs VALUES (?,?,?,?,?,?)", (
            (item["id"], item["service"], normalize(item["title"]), normalize(item["section"]),
             normalize(item["text"]), item["source_url"])
            for item in records
        ))

    def search(self, query, service="softline_store", limit=4):
        terms = list(dict.fromkeys(re.findall(r"[^\W_]+", normalize(query))))
        terms = [term for term in terms if term not in STOP and len(term) >= 2][:12]
        if not terms:
            return []
        # Prefix matches catch simple Russian inflections on this small corpus.
        match = " OR ".join(f'"{term[:5]}"*' if len(term) >= 6 else f'"{term}"' for term in terms)
        rows = self.db.execute(
            "SELECT id FROM docs WHERE docs MATCH ? AND service = ? "
            "ORDER BY bm25(docs, 0, 0, 2, 5, 1, 0), id LIMIT ?",
            (match, service, limit),
        )
        results = [self.original[row["id"]] for row in rows]
        if service == "softline_store" and self.operator_store is not None:
            learned = [{"id": f"operator:{entry['id']}", "service": service,
                        "title": entry["question"], "section": entry["scope"],
                        "text": entry["answer"], "source_url": None, "public_sources": entry["source_refs"],
                        "operator_verified": True, "product_refs": entry["product_refs"]}
                       for entry in self.operator_store.search_knowledge(query, min(2, limit), self.operator_product_lookup)]
            if learned:
                # Preserve the top official result while reserving room for relevant verified entries.
                results = results[:1] + learned + results[1:] if limit > len(learned) else learned
        return results[:limit]

    def product_details(self, name, sku=None):
        """Only use product documentation explicitly scoped to this edition or SKU."""
        found = {}
        for identity in (sku, name):
            if identity:
                for item in self.products.get(normalize(identity), []):
                    found[item["id"]] = item
        return list(found.values())

    def close(self):
        self.db.close()
