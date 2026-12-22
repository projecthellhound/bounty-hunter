"""Offline release checks. All state lives under the temporary test directory."""

import ast
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from hellhound.core import ai_utils, commands, tasks
from hellhound.core.agent import Agent
from hellhound.core.dispatch import RECON_TOOLS, ToolSpec
from hellhound.core.scope import ScopeRules, is_in_scope
from hellhound.core.tui_complete import compute_suggestions


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_utils, "CONFIG_DIR", tmp_path / "data")
    monkeypatch.setattr(ai_utils, "CONFIG_FILE", tmp_path / "data/config.json")
    monkeypatch.chdir(tmp_path)


def run(cmd, ctx):
    return commands.dispatch(cmd, ctx)["response"]


def test_scope_is_explicit_and_persisted():
    ctx = {}
    run("/target example.test", ctx)
    current = lambda: tasks.create_or_load_target(ctx["target"]).scope_rules
    assert not is_in_scope("example.test", None)[0]
    run("/scope in: *.example.test out: private.example.test", ctx)
    assert not current().in_scope
    assert "cancel" in run("hello", ctx)
    run("/scope confirm", ctx)
    run("/target example.test", ctx)
    assert current().out_scope == ["private.example.test"]
    assert not is_in_scope("private.example.test", current())[0]
    assert not is_in_scope("example.test", current())[0]
    assert is_in_scope("www.example.test", current())[0]
    run("/scope clear", ctx)
    run("/scope cancel", ctx)
    run("/scope confirm", ctx)
    assert current().in_scope
    run("/scope in: *.com", ctx)
    assert "No matching" in run("/scope confirm", ctx)
    run("/scope clear", ctx)
    run("/scope confirm", ctx)
    assert not current().in_scope


def test_history_and_scope_isolation():
    ctx = {}
    run("/target example.test", ctx)
    agent = Agent(tasks.create_or_load_target(ctx["target"]))
    agent.history = [{"role": "user", "content": "hello"}]
    agent.set_target("example.test")
    assert agent.history
    run("/scope example.test", ctx)
    run("/target other.test", ctx)
    agent.set_target(ctx["target"])
    assert not agent.history
    run("/scope confirm", ctx)
    assert not tasks.create_or_load_target(ctx["target"]).scope_rules.in_scope


def test_guard_and_dedup(monkeypatch):
    t = tasks.create_or_load_target("example.test")
    a = Agent(t)
    executor = Mock(return_value={"error": "failed"})
    monkeypatch.setitem(RECON_TOOLS, "stub", ToolSpec("stub", "", {}, executor))
    monkeypatch.setattr(a.guard._limiter, "wait", Mock())
    assert a.execute_tool("stub", {}, None)["blocked"]
    t.scope_rules = ScopeRules(in_scope=["example.test"], out_scope=["bad.example.test"])
    assert a.execute_tool("unknown", {}, None)["blocked"]
    for key in ("url", "urls", "js_urls", "hosts", "candidates", "domains"):
        args = {"target": "example.test", key: ["example.test", "bad.example.test"]}
        assert a.execute_tool("stub", args, None)["blocked"]
    assert not executor.called
    for i in range(5):
        assert a.execute_tool("stub", {"i": i}, None)["error"] == "failed"
        if i == 0:
            assert a.execute_tool("stub", {"i": i}, None)["skipped"]
    assert a.execute_tool("stub", {"i": 6}, None)["blocked"]
    assert executor.call_count == 5


