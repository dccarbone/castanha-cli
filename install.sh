#!/usr/bin/env bash
# Installs castanha into a local venv and links it to ~/.local/bin/castanha.
# Usage: ./install.sh [--mcp]   (--mcp also installs the optional Playwright extra)
# One-liner: curl -fsSL https://raw.githubusercontent.com/dccarbone/castanha-cli/main/install.sh | bash
#            curl -fsSL .../install.sh | bash -s -- --mcp
set -euo pipefail

REPO_URL="https://github.com/dccarbone/castanha-cli.git"
SRC_DIR="${CASTANHA_HOME:-$HOME/.local/share/castanha-cli}"

# When piped from curl there is no local checkout: clone (or update) one.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
if [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/pyproject.toml" && -f "$SCRIPT_DIR/castanha_cli.py" ]]; then
  cd "$SCRIPT_DIR"
else
  command -v git >/dev/null || { echo "git not found" >&2; exit 1; }
  if [[ -d "$SRC_DIR/.git" ]]; then
    git -C "$SRC_DIR" pull --ff-only --quiet
  else
    git clone --quiet "$REPO_URL" "$SRC_DIR"
  fi
  cd "$SRC_DIR"
fi

BIN_DIR="${CASTANHA_BIN_DIR:-$HOME/.local/bin}"
EXTRA=""
[[ "${1:-}" == "--mcp" ]] && EXTRA="[mcp]"

PY="$(command -v python3 || true)"
[[ -n "$PY" ]] || { echo "python3 not found" >&2; exit 1; }

"$PY" -m venv .venv
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -e ".${EXTRA}"

mkdir -p "$BIN_DIR"
ln -sf "$PWD/.venv/bin/castanha" "$BIN_DIR/castanha"

# Migrate state (tokens, cookies) from the old names, if present and not yet migrated.
NEW_STATE="$HOME/.local/state/castanha"
for old in pitanga castranha; do
  if [[ -d "$HOME/.local/state/$old" && ! -e "$NEW_STATE" ]]; then
    mv "$HOME/.local/state/$old" "$NEW_STATE"
    echo "Migrated state from ~/.local/state/$old"
  fi
done

echo "Installed: $BIN_DIR/castanha"
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "Add $BIN_DIR to your PATH." ;;
esac
echo "Next: castanha login"
