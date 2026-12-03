#!/usr/bin/env bash
set -Eeuo pipefail

###############################################################################
# XGPT OS v0.2.0 — Bulletproof Termux Zero-to-Hero Setup (Steps 1 to 7)
#
# Specifically hardened against real-world Termux pitfalls:
#  - Guardrail against XGPT_HOME=$HOME or XGPT_HOME=/ (fixes fatal clone error!)
#  - Auto-detects when run directly from inside an existing checkout (`~/XGPT`)
#  - Handles dirty git trees, detached HEADs, and legacy `~/XGPT-checkout`
#  - Preserves Core/.env and ~/.local/share/xgpt-os SQLite memory safely
#  - Resolves exact `Xgpt` launcher path ($PREFIX/bin/Xgpt or ~/.local/bin/Xgpt)
#    even before the interactive shell refreshes its PATH hash table
#  - Executes all 7 stages cleanly and proves health via `Xgpt verify`
###############################################################################

readonly REPO_HTTPS="https://github.com/ilya024as/XGPT.git"
SCRIPT_PATH="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_REPO_ROOT="$(cd -- "$SCRIPT_PATH/../.." 2>/dev/null && pwd || true)"

TARGET_BRANCH="${XGPT_BRANCH:-}"
FRESH_INSTALL=0
ENABLE_TERMUX_ACTIONS=1
WITH_OPENCODE=0
NO_LAUNCH=0
CUSTOM_DEST=""

while (($#)); do
  case "$1" in
    --branch)
      shift
      TARGET_BRANCH="${1:-}"
      ;;
    --dest)
      shift
      CUSTOM_DEST="${1:-}"
      ;;
    --fresh)
      FRESH_INSTALL=1
      ;;
    --with-opencode)
      WITH_OPENCODE=1
      ;;
    --no-actions)
      ENABLE_TERMUX_ACTIONS=0
      ;;
    --no-launch)
      NO_LAUNCH=1
      ;;
    -h|--help)
      cat <<'EOF'
Usage: bash Core/scripts/bootstrap-termux.sh [options]

Options:
  --branch <name>   Git branch to sync/clone (default: current branch or main)
  --dest <path>     Target directory (default: ~/XGPT; never $HOME itself)
  --fresh           Cleanly recreate ~/XGPT while backing up Core/.env
  --with-opencode   Also install Native Bionic OpenCode V2 (`opencode`) in Termux
  --no-actions      Keep XGPT_ENABLE_TERMUX_ACTIONS=0 in Core/.env
  --no-launch       Complete steps 1-7 and verify without blocking on dashboard
EOF
      exit 0
      ;;
    *)
      printf 'Unknown option: %s\n' "$1" >&2
      exit 1
      ;;
  esac
  shift
done

fail() {
  printf '\n\033[1;31m[XGPT ERROR] %s\033[0m\n' "$1" >&2
  exit 1
}

warn() {
  printf '\033[1;33m! %s\033[0m\n' "$1" >&2
}

step() {
  local idx="$1"
  local total="$2"
  local label="$3"
  local width=24
  local pct=$(( idx * 100 / total ))
  local filled=$(( idx * width / total ))
  local empty=$(( width - filled ))
  local bar_fill=""
  local bar_empty=""
  for ((i = 0; i < filled; i++)); do bar_fill+="█"; done
  for ((i = 0; i < empty; i++)); do bar_empty+="░"; done
  printf '\n\033[1;36m[%s%s] %3d%% (%d/%d) ━━ %s\033[0m\n' \
    "$bar_fill" "$bar_empty" "$pct" "$idx" "$total" "$label"
}

ok() {
  printf '\033[1;32m✓ %s\033[0m\n' "$1"
}

# ---------------------------------------------------------------------------
# Safe Destination Resolution (NEVER allow $HOME or / to be used as DEST!)
# ---------------------------------------------------------------------------
resolve_safe_dest() {
  local raw="${CUSTOM_DEST:-${XGPT_HOME:-}}"
  local home_real
  home_real="$(cd -- "$HOME" && pwd -P)"

  if [[ -n "$raw" ]]; then
    local raw_clean="${raw%/}"
    if [[ "$raw_clean" == "$HOME" || "$raw_clean" == "$home_real" || "$raw_clean" == "/" || "$raw_clean" == "." ]]; then
      warn "Ignoring unsafe XGPT_HOME='$raw' (points to HOME/root); using '$HOME/XGPT' instead."
      raw=""
    fi
  fi

  if [[ -n "$raw" ]]; then
    printf '%s' "$raw"
    return 0
  fi

  # If user invoked `bash Core/scripts/bootstrap-termux.sh` from inside a valid XGPT repo
  # (that is NOT $HOME itself), reuse that exact directory!
  if [[ -n "$SCRIPT_REPO_ROOT" && -f "$SCRIPT_REPO_ROOT/Installer.py" && -d "$SCRIPT_REPO_ROOT/Core/xgpt_os" ]]; then
    local repo_real
    repo_real="$(cd -- "$SCRIPT_REPO_ROOT" && pwd -P)"
    if [[ "$repo_real" != "$home_real" && "$repo_real" != "/" ]]; then
      printf '%s' "$SCRIPT_REPO_ROOT"
      return 0
    fi
  fi

  printf '%s' "$HOME/XGPT"
}

