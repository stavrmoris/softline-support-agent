"""Export LLM measurements as JSON without storing or exporting message content."""
import argparse
from collections import defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sqlite3


def aggregate(rows):
    totals = {"calls": len(rows), "errors": sum(row["error"] is not None for row in rows),
              "model_duration_ms": sum(row["duration_ms"] for row in rows)}
    for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
        values = [row[field] for row in rows if row[field] is not None]
        totals[field] = {"reported_total": sum(values) if values else None,
                         "reported_calls": len(values)}
    costs = defaultdict(Decimal)
    for row in rows:
        if row["cost"] is not None:
            costs[row["currency"]] += Decimal(row["cost"])
    totals["reported_cost_by_currency"] = {currency: str(value) for currency, value in sorted(costs.items())}
    totals["unknown_cost_calls"] = sum(row["cost"] is None for row in rows)
    return totals


def export(database, conversation_id=None):
    where, args = (" WHERE conversation_id = ?", (conversation_id,)) if conversation_id else ("", ())
    with sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True) as db:
        rows = [{"created_at": ts, **json.loads(value)} for ts, value in db.execute(
            "SELECT created_at, measurement FROM llm_calls" + where + " ORDER BY id", args)]
    by_dialogue, by_request = defaultdict(list), defaultdict(list)
    for row in rows:
        by_dialogue[row.get("conversation_id"), row.get("channel")].append(row)
        by_request[row.get("request_id")].append(row)
    return {
        "total": aggregate(rows), "measurements": rows,
        "by_dialogue": [{"conversation_id": sid, "channel": channel, **aggregate(calls)}
                        for (sid, channel), calls in by_dialogue.items()],
        "by_request": [{"request_id": rid, "conversation_id": calls[0].get("conversation_id"),
                        "channel": calls[0].get("channel"), **aggregate(calls)}
                       for rid, calls in by_request.items()],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--conversation-id")
    args = parser.parse_args()
    print(json.dumps(export(args.database, args.conversation_id), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
