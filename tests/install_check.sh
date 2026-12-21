#!/usr/bin/env bash
# Exercise the user-facing installer without using the developer's configuration.
set -euo pipefail
src=$(cd "$(dirname "$0")/.." && pwd -P)
work=$(mktemp -d "${TMPDIR:-/tmp}/beast-check.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
export HOME="$work/First User"
unset BEAST_HOME PYTHONPATH PYTHONHOME VIRTUAL_ENV
export PATH="$HOME/.local/bin:$PATH"
mkdir -p "$HOME/.local/bin"
cd "$HOME"
printf 'existing command\n' > "$HOME/.local/bin/beast"
bash "$src/install.sh"
test "$(cat "$HOME/.local/bin/beast")" = 'existing command'
test -x "$HOME/.local/bin/beast-community-mcp"
test -x "$HOME/.local/bin/beast-mcp"
beast-community --version
beast-community --doctor
test ! -e "$HOME/.beast-community/config.json"
python_bin="$HOME/.local/share/beast-community/venv/bin/python"
"$python_bin" -I -c 'from importlib.resources import files
assert (files("hellhound.wordlists.dns") / "subdomains-fast.txt").is_file()'
"$python_bin" -I "$src/tests/smoke_test.py"
