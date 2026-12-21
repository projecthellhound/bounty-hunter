"""Run standalone suites in child processes to isolate config and module patches."""

collect_ignore = [
    "smoke_test.py",
    "test_agentic_graph.py",
    "test_mcp.py",
    "test_provider_params.py",
    "test_tui_settings.py",
]