def test_exports_sessions_and_deletion():
    ctx = {"history": [{"role": "assistant", "content": "<script>unsafe</script> token=sample-secret"}]}
    run("/target example.test", ctx)
    run("/scope example.test out: private.example.test", ctx)
    run("/scope confirm", ctx)
    run("/sessions save", ctx)
    ctx["history"] = commands.dispatch("/sessions resume", ctx)["history"]
    for fmt in ("json", "md", "html", "text"):
        path = Path("test." + fmt)
        assert "Wrote" in run(f"/export {fmt} {path}", ctx)
        assert "sample-secret" not in path.read_text()
        assert path.stat().st_mode & 0o777 == 0o600
        assert "already exists" in run(f"/export {fmt} {path}", ctx)
    assert "<script>" not in Path("test.html").read_text()
    assert json.loads(Path("test.json").read_text())["scope_rules"]["out_scope"]
    run("/scope import test.json", ctx)
    assert "Saved scope" in run("/scope confirm", ctx)
    run("/delete confirm other.test", ctx)
    assert tasks.list_targets()
    run("/delete confirm example.test", ctx)
    assert not tasks.list_targets()


def test_credentials_and_advisor(monkeypatch):
    assert "dummy-secret" not in run("/apikey openai dummy-secret", {})
    assert ai_utils.CONFIG_FILE.stat().st_mode & 0o777 == 0o600
    run("/model advisor anthropic example", {})
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(ai_utils, "call_ai", Mock(side_effect=AssertionError))
    assert "No key" in ai_utils.ask_neural_core("hello", role="synthesizer")
    monkeypatch.setattr(commands, "list_available_models", lambda: [])
    result = run("/model", {})
    assert "advisor" in result and "inactive" in result and "dummy-secret" not in result
    assert compute_suggestions("/stat")[0][0] == "/status "


def test_registered_http_requests_reject_automatic_redirects():
    for path in (Path(tasks.__file__).parent / "tools").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and ast.unparse(node.func) in (
                "requests.get",
                "requests.post",
            ):
                assert any(
                    k.arg == "allow_redirects" and ast.literal_eval(k.value) is False
                    for k in node.keywords
                ), (path.name, node.lineno)


def test_keyring_only(monkeypatch):
    import sys

    backend = Mock()
    monkeypatch.setitem(sys.modules, "keyring", backend)
    commands._cmd_apikey(["openai", "fake-secret"], {}, None, keyring=True)
    backend.set_password.assert_called_once_with("beast-community", "openai", "fake-secret")
    assert "fake-secret" not in ai_utils.CONFIG_FILE.read_text()
    assert ai_utils.load_config()["keyring_providers"] == ["openai"]
    backend.get_password.return_value = "fake-secret"
    monkeypatch.setattr(ai_utils, "call_ai", Mock(return_value="done"))
    assert ai_utils.ask_neural_core("hi") == "done"
    assert ai_utils.call_ai.call_args.kwargs["api_key"] == "fake-secret"
    assert "fake-secret" not in run("/usage", {})


def test_unreadable_state_is_preserved():
    path = Path(tasks.get_target_path("example.test"))
    path.write_text("truncated")
    assert "failed" in run("/target example.test", {})
    assert path.read_text() == "truncated"


