#!/usr/bin/env bash
# Local-development helper: expose the host's loopback LLM proxy to Docker containers.
#
# The VPN/desktop proxy (0dcloudCore) listens only on 127.0.0.1:17891. Containers
# cannot use it directly and Groq rejects the container's raw IP with HTTP 403.
# This starts a TCP relay on port 17892 that forwards to that loopback proxy;
# containers reach it via `host.docker.internal` (see HTTP(S)_PROXY in .env).
set -euo pipefail

PORT=17892
TARGET=127.0.0.1:17891
LOG=/tmp/opencode/socat-relay.log

if ! command -v socat >/dev/null 2>&1; then
  echo "socat is required: sudo apt install socat" >&2
  exit 1
fi

if ss -ltn 2>/dev/null | grep -q ":${PORT} "; then
  echo "Relay already listening on :${PORT}"
  exit 0
fi

mkdir -p /tmp/opencode
nohup socat TCP-LISTEN:${PORT},fork,reuseaddr TCP:${TARGET} >"$LOG" 2>&1 &
sleep 1
if ss -ltn 2>/dev/null | grep -q ":${PORT} "; then
  echo "Relay started on :${PORT} -> ${TARGET} (log: ${LOG})"
  echo "Containers use: http://host.docker.internal:${PORT} (set in .env)"
else
  echo "Relay failed to start; see ${LOG}" >&2
  cat "$LOG" >&2
  exit 1
fi
