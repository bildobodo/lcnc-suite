#!/usr/bin/env bash
set -euo pipefail

# ============================================================
# lcnc-suite installer
#
# Checks for missing system dependencies, offers to install them
# via apt, then clones the repo (if needed), sets up the Python
# venv and Node.js packages, builds the frontend and installs three
# simulation examples into ~/linuxcnc/configs/lcnc_suite_sim/ so you can
# boot LinuxCNC right away.
#
# Usage:
#   # From a fresh machine (no clone yet) — one-line bootstrap:
#   wget -O install.sh https://raw.githubusercontent.com/bildobodo/lcnc-suite/main/install.sh && bash install.sh
#
#   # Or inside an existing clone:
#   ./install.sh [--yes] [--no-root] [target-dir]
#   # target-dir: default the current dir if a clone, else ~/lcnc-suite
#
# Options:
#   --yes      install missing system packages without asking (no terminal
#              needed). Without it and without a terminal the script stops
#              instead of waiting for an answer nobody can give.
#   --no-root  never call sudo: missing system packages stop the script; the
#              two realtime components are COMPILED (proving they build
#              against the installed LinuxCNC) but not installed — the
#              system's modules stay, and the script says so. The merge
#              gate's install probe runs `--yes --no-root` (2026-11-07).
#
# The script uses sudo for system packages and the realtime components.
# ============================================================

# Run as the normal user; packages and the realtime component use sudo.
if [[ "$EUID" -eq 0 ]]; then
  echo "ERROR: Do not run this script as root or with sudo."
  echo "       Run as your normal user:  ./install.sh"
  echo "       The script will call sudo internally when needed."
  exit 1
fi

ASSUME_YES=0
NO_ROOT=0
POSITIONAL=()
for arg in "$@"; do
  case "$arg" in
    -y|--yes)  ASSUME_YES=1 ;;
    --no-root) NO_ROOT=1 ;;
    -h|--help) sed -n '/^# lcnc-suite installer/,/^# =====/p' "$0" | sed '$d'; exit 0 ;;
    -*)        echo "ERROR: unknown option $arg (see --help)" >&2; exit 2 ;;
    *)         POSITIONAL+=("$arg") ;;
  esac
done

NODE_MAJOR_MIN=18
PY_MINOR_MIN=9
REPO_URL="https://github.com/bildobodo/lcnc-suite.git"
SIM_CONFIG_DIR="$HOME/linuxcnc/configs/lcnc_suite_sim"

# Resolve TARGET_DIR:
#   1. If running from inside an existing clone, use it.
#   2. Else use the first positional arg, defaulting to ~/lcnc-suite.
# If TARGET_DIR is not yet a clone, step 3 will git-clone into it.
if [[ -f "$(pwd)/restart.sh" && -d "$(pwd)/lcnc-gateway" ]]; then
  TARGET_DIR="$(pwd)"
else
  TARGET_DIR="${POSITIONAL[0]:-$HOME/lcnc-suite}"
fi

# -- Colors --
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BOLD='\033[1m'
NC='\033[0m'

ok()   { echo -e "  ${GREEN}✓${NC} $*"; }
fail() { echo -e "  ${RED}✗${NC} $*"; }
warn() { echo -e "  ${YELLOW}!${NC} $*"; }
info() { echo -e "  ${YELLOW}→${NC} $*"; }
step() { echo -e "\n${BOLD}[$1/$TOTAL_STEPS] $2${NC}"; }

TOTAL_STEPS=6

# ============================================================
# Step 1: Check system dependencies
# ============================================================
step 1 "Checking system dependencies"

APT_PACKAGES=()    # packages installable via apt
MANUAL_FIXES=()    # problems the user must fix manually

# --- git ---
if command -v git >/dev/null 2>&1; then
  ok "git $(git --version | awk '{print $3}')"
else
  APT_PACKAGES+=(git)
  fail "git — will install"
fi

# --- git-lfs ---
if git lfs version >/dev/null 2>&1; then
  ok "git-lfs $(git lfs version | awk '{print $1}' | cut -d/ -f2)"
else
  APT_PACKAGES+=(git-lfs)
  fail "git-lfs — will install"
