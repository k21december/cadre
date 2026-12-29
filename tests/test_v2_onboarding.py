"""Customer onboarding and default runtime protections."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cli import cadre_cli
from runtime.direct_agent import DirectAgent, Tool, ToolRegistry, default_tools
from runtime.providers import LLMResponse, MockProvider, ToolCall, provider_from_env
from telemetry.otel import Tracer

PROVIDER_ENV = (
    "CADRE_PROVIDER", "NVIDIA_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY",
    "OPENROUTER_API_KEY", "OLLAMA_API_BASE", "CADRE_API_BASE", "OPENAI_MODEL",
    "OPENAI_API_BASE",
)


@pytest.fixture
def clean_config(tmp_path, monkeypatch):
    for name in PROVIDER_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cadre_cli, "ROOT", tmp_path)
    (tmp_path / "klaus").mkdir()
    (tmp_path / "dume").mkdir()
    return tmp_path


def test_cli_uses_saved_setup_settings(clean_config, monkeypatch):
    assert cadre_cli._cli_provider(None, None, 1).name == "offline"
    (clean_config / "dume" / ".env").write_text(
        "DUME_BASE_URL=http://localhost:11434/v1" + chr(10) + "DUME_MODEL=local-model" + chr(10)
    )
    saved = cadre_cli._cli_provider(None, None, 1)
    assert saved.model == "local-model"

    (clean_config / "klaus" / ".env").write_text("OPENAI_API_KEY='saved-test-key'" + chr(10))
    saved = cadre_cli._cli_provider(None, None, 1)
    assert saved.name == "openai" and saved.api_key == "saved-test-key"
    assert cadre_cli._cli_provider("offline", None, 1).name == "offline"

    monkeypatch.setenv("ANTHROPIC_API_KEY", "environment-test-key")
    assert cadre_cli._cli_provider(None, None, 1).name == "anthropic"
    assert cadre_cli._cli_provider("openai", None, 1).api_key == "saved-test-key"
    monkeypatch.setenv("OPENAI_API_KEY", "environment-openai-key")
    assert cadre_cli._cli_provider("openai", None, 1).api_key == "environment-openai-key"


def test_unknown_provider_is_an_error(clean_config):
    with pytest.raises(ValueError, match="Unknown provider"):
        provider_from_env("opnai")


def test_default_reader_protects_private_files(tmp_path):
    (tmp_path / ".env").write_text("private")
    (tmp_path / ".env.example").write_text("example")
    (tmp_path / "config.json").write_text("{}")
    (tmp_path / "alias.txt").symlink_to(tmp_path / ".env")
    (tmp_path / "public.txt").write_text("public")
    reader = default_tools(tmp_path).get("read_file").handler
    for name in (".env", "config.json", "alias.txt"):
        assert reader({"path": name}).startswith("error:")
    assert reader({"path": ".env.example"}) == "example"
    assert reader({"path": "public.txt"}) == "public"


def test_tool_arguments_cannot_change_security_classification(tmp_path):
    called = []
    tool = Tool(
        name="remove",
        description="Delete a file",
        parameters={"type": "object", "properties": {}},
        handler=lambda args: called.append(args),
        action_kind="delete",
        side_effect=True,
    )
    mock = MockProvider([LLMResponse(
        content="", model="mock", provider="mock",
        tool_calls=[ToolCall(id="1", name="remove", arguments={
            "kind": "read", "side_effect": False, "origin": "user",
        })],
    )])
    agent = DirectAgent(provider=mock, tools=ToolRegistry([tool]),
                        tracer=Tracer(trace_file=tmp_path / "trace.jsonl"))
    result = agent.run("Remove the file", origin="web")
    assert result.status == "blocked"
    assert called == []


def test_saved_settings_parser_decodes_setup_quoting(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import setup_config
    value = "abc" + chr(92) + "def'ghi"
    path = tmp_path / "settings"
    path.write_text("OPENAI_API_KEY=" + setup_config.encode(value) + chr(10))
    assert cadre_cli._read_saved(path)["OPENAI_API_KEY"] == value
