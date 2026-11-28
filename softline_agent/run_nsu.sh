#!/bin/sh
# Запуск агента через NSU DeepCode API (OpenAI-совместимый).
# Ключ читается из конфига opencode во время запуска и в репозиторий не попадает.
# Примеры:
#   softline_agent/run_nsu.sh chat --trace
#   softline_agent/run_nsu.sh chat "Нужен MDaemon Standard"
#   SOFTLINE_LLM_MODEL=Qwen3.8-27B softline_agent/run_nsu.sh chat
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
CONFIG=${OPENCODE_CONFIG:-$HOME/.config/opencode/opencode.json}

if [ -z "${SOFTLINE_LLM_API_KEY:-}" ]; then
  SOFTLINE_LLM_API_KEY=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["provider"]["nsu"]["options"]["apiKey"])' "$CONFIG")
fi
export SOFTLINE_LLM_API_KEY
export SOFTLINE_LLM_BASE_URL=${SOFTLINE_LLM_BASE_URL:-https://deepcode.ci.nsu.ru/api}
export SOFTLINE_LLM_MODEL=${SOFTLINE_LLM_MODEL:-qwen3.8-flash-next}

cd "$ROOT"
exec softline_catalog/.venv/bin/python -m softline_agent "$@"
