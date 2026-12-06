#!/bin/bash
set -Eeuo pipefail

# Setup Script Bootstrap
# Download and run with:
# ```bash
# wget https://raw.githubusercontent.com/artofthesmart/dotfiles-bootstrap/main/bootstrap.sh -O bootstrap.sh
# chmod +x bootstrap.sh
# ./bootstrap.sh
# ```
#
# Unattended use (e.g. a container build):
#   bash ./bootstrap.sh --noninteractive [--profile container] [--components zsh,uv,gh]
# Every other option is passed to setup.py; run with --help for details.
# Legacy variables still work: BOOTSTRAP_AUTO=1 skips the tty/sudo-prompt
# guards below, and SETUP_NONINTERACTIVE=1 makes setup.py use its defaults.

usage() {
    cat <<'EOF'
Usage: bootstrap.sh [options]

  --noninteractive       Never prompt. sudo must not need a password.
  --profile NAME         standalone (default) or container. Containers keep
                         their default shell and skip host upgrades, services,
                         firewall, and GUI components.
  --components IDS       Comma-separated component IDs (or 'default').
  --report PATH          Where setup.py writes its JSON report.
  --ref REV              Download setup.py from this commit, tag, or branch
                         instead of the latest main commit.
  --list-components      List component IDs and exit.
  --target-user NAME     Existing account receiving user tools/configuration.
  --target-home PATH     Existing home owned by that account.
  --allow-host-upgrade   Explicitly permit standalone host upgrades.
  --change-shell         Change the target account's default shell.
  --legacy-host-components  Include legacy services/networking components.
  -h, --help             Show this help.

Setup continues past a failed component, prints a report, and exits nonzero
if any component failed.
EOF
}

# Strict boolean parsing: an unexpected value is an error, never "on".
truthy() {
    case "$(printf '%s' "$2" | tr '[:upper:]' '[:lower:]')" in
        1|true|yes|on) return 0 ;;
        ''|0|false|no|off) return 1 ;;
        *) echo "ERROR: $1 must be 1/true/yes/on or 0/false/no/off; got '$2'." >&2; exit 2 ;;
    esac
}

AUTO=0
NONINTERACTIVE=0
PROFILE=standalone
REF=""
SETUP_ARGS=()
REPORT=""
while [ $# -gt 0 ]; do
    case "$1" in
        -h|--help) usage; exit 0 ;;
        --noninteractive) AUTO=1; NONINTERACTIVE=1; SETUP_ARGS+=("$1") ;;
        --profile|--ref|--components|--report|--target-user|--target-home|--command-timeout)
            [ $# -ge 2 ] || { echo "ERROR: $1 needs a value." >&2; exit 2; }
            if [ "$1" = --ref ]; then
                REF=$2
            else
                [ "$1" != --profile ] || PROFILE=$2
                [ "$1" != --report ] || REPORT=$2
                SETUP_ARGS+=("$1" "$2")
            fi
            shift ;;
        --profile=*) PROFILE=${1#*=}; SETUP_ARGS+=("$1") ;;
        --ref=*) REF=${1#*=} ;;
        --allow-host-upgrade|--change-shell|--legacy-host-components|--list-components) SETUP_ARGS+=("$1") ;;
        --report=*) REPORT=${1#*=}; SETUP_ARGS+=("$1") ;;
        --components=*|--target-user=*|--target-home=*|--command-timeout=*) SETUP_ARGS+=("$1") ;;
        *) echo "ERROR: Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done
case "$PROFILE" in
    standalone|container) ;;
    *) echo "ERROR: --profile must be standalone or container; got '$PROFILE'." >&2; exit 2 ;;
esac
if [ -n "$REF" ] && [[ ! "$REF" =~ ^[A-Za-z0-9._/-]+$ ]]; then
    echo "ERROR: --ref may only contain letters, digits, '.', '_', '/', and '-'." >&2
    exit 2