fi

# --- python3 >= 3.x ---
if command -v python3 >/dev/null 2>&1; then
  PY_VER="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
  PY_MAJOR="$(echo "$PY_VER" | cut -d. -f1)"
  PY_MINOR="$(echo "$PY_VER" | cut -d. -f2)"
  if [[ "$PY_MAJOR" -ge 3 && "$PY_MINOR" -ge "$PY_MINOR_MIN" ]]; then
    ok "python3 $PY_VER"
  else
    MANUAL_FIXES+=("python3 $PY_VER found, but >= 3.$PY_MINOR_MIN required — upgrade your system Python")
    fail "python3 $PY_VER (need >= 3.$PY_MINOR_MIN)"
  fi
else
  APT_PACKAGES+=(python3)
  fail "python3 — will install"
fi

# --- python3-venv ---
# `python3 -m venv --help` succeeds on Debian even when ensurepip is missing,
# so actually try creating a throwaway venv — that's the authoritative check.
_venv_probe="$(mktemp -d)"
if python3 -m venv "$_venv_probe/v" >/dev/null 2>&1; then
  ok "python3-venv"
else
  # Debian/Ubuntu ship venv as a versioned package (python3.13-venv, etc.).
  if [[ -n "${PY_MINOR:-}" ]]; then
    APT_PACKAGES+=("python3.${PY_MINOR}-venv")
    fail "python3-venv — will install python3.${PY_MINOR}-venv"
  else
    APT_PACKAGES+=(python3-venv)
    fail "python3-venv — will install"
  fi
fi
rm -rf "$_venv_probe"

# --- curl (needed for nodesource setup) ---
if ! command -v curl >/dev/null 2>&1; then
  APT_PACKAGES+=(curl)
fi

# --- node >= 18 ---
NEED_NODE=0
if command -v node >/dev/null 2>&1; then
  NODE_VER="$(node -v | tr -d 'v')"
  NODE_MAJOR="$(echo "$NODE_VER" | cut -d. -f1)"
  if [[ "$NODE_MAJOR" -ge "$NODE_MAJOR_MIN" ]]; then
    ok "node v$NODE_VER"
  else
    warn "node v$NODE_VER found, but >= $NODE_MAJOR_MIN required — will install from nodesource"
    NEED_NODE=1
  fi
else
  fail "node — will install from nodesource"
  NEED_NODE=1
fi

# --- npm (comes with node) ---
if [[ "$NEED_NODE" -eq 0 ]]; then
  if command -v npm >/dev/null 2>&1; then
    ok "npm $(npm -v)"
  else
    warn "npm not found — will install with node"
    NEED_NODE=1
  fi
fi

# --- realtime component compiler for the shipped TWP example ---
if command -v halcompile >/dev/null 2>&1; then
  ok "halcompile"
else
  APT_PACKAGES+=(linuxcnc-uspace-dev)
  fail "halcompile — will install LinuxCNC development tools"
fi

# --- linuxcnc python bindings ---
if python3 -c "import linuxcnc" 2>/dev/null; then
  ok "linuxcnc python bindings"
else
  MANUAL_FIXES+=("linuxcnc python bindings not found — install LinuxCNC 2.9+ first")
  fail "linuxcnc python bindings (requires LinuxCNC)"
fi

# --- scipy (system Python — compensation.py runs under halcmd before the
#     launcher activates the venv, so this must be on the system path)
if python3 -c "import scipy" 2>/dev/null; then
  ok "scipy"
else
  APT_PACKAGES+=(python3-scipy)
  fail "scipy — will install (python3-scipy)"
fi

# ============================================================
# Step 2: Install missing dependencies
# ============================================================
step 2 "Installing missing dependencies"

