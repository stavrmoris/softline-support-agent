"""Agent-facing hybrid retrieval over the Softline snapshot."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import re

from .catalog import Catalog, DATABASE, SUMMARY, normalize, offer_data
from .licensing import COVERAGE_FIELDS

RANK_CONSTANT = 60
CANDIDATE_LIMIT = 80
CONCEPTS = (
    (r"защит\w*.*почт|почт\w*.*фишинг|фишинг", ("защита почты", "email gateway", "mail security")),
    (r"электронн\w* подп|подпис\w* документ|эцп", ("электронная подпись", "квалифицированная подпись", "криптопро csp")),
    (r"распозна\w*.*текст|\bocr\b", ("распознавание текста", "ocr", "finereader")),
    (r"тр[её]хмерн\w*.*чертеж|3d.*чертеж|\bсапр\b", ("3d cad", "сапр", "проектирование сборок")),
    (r"защит\w*.*конечн\w* устройств|антивирус|\bedr\b", ("endpoint security", "антивирус", "защита рабочих станций")),
    (r"резервн\w* копир|бэкап|бекап", ("резервное копирование", "backup")),
)
SPECIAL_LICENSE = re.compile(r"продлен|обновлен|техподдерж|техническ\w* поддерж|cross.grade|\bupgrade\b|\brenewal\b")
PURCHASE_MODES = tuple(re.compile(pattern, re.I) for pattern in (
    r"подписк|\bsubscription\b|\b(?:365.day|sub)\b",
    r"бессрочн|\bperpetual\b",
    r"продлен|\brenewal\b",
))


def query_terms(value):
    return list(dict.fromkeys(re.findall(r"[^\W_]+", value)))[:16]


class SearchEngine:
    def __init__(self, database=DATABASE, *, semantic=True, index=None, model_dir=None):
        self.catalog = Catalog(database)
        self.semantic_enabled = semantic
        self.index = index
        self.model_dir = model_dir
        self.semantic_index = None
        self.feed_date = self.catalog.metadata().get("feed_date")
        stat = self.catalog.database.stat()
        self.snapshot = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)

    def close(self):
        self.catalog.close()

    def load_semantic(self):
        if self.semantic_index is None:
            from .semantic import INDEX, MODEL, SemanticIndex

            stat = self.catalog.database.stat()
            if self.snapshot != (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size):
                raise ValueError("Catalog was refreshed; reopen the search engine")
            index = SemanticIndex(self.catalog.database, self.index or INDEX, self.model_dir or MODEL)
            stat = self.catalog.database.stat()
            if self.snapshot != (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size):
                raise ValueError("Catalog was refreshed; reopen the search engine")
            self.semantic_index = index
        return self.semantic_index

    def search(self, query, *, intent="auto", keywords=(), limit=8, variants_per_group=2, **requirements):
        """Retrieve candidates. Use intent='product' for product names and 'need' for discovery."""
        if intent not in {"auto", "identifier", "product", "need"}:
            raise ValueError("intent must be auto, identifier, product or need")
        limit = max(1, min(50, limit))
        if variants_per_group < 1:
            raise ValueError("variants_per_group must be positive")
        normalized = normalize(query)
        terms = query_terms(normalized)
        where, args = self.catalog.filter_sql(**requirements)
        result = {"query": query, "intent": intent, "catalog_as_of": self.feed_date,
                  "status": "no_match", "channels": [], "results": []}
        if not terms:
            if not normalized and where and intent != "identifier":
                offers = self.catalog.search("", limit=limit, **requirements)
                return self._single_channel(result, offers, "filters", "candidates")
            return result

        offer_id = query.strip()
        by_id = self.catalog.db.execute("SELECT 1 FROM offers WHERE offer_id = ?", (offer_id,)).fetchone()
        exact_key, value = ("offer_id", offer_id) if by_id else ("sku_key", normalized)
        exact = self.catalog.db.execute(
            f"SELECT {SUMMARY} FROM offers o WHERE {exact_key} = ?{where} "
            "ORDER BY available DESC, offer_id LIMIT ?",
            (value, *args, limit),
        ).fetchall()
        if exact:
            return self._single_channel(result, [offer_data(row) for row in exact], "identifier", "exact")
        if where and self.catalog.db.execute(
            f"SELECT 1 FROM offers WHERE {exact_key} = ? LIMIT 1", (value,),
        ).fetchone():
            return dict(result, status="constraints_mismatch", channels=["identifier"])
        if intent == "identifier":
            return dict(result, channels=["identifier"])

        title = self.catalog.lexical_candidates(normalized, terms, where, args, CANDIDATE_LIMIT, title_only=True)
        if any(requirements.get(field) is not None for field in COVERAGE_FIELDS):
            title = self._expand_license_groups(normalized, terms, title, requirements, variants_per_group)
        exact_title = [offer for offer in title if normalize(offer["name"]) == normalized]
        if exact_title:
            return self._single_channel(result, exact_title[:limit], "title", "exact")
        if where:
            unfiltered = self.catalog.lexical_candidates(normalized, terms, "", [], 1, title_only=True)
            if unfiltered and normalize(unfiltered[0]["name"]) == normalized:
                return dict(result, status="constraints_mismatch", channels=["title"])
        if intent == "product":
            if not title:
                # Product titles often omit purchase phrasing from the customer's question.
                # Probe only keyword phrases grounded in that query, keeping all filters.
                variants = sorted({normalize(word) for word in keywords if word}, key=lambda word: (-len(word), word))
                for variant in variants[:6]:
                    tokens = query_terms(variant)
                    if not tokens or len(variant) < 4 or not re.search(r"(?<!\w)" + re.escape(variant) + r"(?!\w)", normalized):
                        continue
                    if re.fullmatch(r"(?:лицензи\w*|подписк\w*|продлен\w*|бессрочн\w*|электронн\w*|\d+\s+месяц\w*)", variant):
                        continue
                    title = self.catalog.lexical_candidates(variant, tokens, where, args, CANDIDATE_LIMIT, title_only=True)
                    if title:
                        modes = [mode for mode in PURCHASE_MODES if mode.search(normalized)]
                        if modes:
                            title.sort(key=lambda offer: (
                                not any(mode.search(normalize(offer["name"])) for mode in modes),
                                offer["available"] is not True,
                                offer.get("price_minor") is None,
                                not offer.get("sku"),
                            ))
                        return self._single_channel(result, self._diversify(title, limit, variants_per_group),
                                                    "product_keywords", "candidates")
            title = self._diversify(title, limit, variants_per_group)
            return self._single_channel(result, title, "title", "candidates")

        lexical = self.catalog.lexical_candidates(normalized, terms, where, args, CANDIDATE_LIMIT)
        channels = [("title", title, 1.2), ("bm25", lexical, 1.0)]
        if not lexical or intent == "need":
            expanded = [term for pattern, synonyms in CONCEPTS if re.search(pattern, normalized) for term in synonyms]
            expanded.extend(keywords)
            expanded = list(dict.fromkeys(normalize(term) for term in expanded if term))[:8]
            expansion_hits = []
            for term in expanded:
                tokens = query_terms(term)
                if tokens and tokens != terms:
                    expansion_hits.append(self.catalog.lexical_candidates(term, tokens, where, args, 24))
            if expansion_hits:
                # Interleave alternatives so a single synonym cannot monopolize the shortlist.
                seen = set()
                expanded_results = []
                for rank in range(max(map(len, expansion_hits))):
                    for hits in expansion_hits:
                        if rank < len(hits) and hits[rank]["offer_id"] not in seen:
                            expanded_results.append(hits[rank])
                            seen.add(hits[rank]["offer_id"])
                channels.append(("keywords", expanded_results[:CANDIDATE_LIMIT], 1.05))
        similarities = {}
        if self.semantic_enabled:
            eligible = None
            if where:
                eligible = [row[0] for row in self.catalog.db.execute(
                    f"SELECT o.rowid FROM offers o WHERE 1=1{where}", args,
                )]
            vector_hits = []
            if eligible is None or eligible:
                vector_hits = self.load_semantic().candidates(query, eligible=eligible, limit=CANDIDATE_LIMIT)
            ids = [rowid for rowid, _ in vector_hits]
            if ids:
                by_rowid = {row["rowid"]: offer_data(row) for row in self.catalog.db.execute(
                    f"SELECT rowid, {SUMMARY} FROM offers WHERE rowid IN ({','.join('?' for _ in ids)})", ids,
                )}
                semantic = [by_rowid[rowid] for rowid in ids]
                for offer in semantic:
                    offer.pop("rowid")
                similarities = {by_rowid[rowid]["offer_id"]: round(score, 4) for rowid, score in vector_hits}
            else:
                semantic = []
            channels.append(("semantic", semantic, 1.0))

        scores, offers, signals = Counter(), {}, {}
        for channel, hits, weight in channels:
            for rank, offer in enumerate(hits, 1):
                key = offer["offer_id"]
                offers[key] = offer
                scores[key] += weight / (RANK_CONSTANT + rank)
                signals.setdefault(key, {})[channel] = rank
        if intent == "need" and not SPECIAL_LICENSE.search(normalized):
            for key, offer in offers.items():
                if SPECIAL_LICENSE.search(normalize(offer["name"])):
                    scores[key] *= 0.55
        ranked = self._diversify([offers[key] for key, _ in scores.most_common()],
                                 limit, variants_per_group)
        result["channels"] = [name for name, _, _ in channels]
        result["status"] = "candidates" if ranked else "no_match"
        for offer in ranked:
            key = offer["offer_id"]
            result["results"].append(dict(
                offer, match_signals=signals[key], rrf_score=round(scores[key], 6),
                semantic_similarity=similarities.get(key),
                requires_verification=True,
            ))
        return result

    def _expand_license_groups(self, normalized, terms, direct, requirements, variants_per_group):
        # Use textual matches to locate families, then find matching tiers within each family.
        # A seed can represent a completely different quantity from the one requested.
        family_filters = {key: requirements[key] for key in ("vendor", "category_id") if key in requirements}
        where, args = self.catalog.filter_sql(**family_filters)
        seeds = self.catalog.lexical_candidates(normalized, terms, where, args, CANDIDATE_LIMIT, title_only=True)
        groups = list(dict.fromkeys(row["group_id"] for row in seeds if row.get("group_id")))[:16]
        expanded = [row for group_id in groups for row in self.catalog.list_variants(
            group_id, limit=variants_per_group, **requirements
        )]
        return list({row["offer_id"]: row for row in [*direct, *expanded]}.values())

    @staticmethod
    def _single_channel(result, offers, channel, status):
        return dict(result, status=status if offers else "no_match", channels=[channel], results=[
            dict(offer, match_signals={channel: rank}, requires_verification=status != "exact")
            for rank, offer in enumerate(offers, 1)
        ])

    @staticmethod
    def _diversify(offers, limit, variants_per_group):
        counts, selected = Counter(), []
        for offer in offers:
            key = ("group", offer["group_id"]) if offer["group_id"] else ("offer", offer["offer_id"])
            if counts[key] >= variants_per_group:
                continue
            counts[key] += 1
            selected.append(offer)
            if len(selected) == limit:
                break
        return selected

    def get_offer(self, offer_id):
        return self.catalog.get_offer(offer_id)

    def list_variants(self, group_id, **options):
        return self.catalog.list_variants(group_id, **options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--intent", choices=("auto", "need", "product", "identifier"), default="auto")
    parser.add_argument("--lexical-only", action="store_true")
    parser.add_argument("--available-only", action="store_true")
    parser.add_argument("--max-price-minor", type=int)
    parser.add_argument("--min-users", type=int)
    parser.add_argument("--min-nodes", type=int)
    parser.add_argument("--vendor")
    parser.add_argument("--category-id")
    parser.add_argument("--param", nargs=2, action="append", default=[], metavar=("NAME", "VALUE"))
    parser.add_argument("--keyword", action="append", default=[], help="Optional catalog term for discovery")
    parser.add_argument("--limit", type=int, default=8)
    args = parser.parse_args()
    with closing(SearchEngine(args.db, semantic=not args.lexical_only,
                              index=args.index, model_dir=args.model)) as engine:
        result = engine.search(
            args.query, intent=args.intent, keywords=args.keyword, limit=args.limit, vendor=args.vendor,
            category_id=args.category_id, available=True if args.available_only else None,
            max_price_minor=args.max_price_minor, filters=dict(args.param),
            min_users=args.min_users, min_nodes=args.min_nodes,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