fi
if truthy BOOTSTRAP_AUTO "${BOOTSTRAP_AUTO:-}"; then AUTO=1; fi
if truthy SETUP_NONINTERACTIVE "${SETUP_NONINTERACTIVE:-}"; then NONINTERACTIVE=1; fi

bootstrap_failure() {
    status=$1
    trap - ERR
    printf '\nSetup report\n  failed: bootstrap prerequisites (exit %s); components were not started.\n' "$status" >&2
    if command -v python3 >/dev/null 2>&1; then
        python3 - "${REPORT:-${XDG_STATE_HOME:-$HOME/.local/state}/dotfiles-bootstrap/report.json}" "$status" <<'PY' || true
import json, os, sys, tempfile
from pathlib import Path
path = Path(sys.argv[1])
try:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".bootstrap-report-", dir=path.parent)
    with os.fdopen(fd, "w") as file:
        json.dump({"schema_version": 1, "status": "failed", "phase": "bootstrap",
                   "message": "Bootstrap prerequisites failed", "exit_code": int(sys.argv[2]),
                   "components": []}, file, indent=2)
    os.replace(temporary, path)
    print("Report saved to " + str(path), file=sys.stderr)
except OSError as error:
    print("Could not save bootstrap report: " + str(error), file=sys.stderr)
PY
    else
        echo "JSON report unavailable: Python is not installed." >&2
    fi
    exit "$status"
}
trap 'bootstrap_failure "$?"' ERR

# Root (common in containers) needs no sudo; unattended runs never wait for a password.
as_root() {
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    elif [ "$NONINTERACTIVE" = 1 ]; then
        sudo -n "$@"
    else
        sudo "$@"
    fi
}
apt_get() {
    if [ "$NONINTERACTIVE" = 1 ]; then
        as_root env DEBIAN_FRONTEND=noninteractive apt-get "$@"
    else
        as_root apt-get "$@"
    fi
}

# Prevent piping to bash, unless explicitly running unattended
if [ ! -t 0 ] && [ "$AUTO" != 1 ]; then
    echo "ERROR: This script must be downloaded and run directly, not piped to bash."
    echo "Please run: wget <URL> -O bootstrap.sh && chmod +x bootstrap.sh && ./bootstrap.sh"
    echo "For unattended use, run: bash ./bootstrap.sh --noninteractive"
    exit 1
fi

echo "--- Bootstrapping shell-setup ---"

case "$(uname -s)" in
    Darwin)
        if ! command -v brew >/dev/null 2>&1; then
            echo "ERROR: Homebrew is required for macOS. Install it from https://brew.sh, then rerun this script."
            bootstrap_failure 1
        fi
        brew update
        brew install git python
        ;;
    Linux)
        if ! command -v apt-get >/dev/null 2>&1; then
            echo "ERROR: Linux setup requires an Ubuntu/Debian host with apt-get."
            bootstrap_failure 1
        fi
        if [ "$(id -u)" -ne 0 ]; then
            if ! command -v sudo >/dev/null 2>&1; then
                echo "ERROR: You are not root and sudo is not installed. Please run as root."
                bootstrap_failure 1
            fi
            if [ "$AUTO" != 1 ]; then
                sudo -v
            fi
        fi
        echo "Installing base dependencies..."
        apt_get update -y
        apt_get install -y curl python3 python3-pip python3-venv git
        ;;
    *)
        echo "ERROR: Supported systems are macOS and Ubuntu/Debian Linux (including WSL)."
        bootstrap_failure 1
        ;;
esac

# User tools (including zsh and uv) belong to the component runner so their
# failures appear in its report and root cannot install them for the wrong user.

# A repository checkout runs its own setup.py. A downloaded bootstrap.sh always
# fetches setup.py fresh from GitHub into a temporary directory; nothing is reused.
REPO="artofthesmart/dotfiles-bootstrap"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$SCRIPT_DIR/setup.py" ] && git -C "$SCRIPT_DIR" ls-files --error-unmatch -- bootstrap.sh setup.py >/dev/null 2>&1; then
    cd "$SCRIPT_DIR"
    SETUP_SCRIPT="setup.py"
    [ -z "$REF" ] || echo "WARNING: Ignoring --ref; this checkout runs its own setup.py."
    DOTFILES_BOOTSTRAP_REVISION="$(git rev-parse --verify HEAD 2>/dev/null || true)"
