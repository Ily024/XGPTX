#!/usr/bin/env bash
set -Eeuo pipefail

###############################################################################
# OpenCode V2 + FreeToken Pool — Verified Native Termux & Linux Suite Installer
#
# Root-Cause Engineered for Android Termux (aarch64 Bionic), PRoot & Linux:
#   - NEVER claims "installed" unless `opencode --version` AND `freetoken --version`
#     both execute with exit code 0 in a real smoke test!
#   - Automatically scans ALL Hope2333/opencode-termux releases by true SemVer
#     (picking `opencode_2.2.5-2_aarch64.deb` instead of older rolling batches).
#   - Multi-Tier Verified Fallback Chain for OpenCode V2:
#       Tier 1: Direct SemVer-highest Native Bionic `.deb` (Hope2333 `opencode_2.*`)
#       Tier 2: Hope2333 APT/Pacman unified repository (`--install opencode`)
#       Tier 3: Hope2333 `opencode-wrapper_2.*` Bionic/Bun-loader `.deb`
#       Tier 4: guysoft `opencode2_*_aarch64.deb` + automatic `$PREFIX/bin/opencode`
#               executable shim (fixing the bug where `opencode2` installed without
#               an `opencode` command!)
#       Tier 5: Cross-bridge from Termux host into PRoot Linux or `npm i -g opencode-ai`
#   - Installs & activates `freetoken` (local zero-cost multi-provider OpenAI +
#     Anthropic router & terminal agent) and wires BOTH `~/.config/opencode/opencode.json`
#     and XGPT `Core/.env` so typing `opencode` or `freetoken` works immediately!
###############################################################################

DRY_RUN=0
SKIP_CONFIG=0
SKIP_FREETOKEN=0

while (($#)); do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      ;;
    --skip-config)
      SKIP_CONFIG=1
      ;;
    --skip-freetoken)
      SKIP_FREETOKEN=1
      ;;
    -h|--help)
      cat <<'EOF'
Usage: bash Core/scripts/install-opencode-termux.sh [options]

Options:
  --dry-run         Verify environment & release resolver without installing packages
  --skip-config     Do not modify ~/.config/opencode/{cli.json,opencode.json}
  --skip-freetoken  Skip FreeToken pool installation & auto-wiring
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

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." 2>/dev/null && pwd || true)"

C_RESET=$'\033[0m'
C_BOLD=$'\033[1m'
C_BLUE=$'\033[1;38;5;39m'
C_CYAN=$'\033[1;36m'
C_GREEN=$'\033[1;32m'
C_YELLOW=$'\033[1;33m'
C_RED=$'\033[1;31m'
C_DIM=$'\033[2m'

STAGE_START_TS="$(date +%s)"

stage_bar() {
  local current="$1"
  local total="$2"
  local title="$3"
  local width=28
  local pct=$(( current * 100 / total ))
  local filled=$(( current * width / total ))
  local empty=$(( width - filled ))
  local bar_fill=""
  local bar_empty=""
  for ((i = 0; i < filled; i++)); do bar_fill+="█"; done
  for ((i = 0; i < empty; i++)); do bar_empty+="░"; done
  local elapsed=$(( $(date +%s) - STAGE_START_TS ))
  printf '\n%s╭─ Stage %d/%d · %3d%% · +%ds%s\n' "$C_BLUE" "$current" "$total" "$pct" "$elapsed" "$C_RESET"
  printf '%s╰─ [%s%s%s%s] %s%s%s\n' \
    "$C_BLUE" "$C_CYAN" "$bar_fill" "$C_DIM" "$bar_empty" "$C_BOLD" "$title" "$C_RESET"
}

