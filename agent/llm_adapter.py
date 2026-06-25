"""OpenAI-compatible adapter that exposes an Anthropic-style client interface.

Usage:
    from .llm_adapter import create_client
    client = create_client()  # reads MIMO_API_KEY / base / MIMO_model_name from env

The returned object supports `client.messages.create(model, max_tokens, system, tools, messages)`
and returns responses shaped like Anthropic Message objects (content blocks, stop_reason, usage).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

from openai import OpenAI


# ---------------------------------------------------------------------------
# Response wrapper objects (duck-typed to match Anthropic SDK access patterns)
# ---------------------------------------------------------------------------

@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


@dataclass
class TextBlock:
    type: str = "text"
    text: str = ""


@dataclass
class ToolUseBlock:
    type: str = "tool_use"
    id: str = ""
    name: str = ""
    input: dict = field(default_factory=dict)


@dataclass
class Message:
    content: list  # list of TextBlock | ToolUseBlock
    stop_reason: str = "end_turn"
    usage: Usage = field(default_factory=Usage)


# ---------------------------------------------------------------------------
# Message history conversion (Anthropic format → OpenAI format)
# ---------------------------------------------------------------------------

def _convert_history(history: list, system: str | None = None) -> list[dict]:
    """Convert Anthropic-style history to OpenAI messages format.

    Anthropic history format:
      - {"role": "user", "content": "text"}
      - {"role": "user", "content": [{"type": "tool_result", "tool_use_id": ..., "content": ...}, ...]}
      - {"role": "assistant", "content": [TextBlock, ToolUseBlock, ...]}

    OpenAI format:
      - {"role": "system", "content": ...}
      - {"role": "user", "content": "text"}
      - {"role": "assistant", "content": "text", "tool_calls": [...]}
      - {"role": "tool", "tool_call_id": ..., "content": ...}
    """
    messages: list[dict] = []
    if system:
        messages.append({"role": "system", "content": system})

    for msg in history:
        role = msg.get("role", "user")
        content = msg.get("content", "")

        if role == "user":
            if isinstance(content, str):
                messages.append({"role": "user", "content": content})
            elif isinstance(content, list):
                # Could be tool_results or text blocks
                tool_results = []
                text_parts = []
                for block in content:
                    if isinstance(block, dict):
                        btype = block.get("type", "")
                    else:
                        btype = getattr(block, "type", "")

                    if btype == "tool_result":
                        # Each tool_result becomes a separate "tool" message
                        tid = (block.get("tool_call_id") or block.get("tool_use_id", "")) if isinstance(block, dict) else getattr(block, "tool_use_id", "")
                        c = block.get("content", "") if isinstance(block, dict) else getattr(block, "content", "")
                        if isinstance(c, list):
                            c = " ".join(
                                (x.get("text", "") if isinstance(x, dict) else getattr(x, "text", str(x)))
                                for x in c
                            )
                        messages.append({"role": "tool", "tool_call_id": tid, "content": str(c)})
                    elif btype == "text":
                        t = block.get("text", "") if isinstance(block, dict) else getattr(block, "text", "")
                        text_parts.append(t)
                    else:
                        # Unknown block type in user message, try to stringify
                        text_parts.append(str(block))
                if text_parts:
                    messages.append({"role": "user", "content": "\n".join(text_parts)})
            else:
                messages.append({"role": "user", "content": str(content)})

        elif role == "assistant":
            if isinstance(content, str):
                messages.append({"role": "assistant", "content": content})
            elif isinstance(content, list):
                text_parts = []
                tool_calls = []
                for block in content:
                    if isinstance(block, dict):
                        btype = block.get("type", "")
                    else:
                        btype = getattr(block, "type", "")

                    if btype == "text":
                        t = block.get("text", "") if isinstance(block, dict) else getattr(block, "text", "")
                        if t.strip():
                            text_parts.append(t)
                    elif btype == "tool_use":
                        bid = block.get("id", "") if isinstance(block, dict) else getattr(block, "id", "")
                        name = block.get("name", "") if isinstance(block, dict) else getattr(block, "name", "")
                        inp = block.get("input", {}) if isinstance(block, dict) else getattr(block, "input", {})
                        tool_calls.append({
                            "id": bid,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(inp, ensure_ascii=False) if isinstance(inp, dict) else str(inp),
                            },
                        })

                assistant_msg: dict[str, Any] = {"role": "assistant"}
                if text_parts:
                    assistant_msg["content"] = "\n".join(text_parts)
                else:
                    assistant_msg["content"] = None
                if tool_calls:
                    assistant_msg["tool_calls"] = tool_calls
                # Safety net: if neither content nor tool_calls, give default
                if not assistant_msg.get("content") and not assistant_msg.get("tool_calls"):
                    assistant_msg["content"] = "(工具调用完成)"
                messages.append(assistant_msg)
            else:
                messages.append({"role": "assistant", "content": str(content)})

    return messages


# ---------------------------------------------------------------------------
# Tool definitions conversion (Anthropic → OpenAI)
# ---------------------------------------------------------------------------

def _convert_tools(tools: list[dict] | None) -> list[dict] | None:
    if not tools:
        return None
    converted = []
    for tool in tools:
        converted.append({
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool.get("description", ""),
                "parameters": tool.get("input_schema", {"type": "object", "properties": {}}),
            },
        })
    return converted


# ---------------------------------------------------------------------------
# Response conversion (OpenAI → Anthropic-style)
# ---------------------------------------------------------------------------

def _convert_response(oai_response) -> Message:
    """Convert an OpenAI ChatCompletion to an Anthropic-style Message."""
    choice = oai_response.choices[0]
    finish = choice.finish_reason or "end_turn"
    msg = choice.message

    content_blocks: list = []

    # Text content
    if msg.content:
        content_blocks.append(TextBlock(text=msg.content))

    # Tool calls
    if msg.tool_calls:
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments)
            except (json.JSONDecodeError, TypeError):
                args = {}
            content_blocks.append(ToolUseBlock(
                id=tc.id,
                name=tc.function.name,
                input=args,
            ))

    # Map finish_reason to Anthropic stop_reason
    if finish == "tool_calls":
        stop_reason = "tool_use"
    elif finish == "length":
        stop_reason = "max_tokens"
    else:
        stop_reason = "end_turn"

    # Usage
    usage = Usage()
    if oai_response.usage:
        usage.input_tokens = oai_response.usage.prompt_tokens or 0
        usage.output_tokens = oai_response.usage.completion_tokens or 0
        # OpenAI doesn't have cache tokens, leave as 0

    return Message(content=content_blocks, stop_reason=stop_reason, usage=usage)


# ---------------------------------------------------------------------------
# Compat client
# ---------------------------------------------------------------------------

class _MessagesNamespace:
    def __init__(self, openai_client: OpenAI, default_model: str):
        self._client = openai_client
        self._default_model = default_model

    def create(
        self,
        model: str | None = None,
        max_tokens: int = 4096,
        system: str | None = None,
        tools: list[dict] | None = None,
        messages: list | None = None,
        **kwargs,
    ) -> Message:
        model = model or self._default_model
        messages = messages or []

        oai_messages = _convert_history(messages, system=system)
        oai_tools = _convert_tools(tools)

        params: dict[str, Any] = {
            "model": model,
            "messages": oai_messages,
            "max_tokens": max_tokens,
        }
        if oai_tools:
            params["tools"] = oai_tools

        resp = self._client.chat.completions.create(**params)
        return _convert_response(resp)


class CompatClient:
    """Drop-in replacement for anthropic.Anthropic that uses OpenAI under the hood."""

    def __init__(self, api_key: str, base_url: str, default_model: str):
        self._openai = OpenAI(api_key=api_key, base_url=base_url)
        self.messages = _MessagesNamespace(self._openai, default_model)


def create_client() -> CompatClient:
    """Create a CompatClient from environment variables."""
    api_key = os.environ.get("MIMO_API_KEY") or os.environ.get("ANTHROPIC_API_KEY", "")
    base_url = os.environ.get("base") or os.environ.get("ANTHROPIC_BASE_URL", "")
    model = os.environ.get("MIMO_model_name", "mimo-v2.5-pro")

    if not api_key:
        raise ValueError("需要设置 MIMO_API_KEY 或 ANTHROPIC_API_KEY 环境变量")
    if not base_url:
        raise ValueError("需要设置 base 或 ANTHROPIC_BASE_URL 环境变量")

    return CompatClient(api_key=api_key, base_url=base_url, default_model=model)
