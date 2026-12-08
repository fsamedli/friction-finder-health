#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
config_file="${FF_RUNTIME_ENV:-.local/supabase-account/runtime.env}"
if [ ! -r "$config_file" ]; then
  echo 'Run scripts/configure_account_runtime.py or set FF_RUNTIME_ENV first.' >&2
  exit 1
fi
set -a
. "$config_file"
set +a
exec .venv/bin/uvicorn api.main:app --host 127.0.0.1 --port "${PORT:-8031}"
