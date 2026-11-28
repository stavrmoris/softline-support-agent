"""Offline multilingual E5 embeddings for the Softline catalog."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from contextlib import closing
import tempfile
import zlib

import numpy as np
from onnxruntime import InferenceSession, SessionOptions, disable_telemetry_events
from tokenizers import Tokenizer

from .catalog import Catalog, DATABASE, normalize

MODEL = Path(__file__).with_name("models") / "e5-small"
INDEX = Path(__file__).with_name("semantic.npz")
FORMAT_VERSION = 1
DIMENSIONS = 384
MAX_TOKENS = 96


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Encoder:
    def __init__(self, model_dir=MODEL):
        self.model_dir = Path(model_dir)
        disable_telemetry_events()
        options = SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        options.inter_op_num_threads = 1
        self.session = InferenceSession(str(self.model_dir / "model.onnx"), options,
                                        providers=["CPUExecutionProvider"])
        self.inputs = {item.name for item in self.session.get_inputs()}
        self.tokenizer = Tokenizer.from_file(str(self.model_dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=MAX_TOKENS)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")

    def encode(self, texts, *, query=False):
        prefix = "query: " if query else "passage: "
        encoded = self.tokenizer.encode_batch([prefix + text for text in texts])
        mask = np.asarray([item.attention_mask for item in encoded], dtype=np.int64)
        feed = {"input_ids": np.asarray([item.ids for item in encoded], dtype=np.int64),
                "attention_mask": mask}
        if "token_type_ids" in self.inputs:
            feed["token_type_ids"] = np.zeros_like(mask)
        hidden = self.session.run(None, feed)[0]
        vectors = (hidden * mask[..., None]).sum(axis=1).astype(np.float32)
        return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)


def signature(database, model_dir):
    return {"format": FORMAT_VERSION, "catalog_sha256": digest(database),
            "model_sha256": digest(model_dir / "model.onnx"),
            "tokenizer_sha256": digest(model_dir / "tokenizer.json")}


def semantic_documents(catalog):
    rows = catalog.db.execute(
        "SELECT o.rowid, o.name, o.vendor, o.group_id, o.category_id, o.description, c.name AS category "
        "FROM offers o LEFT JOIN categories c ON c.id=o.category_id "
        "ORDER BY o.available DESC, o.price_minor IS NULL, o.rowid"
    )
    docs, keys, mapping = [], {}, {}
    for row in rows:
        description = row["description"]
        # Retain separate documents when a family has different descriptions or categories.
        identity = hashlib.sha256(description).digest() if description else normalize(row["name"])
        product = row["group_id"] or normalize(row["name"])
        key = (product, row["vendor"], row["category_id"], identity)
        if key not in keys:
            keys[key] = len(docs)
            text = zlib.decompress(description).decode("utf-8")[:360] if description else ""
            docs.append(". ".join(part for part in (row["name"], row["category"], text) if part))
        mapping[row["rowid"]] = keys[key]
    return docs, mapping


def reusable_vectors(database, index, model_dir):
    """Use an older vector only when the exact indexed passage and encoder agree."""
    with np.load(index, allow_pickle=False) as data:
        if json.loads(data["signature"].item()) != signature(database, model_dir):
            return {}
        vectors = data["vectors"]
    with closing(Catalog(database)) as catalog:
        documents, _ = semantic_documents(catalog)
    if vectors.shape != (len(documents), DIMENSIONS):
        return {}
    return dict(zip(documents, vectors))


def build(database, output, model_dir=MODEL, *, reuse=None):
    initial = signature(database, model_dir)
    catalog = Catalog(database)
    try:
        docs, mapping = semantic_documents(catalog)
    finally:
        catalog.close()
    if not docs:
        raise ValueError("Cannot index an empty catalog")
    previous = reusable_vectors(*reuse, model_dir) if reuse else {}
    vectors = np.empty((len(docs), DIMENSIONS), dtype=np.float32)
    missing = []
    for index, passage in enumerate(docs):
        original = previous.get(passage)
        if original is None:
            missing.append(index)
        else:
            vectors[index] = original
    if reuse:
        print(f"Reused {len(docs) - len(missing)}/{len(docs)} embeddings", flush=True)
    order = sorted(missing, key=lambda i: len(docs[i]))
    if order:
        encoder = Encoder(model_dir)
        for start in range(0, len(order), 64):
            batch = order[start:start+64]
            vectors[batch] = encoder.encode([docs[i] for i in batch])
            if start % 4096 == 0:
                print(f"Embedded {start + len(batch)}/{len(order)} documents", flush=True)
    if initial != signature(database, model_dir):
        raise ValueError("Catalog or model changed during indexing")
    if not np.all(np.isfinite(vectors)):
        raise ValueError("Invalid embedding values")
    output.parent.mkdir(parents=True, exist_ok=True)
    row_ids = np.fromiter(mapping, dtype=np.int64)
    doc_ids = np.fromiter(mapping.values(), dtype=np.int32)
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        target = Path(directory) / "semantic.npz"
        np.savez(target, vectors=vectors, row_ids=row_ids, doc_ids=doc_ids,
                 signature=json.dumps(initial), offers=len(mapping))
        target.replace(output)
    return len(docs), len(mapping)


class SemanticIndex:
    def __init__(self, database, index=INDEX, model_dir=MODEL):
        with np.load(index, allow_pickle=False) as data:
            expected = signature(database, model_dir)
            if json.loads(data["signature"].item()) != expected:
                raise ValueError("Semantic index belongs to a different catalog or model")
            self.vectors = data["vectors"]
            self.row_ids, self.doc_ids = data["row_ids"], data["doc_ids"]
        if (self.vectors.ndim != 2 or self.vectors.shape[1] != DIMENSIONS
                or self.row_ids.shape != self.doc_ids.shape
                or np.any(self.doc_ids < 0) or np.any(self.doc_ids >= len(self.vectors))):
            raise ValueError("Invalid semantic index shape")
        self.encoder = Encoder(model_dir)

    def candidates(self, query, *, eligible=None, limit=80):
        vector = self.encoder.encode([query], query=True)[0]
        row_ids, doc_ids = self.row_ids, self.doc_ids
        if eligible is not None:
            mask = np.isin(row_ids, eligible)
            row_ids, doc_ids = row_ids[mask], doc_ids[mask]
        if not row_ids.size:
            return []
        documents, first = np.unique(doc_ids, return_index=True)
        scores = self.vectors @ vector
        ranked = np.argsort(-scores[documents], kind="stable")[:limit]
        return [(int(row_ids[first[i]]), float(scores[documents[i]])) for i in ranked]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--model", type=Path, default=MODEL)
    parser.add_argument("--output", type=Path, default=INDEX)
    args = parser.parse_args()
    documents, offers = build(args.db, args.output, args.model)
    print(f"Indexed {documents} documents covering {offers} offers")
