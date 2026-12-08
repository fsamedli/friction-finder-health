#!/usr/bin/env bash
# Dedicated local rehearsal state; never resets the existing :8001 or public service.
set -euo pipefail
cd "$(dirname "$0")/.."
MODE="${1:---rules}"
if [[ "$MODE" != --rules && "$MODE" != --keyed ]]; then
  echo 'Usage: ./scripts/run_solo_demo.sh [--rules|--keyed]' >&2; exit 2
fi
PORT="${FF_DEMO_PORT:-8030}"
if curl -s -m 2 -o /dev/null "http://127.0.0.1:$PORT/"; then
  echo "Port $PORT is already serving. Open http://127.0.0.1:$PORT/ or choose FF_DEMO_PORT; no process was stopped." >&2
  exit 2
fi
STATE="${TMPDIR:-/tmp}/friction-finder-solo-$(id -u)-2026-11-08/${MODE#--}"
mkdir -p "$STATE"
[ -f data/generated/team_ops_monthly.csv ] || .venv/bin/python data/generate.py
(cd web && npm run build)
export FF_ACCOUNT_MODE=demo FF_REHEARSAL_SESSIONS=1
unset FF_DATABASE_URL FF_SUPABASE_URL FF_SUPABASE_ADMIN_KEY FF_SUPABASE_PUBLISHABLE_KEY
export FF_CACHE_DIR="$STATE/cache" FF_APPROVALS_PATH="$STATE/approvals.jsonl"
if [[ "$MODE" == --rules ]]; then
  export GW_AZURE_OPENAI_KEY= OPENAI_API_KEY=
else
  # Use this repository's existing GW .env, avoiding accidentally empty shell exports.
  unset GW_AZURE_OPENAI_KEY OPENAI_API_KEY
  .venv/bin/python -c 'from app import config; assert config.has_key(), "No approved GW key loaded from .env; use --rules"'
fi
echo "Solo demo: http://127.0.0.1:$PORT/ ($MODE; prepared answers remain labelled)"
echo "Each browser has a separate synthetic rehearsal. Ctrl+C stops this rehearsal server."
exec .venv/bin/uvicorn api.main:app --host 127.0.0.1 --port "$PORT" --log-level warning