is_valid_xgpt_dir() {
  local d="$1"
  [[ -d "$d" && -f "$d/Installer.py" && -d "$d/Core/xgpt_os" ]]
}

is_git_repo() {
  local d="$1"
  [[ -d "$d/.git" ]] && git -C "$d" rev-parse --is-inside-work-tree >/dev/null 2>&1
}

DEST="$(resolve_safe_dest)"

# Auto-detect branch if not explicitly passed: keep current checkout branch if available!
if [[ -z "$TARGET_BRANCH" ]]; then
  if is_git_repo "$DEST"; then
    DETECTED_BRANCH="$(git -C "$DEST" rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
    if [[ -n "$DETECTED_BRANCH" && "$DETECTED_BRANCH" != "HEAD" ]]; then
      TARGET_BRANCH="$DETECTED_BRANCH"
    fi
  fi
    DEFAULT_TARGET_BRANCH="main"
    TARGET_BRANCH="${TARGET_BRANCH:-$DEFAULT_TARGET_BRANCH}"
fi

echo "┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓"
echo "┃     XGPT OS v0.2.0 — Professional Termux Clean Setup       ┃"
echo "┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛"

# ---------------------------------------------------------------------------
# STEP 1: Stop old processes & purge broken legacy launchers across all bin dirs
# ---------------------------------------------------------------------------
step 1 7 "Cleaning stale processes & broken legacy launchers"
pkill -f "xgpt_os" 2>/dev/null || true

TERMUX_BIN="${PREFIX:-/data/data/com.termux/files/usr}/bin"
for bin_dir in "$TERMUX_BIN" "$HOME/.local/bin" "$HOME/bin"; do
  for cmd_name in Xgpt xgpt Xupdate; do
    candidate="$bin_dir/$cmd_name"
    if [[ -f "$candidate" || -L "$candidate" ]]; then
      if grep -qE "xgpt_os\.launcher|Installer\.py" "$candidate" 2>/dev/null || [[ ! -s "$candidate" ]]; then
        rm -f -- "$candidate"
        printf '  Removed old launcher: %s\n' "$candidate"
      fi
    fi
  done
done
hash -r 2>/dev/null || true
ok "Legacy broken launcher paths cleared."

# ---------------------------------------------------------------------------
# STEP 2: Ensure Termux packages (git, python, nodejs, ca-certificates, termux-api)
# ---------------------------------------------------------------------------
step 2 7 "Ensuring Termux packages (git, python, nodejs, termux-api)"
if command -v pkg >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  pkg update -y -o Dpkg::Options::="--force-confold" || warn "pkg update returned a warning; continuing…"
  pkg install -y -o Dpkg::Options::="--force-confold" git python nodejs ca-certificates termux-api \
    || pkg install -y git python nodejs \
    || warn "Some Termux packages reported warnings; verifying binaries directly…"
  command -v python3 >/dev/null 2>&1 || fail "Python 3 is still missing. Run: termux-change-repo && pkg install python"
  command -v git >/dev/null 2>&1 || fail "Git is missing. Run: pkg install git"
  ok "Termux system packages verified."
else
  printf '  Note: pkg not detected (non-Termux host); verifying python3 & git…\n'
  command -v python3 >/dev/null 2>&1 || fail "python3 is required."
  command -v git >/dev/null 2>&1 || fail "git is required."
fi

# ---------------------------------------------------------------------------
# STEP 3: Prepare unified repository at $DEST (safe backup + smart sync/clone)
# ---------------------------------------------------------------------------
step 3 7 "Preparing unified repository at $DEST (branch: $TARGET_BRANCH)"
mkdir -p "$HOME/.config/xgpt"
TS="$(date +%Y%m%d-%H%M%S)"

# Back up any existing Core/.env before touching directories
for env_src in "$DEST/Core/.env" "$HOME/XGPT/Core/.env" "$HOME/XGPT-checkout/Core/.env"; do
  if [[ -f "$env_src" ]]; then
    cp -f "$env_src" "$HOME/.config/xgpt/env.backup-$TS" 2>/dev/null || true
    break
  fi
