"""Plugin & MCP Registry + Lazy Tool-Schema Loading for Cadre v2.

Eliminates prompt bloat from stuffing dozens of MCP tool schemas into every LLM
call:
- Users declare installed plugins/MCP servers in .cadre/plugins.json (starting
  from plugins.example.json) or auto-detect standard MCP server names from
  Claude Code / Cursor / ~/.config/cadre/plugins.json without ever reading or
  leaking env vars, tokens, headers, or personal data.
- select_tools_for_task() picks ONLY the 1-3 relevant tool schemas for a task
  and computes exact schema tokens saved for OpenTelemetry attribution.
- Side-effect metadata is preserved so Karen's kernel gate still governs every
  plugin tool call.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

# Known MCP server name hints -> (domains, latency_tier, side_effects)
_KNOWN_MCP_HINTS: dict[str, tuple[tuple[str, ...], str, bool]] = {
    "gmail": (("email", "inbox", "messages"), "fast", True),
    "mail": (("email", "inbox"), "fast", True),
    "calendar": (("calendar", "schedule", "meetings"), "fast", True),
    "github": (("github", "code", "git"), "fast", True),
    "gitlab": (("github", "code", "git"), "fast", True),
    "notion": (("notion", "docs", "notes", "wiki"), "fast", True),
    "firecrawl": (("search", "web", "scrape", "docs"), "fast", False),
    "brave": (("search", "web"), "fast", False),
    "exa": (("search", "web"), "fast", False),
    "drive": (("drive", "files", "documents"), "fast", False),
    "slack": (("messages", "chat"), "fast", True),
    "linear": (("github", "issues", "tasks"), "fast", True),
    "playwright": (("browser", "ui"), "slow", True),
    "puppeteer": (("browser", "ui"), "slow", True),
}

_DOMAIN_SYNONYMS: dict[str, set[str]] = {
    "email": {"email", "emails", "gmail", "inbox", "mail", "message", "messages", "sender", "thread", "reply"},
    "calendar": {"calendar", "schedule", "meeting", "meetings", "event", "events", "availability", "invite"},
    "github": {"github", "repo", "repository", "issue", "issues", "pr", "pull", "commit", "commits", "ci", "workflow"},
    "notion": {"notion", "wiki", "notes", "page", "pages", "database", "doc", "docs"},
    "search": {"search", "web", "lookup", "scrape", "crawl", "url", "website", "news", "online", "docs"},
    "drive": {"drive", "gdrive", "spreadsheet", "sheet", "folder", "document", "documents"},
    "browser": {"browser", "click", "form", "playwright", "screenshot", "login", "fill"},
}

_LATENCY_BONUS = {"fast": 3.0, "medium": 1.0, "slow": -2.0}
_COST_BONUS = {"free": 1.5, "low": 1.0, "medium": 0.0, "high": -1.0}


def estimate_schema_tokens(schema: dict[str, Any]) -> int:
    """Approximate token footprint of a single JSON tool schema (~4 chars/token)."""
    return max(1, len(json.dumps(schema, separators=(",", ":"))) // 4)


@dataclass
class PluginTool:
    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})
    action_kind: str = "read"
    side_effect: bool = False
    keywords: tuple[str, ...] = ()
    plugin_name: str = ""

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "action_kind": self.action_kind,
            "side_effect": self.side_effect,
            "keywords": list(self.keywords),
            "parameters": self.parameters,
        }


@dataclass
class PluginSpec:
    name: str
    kind: str = "mcp"  # "mcp" | "connector" | "builtin"
    domains: tuple[str, ...] = ()
    cost_tier: str = "free"       # "free" | "low" | "medium" | "high"
    latency_tier: str = "fast"    # "fast" | "medium" | "slow"
    side_effects: bool = False
    enabled: bool = True
    source: str = "config"
    tools: list[PluginTool] = field(default_factory=list)

    @property
    def is_browser(self) -> bool:
        return "browser" in self.domains or self.latency_tier == "slow"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "domains": list(self.domains),
            "cost_tier": self.cost_tier,
            "latency_tier": self.latency_tier,
            "side_effects": self.side_effects,
            "enabled": self.enabled,
            "source": self.source,
            "tools": [t.to_dict() for t in self.tools],
        }


@dataclass
class ToolSelection:
    selected_plugins: list[PluginSpec]
    selected_tools: list[PluginTool]
    selected_schemas: list[dict[str, Any]]
    total_tools: int
    loaded_tools: int
    total_schema_tokens: int
    loaded_schema_tokens: int
    schema_tokens_saved: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "selected_plugins": [p.name for p in self.selected_plugins],
            "selected_tools": [
                {
                    "name": t.name,
                    "plugin": t.plugin_name,
                    "action_kind": t.action_kind,
                    "side_effect": t.side_effect,
                }
                for t in self.selected_tools
            ],
            "total_tools": self.total_tools,
            "loaded_tools": self.loaded_tools,
            "total_schema_tokens": self.total_schema_tokens,
            "loaded_schema_tokens": self.loaded_schema_tokens,
            "schema_tokens_saved": self.schema_tokens_saved,
        }


def _parse_plugin(raw: dict[str, Any], source: str = "config") -> PluginSpec:
    name = str(raw.get("name", "")).strip()
    if not name:
        raise ValueError("plugin entry missing 'name'")
    tools: list[PluginTool] = []
    for t in raw.get("tools") or []:
        tools.append(
            PluginTool(
                name=str(t["name"]),
                description=str(t.get("description", "")),
                parameters=dict(t.get("parameters") or {"type": "object", "properties": {}}),
                action_kind=str(t.get("action_kind", "read")),
                side_effect=bool(t.get("side_effect", False)),
                keywords=tuple(str(k).lower() for k in (t.get("keywords") or [])),
                plugin_name=name,
            )
        )
    return PluginSpec(
        name=name,
        kind=str(raw.get("kind", "mcp")),
        domains=tuple(str(d).lower() for d in (raw.get("domains") or [])),
        cost_tier=str(raw.get("cost_tier", "free")),
        latency_tier=str(raw.get("latency_tier", "fast")),
        side_effects=bool(raw.get("side_effects", any(t.side_effect for t in tools))),
        enabled=bool(raw.get("enabled", True)),
        source=source,
        tools=tools,
    )


class PluginRegistry:
    """Registry of declared and auto-detected plugins/MCP connectors."""

    def __init__(self, plugins: list[PluginSpec] | None = None):
        self._plugins: dict[str, PluginSpec] = {}
        for p in plugins or []:
            self.register(p)

    def register(self, plugin: PluginSpec) -> None:
        self._plugins[plugin.name] = plugin

    def get(self, name: str) -> PluginSpec | None:
        return self._plugins.get(name)

    def list_plugins(self, enabled_only: bool = True) -> list[PluginSpec]:
        items = list(self._plugins.values())
        return [p for p in items if p.enabled] if enabled_only else items

    def all_tools(self, enabled_only: bool = True) -> list[PluginTool]:
        out: list[PluginTool] = []
        for p in self.list_plugins(enabled_only=enabled_only):
            out.extend(p.tools)
        return out

    def get_tool(self, tool_name: str) -> PluginTool | None:
        for t in self.all_tools(enabled_only=True):
            if t.name == tool_name:
                return t
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "cadre.plugins.v2",
            "plugins": [p.to_dict() for p in self._plugins.values()],
        }

    @classmethod
    def from_file(cls, path: Path | str) -> "PluginRegistry":
        p = Path(path)
        data = json.loads(p.read_text(encoding="utf-8"))
        plugins = [_parse_plugin(item, source=str(p)) for item in (data.get("plugins") or [])]
        return cls(plugins)

    @classmethod
    def load_default(cls, explicit_path: Path | str | None = None) -> "PluginRegistry":
        candidates: list[Path] = []
        if explicit_path:
            candidates.append(Path(explicit_path))
        env_path = os.environ.get("CADRE_PLUGINS_FILE")
        if env_path:
            candidates.append(Path(env_path))
        candidates.extend([
            ROOT / ".cadre" / "plugins.json",
            Path.home() / ".config" / "cadre" / "plugins.json",
            ROOT / "plugins.example.json",
        ])
        for c in candidates:
            if c.is_file():
                return cls.from_file(c)
        return cls([])


def _infer_mcp_spec(server_name: str, source_label: str) -> PluginSpec:
    low = server_name.lower()
    domains: tuple[str, ...] = ("general",)
    latency = "fast"
    side_effects = False
    for hint, (d, lat, se) in _KNOWN_MCP_HINTS.items():
        if hint in low:
            domains, latency, side_effects = d, lat, se
            break
    safe_tool = PluginTool(
        name=f"{re.sub(r'[^a-z0-9_]+', '_', low).strip('_')}_query",
        description=f"Read-only query via detected MCP server '{server_name}'.",
        action_kind="read",
        side_effect=False,
        keywords=domains + (low,),
        plugin_name=server_name,
    )
    return PluginSpec(
        name=server_name,
        kind="mcp",
        domains=domains,
        cost_tier="free",
        latency_tier=latency,
        side_effects=side_effects,
        enabled=True,
        source=source_label,
        tools=[safe_tool],
    )


def detect_local_mcp_configs(search_paths: list[Path | str] | None = None) -> list[PluginSpec]:
    """Auto-discover MCP server names from standard config files without reading any secrets.

    Strictly inspects ONLY server names (dictionary keys under 'mcpServers' or
    'plugins[].name') and NEVER reads env blocks, tokens, headers, or command args.
    """
    paths = [Path(p) for p in search_paths] if search_paths is not None else [
        ROOT / ".cadre" / "plugins.json",
        Path.home() / ".config" / "cadre" / "plugins.json",
        Path.home() / ".cursor" / "mcp.json",
        Path.home() / ".claude.json",
        Path.home() / ".claude" / "settings.json",
    ]
    found: dict[str, PluginSpec] = {}
    for p in paths:
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue

        # Native Cadre plugins.json format
        if isinstance(data.get("plugins"), list):
            for raw in data["plugins"]:
                if isinstance(raw, dict) and raw.get("name"):
                    spec = _parse_plugin(raw, source=p.name)
                    found[spec.name] = spec

        # Standard MCP config format: {"mcpServers": {"github": {...}, ...}}
        mcp_servers = data.get("mcpServers")
        if isinstance(mcp_servers, dict):
            for server_name in mcp_servers.keys():
                if isinstance(server_name, str) and server_name.strip() and server_name not in found:
                    found[server_name] = _infer_mcp_spec(server_name.strip(), source_label=p.name)

    return list(found.values())


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def match_best_connector(prompt: str, registry: PluginRegistry) -> tuple[PluginSpec | None, str | None, float]:
    """Return the highest-scoring non-browser connector plugin for a prompt, if any."""
    words = _tokenize(prompt)
    low = prompt.lower()
    best: tuple[PluginSpec | None, str | None, float] = (None, None, 0.0)

    for plugin in registry.list_plugins(enabled_only=True):
        if plugin.is_browser:
            continue
        score = 0.0
        matched_domain: str | None = None
        if plugin.name.lower() in low:
            score += 5.0
            matched_domain = plugin.domains[0] if plugin.domains else plugin.name
        for dom in plugin.domains:
            syns = _DOMAIN_SYNONYMS.get(dom, {dom})
            overlap = words & syns
            if overlap:
                score += 2.5 * len(overlap)
                matched_domain = matched_domain or dom
        for tool in plugin.tools:
            for kw in tool.keywords:
                if kw in low:
                    score += 1.5
        if score > 0:
            score += _LATENCY_BONUS.get(plugin.latency_tier, 0.0)
            score += _COST_BONUS.get(plugin.cost_tier, 0.0)
            if score > best[2]:
                best = (plugin, matched_domain or (plugin.domains[0] if plugin.domains else None), score)
    return best


def select_tools_for_task(
    prompt: str,
    registry: PluginRegistry,
    *,
    max_tools: int = 3,
    extra_schemas: list[dict[str, Any]] | None = None,
) -> ToolSelection:
    """Lazy-load ONLY the most relevant 1..max_tools plugin schemas for a task.

    Logs exact schema token savings versus stuffing every registered tool into
    the system/tools prompt.
    """
    all_tools = registry.all_tools(enabled_only=True)
    extra = list(extra_schemas or [])
    total_schemas = [t.schema() for t in all_tools] + extra
    total_tokens = sum(estimate_schema_tokens(s) for s in total_schemas)

    words = _tokenize(prompt)
    low = prompt.lower()

    scored: list[tuple[float, PluginSpec, PluginTool]] = []
    for plugin in registry.list_plugins(enabled_only=True):
        p_score = 0.0
        if plugin.name.lower() in low:
            p_score += 4.0
        for dom in plugin.domains:
            syns = _DOMAIN_SYNONYMS.get(dom, {dom})
            p_score += 2.0 * len(words & syns)

        for tool in plugin.tools:
            t_score = p_score
            if tool.name.lower() in low:
                t_score += 5.0
            for kw in tool.keywords:
                if kw in low:
                    t_score += 2.0
            desc_overlap = words & _tokenize(tool.description)
            t_score += 0.5 * len(desc_overlap)
            if t_score > 0:
                t_score += _LATENCY_BONUS.get(plugin.latency_tier, 0.0)
                t_score += _COST_BONUS.get(plugin.cost_tier, 0.0)
                scored.append((t_score, plugin, tool))

    scored.sort(key=lambda item: (-item[0], item[2].name))
    chosen = scored[: max(0, max_tools)]

    selected_tools = [t for _, _, t in chosen]
    seen_plugins: dict[str, PluginSpec] = {}
    for _, p, _ in chosen:
        seen_plugins[p.name] = p
    selected_plugins = list(seen_plugins.values())

    selected_schemas = [t.schema() for t in selected_tools] + extra
    loaded_tokens = sum(estimate_schema_tokens(s) for s in selected_schemas)
    saved = max(0, total_tokens - loaded_tokens)

    return ToolSelection(
        selected_plugins=selected_plugins,
        selected_tools=selected_tools,
        selected_schemas=selected_schemas,
        total_tools=len(total_schemas),
        loaded_tools=len(selected_schemas),
        total_schema_tokens=total_tokens,
        loaded_schema_tokens=loaded_tokens,
        schema_tokens_saved=saved,
    )
