"""Tests for agent.runner — AgentRunner with mocked LLM."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agent.llm_adapter import TextBlock, ToolUseBlock
from agent.runner import AgentRunner
from agent.tools.base import Tool, tool_parameters
from agent.tools.registry import ToolRegistry
from agent.tools.schema import StringSchema, tool_parameters_schema


@tool_parameters(tool_parameters_schema(command=StringSchema("cmd")))
class _EchoTool(Tool):
    name = "echo"
    description = "echo back"

    def execute(self, command: str = "x", **kwargs) -> str:
        return f"echo: {command}"


def _make_runner(*, text="final answer", tool_sequence=None, max_turns=None):
    """Create an AgentRunner with a mock LLM client.

    Args:
        text: final text response (used when tool_sequence is exhausted)
        tool_sequence: list of tool_use dicts to return before the final text
    """
    client = MagicMock()
    call_count = {"n": 0}

    def side_effect(**kwargs):
        if tool_sequence and call_count["n"] < len(tool_sequence):
            tc = tool_sequence[call_count["n"]]
            call_count["n"] += 1
            return SimpleNamespace(
                content=[
                    TextBlock(text="thinking..."),
                    ToolUseBlock(id=f"tu_{call_count['n']}", name=tc["name"], input=tc["input"]),
                ],
                stop_reason="tool_use",
                usage=SimpleNamespace(input_tokens=100, output_tokens=50),
            )
        call_count["n"] += 1
        return SimpleNamespace(
            content=[TextBlock(text=text)],
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=100, output_tokens=50),
        )

    client.messages.create.side_effect = side_effect

    registry = ToolRegistry()
    registry.register(_EchoTool())

    return AgentRunner(
        client=client,
        model="test",
        registry=registry,
        system_prompt="test system",
        max_turns=max_turns,
    )


class TestAgentRunner:
    def test_simple_text_response(self):
        runner = _make_runner(text="hello world")
        history = [{"role": "user", "content": "hi"}]
        result = runner.step(history)
        assert result == "hello world"
        # history should have user + assistant appended
        assert len(history) == 2

    def test_tool_use_then_text(self):
        runner = _make_runner(
            text="done",
            tool_sequence=[{"name": "echo", "input": {"command": "test"}}],
        )
        history = [{"role": "user", "content": "run echo"}]
        result = runner.step(history)
        assert result == "done"
        # user + assistant(tool_use) + user(tool_result) + assistant(text) = 4
        assert len(history) == 4

    def test_max_turns_limit(self):
        # tool_sequence has 2 items but max_turns=1
        runner = _make_runner(
            text="should not reach",
            tool_sequence=[
                {"name": "echo", "input": {"command": "a"}},
                {"name": "echo", "input": {"command": "b"}},
            ],
            max_turns=1,
        )
        history = [{"role": "user", "content": "do stuff"}]
        result = runner.step(history)
        assert "max_turns" in result

    def test_history_preserved_across_tool_calls(self):
        runner = _make_runner(
            text="final",
            tool_sequence=[{"name": "echo", "input": {"command": "x"}}],
        )
        history = [{"role": "user", "content": "go"}]
        runner.step(history)
        # Check that tool result is in history
        tool_result_msg = [m for m in history if m["role"] == "user" and isinstance(m["content"], list)]
        assert len(tool_result_msg) >= 1
        assert any(b["type"] == "tool_result" for b in tool_result_msg[0]["content"])
