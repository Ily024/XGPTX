#!/usr/bin/env bash
set -Eeuo pipefail

readonly REPO_SSH="git@github.com:ilya024as/XGPT.git"
readonly REPO_HTTPS="https://github.com/ilya024as/XGPT.git"
DEST="${XGPT_HOME:-$HOME/XGPT}"
INSTALL_SYSTEM_DEPS=0
AUTHORIZE_PROJECT_INSTALL=0
ADD_TO_PATH=0
CLONE_METHOD="ssh"

is_termux() {
  [[ -n "${TERMUX_VERSION:-}" || -d "/data/data/com.termux" || "${PREFIX:-}" =~ /com.termux ]]
}

detect_package_manager() {
  if is_termux; then
    printf 'pkg'
  elif command -v apt-get >/dev/null 2>&1; then
    printf 'apt-get'
  else
    printf 'unknown'
  fi
}

detect_shell_startup_file() {
  local shell_name
  shell_name="$(basename "${SHELL:-/bin/sh}")"
  case "$shell_name" in
    zsh)  printf '%s' "$HOME/.zshrc" ;;
    bash) printf '%s' "$HOME/.bashrc" ;;
    *)    printf '%s' "$HOME/.profile" ;;
  esac
}

usage() {
  cat <<'EOF'
Usage: bootstrap-ubuntu.sh [options]

Safely clone/update XGPT in ~/XGPT, install its private project dependencies,
and start the local dashboard. An unrelated existing directory is preserved;
local changes in an existing checkout are never overwritten.

Options:
  --system-deps   Explicitly authorize package manager (apt-get on Ubuntu,
                  pkg on Termux) to install missing system tools.
  --yes           Explicitly authorize Python/npm dependencies in Core/.venv
                  and Core/node_modules. Does not authorize PATH edits.
  --add-to-path   Explicitly allow adding the per-user Xgpt command directory
                  to shell startup files.
  -h, --help      Show this help.

Set XGPT_HOME to choose a different checkout location.
EOF
}

fail() {
  printf 'XGPT bootstrap: %s\n' "$1" >&2
  exit 1
}

confirm() {
  local prompt="$1" reply
  if [[ ! -r /dev/tty || ! -w /dev/tty ]]; then
    return 1
  fi
  if ! IFS= read -r -p "$prompt [y/N] " reply </dev/tty; then
    return 1
  fi
  [[ "${reply,,}" == "y" || "${reply,,}" == "yes" ]]
}

parse_args() {
  while (($#)); do
    case "$1" in
      --system-deps) INSTALL_SYSTEM_DEPS=1 ;;
      --yes) AUTHORIZE_PROJECT_INSTALL=1 ;;
      --add-to-path) ADD_TO_PATH=1 ;;
      -h|--help) usage; exit 0 ;;
      *) usage >&2; fail "unknown option: $1" ;;
    esac
    shift
  done
}

pkg_run() {
  local pkg_manager
  pkg_manager="$(detect_package_manager)"
  case "$pkg_manager" in
    pkg)
      printf 'Using Termux pkg to install missing system packages…\n'
      pkg install -y "$@"
      ;;
    apt-get)
      local -a privilege=()
      if [[ "$(id -u)" -ne 0 ]]; then
        command -v sudo >/dev/null 2>&1 \
          || fail "apt-get needs root; sudo is unavailable. No system packages were installed"
        privilege=(sudo)
      fi
      "${privilege[@]}" apt-get "$@"
      ;;
    *)
      fail "No supported package manager found (apt-get or pkg). Install prerequisites manually."
      ;;
  esac
}

network_reachable() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsS --max-time 10 "https://github.com" >/dev/null 2>&1
  elif command -v wget >/dev/null 2>&1; then
    wget -q --timeout=10 -O /dev/null "https://github.com" 2>/dev/null
  else
    return 1
  fi
}

ssh_access_available() {
  [[ -f "$HOME/.ssh/id_ed25519" || -f "$HOME/.ssh/id_rsa" ]] \
    && git ls-remote "$REPO_SSH" HEAD >/dev/null 2>&1
}

configure_git_credential_store() {
  git config --global credential.helper store 2>/dev/null || true
}

