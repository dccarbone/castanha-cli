#!/usr/bin/env bash
# Installs castanha into a local venv and links it to ~/.local/bin/castanha.
# Usage: ./install.sh [--mcp]   (--mcp also installs the optional Playwright extra)
#        ./install.sh --uninstall [--purge]   (--purge also deletes tokens/cookies/statements)
# One-liner: curl -fsSL https://raw.githubusercontent.com/dccarbone/castanha-cli/main/install.sh | bash
#            curl -fsSL .../install.sh | bash -s -- --mcp
set -euo pipefail

REPO_URL="https://github.com/dccarbone/castanha-cli.git"
SRC_DIR="${CASTANHA_HOME:-$HOME/.local/share/castanha-cli}"
BIN_DIR="${CASTANHA_BIN_DIR:-$HOME/.local/bin}"
NEW_STATE="$HOME/.local/state/castanha"

# ---------- output helpers ----------
if [[ -t 1 ]]; then
  B=$'\033[1m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; D=$'\033[2m'; N=$'\033[0m'
else
  B=""; G=""; Y=""; R=""; D=""; N=""
fi
TOTAL=5
STEP=0
step() { STEP=$((STEP + 1)); printf '%s[%d/%d]%s %s\n' "$B" "$STEP" "$TOTAL" "$N" "$1"; }
ok()   { printf '      %s✓%s %s\n' "$G" "$N" "$1"; }
info() { printf '      %s%s%s\n' "$D" "$1" "$N"; }
warn() { printf '      %s!%s %s\n' "$Y" "$N" "$1"; }
die()  { printf '\n%s✗ %s%s\n' "$R" "$1" "$N" >&2; exit 1; }

LOG="$(mktemp -t castanha-install.XXXXXX)"
trap 'rm -f "$LOG"' EXIT
# Run a command quietly; on failure show its output and abort.
run() {
  if ! "$@" >"$LOG" 2>&1; then
    printf '\n%s✗ Command failed:%s %s\n' "$R" "$N" "$*" >&2
    sed 's/^/    /' "$LOG" >&2
    exit 1
  fi
}

EXTRA=""
UNINSTALL=0
PURGE=0
for arg in "$@"; do
  case "$arg" in
    --mcp) EXTRA="[mcp]" ;;
    --uninstall) UNINSTALL=1 ;;
    --purge) PURGE=1 ;;
    -h|--help) sed -n 2,6p "$0" 2>/dev/null || true; exit 0 ;;
    *) die "Unknown option: $arg" ;;
  esac
done

if [[ $UNINSTALL -eq 1 ]]; then
  TOTAL=3
  printf '\n%sCastanha uninstaller%s\n\n' "$B" "$N"

  step "Removing the castanha command"
  LINK="$BIN_DIR/castanha"
  if [[ -L "$LINK" ]]; then
    rm -f "$LINK"
    ok "Removed $LINK"
  else
    ok "Nothing to remove at $LINK"
  fi

  step "Removing the installed files"
  if [[ -d "$SRC_DIR" ]]; then
    rm -rf "$SRC_DIR"
    ok "Removed $SRC_DIR"
  else
    ok "No install found at $SRC_DIR"
  fi
  info "A local checkout (if you cloned it yourself) is left untouched."

  step "Local data (tokens, cookies, statements)"
  if [[ $PURGE -eq 1 ]]; then
    CB="$NEW_STATE/CastanhaCallback.app"
    LSREG="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
    [[ -d "$CB" && -x "$LSREG" ]] && "$LSREG" -u "$CB" >/dev/null 2>&1 || true
    if [[ -d "$NEW_STATE" ]]; then
      rm -rf "$NEW_STATE"
      ok "Deleted $NEW_STATE"
    else
      ok "No data found"
    fi
  else
    ok "Kept $NEW_STATE"
    info "Delete it too with: --uninstall --purge"
  fi

  printf '\n%s✓ Done!%s castanha is uninstalled.\n\n' "$G$B" "$N"
  exit 0
fi

printf '\n%sCastanha installer%s%s\n\n' "$B" "${EXTRA:+ (with MCP extra)}" "$N"

# ---------- 1. prerequisites ----------
step "Checking requirements"
PY="$(command -v python3 || true)"
[[ -n "$PY" ]] || die "python3 not found. Install Python 3.10+ and try again."
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))' \
  || die "Python 3.10+ is required (found $("$PY" -V 2>&1))."
ok "$("$PY" -V 2>&1)"

# ---------- 2. source ----------
step "Getting the source code"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
if [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/pyproject.toml" && -f "$SCRIPT_DIR/castanha_cli.py" ]]; then
  cd "$SCRIPT_DIR"
  ok "Using local checkout: $PWD"
else
  command -v git >/dev/null || die "git not found. Install git and try again."
  if [[ -d "$SRC_DIR/.git" ]]; then
    info "Updating $SRC_DIR"
    run git -C "$SRC_DIR" pull --ff-only
    ok "Updated $SRC_DIR"
  else
    info "Cloning into $SRC_DIR"
    run git clone "$REPO_URL" "$SRC_DIR"
    ok "Cloned $SRC_DIR"
  fi
  cd "$SRC_DIR"
fi

# ---------- 3. install ----------
step "Creating virtual environment and installing dependencies"
info "This can take a minute..."
run "$PY" -m venv .venv
run .venv/bin/python -m pip install --quiet --upgrade pip
run .venv/bin/python -m pip install --quiet -e ".${EXTRA}"
ok "Installed castanha-cli${EXTRA:+ with the MCP extra}"

# ---------- 4. link ----------
step "Linking the castanha command"
mkdir -p "$BIN_DIR"
ln -sf "$PWD/.venv/bin/castanha" "$BIN_DIR/castanha"
ok "$BIN_DIR/castanha"
ON_PATH=1
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) ON_PATH=0; warn "$BIN_DIR is not on your PATH" ;;
esac

# ---------- 5. state migration ----------
step "Checking for data from older versions"
MIGRATED=0
for old in pitanga castranha; do
  if [[ -d "$HOME/.local/state/$old" && ! -e "$NEW_STATE" ]]; then
    mv "$HOME/.local/state/$old" "$NEW_STATE"
    ok "Migrated ~/.local/state/$old -> ~/.local/state/castanha"
    MIGRATED=1
  fi
done
[[ $MIGRATED -eq 1 ]] || ok "Nothing to migrate"

# ---------- done ----------
printf '\n%s✓ Done!%s castanha is installed.\n\n' "$G$B" "$N"
printf '%sNext steps%s\n' "$B" "$N"
if [[ $ON_PATH -eq 0 ]]; then
  printf '  1. Add it to your PATH (then restart the terminal):\n'
  printf '       echo '\''export PATH="%s:$PATH"'\'' >> ~/.zshrc\n' "$BIN_DIR"
  printf '  2. Log in:\n'
else
  printf '  1. Log in:\n'
fi
printf '       castanha login\n'
if [[ -n "$EXTRA" ]]; then
  printf '  Then, for MCP tools (needs Google Chrome):\n'
  printf '       castanha mcp setup\n'
fi
printf '\n'
