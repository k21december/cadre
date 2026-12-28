"""Provider-agnostic direct HTTP clients for Cadre v2.

Talks straight to any OpenAI-compatible API (NVIDIA NIM / Nemotron, OpenAI,
OpenRouter, local Ollama) or Anthropic Messages API using Python's stdlib
urllib.request — no Claude Code or Grok Bot wrapper required.

Claude Code and Grok Bot remain supported as *optional* plug-in adapters.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from telemetry.otel import estimate_cost_usd


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so Authorization / x-api-key headers never leak cross-host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirects are not followed", headers, fp)


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMResponse:
    content: str
    model: str
    provider: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: TokenUsage = field(default_factory=TokenUsage)
    cost_usd: float = 0.0
    finish_reason: str = "stop"


class Provider:
    """Base interface for all direct model providers."""

    name: str = "base"
    model: str = "unknown"

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> LLMResponse:
        raise NotImplementedError


def _strip_think(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


class OpenAICompatibleProvider(Provider):
    """Direct HTTP client for NVIDIA NIM, OpenAI, OpenRouter, Ollama, or any OpenAI-compatible endpoint."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        name: str = "openai-compatible",
        timeout: int = 45,
        extra_headers: dict[str, str] | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.name = name
        self.timeout = timeout
        self.extra_headers = dict(extra_headers or {})

    def _build_payload(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("parameters", {"type": "object", "properties": {}}),
                    },
                }
                for t in tools
            ]
        return payload

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> LLMResponse:
        payload = self._build_payload(messages, tools, temperature, max_tokens)
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=self.timeout) as resp:
            data = json.load(resp)

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = _strip_think(msg.get("content") or "")

        parsed_calls: list[ToolCall] = []
        for idx, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            if isinstance(raw_args, str):
                try:
                    args = json.loads(raw_args)
                except json.JSONDecodeError:
                    args = {"raw": raw_args}
            elif isinstance(raw_args, dict):
                args = raw_args
            else:
                args = {}
            parsed_calls.append(
                ToolCall(
                    id=str(tc.get("id") or f"call_{idx}"),
                    name=str(fn.get("name") or ""),
                    arguments=args,
                )
            )

        raw_usage = data.get("usage") or {}
        prompt_details = raw_usage.get("prompt_tokens_details") or {}
        usage = TokenUsage(
            prompt_tokens=int(raw_usage.get("prompt_tokens", 0)),
            completion_tokens=int(raw_usage.get("completion_tokens", 0)),
            cached_tokens=int(prompt_details.get("cached_tokens", 0)),
        )
        cost = estimate_cost_usd(self.model, usage.prompt_tokens, usage.completion_tokens, usage.cached_tokens)
        return LLMResponse(
            content=content,
            model=self.model,
            provider=self.name,
            tool_calls=parsed_calls,
            usage=usage,
            cost_usd=cost,
            finish_reason=str(choice.get("finish_reason") or ("tool_calls" if parsed_calls else "stop")),
        )


class AnthropicProvider(Provider):
    """Direct HTTP client for Anthropic Messages API (no Claude Code wrapper required)."""

    def __init__(
        self,
        api_key: str,
        model: str = "claude-sonnet-4-20250514",
        base_url: str = "https://api.anthropic.com",
        timeout: int = 45,
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.name = "anthropic"
        self.timeout = timeout

    def _build_payload(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        system_parts: list[str] = []
        converted: list[dict[str, Any]] = []
        for m in messages:
            role = m.get("role")
            if role == "system":
                system_parts.append(str(m.get("content", "")))
            elif role == "tool":
                converted.append({
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": m.get("tool_call_id", "call_0"),
                        "content": str(m.get("content", "")),
                    }],
                })
            else:
                converted.append({"role": role, "content": m.get("content", "")})

        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": converted,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        if tools:
            payload["tools"] = [
                {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "input_schema": t.get("parameters", {"type": "object", "properties": {}}),
                }
                for t in tools
            ]
        return payload

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> LLMResponse:
        payload = self._build_payload(messages, tools, temperature, max_tokens)
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }
        req = urllib.request.Request(
            f"{self.base_url}/v1/messages",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=self.timeout) as resp:
            data = json.load(resp)

        text_parts: list[str] = []
        calls: list[ToolCall] = []
        for block in data.get("content") or []:
            btype = block.get("type")
            if btype == "text":
                text_parts.append(str(block.get("text", "")))
            elif btype == "tool_use":
                calls.append(
                    ToolCall(
                        id=str(block.get("id") or f"tu_{len(calls)}"),
                        name=str(block.get("name") or ""),
                        arguments=dict(block.get("input") or {}),
                    )
                )

        raw_usage = data.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=int(raw_usage.get("input_tokens", 0)),
            completion_tokens=int(raw_usage.get("output_tokens", 0)),
            cached_tokens=int(raw_usage.get("cache_read_input_tokens", 0)),
        )
        cost = estimate_cost_usd(self.model, usage.prompt_tokens, usage.completion_tokens, usage.cached_tokens)
        return LLMResponse(
            content="\n".join(text_parts).strip(),
            model=self.model,
            provider=self.name,
            tool_calls=calls,
            usage=usage,
            cost_usd=cost,
            finish_reason=str(data.get("stop_reason") or "end_turn"),
        )


