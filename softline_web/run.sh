#!/bin/sh
# Веб-чат агента: API и собранный интерфейс на http://127.0.0.1:8765
# Ключ NSU берётся из конфига opencode во время запуска (см. softline_agent/run_nsu.sh).
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
if [ ! -f "$ROOT/softline_web/ui/dist/index.html" ]; then
    npm --prefix "$ROOT/softline_web/ui" run build
fi
if [ "${1:-}" = "--local" ]; then
    export SOFTLINE_LLM_BASE_URL=${SOFTLINE_LLM_BASE_URL:-http://127.0.0.1:18765/v1}
    export SOFTLINE_LLM_MODEL=${SOFTLINE_LLM_MODEL:-default_model}
    unset SOFTLINE_LLM_API_KEY
    cd "$ROOT"
    exec softline_catalog/.venv/bin/python -m uvicorn softline_web.server:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8765}"
fi
CONFIG=${OPENCODE_CONFIG:-$HOME/.config/opencode/opencode.json}
if [ -z "${SOFTLINE_LLM_API_KEY:-}" ] && [ "${SOFTLINE_LLM_BASE_URL:-https://deepcode.ci.nsu.ru/api}" = "https://deepcode.ci.nsu.ru/api" ] && [ -r "$CONFIG" ]; then
  SOFTLINE_LLM_API_KEY=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["provider"]["nsu"]["options"]["apiKey"])' "$CONFIG")
fi
export SOFTLINE_LLM_BASE_URL=${SOFTLINE_LLM_BASE_URL:-https://deepcode.ci.nsu.ru/api}
export SOFTLINE_LLM_MODEL=${SOFTLINE_LLM_MODEL:-qwen3.8-flash-next}
if [ "$SOFTLINE_LLM_BASE_URL" = "https://deepcode.ci.nsu.ru/api" ] && [ -z "${SOFTLINE_LLM_API_KEY:-}" ]; then
    printf '%s\n' 'Set SOFTLINE_LLM_API_KEY for NSU or configure SOFTLINE_LLM_BASE_URL and SOFTLINE_LLM_MODEL.' >&2
    exit 2
fi
export SOFTLINE_LLM_API_KEY
cd "$ROOT"
exec softline_catalog/.venv/bin/python -m uvicorn softline_web.server:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8765}"
