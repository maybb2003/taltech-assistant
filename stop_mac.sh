#!/bin/bash
# Stops the two model servers started by start_mac.sh.
cd "$(dirname "$0")"
for p in logs/chat.pid logs/embed.pid; do
  [ -f "$p" ] && kill "$(cat "$p")" 2>/dev/null && echo "stopped $(basename "$p" .pid)"
  rm -f "$p"
done
