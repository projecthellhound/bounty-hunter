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
Recon-state memory for the Community edition.

Only the recon surface-state helpers from investigation.py are re-exported.
The Enterprise cross-target attack-pattern learning (lessons.py, pattern_db.py)
is deliberately NOT part of the Community edition.
"""
from hellhound.memory.investigation import (
    LIST_FIELDS,
    merge_state_list,
    record_timeline,
    record_evidence,
    record_evidence_card,
    dismiss_false_positive,
    is_dismissed_as_false_positive,
    update_from_subfinder,
    update_from_httpx,
    update_from_spider,
    update_from_subzy,
    update_from_bac,
    update_from_gowitness,
    build_investigation_summary,
    build_next_actions,
    build_recent_activity,
    build_case_delta,
    build_investigation_graph,
    snapshot_briefing_state,
    answer_from_memory,
)

__all__ = [
    "LIST_FIELDS",
    "merge_state_list",
    "record_timeline",
    "record_evidence",
    "record_evidence_card",
    "dismiss_false_positive",
    "is_dismissed_as_false_positive",
    "update_from_subfinder",
    "update_from_httpx",
    "update_from_spider",
    "update_from_subzy",
    "update_from_bac",
    "update_from_gowitness",
    "build_investigation_summary",
    "build_next_actions",
    "build_recent_activity",
    "build_case_delta",
    "build_investigation_graph",
    "snapshot_briefing_state",
    "answer_from_memory",
]