def test_modal_and_target_flow(monkeypatch):
    import asyncio
    from textual.widgets import Input
    from hellhound.core import tui
    from hellhound.core import agent as agent_module

    monkeypatch.setattr(tui, "_ai_readiness", lambda: [])
    monkeypatch.setattr(agent_module, "_AGENT", None)
    monkeypatch.setattr(agent_module, "ask_neural_core", lambda **kw: "Local answer")

    async def exercise():
        app = tui.HellhoundApp()
        async with app.run_test(size=(120, 42)) as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt", tui.PromptArea)

            async def submit(line):
                prompt.value = line
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()

            await submit("/setup")
            app.screen.query_one("#setup-model", Input).value = "local-test"
            await pilot.click("#setup-save")
            await pilot.pause()
            assert ai_utils.load_config()["orchestrator_model"] == "local-test"
            await submit("/apikey openai")
            field = app.screen.query_one(Input)
            assert field.password
            field.value = "fake-private"
            await pilot.press("enter")
            await pilot.pause()
            assert ai_utils.load_config()["api_keys"]["openai"] == "fake-private"
            await submit("/model set-key nvidia other-secret")
            assert not any("secret" in line or "private" in line for line in app._input_history)
            await submit("/target example.test")
            await submit("/scope in: example.test out: bad.example.test")
            assert not app._agent.target.scope_rules.in_scope
            await submit("/scope confirm")
            assert app._agent.target.scope_rules.in_scope == ["example.test"]
            await submit("/findings add low Example note")
            await submit("/findings add high Second issue")
            await submit("/findings evidence 1 Private text")
            await submit("/program set demo")
            assert app._agent.target.program == "demo"
            await submit("/findings set 1 summary Old address")
            Path("note.txt").write_text("private attachment")
            await submit("/findings attach 1 note.txt")
            await submit("/report 1")
            assert "Old address" in Path("example.test.finding-1.md").read_text()
            assert not any("note.txt" in line for line in app._input_history)
            assert not any("Private text" in entry for entry in app._input_history)
            await pilot.press("ctrl+f")
            await pilot.pause()
            assert isinstance(app.screen, tui.FindingsScreen)
            cards = list(app.screen.query(tui.FindingCard))
            assert len(cards) == 2
            assert "#2" in str(cards[0].title)
            await pilot.press("escape")
            await pilot.pause()
            await submit("First question")
            await submit("/status")
            await submit("/sessions save first")
            await submit("/sessions new")
            assert not app._agent.history
            await submit("/sessions resume first")
            assert len(app._agent.history) == 2
            await submit("Follow-up question")
            await submit("/findings draft")
            assert app._agent.target.findings[-1]["ai_note"] == "Local answer"
            await pilot.press("ctrl+f")
            await pilot.pause()
            assert len(app.screen.query(tui.FindingCard)) == 3
            await pilot.press("escape")
            await pilot.pause()
            assert len(app._agent.history) == 4
            await submit("/target example.test")
            assert app._agent.target.scope_rules.out_scope == ["bad.example.test"]
            assert len(app._agent.history) == 4

    asyncio.run(exercise())


def test_damaged_config_never_disables_approvals(monkeypatch):
    ai_utils.CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    ai_utils.CONFIG_FILE.write_text('{"agentic_graph":true,')
    agent = Agent(tasks.create_or_load_target("example.test"))
    monkeypatch.setattr("hellhound.core.agent.ask_neural_core", Mock(side_effect=AssertionError))
    assert "unreadable" in agent.handle_message("hello")
    assert "unreadable" in run("/doctor", {})
    assert "No key saved" in run("/apikey openai dummy", {})
    assert ai_utils.CONFIG_FILE.read_text() == '{"agentic_graph":true,'


def test_scope_change_invalidates_pending_confirmation():
    ctx = {}
    run("/target example.test", ctx)
    run("/scope example.test", ctx)
    t = tasks.create_or_load_target(ctx["target"])
    t.scope_rules.out_scope = ["private.example.test"]
    tasks.save_target(t)
    assert "No matching" in run("/scope confirm", ctx)
    assert not tasks.create_or_load_target(ctx["target"]).scope_rules.in_scope


def test_advisor_inactive_without_agentic_mode(monkeypatch):
    calls = []

    def reply(**kwargs):
        calls.append(kwargs["role"])
        return "answer"

    monkeypatch.setattr("hellhound.core.agent.ask_neural_core", reply)
    ai_utils.save_config({"advisor_enabled": True, "agentic_graph": False})
    agent = Agent(tasks.create_or_load_target("example.test"))
    assert agent.handle_message("hello") == "answer"
    assert calls == ["orchestrator"]


