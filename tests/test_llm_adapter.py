"""Tests for agent.llm_adapter — format conversion functions."""
from __future__ import annotations

import json
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from agent.llm_adapter import (
    Message,
    TextBlock,
    ToolUseBlock,
    Usage,
    _convert_history,
    _convert_response,
    _convert_tools,
)


# ── _convert_history ──────────────────────────────────────────────


class TestConvertHistory:
    def test_user_text(self):
        history = [{"role": "user", "content": "hello"}]
        result = _convert_history(history, system="sys")
        assert result[0] == {"role": "system", "content": "sys"}
        assert result[1] == {"role": "user", "content": "hello"}

    def test_assistant_text(self):
        history = [{"role": "assistant", "content": "hi there"}]
        result = _convert_history(history)
        assert result[0] == {"role": "assistant", "content": "hi there"}

    def test_assistant_with_tool_use(self):
        history = [{
            "role": "assistant",
            "content": [
                TextBlock(text="let me check"),
                ToolUseBlock(id="tu_1", name="read_file", input={"path": "a.py"}),
            ],
        }]
        result = _convert_history(history)
        msg = result[0]
        assert msg["role"] == "assistant"
        assert msg["content"] == "let me check"
        assert len(msg["tool_calls"]) == 1
        assert msg["tool_calls"][0]["id"] == "tu_1"
        assert msg["tool_calls"][0]["function"]["name"] == "read_file"

    def test_tool_result_as_user_message(self):
        history = [{
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "tu_1", "content": "file content"},
            ],
        }]
        result = _convert_history(history)
        assert result[0]["role"] == "tool"
        assert result[0]["tool_call_id"] == "tu_1"
        assert result[0]["content"] == "file content"

    def test_tool_result_with_list_content(self):
        history = [{
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "tu_1", "content": [{"text": "part1"}, {"text": "part2"}]},
            ],
        }]
        result = _convert_history(history)
        assert "part1" in result[0]["content"]
        assert "part2" in result[0]["content"]

    def test_mixed_user_text_and_tool_results(self):
        history = [{
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "tu_1", "content": "ok"},
                {"type": "text", "text": "some text"},
            ],
        }]
        result = _convert_history(history)
        # Should produce a tool message and a user message
        assert any(m["role"] == "tool" for m in result)
        assert any(m["role"] == "user" and "some text" in m["content"] for m in result)

    def test_empty_history(self):
        assert _convert_history([]) == []

    def test_system_only(self):
        result = _convert_history([], system="test system")
        assert result == [{"role": "system", "content": "test system"}]


# ── _convert_tools ────────────────────────────────────────────────


class TestConvertTools:
    def test_basic_tool(self):
        tools = [{
            "name": "read_file",
            "description": "Read a file",
            "input_schema": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        }]
        result = _convert_tools(tools)
        assert len(result) == 1
        fn = result[0]["function"]
        assert fn["name"] == "read_file"
        assert fn["description"] == "Read a file"
        assert fn["parameters"]["type"] == "object"

    def test_none_input(self):
        assert _convert_tools(None) is None

    def test_empty_list(self):
        assert _convert_tools([]) is None


# ── _convert_response ─────────────────────────────────────────────


class TestConvertResponse:
    def _make_response(self, *, content="hello", tool_calls=None, finish_reason="stop", usage=None):
        msg = SimpleNamespace(content=content, tool_calls=tool_calls)
        if usage is None:
            usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5)
        choice = SimpleNamespace(message=msg, finish_reason=finish_reason)
        return SimpleNamespace(choices=[choice], usage=usage)

    def test_text_only(self):
        resp = self._make_response()
        msg = _convert_response(resp)
        assert isinstance(msg, Message)
        assert msg.stop_reason == "end_turn"
        assert len(msg.content) == 1
        assert msg.content[0].text == "hello"
        assert msg.usage.input_tokens == 10

    def test_tool_calls(self):
        tc = SimpleNamespace(
            id="call_1",
            function=SimpleNamespace(
                name="read_file",
                arguments=json.dumps({"path": "a.py"}),
            ),
        )
        resp = self._make_response(content=None, tool_calls=[tc], finish_reason="tool_calls")
        msg = _convert_response(resp)
        assert msg.stop_reason == "tool_use"
        assert len(msg.content) == 1
        assert isinstance(msg.content[0], ToolUseBlock)
        assert msg.content[0].name == "read_file"

    def test_length_finish(self):
        resp = self._make_response(finish_reason="length")
        msg = _convert_response(resp)
        assert msg.stop_reason == "max_tokens"

    def test_bad_json_in_tool_args(self):
        tc = SimpleNamespace(
            id="call_1",
            function=SimpleNamespace(name="test", arguments="not json"),
        )
        resp = self._make_response(content=None, tool_calls=[tc])
        msg = _convert_response(resp)
        assert msg.content[0].input == {}
