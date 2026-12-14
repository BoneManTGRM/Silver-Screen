#!/usr/bin/env bash
set -euo pipefail
# Only the web process needs the private access key.
unset SILVER_SCREEN_PASSWORD SILVER_SCREEN_PASSWORD_HASH
: "${SILVER_SCREEN_ACCESS_SECRET:?Configure the studio access secret}"
python -m uvicorn railway_studio:app --host 127.0.0.1 --port 8501 --no-access-log &
studio_pid=$!
unset SILVER_SCREEN_CHARACTER_KEY SILVER_SCREEN_ACCESS_SECRET
caddy run --config /etc/caddy/Caddyfile --adapter caddyfile &
proxy_pid=$!
trap 'kill "$studio_pid" "$proxy_pid" 2>/dev/null || true' EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
wait -n "$studio_pid" "$proxy_pid"
