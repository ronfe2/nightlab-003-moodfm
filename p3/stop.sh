#!/bin/bash
# NL-003 MoodFM · stop the local MoodFM service. Usage: bash p3/stop.sh [--with-qwen4]
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; P3="$ROOT/p3"
WITH_QWEN4=0; for a in "$@"; do [ "$a" = "--with-qwen4" ] && WITH_QWEN4=1; done
if [ -f "$P3/logs/server.pid" ] && kill -0 "$(cat "$P3/logs/server.pid" 2>/dev/null)" 2>/dev/null; then
  kill "$(cat "$P3/logs/server.pid")" && echo "[stop] MoodFM server stopped"
else echo "[stop] MoodFM server not running"; fi
pkill -f "p3/scripts/real_render.py" 2>/dev/null && echo "[stop] stopped lingering real_render.py" || true
if [ "$WITH_QWEN4" = "1" ] && [ -f "$P3/logs/qwen4.pid" ]; then kill "$(cat "$P3/logs/qwen4.pid")" 2>/dev/null && echo "[stop] local LLM stopped" || true; fi
echo "[stop] done."