prompt_github_credentials() {
  printf '\nGitHub needs authentication for HTTPS clone.\n'
  printf 'Create a Personal Access Token at: https://github.com/settings/tokens\n'
  printf 'Select repo scope, copy the token (starts with ghp_), then paste below.\n\n'
  IFS= read -r -p 'GitHub username: ' GIT_USER </dev/tty || true
  IFS= read -r -s -p 'Personal Access Token (ghp_...): ' GIT_TOKEN </dev/tty || true
  printf '\n'
  if [[ -z "${GIT_USER:-}" || -z "${GIT_TOKEN:-}" ]]; then
    fail 'GitHub username and token are required for HTTPS clone.'
  fi
  git config --global credential.helper store 2>/dev/null || true
  printf '%s\n%s\n' "$GIT_USER" "$GIT_TOKEN" \
    | git credential approve 2>/dev/null \
    || printf 'https://%s:%s@github.com\n' "$GIT_USER" "$GIT_TOKEN" \
       >> "$HOME/.git-credentials" 2>/dev/null || true
  chmod 600 "$HOME/.git-credentials" 2>/dev/null || true
}

clone_repository() {
  local method="$1"
  local url
  if [[ "$method" == "ssh" ]]; then
    url="$REPO_SSH"
  else
    url="$REPO_HTTPS"
  fi

  printf 'Cloning XGPT from %s into %s…\n' "$url" "$DEST"
  git clone --depth 1 --branch main "$url" "$DEST"
}

update_or_clone_repository() {
  local origin branch status

  if [[ -d "$DEST" ]] && git -C "$DEST" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    origin="$(git -C "$DEST" remote get-url origin 2>/dev/null || true)"
    case "${origin,,}" in
      git@github.com:ilya024as/xgpt.git|https://github.com/ilya024as/xgpt.git|https://github.com/ilya024as/xgpt)
        ;;
      *)
        fail "${DEST} is a Git repository for a different remote; it was left untouched"
        ;;
    esac
    status="$(git -C "$DEST" status --porcelain)"
    [[ -z "$status" ]] || fail "${DEST} has local changes; commit or back them up before updating"
    branch="$(git -C "$DEST" branch --show-current)"
    [[ "$branch" == "main" ]] || fail \
      "${DEST} is on '${branch:-detached}', not main; it was left untouched"
    printf 'Updating the existing XGPT checkout with a fast-forward only…\n'
    git -C "$DEST" pull --ff-only origin main
    return
  fi

  if [[ -e "$DEST" || -L "$DEST" ]]; then
    fail "${DEST} exists and is not XGPT; left untouched. Set XGPT_HOME to a new path"
  fi

  mkdir -p -- "$(dirname "$DEST")"

  if [[ "$CLONE_METHOD" == "ssh" ]]; then
    if ! ssh_access_available; then
      printf 'SSH key not found or SSH access failed.\n' >&2
      if is_termux || confirm 'Use HTTPS clone with stored credentials?'; then
        CLONE_METHOD="https"
      else
        fail 'SSH access is required. Set up GitHub SSH key, then retry.'
      fi
    fi
  fi

  if [[ "$CLONE_METHOD" == "https" ]]; then
    if ! network_reachable; then
      fail 'Cannot reach github.com. Check your internet connection, then retry.'
    fi
    configure_git_credential_store
    if ! git ls-remote "$REPO_HTTPS" HEAD >/dev/null 2>&1; then
      prompt_github_credentials
    fi
    clone_repository "https"
  else
    clone_repository "ssh"
  fi
}

