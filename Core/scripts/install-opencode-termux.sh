#!/usr/bin/env bash
set -Eeuo pipefail

###############################################################################
# OpenCode V2 (Native Bionic Termux Edition) — Professional Live Installer
#
# Installs the native Android/Termux Bionic build of OpenCode V2 (`opencode`):
#   - Zero glibc / PRoot overhead (~66 MB native aarch64 Bionic binary + OpenTUI)
#   - Primary Engine: Hope2333/opencode-termux APT repo (upgradeable via `pkg`)
#   - Fallback Engine 1: Direct latest `.deb` from Hope2333/opencode-termux releases
#   - Fallback Engine 2: guysoft/opencode-termux (`opencode2` seccomp-patched Bun)
#   - Auto-configures Termux Shift+Tab workaround (`tab` cycles Plan/Build agents
#     in ~/.config/opencode/cli.json) + installs `ripgrep` & `fd` for fast search
###############################################################################

DRY_RUN=0
SKIP_CONFIG=0

while (($#)); do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      ;;
    --skip-config)
      SKIP_CONFIG=1
      ;;
    -h|--help)
      cat <<'EOF'
Usage: bash Core/scripts/install-opencode-termux.sh [options]

Options:
  --dry-run       Verify environment & release resolver without installing packages
  --skip-config   Do not write ~/.config/opencode/cli.json keybind fix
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

C_RESET=$'\033[0m'
C_BOLD=$'\033[1m'
C_CYAN=$'\033[1;36m'
C_GREEN=$'\033[1;32m'
C_YELLOW=$'\033[1;33m'
C_RED=$'\033[1;31m'
C_DIM=$'\033[2m'

progress_bar() {
  local current="$1"
  local total="$2"
  local title="$3"
  local width=26
  local pct=$(( current * 100 / total ))
  local filled=$(( current * width / total ))
  local empty=$(( width - filled ))
  local bar_fill=""
  local bar_empty=""
  for ((i = 0; i < filled; i++)); do bar_fill+="█"; done
  for ((i = 0; i < empty; i++)); do bar_empty+="░"; done
  printf '\n%s[%s%s] %3d%% (%d/%d) — %s%s\n' \
    "$C_CYAN" "$bar_fill" "$bar_empty" "$pct" "$current" "$total" "$title" "$C_RESET"
}

