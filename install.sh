#!/usr/bin/env bash
# Beast Community — per-user installation for Linux, macOS and WSL2.
set -euo pipefail
umask 077

case "${1:-}" in
  -h|--help)
    echo 'Usage: bash install.sh [--keyring]'
    echo 'Install the console and MCP server. Set PYTHON to choose Python 3.11+.'
    exit 0 ;;
  --keyring) extra='[keyring]' ;;
  '') extra='' ;;
  *) echo 'Unknown option. See bash install.sh --help.' >&2; exit 2 ;;
esac
if (( $# > 1 )); then echo 'Too many arguments.' >&2; exit 2; fi
case "$(uname -s)" in
  Linux|Darwin) ;;
  *) echo 'Use Linux, macOS or a Linux shell inside WSL2.' >&2; exit 1 ;;
esac

src=$(cd "$(dirname "$0")" && pwd -P)
root="${HOME:?HOME is required}/.local/share/beast-community"
bin="$HOME/.local/bin"
venv="$root/venv"
if [[ ! -f "$src/setup.py" || ! -f "$src/hellhound/cli.py" ]]; then
  echo 'Run install.sh from a complete Beast Community checkout.' >&2
  exit 1
fi
if [[ -L "$root" || -L "$venv" || ( -e "$venv" && ! -f "$venv/.beast-community" ) ]]; then
  echo "Refusing to change an unmanaged installation at $venv." >&2
  exit 1
fi
mkdir -p "$root" "$bin"
if [[ ! -x "$venv/bin/python" ]] || ! "$venv/bin/python" -I -m pip --version >/dev/null 2>&1; then
  interpreter=''
  for candidate in "${PYTHON:-}" python3 python3.14 python3.13 python3.12 python3.11; do
    [[ -n "$candidate" ]] || continue
    if "$candidate" -I -c 'import ensurepip, sys, venv; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
      interpreter=$candidate
      break
    fi
    if [[ -n "${PYTHON:-}" ]]; then
      echo 'PYTHON must point to Python 3.11+ with venv and ensurepip.' >&2
      exit 1
    fi
  done
  if [[ -n "$interpreter" ]]; then
    mkdir -p "$venv"
    touch "$venv/.beast-community"
    "$interpreter" -I -m venv "$venv"
  elif command -v uv >/dev/null 2>&1; then
    echo 'Using uv to provision Python 3.12 and pip.'
    uv venv --python 3.12 --seed "$venv"
  else
    echo 'Install Python 3.11+ with venv and pip, or install uv, then rerun this command.' >&2
    echo 'Ubuntu/Debian/WSL2 may need python3-venv. On macOS use Python from python.org or Homebrew.' >&2
    exit 1
  fi
  touch "$venv/.beast-community"
fi

# Build from a clean copy so a previous build/ cannot leak stale modules into the wheel.
stage=$(mktemp -d "${TMPDIR:-/tmp}/beast-install.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
cp "$src"/{setup.py,README.md,LICENSE,requirements.txt,MANIFEST.in} "$stage/"
cp -R "$src/hellhound" "$stage/"
cd "$stage"
echo "Installing Beast Community in $venv"
"$venv/bin/python" -I -m pip install --disable-pip-version-check --upgrade ".${extra}"
"$venv/bin/python" -I -m pip check
cd "$root"
unset PYTHONPATH PYTHONHOME
"$venv/bin/python" -I -c 'from hellhound.core.tui import HellhoundApp; import langgraph, mcp'
"$venv/bin/beast" --version
"$venv/bin/python" -I -c 'from hellhound.core.local import missing_binaries
print("Missing optional binaries:", ", ".join(missing_binaries()) or "none detected")'

# Keep other editions and user-managed launchers intact, including broken symlinks.
link_command() {
  local source=$1 destination=$2
  if [[ -L "$destination" && "$(readlink "$destination")" == "$source" ]]; then return; fi
  if [[ -e "$destination" || -L "$destination" ]]; then
    echo "Kept existing $destination" >&2
    return
  fi
  ln -s "$source" "$destination"
}
for name in beast beast-mcp; do
  link_command "$venv/bin/$name" "$bin/$name"
  link_command "$venv/bin/$name" "$bin/beast-community${name#beast}"
done
echo 'Installation complete. Open /setup to choose a model or /doctor for diagnostics.'
echo "Launch directly with \"$venv/bin/beast\""
case ":${PATH:-}:" in
  *":$bin:"*) ;;
  *) echo 'For short commands, add this line to your shell profile and run it now:'
     echo 'export PATH="$HOME/.local/bin:$PATH"' ;;
esac
if [[ "$(readlink "$bin/beast-community" 2>/dev/null || true)" == "$venv/bin/beast" ]]; then
  echo 'With ~/.local/bin on PATH, run beast-community.'
fi