def test_researcher_findings_and_reports():
    ctx = {}
    assert "Choose /target" in run("/findings", ctx)
    run("/target example.test", ctx)
    assert "#1" in run('/findings add low "Outdated email"', ctx)
    assert "#2" in run("/findings add medium Other issue", ctx)
    assert "Unknown" in run("/findings status 0 reported", ctx)
    assert "Choose" in run("/findings status 1 fake", ctx)
    run('/findings evidence 1 "Screenshot <script> token=fake-secret"', ctx)
    run("/findings status 1 reported", ctx)
    run("/target other.test", ctx)
    assert "No findings" in run("/findings", ctx)
    run("/target example.test", ctx)
    assert "#1 · low · reported — Outdated email" in run("/findings", ctx)
    for fmt in ("json", "text", "html", "md"):
        run(f"/export {fmt} sample.{fmt}", ctx)
        content = Path(f"sample.{fmt}").read_text()
        assert "Screenshot" in content and "Outdated email" in content
        assert "fake-secret" not in content
    assert "&lt;script&gt;" in Path("sample.html").read_text()
    data = json.loads(Path("sample.json").read_text())
    assert data["findings"][0]["status"] == "reported"
    assert data["findings"][1]["status"] == "draft"
    assert data["analysis"] == ""


def test_programs_are_labels_only():
    ctx = {}
    assert "Choose /target" in run("/program set team", ctx)
    run("/target one.test", ctx)
    run("/scope one.test", ctx)
    run("/scope confirm", ctx)
    run("/program set Team", ctx)
    run("/target two.test", ctx)
    run("/program set team", ctx)
    assert not tasks.create_or_load_target("two.test").scope_rules.in_scope
    assert tasks.create_or_load_target("one.test").scope_rules.in_scope == ["one.test"]
    listing = run("/program show team", ctx)
    assert "one.test" in listing and "two.test" in listing
    run("/program clear", ctx)
    assert "two.test" not in run("/program show team", ctx)
    assert "ungrouped" in run("/program list", ctx)


def test_named_sessions_isolation_and_cleanup():
    ctx = {}
    run("/target one.test", ctx)
    for name in ("default", "alpha", "beta"):
        ctx["history"] = [{"role": "user", "content": name}] * 30
        run("/sessions save " + name, ctx)
    assert "beta" in run("/sessions list", ctx)
    assert "failed" in run("/sessions save ../bad", ctx)
    assert commands.dispatch("/sessions new", ctx)["history"] == []
    assert commands.dispatch("/sessions resume", ctx)["history"][0]["content"] == "default"
    restored = commands.dispatch("/sessions resume alpha", ctx)["history"]
    assert len(restored) == 24 and restored[0]["content"] == "alpha"
    run("/target two.test", ctx)
    assert "not found" in run("/sessions resume alpha", ctx)
    run("/target one.test", ctx)
    run("/delete confirm one.test", ctx)
    run("/target one.test", ctx)
    assert "No saved" in run("/sessions", ctx)


def test_private_attachments_and_single_finding_report():
    ctx = {"history": [{"role": "assistant", "content": "private-chat"}]}
    run("/target one.test", ctx)
    run("/program set demo", ctx)
    run("/findings add low First", ctx)
    run("/findings add high private-other", ctx)
    run('/findings set 1 impact "Outdated <script> token=hidden"', ctx)
    run("/findings evidence 1 visible-note", ctx)
    source = Path("screen capture.png")
    source.write_bytes(b"private-file")
    Path("link.png").symlink_to(source)
    assert "regular file" in run("/findings attach 1 link.png", ctx)
    assert "Unknown" in run("/findings attach 3 link.png", ctx)
    assert "Saved" in run('/findings attach 1 "screen capture.png"', ctx)
    meta = tasks.create_or_load_target("one.test").findings[0]["attachments"][0]
    stored = Path(tasks.get_target_path("one.test")).parent / meta["file"]
    assert stored.read_bytes() == source.read_bytes()
    assert stored.stat().st_mode & 0o777 == 0o600
    for fmt in ("json", "html", "md", "text"):
        path = Path("draft." + fmt)
        cmd = f"/report 1 {fmt} {path}"
        assert "Wrote" in run(cmd, ctx)
        content = path.read_text()
        assert all(x in content for x in ("demo", "First", "visible-note", "Outdated", meta["sha256"]))
        assert not any(x in content for x in ("hidden", "private-other", "private-chat", "private-file"))
        assert "already exists" in run(cmd, ctx)
    assert "<script>" not in Path("draft.html").read_text()
    run("/delete confirm one.test", ctx)
    assert not stored.exists() and source.exists() and path.exists()