done

if ((FRESH_INSTALL == 1)); then
  cd -- "$HOME"
  for old_dir in "$DEST" "$HOME/XGPT-checkout"; do
    if [[ -d "$old_dir" && "$old_dir" != "$HOME" && "$old_dir" != "/" ]]; then
      rm -rf -- "$old_dir"
      printf '  Cleaned directory (--fresh): %s\n' "$old_dir"
    fi
  done
fi

git config --global credential.helper store 2>/dev/null || true

ensure_github_auth_if_needed() {
  if git ls-remote "$REPO_HTTPS" HEAD >/dev/null 2>&1; then
    return 0
  fi
  echo "  GitHub authentication required for private repository ($REPO_HTTPS):"
  echo "  Generate token (repo scope) at: https://github.com/settings/tokens"
  IFS= read -r -p "  GitHub username [ilya024as]: " GIT_USER </dev/tty || true
  GIT_USER="${GIT_USER:-ilya024as}"
  IFS= read -r -s -p "  Personal Access Token (ghp_...): " GIT_TOKEN </dev/tty || true
  echo ""
  [[ -n "${GIT_TOKEN:-}" ]] || fail "Personal Access Token is required to clone private repo."
  touch "$HOME/.git-credentials"
  chmod 600 "$HOME/.git-credentials" 2>/dev/null || true
  grep -v "@github.com" "$HOME/.git-credentials" > "$HOME/.git-credentials.tmp" 2>/dev/null || true
  printf 'https://%s:%s@github.com\n' "$GIT_USER" "$GIT_TOKEN" >> "$HOME/.git-credentials.tmp"
  mv -f "$HOME/.git-credentials.tmp" "$HOME/.git-credentials"
  chmod 600 "$HOME/.git-credentials" 2>/dev/null || true
}

if is_git_repo "$DEST"; then
  printf '  Existing Git checkout detected at %s; syncing branch %s…\n' "$DEST" "$TARGET_BRANCH"
  if git -C "$DEST" fetch origin "$TARGET_BRANCH" 2>/dev/null; then
    if ! git -C "$DEST" checkout "$TARGET_BRANCH" 2>/dev/null; then
      git -C "$DEST" checkout -b "$TARGET_BRANCH" "origin/$TARGET_BRANCH" 2>/dev/null \
        || git -C "$DEST" checkout -B "$TARGET_BRANCH" "origin/$TARGET_BRANCH"
    fi
    if ! git -C "$DEST" pull --ff-only origin "$TARGET_BRANCH" 2>/dev/null; then
      warn "Local changes present in $DEST; stashing safely before fast-forward…"
      git -C "$DEST" stash push -m "xgpt-bootstrap-$TS" >/dev/null 2>&1 || true
      git -C "$DEST" reset --hard "origin/$TARGET_BRANCH" >/dev/null 2>&1 || true
    fi
    ok "Synced $DEST to origin/$TARGET_BRANCH."
  elif is_valid_xgpt_dir "$DEST"; then
    warn "Offline or remote branch unreachable; continuing with existing local files in $DEST."
  else
    fail "Directory $DEST is an incomplete git repo and fetch failed."
  fi
elif is_valid_xgpt_dir "$DEST"; then
  ok "Using existing XGPT source tree at $DEST."
else
  cd -- "$HOME"
  if [[ -e "$DEST" ]]; then
    # Move non-XGPT leftover folder out of the way safely instead of crashing git clone!
    BACKUP_DIR="${DEST}.old-$TS"
    mv -- "$DEST" "$BACKUP_DIR"
    warn "Moved non-git leftover directory $DEST -> $BACKUP_DIR"
  fi
  ensure_github_auth_if_needed
  mkdir -p -- "$(dirname -- "$DEST")"
  if ! git clone --branch "$TARGET_BRANCH" "$REPO_HTTPS" "$DEST"; then
    warn "Branch '$TARGET_BRANCH' clone failed; falling back to default branch…"
    git clone "$REPO_HTTPS" "$DEST" || fail "Failed to clone $REPO_HTTPS into $DEST"
  fi
  ok "Cloned fresh repository into $DEST."
fi

# Clean up legacy duplicate `~/XGPT-checkout` if we are now standardized on `~/XGPT`
if [[ "$DEST" == "$HOME/XGPT" && -d "$HOME/XGPT-checkout" ]]; then
  rm -rf -- "$HOME/XGPT-checkout" 2>/dev/null || true
  ok "Removed duplicate legacy ~/XGPT-checkout folder."
fi

cd -- "$DEST"