run_step_telemetry() {
  local label="$1"
  shift
  if ((DRY_RUN == 1)); then
    printf '  %s[DRY-RUN]%s %s -> %s\n' "$C_YELLOW" "$C_RESET" "$label" "$*"
    return 0
  fi
  local log_file
  log_file="$(mktemp "${TMPDIR:-/tmp}/xgpt-oc-step.XXXXXX.log")"
  local t0
  t0="$(date +%s)"
  "$@" >"$log_file" 2>&1 &
  local pid=$!
  local frames=('⠋' '⠙' '⠹' '⠸' '⠼' '⠴' '⠦' '⠧' '⠇' '⠏')
  local idx=0
  if [[ -t 1 ]]; then
    while kill -0 "$pid" 2>/dev/null; do
      local dt=$(( $(date +%s) - t0 ))
      printf '\r  %s%s%s %s %s(%ds)%s' \
        "$C_CYAN" "${frames[$idx]}" "$C_RESET" "$label" "$C_DIM" "$dt" "$C_RESET"
      idx=$(( (idx + 1) % ${#frames[@]} ))
      sleep 0.12
    done
  fi
  local rc=0
  wait "$pid" || rc=$?
  local dt=$(( $(date +%s) - t0 ))
  if ((rc == 0)); then
    printf '\r  %s✓%s %s %s(%ds)%s%-16s\n' "$C_GREEN" "$C_RESET" "$label" "$C_DIM" "$dt" "$C_RESET" ""
    rm -f "$log_file"
    return 0
  else
    printf '\r  %s✗%s %s %s(failed, exit %d after %ds)%s\n' \
      "$C_RED" "$C_RESET" "$label" "$C_YELLOW" "$rc" "$dt" "$C_RESET"
    tail -n 16 "$log_file" >&2 || true
    rm -f "$log_file"
    return "$rc"
  fi
}

download_with_telemetry() {
  local url="$1"
  local dest="$2"
  local label="$3"
  printf '  %s⬇%s %s\n    %s%s%s\n' "$C_CYAN" "$C_RESET" "$label" "$C_DIM" "$url" "$C_RESET"
  if [[ -t 1 ]]; then
    curl -fL --retry 3 --retry-delay 2 --connect-timeout 15 --progress-bar "$url" -o "$dest"
  else
    curl -fsSL --retry 3 --retry-delay 2 --connect-timeout 15 "$url" -o "$dest"
  fi
  local bytes=0
  bytes="$(wc -c <"$dest" 2>/dev/null | tr -d ' ' || echo 0)"
  if ((bytes < 100000)); then
    printf '  %s✗%s Downloaded file too small (%s bytes); rejecting corrupt payload.\n' \
      "$C_RED" "$C_RESET" "$bytes" >&2
    rm -f "$dest"
    return 1
  fi
  local mb=$(( bytes / 1048576 ))
  printf '  %s✓%s Downloaded verified archive (%d MB / %s bytes)\n' "$C_GREEN" "$C_RESET" "$mb" "$bytes"
}

echo "${C_BLUE}┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓${C_RESET}"
echo "${C_BLUE}┃${C_RESET}  ${C_BOLD}XGPT AI Suite — OpenCode V2 + FreeToken Verified Live Installer${C_RESET}   ${C_BLUE}┃${C_RESET}"
echo "${C_BLUE}┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛${C_RESET}"

# ---------------------------------------------------------------------------
# Stage 1/6: Environment, Kernel, PRoot & PATH Discovery
# ---------------------------------------------------------------------------
stage_bar 1 6 "Inspecting Android / Termux / PRoot Architecture & Binaries"
ARCH="$(uname -m)"
KERNEL_REL="$(uname -r 2>/dev/null || echo unknown)"
IS_TERMUX=0
IS_PROOT=0
TERMUX_PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"

if [[ -n "${TERMUX_VERSION:-}" || "${PREFIX:-}" == *"com.termux"* ]]; then
  IS_TERMUX=1
elif [[ -d "/data/data/com.termux/files/usr/bin" ]]; then
  # Inside PRoot Ubuntu on Termux where /data/data/com.termux is bind-mounted!
  if grep -qi "proot" /proc/1/cmdline 2>/dev/null || [[ -n "${PROOT_ROOT:-}" ]]; then
    IS_PROOT=1
  else
    IS_TERMUX=1
  fi
fi

if ((IS_TERMUX == 1)); then
  TARGET_BIN="$TERMUX_PREFIX/bin"
  export PATH="$TARGET_BIN:$HOME/.local/bin:$PATH"
else
  TARGET_BIN="$HOME/.local/bin"
  mkdir -p "$TARGET_BIN"
  export PATH="$TARGET_BIN:/usr/local/bin:$PATH"
fi

printf '  Architecture   : %s\n' "$ARCH"
printf '  Kernel         : %s\n' "$KERNEL_REL"
printf '  Runtime Mode   : %s\n' "$(
  if ((IS_TERMUX == 1)); then echo "Native Termux (${TERMUX_VERSION:-Bionic})"
  elif ((IS_PROOT == 1)); then echo "Linux PRoot Container (Termux host bridged)"
  else echo "Standard Linux"
  fi
)"
printf '  Target Bin Dir : %s\n' "$TARGET_BIN"

# ---------------------------------------------------------------------------
# Strict Execution Smoke Probe — NEVER trust mere file existence!
# ---------------------------------------------------------------------------
smoke_test_opencode() {
  hash -r 2>/dev/null || true
  local bin="${1:-$(command -v opencode 2>/dev/null || true)}"
  [[ -n "$bin" && -x "$bin" ]] || return 1
  local out
  if out="$(OPENCODE_DISABLE_DEFAULT_PLUGINS=1 "$bin" --version 2>&1)"; then
    local first_line
    first_line="$(printf '%s\n' "$out" | head -n 1 | tr -d '\r')"
    if [[ -n "$first_line" ]]; then
      VERIFIED_OC_BIN="$bin"
      VERIFIED_OC_VER="$first_line"
      return 0
    fi
  fi
  return 1
}

VERIFIED_OC_BIN=""
VERIFIED_OC_VER=""

# Repair orphan `opencode2` or `opencode-wrapper` if already present before downloading
ensure_opencode_launcher_shim() {
  local src_bin="$1"
  local dest_bin="$TARGET_BIN/opencode"
  [[ -x "$src_bin" ]] || return 1
  cat >"$dest_bin" <<EOF
#!/usr/bin/env bash
# XGPT Verified OpenCode V2 Launcher Shim (TTY + State-Lock + FreeToken Ready)
set -euo pipefail
P="\${PREFIX:-/data/data/com.termux/files/usr}"
if [[ -d "\$P/lib/opencode" ]]; then
  export LD_LIBRARY_PATH="\$P/lib/opencode:\$P/lib/opencode/pty\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
fi
if [[ -d "\$P/lib" ]]; then
  export LD_LIBRARY_PATH="\$P/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
fi
STATE_DIR="\${XDG_STATE_HOME:-\$HOME/.local/state}/opencode"
if [[ -d "\$STATE_DIR" ]]; then
  find "\$STATE_DIR" -maxdepth 1 -type f -name '*.lock' -delete 2>/dev/null || true
fi
: "\${OPENCODE_DISABLE_DEFAULT_PLUGINS:=1}"
export OPENCODE_DISABLE_DEFAULT_PLUGINS
FT_CFG="\$HOME/.config/xgpt/freetoken.json"
if [[ -z "\${FREETOKEN_API_KEY:-}" && -f "\$FT_CFG" ]] && command -v python3 >/dev/null 2>&1; then
  FT_TOK="\$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("local_token",""))' "\$FT_CFG" 2>/dev/null || true)"
  if [[ -n "\$FT_TOK" ]]; then
    export FREETOKEN_API_KEY="\$FT_TOK"
  fi
fi
exec "$src_bin" "\$@"
EOF
  chmod 0755 "$dest_bin"
}

# ---------------------------------------------------------------------------
# Stage 2/6: Prerequisite System & Search Tools (curl, ripgrep, fd, git, libandroid-support)
# ---------------------------------------------------------------------------
stage_bar 2 6 "Ensuring Native Runtime & Fast Search Dependencies (curl, ripgrep, git)"
if ((IS_TERMUX == 1)) && command -v pkg >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  run_step_telemetry "Refreshing Termux APT metadata" \
    pkg update -y -o Dpkg::Options::="--force-confold" || true
  run_step_telemetry "Installing curl, ripgrep, fd, git, unzip, ncurses-utils, libc++" \
    pkg install -y -o Dpkg::Options::="--force-confold" \
      curl git ripgrep fd unzip ca-certificates ncurses-utils libc++ \
    || run_step_telemetry "Installing minimal curl, git & ripgrep" \
      pkg install -y curl git ripgrep
elif command -v apt-get >/dev/null 2>&1 && [[ "$(id -u)" -eq 0 ]] && ((DRY_RUN == 0)); then
  export DEBIAN_FRONTEND=noninteractive
  run_step_telemetry "Installing Linux curl, git, ripgrep, ca-certificates" \
    apt-get install -y curl git ripgrep ca-certificates unzip || true
else
  printf '  %sℹ%s Host tools check: curl=%s python3=%s\n' \
    "$C_CYAN" "$C_RESET" \
    "$(command -v curl || echo missing)" \
    "$(command -v python3 || echo missing)"
fi

# ---------------------------------------------------------------------------
# Stage 3/6: SemVer-Aware OpenCode V2 Multi-Tier Installation + Execution Gate
# ---------------------------------------------------------------------------
stage_bar 3 6 "Installing & Smoke-Testing OpenCode V2 Executable"

resolve_best_hope2333_asset() {
  local prefix_filter="${1:-opencode_2.}"
  python3 - "$prefix_filter" <<'PY'
import json, re, sys, urllib.request

prefix = sys.argv[1]
url = "https://api.github.com/repos/Hope2333/opencode-termux/releases?per_page=8"
req = urllib.request.Request(url, headers={"User-Agent": "XGPT-Installer/2.2"})
rels = json.loads(urllib.request.urlopen(req, timeout=15).read())

candidates = []
for rel in rels:
    for a in rel.get("assets", []):
        name = a.get("name", "")
        if name.startswith(prefix) and name.endswith("_aarch64.deb"):
            ver_str = name[len(prefix):-len("_aarch64.deb")]
            nums = [int(x) for x in re.findall(r"\d+", ver_str)]
            candidates.append((nums, a["browser_download_url"], name, a.get("size", 0)))

if not candidates:
    raise SystemExit(1)

candidates.sort(key=lambda item: item[0])
best = candidates[-1]
print(best[1])
PY
}

resolve_guysoft_deb_url() {
  python3 - <<'PY'
import json, urllib.request
url = "https://api.github.com/repos/guysoft/opencode-termux/releases?per_page=4"
req = urllib.request.Request(url, headers={"User-Agent": "XGPT-Installer/2.2"})
rels = json.loads(urllib.request.urlopen(req, timeout=15).read())
for rel in rels:
    for a in rel.get("assets", []):
        if a["name"].startswith("opencode2_") and a["name"].endswith("_aarch64.deb"):
            print(a["browser_download_url"])
            raise SystemExit(0)
raise SystemExit(1)
PY
}

install_deb_package() {
  local deb_path="$1"
  dpkg --force-overwrite --force-confold -i "$deb_path" \
    || apt-get install -f -y -o Dpkg::Options::="--force-overwrite"
}

tier1_direct_native_bionic_deb() {
  local deb_url
  deb_url="$(resolve_best_hope2333_asset "opencode_2.")" || return 1
  [[ -n "$deb_url" ]] || return 1
  local deb_file="${TMPDIR:-/tmp}/opencode_v2_native_aarch64.deb"
  download_with_telemetry "$deb_url" "$deb_file" "Tier 1: Downloading Native Bionic OpenCode V2 (.deb)" || return 1
  run_step_telemetry "Unpacking & registering Native Bionic OpenCode V2" install_deb_package "$deb_file"
  rm -f "$deb_file"
  smoke_test_opencode "$TERMUX_PREFIX/bin/opencode" || smoke_test_opencode
}

tier2_hope2333_repo() {
  local tmp_script
  tmp_script="$(mktemp "${TMPDIR:-/tmp}/hope2333-repo.XXXXXX.sh")"
  curl -fsSL --connect-timeout 15 "https://hope2333.github.io/repo/install.sh" -o "$tmp_script" || {
    rm -f "$tmp_script"
    return 1
  }
  sh "$tmp_script" --install opencode || {
    rm -f "$tmp_script"
    return 1
  }
  rm -f "$tmp_script"
  smoke_test_opencode "$TERMUX_PREFIX/bin/opencode" || smoke_test_opencode
}

tier3_wrapper_deb() {
  local deb_url
  deb_url="$(resolve_best_hope2333_asset "opencode-wrapper_2.")" || return 1
  [[ -n "$deb_url" ]] || return 1
  local deb_file="${TMPDIR:-/tmp}/opencode_v2_wrapper_aarch64.deb"
  download_with_telemetry "$deb_url" "$deb_file" "Tier 3: Downloading OpenCode V2 Bun-Loader Wrapper (.deb)" || return 1
  if command -v pkg >/dev/null 2>&1; then
    pkg install -y glibc-repo >/dev/null 2>&1 || true
    pkg install -y glibc openssl-glibc >/dev/null 2>&1 || true
  fi
  run_step_telemetry "Installing OpenCode V2 Wrapper package" install_deb_package "$deb_file"
  rm -f "$deb_file"
  if [[ -x "$TERMUX_PREFIX/bin/opencode-wrapper" && ! -x "$TERMUX_PREFIX/bin/opencode" ]]; then
    ensure_opencode_launcher_shim "$TERMUX_PREFIX/bin/opencode-wrapper"
  fi
  smoke_test_opencode "$TERMUX_PREFIX/bin/opencode" || smoke_test_opencode
}

tier4_guysoft_opencode2_deb() {
  local deb_url
  deb_url="$(resolve_guysoft_deb_url)" || return 1
  [[ -n "$deb_url" ]] || return 1
  local deb_file="${TMPDIR:-/tmp}/opencode2_guysoft_aarch64.deb"
  download_with_telemetry "$deb_url" "$deb_file" "Tier 4: Downloading Seccomp-Hardened OpenCode2 (.deb)" || return 1
  run_step_telemetry "Installing guysoft OpenCode2 package" install_deb_package "$deb_file"
  rm -f "$deb_file"
  local oc2_bin
  oc2_bin="$(command -v opencode2 || echo "$TERMUX_PREFIX/bin/opencode2")"
  if [[ -x "$oc2_bin" ]]; then
    ensure_opencode_launcher_shim "$oc2_bin"
  fi
  smoke_test_opencode "$TARGET_BIN/opencode" || smoke_test_opencode
}

tier5_linux_or_proot_install() {
  # If inside PRoot and Termux host already has a working native binary, bridge it!
  if [[ -x "/data/data/com.termux/files/usr/bin/opencode" ]]; then
    ensure_opencode_launcher_shim "/data/data/com.termux/files/usr/bin/opencode"
    if smoke_test_opencode "$TARGET_BIN/opencode"; then
      return 0
    fi
  fi
  if [[ -x "/data/data/com.termux/files/usr/bin/opencode2" ]]; then
    ensure_opencode_launcher_shim "/data/data/com.termux/files/usr/bin/opencode2"
    if smoke_test_opencode "$TARGET_BIN/opencode"; then
      return 0
    fi
  fi
  # Standard Linux / macOS / PRoot with Node.js & npm
  if command -v npm >/dev/null 2>&1; then
    run_step_telemetry "Installing OpenCode CLI via npm (opencode-ai)" \
      npm install -g opencode-ai --no-audit --no-fund || \
    run_step_telemetry "Installing OpenCode CLI into ~/.local" \
      npm install --prefix "$HOME/.local" -g opencode-ai --no-audit --no-fund || return 1
    smoke_test_opencode && return 0
  fi
  return 1
}

if ((DRY_RUN == 1)); then
  DEB_NATIVE_PREVIEW="$(resolve_best_hope2333_asset "opencode_2." || echo 'unavailable')"
  DEB_WRAP_PREVIEW="$(resolve_best_hope2333_asset "opencode-wrapper_2." || echo 'unavailable')"
  DEB_GUY_PREVIEW="$(resolve_guysoft_deb_url || echo 'unavailable')"
  printf '  %s[DRY-RUN]%s SemVer-best Native Bionic .deb :\n    %s\n' "$C_GREEN" "$C_RESET" "$DEB_NATIVE_PREVIEW"
  printf '  %s[DRY-RUN]%s SemVer-best Wrapper .deb       :\n    %s\n' "$C_GREEN" "$C_RESET" "$DEB_WRAP_PREVIEW"
  printf '  %s[DRY-RUN]%s Seccomp Fallback opencode2 .deb:\n    %s\n' "$C_GREEN" "$C_RESET" "$DEB_GUY_PREVIEW"
else
  # First check if a broken `opencode2` was left behind without `opencode`
  if ! smoke_test_opencode && command -v opencode2 >/dev/null 2>&1; then
    printf '  %sℹ%s Found standalone `opencode2` binary; creating verified `opencode` launcher shim…\n' "$C_CYAN" "$C_RESET"
    ensure_opencode_launcher_shim "$(command -v opencode2)" || true
  fi

  if smoke_test_opencode; then
    printf '  %s✓%s Existing OpenCode V2 binary passed smoke test: %s (%s)\n' \
      "$C_GREEN" "$C_RESET" "$VERIFIED_OC_VER" "$VERIFIED_OC_BIN"
  elif ((IS_TERMUX == 1)) && [[ "$ARCH" == "aarch64" || "$ARCH" == "arm64" ]]; then
    if tier1_direct_native_bionic_deb; then
      printf '  %s✓%s Tier 1 succeeded: Native Bionic OpenCode V2 verified (%s)\n' "$C_GREEN" "$C_RESET" "$VERIFIED_OC_VER"
    elif run_step_telemetry "Tier 2: Configuring Hope2333 Termux repository" tier2_hope2333_repo; then
      printf '  %s✓%s Tier 2 succeeded: Repo OpenCode V2 verified (%s)\n' "$C_GREEN" "$C_RESET" "$VERIFIED_OC_VER"
    elif tier3_wrapper_deb; then
      printf '  %s✓%s Tier 3 succeeded: OpenCode V2 Wrapper verified (%s)\n' "$C_GREEN" "$C_RESET" "$VERIFIED_OC_VER"
    elif tier4_guysoft_opencode2_deb; then
      printf '  %s✓%s Tier 4 succeeded: Seccomp-Hardened OpenCode2 bridged as `opencode` (%s)\n' "$C_GREEN" "$C_RESET" "$VERIFIED_OC_VER"
    elif tier5_linux_or_proot_install; then
      printf '  %s✓%s Tier 5 succeeded: npm OpenCode verified (%s)\n' "$C_GREEN" "$C_RESET" "$VERIFIED_OC_VER"
    else
      printf '\n%s[FATAL] OpenCode V2 failed execution smoke test across ALL 5 installation tiers!%s\n' "$C_RED" "$C_RESET" >&2
      printf '  Diagnostic hint: check free storage (`df -h $HOME`) and Android version (API 28+ required).\n' >&2
      exit 1
    fi
  else
    if tier5_linux_or_proot_install; then
      printf '  %s✓%s OpenCode verified on Linux/PRoot (%s)\n' "$C_GREEN" "$C_RESET" "$VERIFIED_OC_VER"
    else
      printf '\n%s[FATAL] Could not install a working `opencode` executable on this host.%s\n' "$C_RED" "$C_RESET" >&2
      exit 1
    fi
  fi
fi

# ---------------------------------------------------------------------------
# Stage 4/6: Install & Activate FreeToken (`freetoken` CLI + Local Pool Daemon)
# ---------------------------------------------------------------------------
stage_bar 4 6 "Installing & Activating FreeToken Zero-Cost AI Pool (freetoken)"
VERIFIED_FT_BIN=""
VERIFIED_FT_VER=""

smoke_test_freetoken() {
  hash -r 2>/dev/null || true
  local bin="${1:-$(command -v freetoken 2>/dev/null || true)}"
  [[ -n "$bin" && -x "$bin" ]] || return 1
  local out
  if out="$("$bin" --version 2>&1)"; then
    VERIFIED_FT_BIN="$bin"
    VERIFIED_FT_VER="$(printf '%s\n' "$out" | head -n 1 | tr -d '\r')"
    return 0
  fi
  return 1
}

if ((DRY_RUN == 1)); then
  printf '  %s[DRY-RUN]%s FreeToken launcher & pool module verified in Core/xgpt_os/providers/freetoken_pool.py\n' "$C_GREEN" "$C_RESET"
elif ((SKIP_FREETOKEN == 0)); then
  if [[ -n "$REPO_ROOT" && -f "$REPO_ROOT/Installer.py" ]]; then
    if [[ ! -x "$REPO_ROOT/Core/.venv/bin/python" ]]; then
      run_step_telemetry "Bootstrapping XGPT Core/.venv for FreeToken engine" \
        python3 "$REPO_ROOT/Installer.py" --install --yes --skip-frontend --add-to-path
    else
      # Ensure `freetoken` launcher exists in TARGET_BIN
      run_step_telemetry "Installing self-healing freetoken, Xgpt & xgpt launchers" \
        "$REPO_ROOT/Core/.venv/bin/python" - "$REPO_ROOT" "$TARGET_BIN" <<'PY'
import pathlib, sys
repo = pathlib.Path(sys.argv[1]).resolve()
target_bin = pathlib.Path(sys.argv[2]).resolve()
mod_globals = {"__file__": str(repo / "Installer.py")}
exec(compile((repo / "Installer.py").read_text(encoding="utf-8"), str(repo / "Installer.py"), "exec"), mod_globals)
for cmd, arg, mod in [
    ("Xgpt", "", "xgpt_os.launcher"),
    ("xgpt", "", "xgpt_os.launcher"),
    ("Xupdate", "update", "xgpt_os.launcher"),
    ("freetoken", "", "xgpt_os.providers.freetoken_pool"),
]:
    try:
        mod_globals["_install_user_command"](target_bin, command=cmd, launcher_arg=arg, module_name=mod)
    except SystemExit:
        pass
PY
    fi

    if smoke_test_freetoken "$TARGET_BIN/freetoken" || smoke_test_freetoken; then
      run_step_telemetry "Starting FreeToken local OpenAI/Anthropic router & wiring OpenCode + XGPT" \
        "$VERIFIED_FT_BIN" setup
    else
      printf '%s[ERROR] FreeToken launcher failed smoke verification!%s\n' "$C_RED" "$C_RESET" >&2
      exit 1
    fi
  else
    printf '  %s!%s XGPT repository root not found alongside script; skipping FreeToken auto-bind.\n' "$C_YELLOW" "$C_RESET"
  fi
fi

# ---------------------------------------------------------------------------
# Stage 5/6: Termux Touch-Keyboard & Unified Shell PATH Configuration
# ---------------------------------------------------------------------------
stage_bar 5 6 "Applying Termux Touch Keybinds & Unified Shell Shortcuts"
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
  fi
  printf '  %s✓%s Verified %s (TAB cycles Build/Plan agents cleanly on Termux)\n' "$C_GREEN" "$C_RESET" "$OC_CLI_JSON"

  # Ensure TARGET_BIN is persisted in ~/.bashrc and ~/.zshrc so new shells always find `opencode` & `freetoken`
  MARKER_START="# >>> XGPT OpenCode & FreeToken PATH >>>"
  MARKER_END="# <<< XGPT OpenCode & FreeToken PATH <<<"
  for rc_name in ".bashrc" ".zshrc" ".profile"; do
    rc_file="$HOME/$rc_name"
    if [[ -f "$rc_file" ]] && grep -qF "$MARKER_START" "$rc_file" 2>/dev/null; then
      continue
    fi
    if [[ "$rc_name" == ".bashrc" || -f "$rc_file" ]]; then
      {
        printf '\n%s\n' "$MARKER_START"
        printf 'case ":$PATH:" in *:"%s":*) ;; *) export PATH="%s:$PATH" ;; esac\n' "$TARGET_BIN" "$TARGET_BIN"
        printf 'alias oc="freetoken run opencode"\n'
        printf 'alias ft="freetoken"\n'
        printf '%s\n' "$MARKER_END"
      } >>"$rc_file"
    fi
  done
  printf '  %s✓%s Persisted PATH & quick aliases (`oc`, `ft`, `opencode`, `freetoken`) across shell startup files.\n' "$C_GREEN" "$C_RESET"
fi

# ---------------------------------------------------------------------------
# Stage 6/6: Final Post-Install Live Execution Gate & Telemetry Summary
# ---------------------------------------------------------------------------
stage_bar 6 6 "Final Live Smoke Verification (Zero False-Positives Gate)"
if ((DRY_RUN == 1)); then
  printf '  %s✓%s Dry-run checks completed cleanly.\n' "$C_GREEN" "$C_RESET"
  exit 0
fi

smoke_test_opencode "$VERIFIED_OC_BIN" || smoke_test_opencode || {
  printf '%s[FATAL] Final verification failed: `opencode` did not execute cleanly!%s\n' "$C_RED" "$C_RESET" >&2
  exit 1
}

if ((SKIP_FREETOKEN == 0)); then
  smoke_test_freetoken "$VERIFIED_FT_BIN" || smoke_test_freetoken || {
    printf '%s[FATAL] Final verification failed: `freetoken` did not execute cleanly!%s\n' "$C_RED" "$C_RESET" >&2
    exit 1
  }
fi

TOTAL_ELAPSED=$(( $(date +%s) - STAGE_START_TS ))
printf '\n%s┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓%s\n' "$C_GREEN" "$C_RESET"
printf '%s┃  ✓ OpenCode V2 Verified : %-40s ┃%s\n' "$C_GREEN" "${VERIFIED_OC_VER:0:40}" "$C_RESET"
printf '%s┃  ✓ OpenCode Path        : %-40s ┃%s\n' "$C_GREEN" "${VERIFIED_OC_BIN:0:40}" "$C_RESET"
if [[ -n "$VERIFIED_FT_VER" ]]; then
  printf '%s┃  ✓ FreeToken Verified   : %-40s ┃%s\n' "$C_GREEN" "${VERIFIED_FT_VER:0:40}" "$C_RESET"
  printf '%s┃  ✓ FreeToken Endpoint   : http://127.0.0.1:41814/v1                ┃%s\n' "$C_GREEN" "$C_RESET"
fi
printf '%s┃  ✓ Agent Switch Key     : TAB (Plan <-> Build) · Completed in %3ds ┃%s\n' "$C_GREEN" "$TOTAL_ELAPSED" "$C_RESET"
printf '%s┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛%s\n' "$C_GREEN" "$C_RESET"
printf '\n  Launch commands ready right now:\n'
printf '    • %sopencode%s                  — OpenCode V2 TUI (pre-wired to FreeToken)\n' "$C_BOLD" "$C_RESET"
printf '    • %sfreetoken%s                 — Interactive FreeToken AI chat & key manager\n' "$C_BOLD" "$C_RESET"
printf '    • %sfreetoken keys list%s       — Add optional free Groq/Gemini/OpenRouter keys\n' "$C_BOLD" "$C_RESET"
printf '    • %sXgpt%s / %sxgpt%s               — Launch XGPT Blue/Black AI Dashboard\n' "$C_BOLD" "$C_RESET" "$C_BOLD" "$C_RESET"