def test_user_saved_reply_is_unverified_and_separate_from_evidence():
    ctx = {}
    run("/target demo.test", ctx)
    assert "No assistant" in run("/findings draft", ctx)
    ctx["history"] = [{"role": "user", "content": "private prompt"},
                      {"role": "assistant", "content": "Review <script> token=hidden"}]
    assert "Saved" in run("/findings draft Review notes", ctx)
    assert "already saved" in run("/findings draft", ctx)
    item, = tasks.create_or_load_target("demo.test").findings
    assert item["status"] == "draft" and item["severity"] == "info"
    assert item["type"] == "Review notes" and item["raw_evidence"] == []
    assert "hidden" not in item["ai_note"]
    run("/report 1 html review.html", ctx)
    report = Path("review.html").read_text()
    assert "Unverified AI note" in report and "No notes" in report
    assert "private prompt" not in report and "<script>" not in report
    run("/target other.test", ctx)
    assert "No findings" in run("/findings", ctx)


def test_nvidia_picker_filters_catalog_and_failed_chat_ids(monkeypatch):
    monkeypatch.setattr(ai_utils, "_nim_unavailable", set())
    monkeypatch.setenv("NVIDIA_API_KEY", "fake-private")
    model = ai_utils.NVIDIA_DEFAULT_MODEL
    def get(url, **kwargs):
        assert "headers" not in kwargs
        if "localhost" in url:
            return Mock(status_code=503)
        assert url == "https://integrate.api.nvidia.com/v1/models"
        result = Mock(status_code=200)
        result.json.return_value = {"data": [{"id": name} for name in
                                    (model, ai_utils._NIM_OLD_DEFAULT, "vendor/embed", model)]}
        return result

    monkeypatch.setattr(ai_utils.requests, "get", get)
    def names():
        return [m["name"] for m in ai_utils.list_available_models() if m["provider"] == "nvidia"]
    assert names() == [model]
    for status in (404, 410):
        ai_utils._nim_unavailable.clear()
        monkeypatch.setattr(ai_utils.requests, "post", Mock(return_value=Mock(status_code=status)))
        assert str(status) in ai_utils.call_nvidia("hello", "dummy")
        assert names() == []
    ai_utils._nim_unavailable.clear()
    monkeypatch.setattr(ai_utils.requests, "get", Mock(side_effect=ai_utils.requests.Timeout))
    assert names() == []


def test_nvidia_default_and_custom_switch():
    old = ai_utils._NIM_OLD_DEFAULT
    ai_utils.save_config({"ai_provider": "nvidia", "ai_model": old,
                          "synthesizer_provider": "ollama", "synthesizer_model": "local"})
    cfg = ai_utils.load_config()
    assert cfg["orchestrator_model"] == cfg["ai_model"] == ai_utils.NVIDIA_DEFAULT_MODEL
    assert cfg["synthesizer_model"] == "local"
    run("/model nvidia vendor/new-chat", {})
    assert "unavailable" in run("/model nvidia " + old, {})
    assert ai_utils.load_config()["orchestrator_model"] == "vendor/new-chat"


def test_nvidia_timeout_and_late_tokens(monkeypatch):
    import threading
    release = threading.Event()
    finished = threading.Event()
    tokens = []

    def stalled(*args, **kwargs):
        release.wait(2)
        response = Mock(status_code=200)
        response.iter_lines.return_value = [b'data: {"choices":[{"delta":{"content":"late"}}]}']
        response.close.side_effect = finished.set
        return response

    post = Mock(side_effect=stalled)
    monkeypatch.setattr(ai_utils.requests, "post", post)
    try:
        result, usage = ai_utils.call_nvidia("hello", "fake-private", timeout=0.1,
                                              on_token=tokens.append, return_usage=True)
        assert "No visible reply" in result and "fake-private" not in result and usage is None
    finally:
        release.set()
    assert finished.wait(2) and not tokens
    assert post.call_count == 1


