#!/bin/bash
# Development on macOS / Linux only. The real deployment is Windows (start.bat).
# Starts both models in the background (logs in logs/) and the assistant in this window.
cd "$(dirname "$0")"

CHAT_MODEL=models/dicta-1.7b-q8_0.gguf
EMBED_MODEL=models/bge-m3-f16.gguf

LLAMA="${LLAMA_SERVER:-$(command -v llama-server || echo bin/llama/llama-server)}"
if [ ! -x "$LLAMA" ]; then
  echo "llama-server not found. Install it with:  brew install llama.cpp"
  exit 1
fi
for f in "$CHAT_MODEL" "$EMBED_MODEL"; do
  [ -f "$f" ] || { echo "Missing $f (download it from Google Drive into models/)"; exit 1; }
done
command -v python3 >/dev/null || { echo "python3 not found"; exit 1; }

mkdir -p logs
if [ -f logs/chat.pid ] && kill -0 "$(cat logs/chat.pid)" 2>/dev/null; then
  echo "Models already running - starting only the assistant."
else
  # Job control on: each model gets its own process group, so Ctrl+C in this window
  # stops only the assistant and the models keep running (llama-server handles SIGINT itself).
  set -m
  echo "Starting the language model (port 8080)..."
  "$LLAMA" -m "$CHAT_MODEL" --host 127.0.0.1 --port 8080 -c 8192 --jinja > logs/chat.log 2>&1 &
  echo $! > logs/chat.pid
  echo "Starting the search model (port 8081)..."
  "$LLAMA" -m "$EMBED_MODEL" --host 127.0.0.1 --port 8081 --embeddings --pooling cls -c 8192 > logs/embed.log 2>&1 &
  echo $! > logs/embed.pid
  set +m
  echo "Waiting for the models to load..."
  for i in $(seq 1 120); do
    curl -sf -o /dev/null http://127.0.0.1:8081/health && curl -sf -o /dev/null http://127.0.0.1:8080/health && break
    sleep 1
  done
fi

echo "Starting the assistant (port 8000)..."
python3 app/server.py