# Restore backed-up Core/.env if needed
LATEST_ENV_BAK="$(ls -1t "$HOME/.config/xgpt"/env.backup-* 2>/dev/null | head -n 1 || true)"
if [[ -n "$LATEST_ENV_BAK" && ! -f "$DEST/Core/.env" ]]; then
  cp -f "$LATEST_ENV_BAK" "$DEST/Core/.env"
  ok "Restored previous Core/.env configuration."
fi

# ---------------------------------------------------------------------------
# STEP 4: Build Core/.venv, PWA frontend & 5-Layer Self-Healing Launchers
# ---------------------------------------------------------------------------
step 4 7 "Building Bionic-Safe Core/.venv (Python 3.14 ready) & Launchers"
python3 "$DEST/Installer.py" --install --yes --add-to-path || fail "Installer.py failed during step 4."

# Ensure both Termux $PREFIX/bin and ~/.local/bin are immediately on PATH in this subshell
if [[ -d "$TERMUX_BIN" && -w "$TERMUX_BIN" ]]; then
  export PATH="$TERMUX_BIN:$HOME/.local/bin:$PATH"
else
  export PATH="$HOME/.local/bin:$PATH"
fi
hash -r 2>/dev/null || true

# Resolve exact Xgpt binary path deterministically (never fail with "No command Xgpt found"!)
XGPT_CMD="$(command -v Xgpt || true)"
if [[ -z "$XGPT_CMD" ]]; then
  for candidate in "$TERMUX_BIN/Xgpt" "$HOME/.local/bin/Xgpt"; do
    if [[ -x "$candidate" ]]; then
      XGPT_CMD="$candidate"
      break
    fi
  done
fi
[[ -n "$XGPT_CMD" && -x "$XGPT_CMD" ]] || fail "Xgpt launcher was not created in $TERMUX_BIN or ~/.local/bin."
ok "Xgpt command installed & verified at: $XGPT_CMD"

# ---------------------------------------------------------------------------
# STEP 5: Enable Termux typed Core actions, Widget shortcuts, Boot, Service & Aliases
# ---------------------------------------------------------------------------
step 5 7 "Configuring Termux Core capabilities, Widget, Boot & Smart Aliases"
if ((ENABLE_TERMUX_ACTIONS == 1)) && [[ -f "$DEST/Core/.env" ]]; then
  if grep -q "^XGPT_ENABLE_TERMUX_ACTIONS=" "$DEST/Core/.env"; then
    sed -i.bak 's/^XGPT_ENABLE_TERMUX_ACTIONS=.*/XGPT_ENABLE_TERMUX_ACTIONS=1/' "$DEST/Core/.env" \
      && rm -f "$DEST/Core/.env.bak"
  else
    printf '\nXGPT_ENABLE_TERMUX_ACTIONS=1\n' >> "$DEST/Core/.env"
  fi
  ok "Enabled policy-gated Termux:API actions in Core/.env."
fi

"$XGPT_CMD" termux setup-all || warn "Some optional Termux helpers skipped."
# Activate FreeToken zero-cost local AI pool by default so XGPT & OpenCode work immediately
if command -v freetoken >/dev/null 2>&1; then
  freetoken setup || warn "FreeToken initial auto-wire skipped."
elif [[ -x "$TERMUX_BIN/freetoken" ]]; then
  "$TERMUX_BIN/freetoken" setup || warn "FreeToken initial auto-wire skipped."
elif [[ -x "$HOME/.local/bin/freetoken" ]]; then
  "$HOME/.local/bin/freetoken" setup || warn "FreeToken initial auto-wire skipped."
fi
if ((WITH_OPENCODE == 1)); then
  bash "$DEST/Core/scripts/install-opencode-termux.sh" || fail "OpenCode V2 + FreeToken verified installation failed."
fi
ok "Termux integration suite (FreeToken Pool, Modern Blue/Black Cockpit, Widget, Boot, aliases) ready."

# ---------------------------------------------------------------------------
# STEP 6: Cryptographic & Runtime Smoke Proof (`Xgpt verify`)
# ---------------------------------------------------------------------------
step 6 7 "Running Cryptographic & Functional Proof (Xgpt verify)"
"$XGPT_CMD" verify || fail "Verification check failed."

# ---------------------------------------------------------------------------
# STEP 7: Launch XGPT OS cleanly!
# ---------------------------------------------------------------------------
step 7 7 "Setup Complete — Launching XGPT OS"
if ((NO_LAUNCH == 1)); then
  ok "All 7 steps completed (--no-launch). Start anytime by typing: Xgpt  (or: xg)"
  exit 0
fi

echo "Starting XGPT OS in background daemon mode with Android Wake-Lock…"
exec "$XGPT_CMD" --daemon