def test_nvidia_no_hidden_reasoning_or_blank_replies(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = {"choices": [{"message": {"reasoning_content": "private"}}]}
    response.iter_lines.return_value = [b'data: {"choices":[{"delta":{"reasoning_content":"private"}}]}']
    monkeypatch.setattr(ai_utils.requests, "post", Mock(return_value=response))
    for tools in (None, [{"type": "function"}]):
        result = ai_utils.call_nvidia("hello", "dummy", tools=tools)
        assert "no answer" in result and "private" not in result


def test_nvidia_dynamic_catalog(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = {"data": [
        {"id": "vendor/new-model"}, {"id": "vendor/new-model"},
        {"id": "vendor/embed-1"}, {"id": "vendor/reranker-1"},
        {"id": "vendor/unknown", "supported_endpoints": ["/v1/embeddings"]},
        {"id": "vendor/chat", "supported_endpoints": ["/v1/chat/completions"]},
        {"id": "vendor/nonchat", "capabilities": {"chat": False}},
        {"id": "bad|name"}, {"id": []}, None, {"id": ai_utils.NVIDIA_DEFAULT_MODEL},
    ]}
    monkeypatch.setattr(ai_utils.requests, "get", Mock(return_value=response))
    assert ai_utils._nim_suggestions() == [ai_utils.NVIDIA_DEFAULT_MODEL, "vendor/chat", "vendor/new-model"]
    response.json.return_value = {"data": [{"id": "new-vendor/future-model"}]}
    assert ai_utils._nim_suggestions() == ["new-vendor/future-model"]


def test_model_search_and_selection(monkeypatch):
    import asyncio
    from textual.widgets import OptionList
    from hellhound.core import tui, agent
    monkeypatch.setattr(tui, "_ai_readiness", lambda: [])
    monkeypatch.setattr(agent, "_AGENT", None)
    catalog = Mock(return_value=[{"name": name, "provider": "nvidia"}
                                 for name in ("vendor/first", "qwen/new-model")])
    monkeypatch.setattr(ai_utils, "list_available_models", catalog)

    async def exercise():
        app = tui.HellhoundApp()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("ctrl+s")
            await app.workers.wait_for_complete()
            await pilot.press("q", "w", "e", "n")
            await pilot.pause()
            rows = app.screen.query_one("#model-list", OptionList)
            assert rows.option_count == 1
            assert rows.get_option_at_index(0).id == "nvidia|qwen/new-model"
            await pilot.press("enter", "enter")
            await pilot.pause()
            assert ai_utils.load_config()["orchestrator_model"] == "qwen/new-model"
            catalog.assert_called_once()
    asyncio.run(exercise())


def test_custom_provider_isolation_and_switching(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "built-in-secret")
    monkeypatch.setattr(ai_utils.requests, "get", Mock(return_value=Mock(status_code=503)))
    post = Mock(return_value=Mock(status_code=200))
    post.return_value.json.return_value = {"choices": [{"message": {"content": "READY"}}]}
    monkeypatch.setattr(ai_utils.requests, "post", post)
    run("/provider add lab https://chat.example.test/v1/ vendor/first", {})
    run("/provider add lab https://chat.example.test/v1 vendor/second", {})
    assert "another endpoint" in run("/provider add lab https://other.test/v1 model", {})
    assert "vendor/first" in run("/model lab", {})
    assert "No key" in ai_utils.ask_neural_core("hello")
    post.assert_not_called()
    assert "Saved" in run("/apikey lab fake-lab-key", {})
    assert "fake-lab-key" not in run("/provider list", {})
    assert "vendor/second" in run("/model lab vendor/second", {})
    assert ai_utils.ask_neural_core("hello", system_prompt="hello") == "READY"
    args, kwargs = post.call_args
    assert args == ("https://chat.example.test/v1/chat/completions",)
    assert kwargs["headers"]["Authorization"] == "Bearer fake-lab-key"
    assert not kwargs["allow_redirects"]
    assert kwargs["json"]["model"] == "vendor/second"
    assert [m["name"] for m in ai_utils.list_available_models() if m["provider"] == "lab"] == [
        "vendor/first", "vendor/second"]
    post.return_value.status_code = 307
    assert "307" in ai_utils.ask_neural_core("hello")
    assert post.call_count == 2
    run("/model openai gpt-4o", {})
    ai_utils.ask_neural_core("hello", tools=[{"type": "function"}])
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer built-in-secret"


@pytest.mark.parametrize("name,url", [
    ("openai", "https://example.test"), ("main", "https://example.test"),
    ("lab", "http://public.example.test"), ("lab", "https://key@host.test"),
    ("lab", "https://host.test/v1?key=private"), ("lab", "file:///tmp"),
    ("lab", "https://example.test/v1/chat/completions"),
])
def test_invalid_custom_providers(name, url):
    assert "failed" in run(f"/provider add {name} {url} model", {})
    assert not ai_utils.load_config().get("custom_providers")


def test_custom_keyring_bound_to_endpoint(monkeypatch):
    import sys
    backend = Mock()
    monkeypatch.setitem(sys.modules, "keyring", backend)
    run("/provider add lab https://chat.example.test/v1 vendor/model", {})
    commands._cmd_apikey(["lab", "fake-secret"], {}, None, keyring=True)
    account = "lab@https://chat.example.test/v1"
    backend.set_password.assert_called_once_with("beast-community", account, "fake-secret")
    assert "fake-secret" not in ai_utils.CONFIG_FILE.read_text()
    backend.get_password.return_value = "fake-secret"
    monkeypatch.setattr(ai_utils, "call_ai", Mock(return_value="OK"))
    assert ai_utils.ask_neural_core("hello") == "OK"
    backend.get_password.assert_called_once_with("beast-community", account)


def test_custom_provider_in_terminal(monkeypatch):
    import asyncio
    from textual.widgets import Input, OptionList
    from hellhound.core import agent, tui
    monkeypatch.setattr(tui, "_ai_readiness", lambda: [])
    monkeypatch.setattr(agent, "_AGENT", None)
    monkeypatch.setattr(ai_utils.requests, "get", Mock(return_value=Mock(status_code=503)))

    async def exercise():
        app = tui.HellhoundApp()
        async with app.run_test(size=(120, 40)) as pilot:
            async def send(line):
                app.query_one("#prompt", tui.PromptArea).value = line
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()

            await send("/provider add lab https://chat.example.test/v1 vendor/demo")
            await send("/apikey lab")
            field = app.screen.query_one(Input)
            assert field.password
            field.value = "dummy-demo"
            await pilot.press("enter")
            await pilot.pause()
            assert ai_utils.load_config()["orchestrator_provider"] == "lab"
            assert not any("dummy-demo" in line for line in app._input_history)
            await pilot.press("ctrl+s")
            await app.workers.wait_for_complete()
            rows = app.screen.query_one("#model-list", OptionList)
            assert rows.get_option("lab|vendor/demo")
    asyncio.run(exercise())


def test_nvidia_repeated_failures_filtered_and_stalled_model_recoverable(monkeypatch):
    stalled = "minimaxai/minimax-m3.1-flash"
    monkeypatch.setattr(ai_utils, "_nim_unavailable", set(ai_utils._NIM_STALLED))
    for model in ("google/gemma-3-12b-it", "google/gemma-3-4b-it", "nvidia/cosmos-reason2-8b", stalled):
        assert not ai_utils._nim_chat_candidate({"id": model})
    response = Mock(status_code=200)
    response.iter_lines.return_value = [b'data: {"choices":[{"delta":{"content":"READY"}}]}']
    monkeypatch.setattr(ai_utils.requests, "post", Mock(return_value=response))
    assert ai_utils.call_nvidia("hello", "fake", model=stalled) == "READY"
    assert ai_utils._nim_chat_candidate({"id": stalled})
