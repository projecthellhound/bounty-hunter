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
from pathlib import Path
from setuptools import setup, find_packages

setup(
    name="beast-community",
    version="1.0.0+community",
    description="Beast — a free, open-source AI bug bounty agent for the terminal.",
    long_description=open("README.md", encoding="utf-8").read(),
    long_description_content_type="text/markdown",
    author="Sree Danush S",
    license="AGPL-3.0-or-later",
    packages=find_packages(include=["hellhound", "hellhound.*"]),
    include_package_data=True,
    package_data={"hellhound": ["wordlists/dns/*.txt"]},
    install_requires=[
        line.strip() for line in Path("requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ],
    extras_require={"keyring": ["keyring>=25,<26"], "test": ["pytest>=8,<10"]},
    entry_points={
        "console_scripts": [
            # TUI: `beast` launches the interactive recon console directly.
            "beast = hellhound.cli:main",
            # MCP stdio server: recon tools for an MCP client (e.g. Claude). No LLM here.
            "beast-mcp = hellhound.mcp_server:main",
        ]
    },
    python_requires=">=3.11",  # LangGraph 1.x (agentic core) requires >=3.11
    classifiers=[
        # License is declared via the SPDX `license` field above; the license
        # classifier is deprecated in modern setuptools, so it's intentionally omitted.
        "Programming Language :: Python :: 3",
        "Environment :: Console",
        "Topic :: Security",
    ],
)
