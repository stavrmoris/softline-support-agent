import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sys

from softline_catalog.catalog import DATABASE
from softline_catalog.search_engine import SearchEngine

from .agent import AgentError, ChatCompletions, SupportAgent
from .knowledge import DEFAULT_KB, KnowledgeBase
from .tools import SCHEMAS, SupportTools


def main():
    parser = argparse.ArgumentParser(description="Softline Store support agent")
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--knowledge", type=Path, default=DEFAULT_KB)
    parser.add_argument("--lexical-only", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)
    chat = commands.add_parser("chat")
    chat.add_argument("question", nargs="?")
    chat.add_argument("--trace", action="store_true")
    tool = commands.add_parser("tool")
    tool.add_argument("name", choices=SCHEMAS)
    tool.add_argument("arguments", type=json.loads)
    args = parser.parse_args()

    if args.command == "chat":
        base_url = os.getenv("SOFTLINE_LLM_BASE_URL")
        model_name = os.getenv("SOFTLINE_LLM_MODEL")
        if not base_url or not model_name:
            parser.error("Для чата укажите SOFTLINE_LLM_BASE_URL и SOFTLINE_LLM_MODEL.")
        try:
            client = ChatCompletions(base_url, model_name, os.getenv("SOFTLINE_LLM_API_KEY"))
        except ValueError as error:
            parser.error(str(error))
    with closing(SearchEngine(args.db, semantic=not args.lexical_only)) as engine:
        with closing(KnowledgeBase(args.knowledge)) as knowledge:
            tools = SupportTools(engine, knowledge)
            if args.command == "tool":
                result = tools.run(args.name, args.arguments)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return int("error" in result)
            trace = (lambda name, status: print(f"[{name}] {status}", file=sys.stderr)) if args.trace else None
            agent = SupportAgent(client, tools, trace=trace)
            if args.question is not None:
                try:
                    print(agent.ask(args.question))
                except (AgentError, ValueError) as error:
                    print(error, file=sys.stderr)
                    return 1
                return 0
            while True:
                try:
                    question = input("Вы: ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    return 0
                if question == "/exit":
                    return 0
                if question == "/reset":
                    agent.reset()
                    print("Диалог сброшен.")
                elif question:
                    try:
                        print(f"Агент: {agent.ask(question)}\n")
                    except (AgentError, ValueError) as error:
                        print(error, file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
