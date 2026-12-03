#!/usr/bin/env bash
# Full verification gate for XGPT: backend suite, frontend build/tests, and a
# live contract smoke test against the supervised service.
#
# The backend suite needs exclusive access to the local database, so the
# service is stopped first and always restored on exit.
set -euo pipefail

cd "$(dirname "$0")/.."

BASE="${XGPT_BASE:-http://127.0.0.1:41813}"
SERVICE_WAS_RUNNING=0
SERVICE_RESTARTED=0

restart_service() {
  if [ "$SERVICE_WAS_RUNNING" = 1 ] && [ "$SERVICE_RESTARTED" = 0 ]; then
    SERVICE_RESTARTED=1
    sv up xgpt >/dev/null 2>&1 || true
    for _ in $(seq 1 30); do
      if curl -fsS --max-time 2 "$BASE/api/v1/health" >/dev/null 2>&1; then
        return 0
      fi
      sleep 1
    done
    echo "service did not become healthy at $BASE" >&2
    return 1
  fi
}

on_exit() {
  status=$?
  restart_service || true
  exit "$status"
}
trap on_exit EXIT

if sv status xgpt 2>/dev/null | grep -q '^run:'; then
  SERVICE_WAS_RUNNING=1
  echo "== stopping xgpt for exclusive database access"
  sv down xgpt >/dev/null 2>&1 || true
  sleep 1
fi

echo "== backend test suite"
.venv/bin/python -m pytest -o addopts="" -p no:warnings -q

echo "== frontend checks"
(
  cd frontend
  echo "== frontend lint"
  npm run lint
  npm run typecheck
  echo "== frontend unit tests"
  npm test -- --run
  echo "== frontend production build"
  npm run build
)

echo "== starting service for live checks"
if [ "$SERVICE_RESTARTED" = 0 ]; then
  SERVICE_RESTARTED=1
  sv up xgpt >/dev/null 2>&1 || true
  for _ in $(seq 1 30); do
    if curl -fsS --max-time 2 "$BASE/api/v1/health" >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
fi
curl -fsS --max-time 3 "$BASE/api/v1/health" >/dev/null

echo "== live contract smoke (read-only)"
.venv/bin/python scripts/live_smoke.py --base "$BASE"

echo
echo "verification gate passed"