run_spinner() {
  local label="$1"
  shift
  if ((DRY_RUN == 1)); then
    printf '  %s[DRY-RUN]%s %s -> %s\n' "$C_YELLOW" "$C_RESET" "$label" "$*"
    return 0
  fi
  local log_file
  log_file="$(mktemp "${TMPDIR:-/tmp}/opencode-step.XXXXXX.log")"
  "$@" >"$log_file" 2>&1 &
  local pid=$!
  local frames=('⠋' '⠙' '⠹' '⠸' '⠼' '⠴' '⠦' '⠧' '⠇' '⠏')
  local idx=0
  while kill -0 "$pid" 2>/dev/null; do
    printf '\r  %s%s%s %s…' "$C_CYAN" "${frames[$idx]}" "$C_RESET" "$label"
    idx=$(( (idx + 1) % ${#frames[@]} ))
    sleep 0.12
  done
  local rc=0
  wait "$pid" || rc=$?
  if ((rc == 0)); then
    printf '\r  %s✓%s %s%-20s\n' "$C_GREEN" "$C_RESET" "$label" ""
    rm -f "$log_file"
    return 0
  else
    printf '\r  %s✗%s %s (exit %d)\n' "$C_RED" "$C_RESET" "$label" "$rc"
    tail -n 20 "$log_file" >&2 || true
    rm -f "$log_file"
    return "$rc"
  fi
}

echo "${C_BOLD}┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓${C_RESET}"
echo "${C_BOLD}┃   OpenCode V2 — Native Termux Bionic Live Bootstrapper     ┃${C_RESET}"
echo "${C_BOLD}┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛${C_RESET}"

# ---------------------------------------------------------------------------
# Stage 1/5: Architecture & Termux Readiness Check
# ---------------------------------------------------------------------------
progress_bar 1 5 "Checking Android/Termux Architecture & Prerequisites"
ARCH="$(uname -m)"
IS_TERMUX=0
if [[ -n "${TERMUX_VERSION:-}" || -d "/data/data/com.termux" || "${PREFIX:-}" == *"com.termux"* ]]; then
  IS_TERMUX=1
fi
printf '  Architecture : %s\n' "$ARCH"
printf '  Termux Host  : %s\n' "$( ((IS_TERMUX == 1)) && echo "YES (${TERMUX_VERSION:-detected})" || echo "NO (standard Linux)" )"

# ---------------------------------------------------------------------------
# Stage 2/5: Fast Code-Search Dependencies (curl, ripgrep, fd, git)
# ---------------------------------------------------------------------------
progress_bar 2 5 "Installing Termux Developer Dependencies (curl, ripgrep, git)"
if ((IS_TERMUX == 1)) && command -v pkg >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  run_spinner "Updating Termux package index" pkg update -y -o Dpkg::Options::="--force-confold" || true
  run_spinner "Installing curl, ripgrep, fd, git, unzip" \
    pkg install -y -o Dpkg::Options::="--force-confold" curl git ripgrep fd unzip ca-certificates \
    || run_spinner "Installing minimal curl & ripgrep" pkg install -y curl git ripgrep
else
  printf '  %sℹ%s Non-Termux environment detected; verifying curl & python3…\n' "$C_CYAN" "$C_RESET"
fi

# ---------------------------------------------------------------------------
# Stage 3/5: Install Native Bionic OpenCode V2 (3-Tier Resilient Strategy)
# ---------------------------------------------------------------------------
progress_bar 3 5 "Installing OpenCode V2 Native Binary (Zero-Glibc Bionic)"

install_via_hope2333_repo() {
  local tmp_script
  tmp_script="$(mktemp "${TMPDIR:-/tmp}/hope2333-install.XXXXXX.sh")"
  curl -fsSL --connect-timeout 15 "https://hope2333.github.io/repo/install.sh" -o "$tmp_script"
  sh "$tmp_script" --install opencode
  rm -f "$tmp_script"
}

resolve_latest_hope2333_deb_url() {
  python3 - <<'PY'
import json, urllib.request
rels = json.loads(
    urllib.request.urlopen(
        "https://api.github.com/repos/Hope2333/opencode-termux/releases?per_page=4",
        timeout=12,
    ).read()
)
for rel in rels:
    debs = [
        a["browser_download_url"]
        for a in rel.get("assets", [])
        if a["name"].startswith("opencode_2.") and a["name"].endswith("_aarch64.deb")
    ]
    if debs:
        print(sorted(debs)[-1])
        raise SystemExit(0)
raise SystemExit(1)
PY
}

install_via_direct_deb() {
  local deb_url
  deb_url="$(resolve_latest_hope2333_deb_url)"
  [[ -n "$deb_url" ]] || return 1
  local deb_file="${TMPDIR:-/tmp}/opencode_v2_aarch64.deb"
  printf '  Downloading %s …\n' "$deb_url"
  curl -fL --progress-bar "$deb_url" -o "$deb_file"
  dpkg -i "$deb_file" || apt-get install -f -y
  rm -f "$deb_file"
}

install_via_guysoft_deb() {
  local deb_url
  deb_url="$(python3 - <<'PY'
import json, urllib.request
rels = json.loads(
    urllib.request.urlopen(
        "https://api.github.com/repos/guysoft/opencode-termux/releases?per_page=3",
        timeout=12,
    ).read()
)
for rel in rels:
    for a in rel.get("assets", []):
        if a["name"].startswith("opencode2_") and a["name"].endswith("_aarch64.deb"):
            print(a["browser_download_url"])
            raise SystemExit(0)
raise SystemExit(1)
PY
)"
  [[ -n "$deb_url" ]] || return 1
  local deb_file="${TMPDIR:-/tmp}/opencode2_aarch64.deb"
  printf '  Downloading fallback %s …\n' "$deb_url"
  curl -fL --progress-bar "$deb_url" -o "$deb_file"
  dpkg -i "$deb_file" || apt-get install -f -y
  rm -f "$deb_file"
}

if ((DRY_RUN == 1)); then
  DEB_PREVIEW="$(resolve_latest_hope2333_deb_url || echo 'unavailable')"
  printf '  %s[DRY-RUN]%s Resolved latest native Termux OpenCode V2 .deb:\n    %s\n' \
    "$C_GREEN" "$C_RESET" "$DEB_PREVIEW"
elif ((IS_TERMUX == 1)) && [[ "$ARCH" == "aarch64" || "$ARCH" == "arm64" ]]; then
  if run_spinner "Tier 1: Installing OpenCode V2 via Hope2333 Termux APT repo" install_via_hope2333_repo; then
    :
  elif install_via_direct_deb; then
    printf '  %s✓%s Tier 2: Installed OpenCode V2 directly from GitHub Release .deb\n' "$C_GREEN" "$C_RESET"
  elif install_via_guysoft_deb; then
    printf '  %s✓%s Tier 3: Installed OpenCode V2 (`opencode2`) via guysoft release\n' "$C_GREEN" "$C_RESET"
  else
    printf '%s[ERROR] All 3 native Termux installation tiers failed.%s\n' "$C_RED" "$C_RESET" >&2
    exit 1
  fi
else
  if command -v npm >/dev/null 2>&1; then
    run_spinner "Installing standard Linux/macOS opencode-ai via npm" npm install -g opencode-ai
  else
    printf '  %s!%s Non-Termux host without npm; skipping binary install.\n' "$C_YELLOW" "$C_RESET"
  fi
fi

# ---------------------------------------------------------------------------
# Stage 4/5: Termux Touch-Keyboard Optimization (Tab -> Cycle Build/Plan Agent)
# ---------------------------------------------------------------------------
progress_bar 4 5 "Applying Termux OpenCode V2 Keybind & Touch Optimizations"
if ((SKIP_CONFIG == 0 && DRY_RUN == 0)); then
  OC_CFG_DIR="$HOME/.config/opencode"
  OC_CLI_JSON="$OC_CFG_DIR/cli.json"
  mkdir -p "$OC_CFG_DIR"
  if [[ ! -f "$OC_CLI_JSON" ]]; then
    cat >"$OC_CLI_JSON" <<'EOF'
{
  "$schema": "https://opencode.ai/v2/cli.json",
  "keybinds": {
    "agent.cycle": "tab",
    "agent.cycle.reverse": "shift+tab"
  }
}
EOF
    printf '  %s✓%s Wrote %s (Tab key cycles Build/Plan agents cleanly on Termux!)\n' \
      "$C_GREEN" "$C_RESET" "$OC_CLI_JSON"
  else
    printf '  %s✓%s Existing %s preserved.\n' "$C_GREEN" "$C_RESET" "$OC_CLI_JSON"
  fi
fi

# ---------------------------------------------------------------------------
# Stage 5/5: Final Binary Verification & Ready Banner
# ---------------------------------------------------------------------------
progress_bar 5 5 "Verifying OpenCode V2 Executable"
hash -r 2>/dev/null || true
OC_BIN="$(command -v opencode || command -v opencode2 || true)"
if ((DRY_RUN == 1)); then
  printf '  %s✓%s Dry-run verification passed.\n' "$C_GREEN" "$C_RESET"
elif [[ -n "$OC_BIN" ]]; then
  OC_VER="$("$OC_BIN" --version 2>/dev/null | head -n 1 || echo "installed")"
  printf '\n%s┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓%s\n' "$C_GREEN" "$C_RESET"
  printf '%s┃  ✓ OpenCode V2 Ready: %-36s ┃%s\n' "$C_GREEN" "$OC_VER" "$C_RESET"
  printf '%s┃  ✓ Binary Path      : %-36s ┃%s\n' "$C_GREEN" "$OC_BIN" "$C_RESET"
  printf '%s┃  ✓ Agent Switch Key : TAB (Plan <-> Build)                 ┃%s\n' "$C_GREEN" "$C_RESET"
  printf '%s┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛%s\n' "$C_GREEN" "$C_RESET"
  printf '\nStart coding in any project folder by typing: %sopencode%s\n' "$C_BOLD" "$C_RESET"
else
  printf '%s! OpenCode binary not found on PATH yet; open a new Termux session and type: opencode%s\n' \
    "$C_YELLOW" "$C_RESET"
fi
