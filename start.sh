#!/bin/sh
set -eu
cd "$(dirname "$0")"
uv run --project backend python backend/scripts/run_dev.py &
backend_pid=$!
cleanup() {
  kill "$backend_pid" 2>/dev/null || true
  wait "$backend_pid" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
npm --prefix frontend run dev
