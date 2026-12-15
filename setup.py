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
    ],
    entry_points={
        "console_scripts": [
            # TUI-only: `beast` launches the interactive recon console directly.
            "beast = hellhound.cli:main",
        ]
    },
    python_requires=">=3.10",
    classifiers=[
        "License :: OSI Approved :: GNU Affero General Public License v3 or later (AGPLv3+)",
        "Programming Language :: Python :: 3",
        "Environment :: Console",
        "Topic :: Security",
    ],
)
