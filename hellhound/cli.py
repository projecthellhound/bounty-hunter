# Beast Community Edition — recon-only bug-bounty reconnaissance (TUI).
# Copyright (C) 2026 Sree Danush S
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or (at your
# option) any later version.
#
# This program is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE. See the GNU Affero General Public License for more
# details. You should have received a copy of the license along with this
# program. If not, see <https://www.gnu.org/licenses/>.
"""
Entry point. Community edition is TUI-only: running `beast` launches the
interactive recon console directly. There is no GUI and no `--gui` flag.
"""
import sys

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("beast-community")
except PackageNotFoundError:
    __version__ = "development"


def main() -> None:
    args = sys.argv[1:]
    if args and args[0] in ("-V", "--version"):
        print(f"beast {__version__}")
        return
    if args == ["--doctor"]:
        from hellhound.core.local import doctor
        print(doctor([], {}, None)["response"])
        return
    if args and args[0] in ("-h", "--help"):
        print(
            "Beast — AI Bug Bounty Hunter\n\n"
            "Usage:\n"
            "  beast              Launch the bug hunting console\n"
            "  beast --doctor     Check local dependencies and configuration\n"
            "  beast --version    Print version\n\n"
            "Inside the console, type `help` for commands. Only scan targets you\n"
            "are authorized to test."
        )
        return
    from hellhound.core.tui import start_tui_session
    start_tui_session()


if __name__ == "__main__":
    main()
