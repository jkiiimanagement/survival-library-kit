#!/bin/bash
# Starts the library. Open http://localhost:8080 on this computer, or http://<this computer's address>:8080 from a
# phone on the same Wi-Fi. Stop it with Ctrl+C.
#   AI steps (optional): install Ollama, pull a model, then:  SBOX_MODEL=gemma4:e2b ./start.sh
set -eu
cd "$(dirname "$0")"
PY=.venv/bin/python
[ -f build/search.db ] || { echo "Run ./build-library.sh first."; exit 1; }
ARGS=(--db build/search.db --reranker models/rerank --library library --model "${SBOX_MODEL:-}" --model-file build/model.txt --port "${SBOX_PORT:-8080}")
[ -f build/vectors.f16 ] && ARGS+=(--vectors build/vectors.f16 --embed-model models/embed)
[ -d library/zim ] && ls library/zim/*.zim > /dev/null 2>&1 && ARGS+=(--zims library/zim)
[ -d library/videos ] && ARGS+=(--videos library/videos)
# The reader for whole reference articles ("Open the full article") is Kiwix's own server, on port 8090.
if [ -d library/zim ] && ls library/zim/*.zim > /dev/null 2>&1 && command -v kiwix-serve > /dev/null; then
  kiwix-serve --port 8090 library/zim/*.zim > build/reader.log 2>&1 &
  trap 'kill $! 2>/dev/null' EXIT
  $PY box/server.py "${ARGS[@]}"
else
  exec $PY box/server.py "${ARGS[@]}"
fi
