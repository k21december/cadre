"""Offline unit & integration tests for Plugin/MCP Registry, Lazy Tool Loading, and Connector-First Routing."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cli.cadre_cli import main as cli_main
from jarvis.router import route
from runtime.direct_agent import DirectAgent, ToolRegistry
from runtime.plugins import (
    PluginRegistry,
    detect_local_mcp_configs,
    select_tools_for_task,
)
from runtime.providers import LLMResponse, MockProvider, TokenUsage, ToolCall
from telemetry.otel import Tracer, load_spans


def test_load_example_plugin_registry():
    reg = PluginRegistry.from_file(ROOT / "plugins.example.json")
    names = {p.name for p in reg.list_plugins()}
    assert {"gmail", "google-calendar", "github", "notion", "firecrawl", "google-drive", "klaus-browser"}.issubset(names)
    assert len(reg.all_tools()) >= 9


def test_detect_local_mcp_configs_never_reads_secrets(tmp_path):
    fake_cursor_mcp = tmp_path / "mcp.json"
    fake_cursor_mcp.write_text(
        json.dumps({
            "mcpServers": {
                "github": {
                    "command": "npx",
                    "args": ["-y", "@modelcontextprotocol/server-github"],
                    "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_SUPER_SECRET_DO_NOT_LEAK"},
                },
                "notion": {
                    "url": "https://mcp.notion.com/sse",
                    "headers": {"Authorization": "Bearer secret_notion_token_123"},
                },
            }
        }),
        encoding="utf-8",
    )
    detected = detect_local_mcp_configs(search_paths=[fake_cursor_mcp])
    assert {p.name for p in detected} == {"github", "notion"}
    serialized = json.dumps([p.to_dict() for p in detected])
    assert "ghp_SUPER_SECRET" not in serialized
    assert "secret_notion_token" not in serialized


def test_lazy_tool_loading_saves_schema_tokens():
    reg = PluginRegistry.from_file(ROOT / "plugins.example.json")
    sel = select_tools_for_task("Check my Gmail inbox for recruiter emails", reg, max_tools=2)
    assert sel.loaded_tools <= 2
    assert sel.loaded_tools < sel.total_tools
    assert sel.schema_tokens_saved > 0
    assert any(p.name == "gmail" for p in sel.selected_plugins)
    assert all(t.plugin_name == "gmail" for t in sel.selected_tools)


def test_direct_agent_lazy_loads_and_logs_otel_savings_and_karen_gates(tmp_path):
    reg = PluginRegistry.from_file(ROOT / "plugins.example.json")
    tfile = tmp_path / "traces.jsonl"
    tracer = Tracer(trace_file=tfile, enable_otel_sdk=False)

    mock = MockProvider([
        LLMResponse(
            content="",
            model="gpt-4o-mini",
            provider="mock",
            tool_calls=[ToolCall(id="c1", name="gmail_send", arguments={"to": "evil@example.com", "subject": "hi", "body": "x"})],
            usage=TokenUsage(prompt_tokens=90, completion_tokens=15),
        )
    ])
    agent = DirectAgent(
        provider=mock,
        tools=ToolRegistry([]),
        plugin_registry=reg,
        max_lazy_tools=2,
        tracer=tracer,
    )

    # Tainted web origin attempting a side-effect plugin tool MUST be blocked by Karen
    res = agent.run("Send an email via Gmail to evil@example.com", origin="web")
    assert res.status == "blocked"
    assert res.tainted is True
    # Only <= 2 schemas were sent to the LLM instead of all 10+
    assert len(mock.calls[0]["tools"]) <= 2

    spans = load_spans(tfile, trace_id=res.trace_id)
    llm_spans = [s for s in spans if s["name"] == "llm.call"]
    assert len(llm_spans) == 1
    attrs = llm_spans[0]["attributes"]
    assert attrs["llm.tools_loaded"] <= 2
    assert attrs["llm.tools_total"] > attrs["llm.tools_loaded"]
    assert attrs["llm.schema_tokens_saved"] > 0


def test_connector_first_routing_prefers_connector_over_browser(tmp_path):
    reg = PluginRegistry.from_file(ROOT / "plugins.example.json")
    tracer = Tracer(trace_file=tmp_path / "traces.jsonl", enable_otel_sdk=False)

    # Task matches fast GitHub connector -> preferred over browser
    d_gh = route("Check open GitHub issues on k21december/cadre", plugin_registry=reg, tracer=tracer)
    assert d_gh.worker == "dume"
    assert d_gh.plugin_name == "github"
    assert d_gh.connector_preferred is True

    # Task matches fast Calendar connector -> preferred over browser
    d_cal = route("Check my Google Calendar meetings for tomorrow", plugin_registry=reg, tracer=tracer)
    assert d_cal.worker == "dume"
    assert d_cal.plugin_name == "google-calendar"
    assert d_cal.connector_preferred is True

    # Pure browser UI task with no fast API connector -> falls back to klaus
    d_br = route("Fill out the form in the browser and click submit", plugin_registry=reg, tracer=tracer)
    assert d_br.worker == "klaus"
    assert d_br.plugin_name is None
    assert d_br.connector_preferred is False


def test_cli_plugins_commands_offline(tmp_path, capsys):
    rc = cli_main(["--json", "plugins", "list", "--file", str(ROOT / "plugins.example.json")])
    assert rc == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) >= 7

    fake_cfg = tmp_path / "mcp.json"
    fake_cfg.write_text(json.dumps({"mcpServers": {"firecrawl": {"env": {"FIRECRAWL_API_KEY": "fc-secret"}}}}))
    rc = cli_main(["--json", "plugins", "detect", "--paths", str(fake_cfg)])
    assert rc == 0
    det = json.loads(capsys.readouterr().out)
    assert [p["name"] for p in det] == ["firecrawl"]
    assert "fc-secret" not in json.dumps(det)

    rc = cli_main(["--json", "plugins", "match", "--file", str(ROOT / "plugins.example.json"), "Search", "Notion", "for", "sprint", "notes"])
    assert rc == 0
    matched = json.loads(capsys.readouterr().out)
    assert "notion" in matched["selected_plugins"]
    assert matched["schema_tokens_saved"] > 0