# Bail on manual-only issues
if [[ ${#MANUAL_FIXES[@]} -gt 0 ]]; then
  echo ""
  echo -e "  ${RED}${BOLD}The following issues must be fixed manually:${NC}"
  for fix in "${MANUAL_FIXES[@]}"; do
    echo -e "    ${RED}•${NC} $fix"
  done
  echo ""
  echo -e "  Fix these and re-run ./install.sh"
  exit 1
fi

# Collect what needs installing
HAS_WORK=0

if [[ ${#APT_PACKAGES[@]} -gt 0 ]]; then
  HAS_WORK=1
fi
if [[ "$NEED_NODE" -eq 1 ]]; then
  HAS_WORK=1
fi

if [[ "$HAS_WORK" -eq 0 ]]; then
  ok "All system dependencies already installed"
else
  echo ""
  echo -e "  ${BOLD}The following will be installed:${NC}"
  if [[ ${#APT_PACKAGES[@]} -gt 0 ]]; then
    echo -e "    ${YELLOW}apt:${NC}  ${APT_PACKAGES[*]}"
  fi
  if [[ "$NEED_NODE" -eq 1 ]]; then
    echo -e "    ${YELLOW}nodesource:${NC}  nodejs (v22.x LTS)"
  fi
  echo ""
  if [[ "$NO_ROOT" -eq 1 ]]; then
    fail "--no-root: these need root — install them, then re-run"
    exit 1
  elif [[ "$ASSUME_YES" -eq 1 ]]; then
    info "--yes: installing without asking"
  elif [[ ! -t 0 ]]; then
    fail "No terminal to ask — re-run with --yes to install these packages"
    exit 1
  else
    read -rp "  Install these packages? [y/N] " REPLY
    if [[ ! "$REPLY" =~ ^[Yy]$ ]]; then
      echo -e "  ${RED}Aborted.${NC}"
      exit 1
    fi
  fi

  # Install apt packages
  if [[ ${#APT_PACKAGES[@]} -gt 0 ]]; then
    info "Installing apt packages: ${APT_PACKAGES[*]}"
    sudo apt-get update -qq
    sudo apt-get install -y -qq "${APT_PACKAGES[@]}"
    ok "apt packages installed"
  fi

  # Install git-lfs hooks if just installed
  if [[ " ${APT_PACKAGES[*]} " == *" git-lfs "* ]]; then
    git lfs install
    ok "git-lfs initialized"
  fi

  # Install Node.js from nodesource
  if [[ "$NEED_NODE" -eq 1 ]]; then
    info "Installing Node.js 22.x LTS from nodesource..."
    curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
    sudo apt-get install -y -qq nodejs
    ok "node $(node -v), npm $(npm -v)"
  fi
fi

# ============================================================
# Step 3: Clone repo if needed (bootstrap mode)
# ============================================================
step 3 "Fetching lcnc-suite source"

if [[ -d "$TARGET_DIR/lcnc-gateway" ]]; then
  ok "lcnc-suite already present at $TARGET_DIR"
else
  # Refuse to clone into a non-empty directory that isn't a clone — protects
  # the user from a half-populated TARGET_DIR (e.g. they ran the installer
  # from a dir holding unrelated files).
  if [[ -d "$TARGET_DIR" ]] && [[ -n "$(ls -A "$TARGET_DIR" 2>/dev/null)" ]]; then
    fail "$TARGET_DIR exists and is not empty — refusing to clone over it"
    echo -e "  Either remove the directory, choose a different target,"
    echo -e "    or run the installer from inside an existing clone."
    exit 1
  fi

  info "Cloning $REPO_URL → $TARGET_DIR"
  git clone "$REPO_URL" "$TARGET_DIR"
  ok "Repo cloned"
fi

cd "$TARGET_DIR"

# ============================================================
# Step 4: Setup project dependencies
# ============================================================
step 4 "Setting up project dependencies"

# Fetch LFS objects if in a git repo
if [[ -d ".git" ]]; then
  info "Fetching Git LFS objects..."
  git lfs pull
  ok "LFS objects ready"
fi

# --- Python venv ---
VENV_DIR="$TARGET_DIR/lcnc-gateway/.venv"
REQ_FILE="$TARGET_DIR/lcnc-gateway/requirements.txt"

if [[ ! -f "$REQ_FILE" ]]; then
  fail "requirements.txt not found at $REQ_FILE"
  exit 1
fi

info "Creating Python venv (with system-site-packages for linuxcnc bindings)..."
rm -rf "$VENV_DIR"
python3 -m venv "$VENV_DIR" --system-site-packages

# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

info "Upgrading pip..."
python3 -m pip install -U pip --quiet

info "Installing Python dependencies..."
python3 -m pip install -r "$REQ_FILE" --quiet

# numpy must stay the system's: a venv copy, pulled in by any requirement,
# shadows the numpy the system's scipy was built against (issues #12, #42).
info "Checking that numpy comes from the system..."
if python3 "$TARGET_DIR/lcnc-gateway/venv_check.py" >/dev/null; then
  ok "numpy from the system"
else
  fail "numpy in the venv is not the system's — see above"
  exit 1
fi

info "Verifying Python imports..."
if _imports="$(python3 -c "import linuxcnc, fastapi, uvicorn" 2>&1)"; then
  ok "Python environment ready"
else
  fail "The gateway's Python imports failed — it would not start:"
  echo "$_imports" | sed 's/^/      /'
  exit 1
fi

deactivate

# --- Node.js packages ---
info "Installing Node.js dependencies (exactly the lock file)..."
cd "$TARGET_DIR/lcnc-webui"
npm ci --loglevel=warn
ok "Node.js dependencies installed"

info "Building the frontend..."
npm run build --silent
ok "Frontend built (lcnc-webui/dist)"

cd "$TARGET_DIR"

# --- Symlinks ---
# Put the launcher and the four HAL helpers on PATH so halcmd / haltcl /
# LinuxCNC's DISPLAY launcher all resolve them via execvp, independent of
# clone location and TWOPASS mode. Removes the need for $(HOME)/$::env(HOME)
# substitution gymnastics in HAL files.
info "Installing symlinks to ~/.local/bin..."
mkdir -p "$HOME/.local/bin"
ln -sf "$TARGET_DIR/lcnc-suite"                                   "$HOME/.local/bin/lcnc-suite"
ln -sf "$TARGET_DIR/lcnc-gateway/hal_watchdog.py"                 "$HOME/.local/bin/hal_watchdog.py"
ln -sf "$TARGET_DIR/lcnc-gateway/hal_reader.py"                   "$HOME/.local/bin/hal_reader.py"
ln -sf "$TARGET_DIR/lcnc-gateway/err_reader.py"                   "$HOME/.local/bin/err_reader.py"
ln -sf "$TARGET_DIR/subroutines/surfacemap/compensation.py"       "$HOME/.local/bin/compensation.py"
ok "Symlinks installed (lcnc-suite, hal_watchdog.py, hal_reader.py, err_reader.py, compensation.py)"

case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) warn '~/.local/bin is not on PATH — add `export PATH="$HOME/.local/bin:$PATH"` to your shell rc' ;;
esac

# ============================================================
# Step 5: Install sample sim config
# ============================================================
step 5 "Installing sample sim config"

# A FRESH install (no config folder before this step) must match the
# templates exactly; an upgrade keeps the operator's local edits.
FRESH_CONFIG=0
[[ -e "$SIM_CONFIG_DIR" ]] || FRESH_CONFIG=1

# All three supported examples are installed on fresh installs AND upgrades.
# The helper refuses an active LinuxCNC session and snapshots local changes.
python3 "$TARGET_DIR/scripts/install_examples.py" --repo "$TARGET_DIR" --destination "$SIM_CONFIG_DIR"

# Every profile the catalog ships is there (config_sync_check passes a
# missing folder).
while read -r ini; do
  if [[ ! -f "$SIM_CONFIG_DIR/$ini" ]]; then
    fail "$ini was not installed in $SIM_CONFIG_DIR"
    exit 1
  fi
done < <(python3 -c "import json, sys; [print(p['ini']) for p in json.load(open(sys.argv[1]))['profiles']]" \
           "$TARGET_DIR/examples/sim_config/profiles.json")
ok "Sim profiles installed"

# The realtime components the sim configs load. With --no-root they are
# compiled (they build against the installed LinuxCNC) and NOT installed:
# the system's module stays, which this script then cannot vouch for.
MODULE_DIR="$(python3 -c "import sys; sys.path.insert(0, sys.argv[1]); from config_sync_check import rtlib_dir; print(rtlib_dir() or '')" "$TARGET_DIR/scripts")"
install_component() {
  local comp="$1" what="$2" name build
  name="$(basename "$comp" .comp)"
  if [[ "$NO_ROOT" -eq 0 ]]; then
    info "Building $what..."
    sudo halcompile --install "$comp"
    ok "$what installed"
    return
  fi
  build="$(mktemp -d)"
  cp "$comp" "$build/"
  if (cd "$build" && halcompile --compile "$name.comp" >halcompile.log 2>&1); then
    ok "$what compiles"
  else
    fail "$what does not compile:"
    sed 's/^/      /' "$build/halcompile.log"
    rm -rf "$build"
    exit 1
  fi
  rm -rf "$build"
  if [[ -n "$MODULE_DIR" && -e "$MODULE_DIR/$name.so" ]]; then
    warn "$what NOT installed (--no-root): the system's $MODULE_DIR/$name.so stays — to install this one: sudo halcompile --install $comp"
  else
    fail "$what NOT installed (--no-root) and LinuxCNC has no $name.so — run: sudo halcompile --install $comp"
    exit 1
  fi
}
install_component "$TARGET_DIR/examples/sim_config/twp/xyzacb_trsrn.comp" "the 6-axis TWP kinematics component"
# The sim configs' tool setter: trips the probe where a real tool setter
# would (hallib/sim_toolsetter.hal) — every sim profile loads it.
install_component "$TARGET_DIR/examples/sim_config/sim_toolsetter/sim_toolsetter.comp" "the simulated tool setter component"
install_component "$TARGET_DIR/examples/sim_config/sim_twp_contact/sim_twp_contact.comp" "the six-axis TWP contact body"

# Local INI settings stay operator-owned. Report functional template drift;
# shared code follows the checkout and per-install secrets are excluded.
# A fresh install has no local edits: there, drift is a defect.
# <checker exit> <fresh 0|1> → ok | warn | fail-drift | fail-check
sync_verdict() {
  if [[ "$1" -eq 0 ]]; then echo ok
  elif [[ "$1" -eq 1 && "$2" -eq 0 ]]; then echo warn
  elif [[ "$1" -eq 1 ]]; then echo fail-drift
  else echo fail-check
  fi
}
set +e
python3 "$TARGET_DIR/scripts/config_sync_check.py" \
  --repo "$TARGET_DIR/examples/sim_config" --deployed "$SIM_CONFIG_DIR"
SYNC=$?
set -e
case "$(sync_verdict "$SYNC" "$FRESH_CONFIG")" in
  ok)   ok "Deployed sim config matches the repo templates" ;;
  warn) warn "Deployed sim config has drifted from the repo templates (see lines above) — carry over any repo-only lines you want; local edits are yours to keep" ;;
  fail-drift)
    fail "A fresh install differs from the repo templates (see lines above) — a defect of the installer"
    exit 1 ;;
  *)
    fail "The config check could not run (exit $SYNC)"
    exit 1 ;;
esac

# ============================================================
# Step 6: Done
# ============================================================
step 6 "Installation complete"

echo -e "
  ${GREEN}${BOLD}lcnc-suite installed successfully!${NC}

  ${BOLD}Location:${NC}    $TARGET_DIR
  ${BOLD}Sim config:${NC}  $SIM_CONFIG_DIR

  ${BOLD}Next steps:${NC}

    1. Try the sim:
       linuxcnc $SIM_CONFIG_DIR/lcnc_suite_sim_3axis_xyz.ini
       # Or select lcnc_suite_sim_5axis_xyzac.ini / lcnc_suite_sim_6axis_twp_xyzabc.ini

    2. Adjust the sample config for your real machine:
       - Copy $SIM_CONFIG_DIR/ to a new dir under ~/linuxcnc/configs/
       - Edit lcnc_suite_sim_3axis_xyz.ini (axis limits, kinematics, HAL files)
       - Keep the [DISPLAY] WEBUI_* lines and the lcnc_webui.hal include
       - hallib/ links to the repo (shared suite HAL); for custom HAL, first
         replace the directory link in your machine copy with its own files:
         cp -aL hallib hallib.local && rm hallib && mv hallib.local hallib

  ${BOLD}See README.md for full configuration details.${NC}
"
