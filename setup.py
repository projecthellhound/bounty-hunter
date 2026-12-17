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
from setuptools import setup, find_packages

setup(
    name="beast-community",
    version="1.0.0+community",
    description="Beast Community Edition — recon-only bug-bounty reconnaissance (TUI).",
    long_description=open("README.md", encoding="utf-8").read(),
    long_description_content_type="text/markdown",
    author="Sree Danush S",
    license="AGPL-3.0-or-later",
    packages=find_packages(include=["hellhound", "hellhound.*"]),
    include_package_data=True,
    package_data={"hellhound": ["wordlists/dns/*.txt"]},
    install_requires=[
        "requests==2.34.2",
        "colorama==0.4.6",
        "textual==8.2.8",
        "rich==15.0.0",
        # Agentic core: LangGraph drives the stateful orchestration graph
        # (planner/approval/execute/replan nodes, checkpointing, interrupt-based
        # human-in-the-loop). langchain-core comes in as its typed-message
        # substrate; pydantic types the tool calls, plans and model params.
        # LangGraph 1.x requires Python >=3.11, which sets the floor below.
        "langgraph==1.3.3",
        "langchain-core==1.9.5",
        "pydantic==2.14.1",
        # MCP server (`beast-mcp`): exposes the recon tools to an MCP client. Imported
        # ONLY by hellhound/mcp_server.py, so the TUI runs even if this is absent.
        "mcp==1.30.0",
    ],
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
