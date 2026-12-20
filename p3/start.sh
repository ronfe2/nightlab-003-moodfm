#!/bin/bash
# NL-003 MoodFM · start the local MoodFM service (Python stdlib + SQLite, http://127.0.0.1:8790)
# Usage: bash p3/start.sh [--with-qwen4] [--with-ollama]
#   Optional LLM services are only needed by the experimental directed_creation path.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
P3="$ROOT/p3"
PY="$(ls "$ROOT"/.runtime/*/venv/bin/python 2>/dev/null | head -1 || true)"
[ -n "$PY" ] || PY="$(command -v python3)"
WITH_QWEN4=0; WITH_OLLAMA=0
for a in "$@"; do case "$a" in --with-qwen4) WITH_QWEN4=1;; --with-ollama) WITH_OLLAMA=1;; esac; done
mkdir -p "$P3/data" "$P3/logs"
if [ -f "$P3/scripts/seed.py" ]; then "$PY" "$P3/scripts/seed.py" 2>/dev/null || echo "[start] seed skipped"; else echo "[start] baseline seed data not included (add your own tracks via API/DB)"; fi
if [ "$WITH_QWEN4" = "1" ] && [ -n "${QWEN4_SERVE_DIR:-}" ] && [ -d "$QWEN4_SERVE_DIR" ]; then
  if ! curl -sS -m 1 http://127.0.0.1:18080/health 2>/dev/null | grep -q ok; then
    ( cd "$QWEN4_SERVE_DIR" && nohup bash scripts/serve.sh 16384 --effort off >> "$P3/logs/qwen4-serve.log" 2>&1 & echo $! > "$P3/logs/qwen4.pid" )
    echo "[start] local LLM starting on 127.0.0.1:18080"
    for i in $(seq 1 60); do curl -sS -m 1 http://127.0.0.1:18080/health 2>/dev/null | grep -q ok && break; sleep 1; done
  fi
elif [ "$WITH_QWEN4" = "1" ]; then
  echo "[start] --with-qwen4 ignored: set QWEN4_SERVE_DIR to the llama.cpp launch directory"
fi
if [ "$WITH_OLLAMA" = "1" ] && [ -n "${OLLAMA_MODELS:-}" ]; then
  if ! curl -sS -m 1 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    nohup env OLLAMA_MODELS="$OLLAMA_MODELS" ollama serve > "$P3/logs/ollama.log" 2>&1 &
  fi
fi
if lsof -nP -iTCP:8790 -sTCP:LISTEN >/dev/null 2>&1; then
  echo "[start] MoodFM server already listening on 127.0.0.1:8790"
else
  nohup "$PY" "$P3/app/server.py" > "$P3/logs/server.log" 2>&1 &
  echo $! > "$P3/logs/server.pid"
  for i in $(seq 1 20); do curl -sS -m 1 http://127.0.0.1:8790/api/health >/dev/null 2>&1 && break; sleep 0.4; done
  echo "[start] MoodFM server -> http://127.0.0.1:8790 (pid $(cat "$P3/logs/server.pid"))"
fi
curl -sS -m 3 http://127.0.0.1:8790/api/health || true; echo