else
    if [ -n "$REF" ] && [[ ! "$REF" =~ ^[0-9a-f]{40}$ ]]; then
        REF="$(curl -fsSL --proto '=https' --proto-redir '=https' -H "Accept: application/vnd.github.sha" \
            "https://api.github.com/repos/$REPO/commits/$REF")"
        [[ "$REF" =~ ^[0-9a-f]{40}$ ]] || { echo "ERROR: Could not resolve --ref to a commit." >&2; exit 1; }
    elif [ -z "$REF" ]; then
        # Pin to main's current commit; raw.githubusercontent.com can serve a stale
        # copy of a branch URL for several minutes after a merge.
        REF="$(curl -fsSL --proto '=https' --proto-redir '=https' -H "Accept: application/vnd.github.sha" "https://api.github.com/repos/$REPO/commits/main" || true)"
        if [[ ! "$REF" =~ ^[0-9a-f]{40}$ ]]; then
            echo "WARNING: Could not resolve the latest commit; downloading from the main branch."
            REF="main"
        fi
    fi
    DOTFILES_BOOTSTRAP_REVISION="$REF"
    SETUP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/dotfiles-bootstrap.XXXXXXXX")"
    trap 'rm -rf "$SETUP_DIR"' EXIT
    SETUP_SCRIPT="$SETUP_DIR/setup.py"
    echo "Downloading latest setup.py ($REF)..."
    curl -fsSL --proto '=https' --proto-redir '=https' -H "Cache-Control: no-cache" "https://raw.githubusercontent.com/$REPO/$REF/setup.py" -o "$SETUP_SCRIPT"
fi

# Provision dependencies separately so a setup failure never retries the installer.
SETUP_VENV="${XDG_CACHE_HOME:-$HOME/.cache}/dotfiles-bootstrap/venv"
if [ "$(id -u)" -eq 0 ]; then
    # Never execute an interpreter from a cache writable by the target account.
    if [ -z "${SETUP_DIR:-}" ]; then
        SETUP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/dotfiles-bootstrap.XXXXXXXX")"
        trap 'rm -rf "$SETUP_DIR"' EXIT
    fi
    SETUP_VENV="$SETUP_DIR/venv"
fi
echo "Preparing isolated setup environment..."
python3 -m venv "$SETUP_VENV"
SETUP_PYTHON="$SETUP_VENV/bin/python"
DEPS=(rich==13.9.4 questionary==2.1.1 markdown-it-py==3.0.0 mdurl==0.1.2 pygments==2.19.2 prompt-toolkit==3.0.52 wcwidth==0.2.14 typing-extensions==4.16.0)
if ! command -v uv >/dev/null 2>&1 || ! uv pip install --python "$SETUP_PYTHON" "${DEPS[@]}"; then
    echo "WARNING: uv could not install setup dependencies. Retrying with Python pip in the same virtual environment."
    if ! "$SETUP_PYTHON" -m pip install "${DEPS[@]}"; then
        echo "ERROR: Both uv and pip failed to install setup dependencies; the setup wizard has not run."
        echo "Check access to https://pypi.org and https://files.pythonhosted.org, plus any VPN, proxy, or certificate configuration."
        echo "Rerun bootstrap.sh after fixing connectivity. No global Python packages were installed."
        bootstrap_failure 1
    fi
fi

echo "Launching modern hybrid setup..."
# Not exec'd, so the EXIT trap can remove the downloaded setup.py afterwards.
export DOTFILES_BOOTSTRAP_REVISION
trap - ERR
"$SETUP_PYTHON" "$SETUP_SCRIPT" ${SETUP_ARGS[@]+"${SETUP_ARGS[@]}"}
