"""Direct-to-model provider-agnostic runtime for Cadre v2 (zero wrapper bloat)."""

from .providers import (
    AnthropicProvider,
    ClaudeCodeAdapter,
    GrokBotAdapter,
    LLMResponse,
    MockProvider,
    OfflineProvider,
    OpenAICompatibleProvider,
    Provider,
    TokenUsage,
    ToolCall,
    provider_from_env,
)
from .direct_agent import (
    AgentResult,
    DirectAgent,
    Tool,
    ToolRegistry,
    default_tools,
)

__all__ = [
    "AnthropicProvider",
    "ClaudeCodeAdapter",
    "GrokBotAdapter",
    "LLMResponse",
    "MockProvider",
    "OfflineProvider",
    "OpenAICompatibleProvider",
    "Provider",
    "TokenUsage",
    "ToolCall",
    "provider_from_env",
    "AgentResult",
    "DirectAgent",
    "Tool",
    "ToolRegistry",
    "default_tools",
]
