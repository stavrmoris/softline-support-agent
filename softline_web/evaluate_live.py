"""Replay the 15 reference requests against the running chat and its real catalog."""
import argparse
import json
from pathlib import Path
from time import monotonic
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen
from http.cookiejar import CookieJar

FIXTURES = Path(__file__).resolve().parents[1] / "softline_few_shot_examples.json"
# Actual catalog SKUs establish the dialogue state for the three contextual scenarios.
SETUP = {
    "13_quote_ambiguous": "Сравни ALT11-0101W и ALT11-0100W",
    "14_quote_confirmed": "Сколько стоит одна лицензия ALT11-0101W?",
    "15_followup_tier": "Сколько стоят 50 лицензий KL4863RAQFS?",
}


def ask(opener, base, session, message):
    data = json.dumps({"session_id": session, "message": message}).encode()
    request = Request(base + "/api/chat", data, {"Content-Type": "application/json"})
    steps, answer, lines = [], None, []
    with opener.open(request, timeout=240) as response:
        for line in response:
            line = line.decode().rstrip("\r\n")
            if line:
                lines.append(line)
                continue
            event = next((x[7:] for x in lines if x.startswith("event: ")), None)
            value = next((x[6:] for x in lines if x.startswith("data: ")), None)
            lines.clear()
            if value is None:
                continue
            payload = json.loads(value)
            if event == "step":
                steps.append(payload["tool"])
            elif event == "answer":
                answer = payload
            elif event == "saved":
                answer = {"saved": True, "products": [], "presentation": {"blocks": []}}
            elif event == "error":
                raise RuntimeError(payload["message"])
    if answer is None:
        raise RuntimeError("No answer event received")
    return answer, steps


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8765")
    parser.add_argument("--model", default="qwen3.8-flash-next")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", action="append", help="Run only the specified case IDs.")
    args = parser.parse_args()
    with urlopen(args.base + "/api/meta", timeout=10) as response:
        meta = json.load(response)
    if meta["model"] != args.model:
        raise ValueError(f"Expected {args.model}, got {meta['model']}")
    results = []
    print(meta["model"], meta["catalog"].get("feed_date"), flush=True)
    for case in json.loads(FIXTURES.read_text())["cases"]:
        key, question = case["id"], case["user_message"]
        if args.case and key not in args.case:
            continue
        opener = build_opener(HTTPCookieProcessor(CookieJar()))
        with opener.open(args.base + "/api/meta", timeout=10) as response:
            session = json.load(response)["session_id"]
        start = monotonic()
        row = {"id": key, "question": question}
        try:
            if key in SETUP:
                row["setup_question"] = SETUP[key]
                row["setup_answer"], _ = ask(opener, args.base, session, SETUP[key])
            answer, row["steps"] = ask(opener, args.base, session, question)
            row["answer"] = answer
            pdf_url = (answer.get("quote") or {}).get("pdf_url")
            if pdf_url and pdf_url.startswith("/api/quotes/"):
                with opener.open(args.base + pdf_url, timeout=10) as response:
                    row["pdf_verified"] = response.read(5) == b"%PDF-"
        except (OSError, ValueError, RuntimeError) as error:
            row["error"] = str(error)
        row["seconds"] = round(monotonic() - start, 1)
        results.append(row)
        args.output.write_text(json.dumps({"meta": meta, "cases": results}, ensure_ascii=False, indent=2))
        print(key, row["seconds"], row.get("error") or [b["type"] for b in row["answer"]["presentation"]["blocks"]], flush=True)


if __name__ == "__main__":
    main()
