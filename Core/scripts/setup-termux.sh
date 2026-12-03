#!/usr/bin/env bash
set -Eeuo pipefail

###############################################################################
# XGPT Termux Setup Wrapper
# Delegates cleanly to Core/scripts/bootstrap-termux.sh without deleting data.
###############################################################################

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$SCRIPT_DIR/bootstrap-termux.sh" "$@"