class OfflineProvider(Provider):
    """Zero-key deterministic provider for offline demos, local triage, and CI tests."""

    name = "offline"
    model = "offline-deterministic"

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> LLMResponse:
        last_user = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user = str(m.get("content", ""))
                break
        words = set(re.findall(r"[a-z]+", last_user.lower()))
        if words & {"urgent", "outage", "failed", "failing", "security", "deadline"}:
            label = "urgent"
        elif words & {"newsletter", "unsubscribe", "promotion", "sale"}:
            label = "ignore"
        else:
            label = "routine"
        reply = f"OFFLINE: deterministic reply ({label}) for: {last_user[:120]}"
        prompt_tokens = max(1, sum(len(str(m.get("content", ""))) for m in messages) // 4)
        completion_tokens = max(1, len(reply) // 4)
        return LLMResponse(
            content=reply,
            model=self.model,
            provider=self.name,
            usage=TokenUsage(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
            cost_usd=0.0,
        )


class MockProvider(Provider):
    """Scripted provider for deterministic unit/integration tests and trace replay."""

    def __init__(self, responses: list[LLMResponse], model: str = "mock-model"):
        self._responses = list(responses)
        self.model = model
        self.name = "mock"
        self.calls: list[dict[str, Any]] = []

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> LLMResponse:
        self.calls.append({"messages": list(messages), "tools": tools})
        if not self._responses:
            return LLMResponse(content="(no more mock responses)", model=self.model, provider=self.name)
        return self._responses.pop(0)


class ClaudeCodeAdapter:
    """Optional plug-in adapter for Claude Code CLI. Never required by Cadre v2."""

    def __init__(self, binary: str = "claude"):
        self.binary = binary

    def available(self) -> bool:
        return shutil.which(self.binary) is not None

    def run(self, prompt: str, cwd: str | None = None, timeout: int = 120) -> str:
        if not self.available():
            raise RuntimeError(f"optional adapter '{self.binary}' is not installed")
        proc = subprocess.run(
            [self.binary, "-p", prompt],
            cwd=cwd,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or f"claude exited with {proc.returncode}")
        return proc.stdout.strip()


class GrokBotAdapter:
    """Optional webhook frontend adapter for Grok Bot. Never required by Cadre v2."""

    def __init__(self, webhook_url: str | None = None):
        self.webhook_url = webhook_url or os.environ.get("CADRE_GROKBOT_WEBHOOK", "")

    def available(self) -> bool:
        return bool(self.webhook_url)

    def format_relay(self, task_id: str, summary: str, status: str) -> dict[str, Any]:
        return {
            "adapter": "grok-bot-optional",
            "task_id": task_id,
            "status": status,
            "summary": summary,
        }


def provider_from_env(
    provider_name: str | None = None,
    model: str | None = None,
    tier: int = 1,
) -> Provider:
    """Resolve a direct model provider from environment variables, falling back to OfflineProvider."""
    choice = (provider_name or os.environ.get("CADRE_PROVIDER") or "auto").lower()
    supported = {"auto", "offline", "nvidia", "nemotron", "anthropic", "openai",
                 "openrouter", "ollama", "local"}
    if choice not in supported:
        raise ValueError(
            f"Unknown provider '{choice}'. Choose from: auto, offline, openai, anthropic, "
            "nvidia, openrouter, ollama."
        )

    if choice == "offline":
        return OfflineProvider()

    if choice in ("auto", "nvidia", "nemotron"):
        nv_key = os.environ.get("NVIDIA_API_KEY", "").strip()
        if nv_key and (choice != "auto" or tier <= 1 or not os.environ.get("ANTHROPIC_API_KEY")):
            return OpenAICompatibleProvider(
                base_url=os.environ.get("NVIDIA_API_BASE", "https://integrate.api.nvidia.com/v1"),
                model=model or os.environ.get("NVIDIA_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
                api_key=nv_key,
                name="nvidia",
            )
        if choice in ("nvidia", "nemotron"):
            raise ValueError("NVIDIA_API_KEY is not set")

    if choice in ("auto", "anthropic"):
        ant_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if ant_key:
            return AnthropicProvider(
                api_key=ant_key,
                model=model or os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-20250514"),
            )
        if choice == "anthropic":
            raise ValueError("ANTHROPIC_API_KEY is not set")

    if choice in ("auto", "openai"):
        oa_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if oa_key:
            default_model = "gpt-4o" if tier >= 2 else "gpt-4o-mini"
            return OpenAICompatibleProvider(
                base_url=os.environ.get("OPENAI_API_BASE", "https://api.openai.com/v1"),
                model=model or os.environ.get("OPENAI_MODEL", default_model),
                api_key=oa_key,
                name="openai",
            )
        if choice == "openai":
            raise ValueError("OPENAI_API_KEY is not set")

    if choice in ("auto", "openrouter"):
        or_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        if or_key:
            return OpenAICompatibleProvider(
                base_url="https://openrouter.ai/api/v1",
                model=model or os.environ.get("OPENROUTER_MODEL", "openai/gpt-4o-mini"),
                api_key=or_key,
                name="openrouter",
            )
        if choice == "openrouter":
            raise ValueError("OPENROUTER_API_KEY is not set")

    if choice in ("auto", "ollama", "local"):
        ollama_base = os.environ.get("OLLAMA_API_BASE") or os.environ.get("CADRE_API_BASE")
        if ollama_base or choice in ("ollama", "local"):
            return OpenAICompatibleProvider(
                base_url=ollama_base or "http://localhost:11434/v1",
                model=model or os.environ.get("OLLAMA_MODEL", "llama3.1"),
                api_key=os.environ.get("CADRE_API_KEY", ""),
                name="ollama",
            )

    return OfflineProvider()