ensure_system_tools() {
  local -a missing=()
  local pkg_manager
  pkg_manager="$(detect_package_manager)"
  command -v git >/dev/null 2>&1 || missing+=(git)
  if ! python_is_supported; then
    missing+=("Python 3.11+")
  elif ! python_venv_is_supported; then
    missing+=(python3-venv)
  fi
  command -v npm >/dev/null 2>&1 || missing+=(npm)
  node_is_supported || missing+=("Node.js 22.12+")
  ((${#missing[@]} == 0)) && return 0

  printf 'Missing or unsupported prerequisites: %s\n' "${missing[*]}" >&2

  if [[ "$pkg_manager" == "pkg" ]]; then
    printf 'Termux detected. Install missing packages with:\n'
    printf '  pkg install git python nodejs\n\n'
    fail "Termux prerequisites missing; run the pkg command above, then retry."
  fi

  command -v apt-get >/dev/null 2>&1 \
    || fail "No supported package manager found (apt-get or pkg). Install prerequisites manually."
  if ((INSTALL_SYSTEM_DEPS == 0)); then
    confirm "Install git, Python, Node.js and npm via apt-get? This may use sudo" \
      || fail "No system packages were installed; install prerequisites manually or \
        retry with --system-deps"
  fi

  printf 'Installing the requested system packages…\n'
  pkg_run update
  pkg_run install -y git python3 python3-venv nodejs npm

  command -v git >/dev/null 2>&1 || fail "git is still unavailable after package install"
  command -v npm >/dev/null 2>&1 || fail "npm is still unavailable after package install"
  python_is_supported || fail "Python 3.11+ is required; the installed Python version is too old"
  python_venv_is_supported || fail "Python venv support is missing; install python3-venv and retry"
  node_is_supported || fail "Node.js 22.12+ is required; install a supported release and retry"
}

python_is_supported() {
  command -v python3 >/dev/null 2>&1 || return 1
  python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
    >/dev/null 2>&1
}

python_venv_is_supported() {
  python_is_supported || return 1
  python3 -c '
import subprocess
import tempfile
with tempfile.TemporaryDirectory(prefix="xgpt-venv-check-") as directory:
    subprocess.run(
        ["python3", "-m", "venv", f"{directory}/check"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
' >/dev/null 2>&1
}

node_is_supported() {
  command -v node >/dev/null 2>&1 || return 1
  node -e '
const [major, minor] = process.versions.node.split(".").map(Number);
process.exit(major > 22 || (major === 22 && minor >= 12) ? 0 : 1);
' >/dev/null 2>&1
}

user_command_directory() {
  if [[ -n "${PREFIX:-}" && -d "$PREFIX/bin" && -w "$PREFIX/bin" ]]; then
    printf '%s' "$PREFIX/bin"
  else
    printf '%s' "$HOME/.local/bin"
  fi
}

path_contains() {
  local wanted="$1" entry
  local -a entries=()
  IFS=':' read -r -a entries <<<"${PATH:-}"
  for entry in "${entries[@]}"; do
    [[ -n "$entry" && "$entry" == "$wanted" ]] && return 0
  done
  return 1
}

confirm_path_setup_if_needed() {
  local command_bin="$1"
  ((ADD_TO_PATH == 1)) && return 0
  path_contains "$command_bin" && return 0
  if confirm \
    "Add $command_bin to shell startup files so Xgpt works in new terminals?"; then
    ADD_TO_PATH=1
  fi
}

main() {
  parse_args "$@"

  if is_termux; then
    printf 'Termux environment detected.\n'
  else
    printf 'Ubuntu/Andronix environment detected.\n'
  fi

  if [[ -z "${XGPT_HOME:-}" ]]; then
    local script_dir
    script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
    if [[ -f "$script_dir/../../Installer.py" ]]; then
      DEST="$(cd "$script_dir/../.." && pwd)"
    elif [[ -f "$PWD/Installer.py" ]]; then
      DEST="$(pwd)"
    elif [[ -f "$PWD/../Installer.py" ]]; then
      DEST="$(cd "$PWD/.." && pwd)"
    fi
  fi

  ensure_system_tools
  local command_bin
  command_bin="$(user_command_directory)"
  confirm_path_setup_if_needed "$command_bin"
  update_or_clone_repository

  [[ -f "$DEST/Installer.py" ]] || fail "the checkout does not contain Installer.py"
  cd "$DEST"
  python3 Installer.py --check

  local -a installer_args=(--install)
  ((AUTHORIZE_PROJECT_INSTALL == 1)) && installer_args+=(--yes)
  ((ADD_TO_PATH == 1)) && installer_args+=(--add-to-path)
  python3 Installer.py "${installer_args[@]}"

  [[ -x "$command_bin/Xgpt" ]] || fail "launcher was not created at $command_bin/Xgpt"
  local path_persisted=0
  if ((ADD_TO_PATH == 1)) || path_contains "$command_bin"; then
    path_persisted=1
  fi
  export PATH="$command_bin:$PATH"
  hash -r 2>/dev/null || true
  if ((path_persisted == 1)); then
    printf '\nTo start the dashboard in a future terminal, type: Xgpt\n'
  else
    printf '\nLauncher installed at %s/Xgpt. To use Xgpt in this terminal:\n' \
      "$command_bin"
    printf '  export PATH=%q:"$PATH"\n' "$command_bin"
  fi
  printf 'Starting the XGPT dashboard. Press Ctrl+C here to stop it.\n'
  "$command_bin/Xgpt"
}

main "$@"
