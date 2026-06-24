"""Tests for agent.tools.registry — ToolRegistry."""
from __future__ import annotations

import pytest

from agent.tools.base import Tool, tool_parameters
from agent.tools.registry import ToolRegistry
from agent.tools.schema import StringSchema, tool_parameters_schema


@tool_parameters(tool_parameters_schema(command=StringSchema("cmd")))
class _DummyTool(Tool):
    name = "dummy"
    description = "a test tool"

    def execute(self, command: str = "x", **kwargs) -> str:
        return f"ran: {command}"


@tool_parameters(tool_parameters_schema(command=StringSchema("cmd")))
class _ErrorTool(Tool):
    name = "error_tool"
    description = "always errors"

    def execute(self, command: str = "x", **kwargs) -> str:
        raise RuntimeError("boom")


class TestToolRegistry:
    def test_register_and_get(self):
        reg = ToolRegistry()
        tool = _DummyTool()
        reg.register(tool)
        assert reg.get("dummy") is tool
        assert reg.get("nonexistent") is None

    def test_names(self):
        reg = ToolRegistry()
        reg.register(_DummyTool())
        reg.register(_ErrorTool())
        names = reg.names()
        assert names == sorted(names)
        assert "dummy" in names
        assert "error_tool" in names

    def test_get_definitions(self):
        reg = ToolRegistry()
        reg.register(_DummyTool())
        defs = reg.get_definitions()
        assert len(defs) == 1
        assert defs[0]["name"] == "dummy"
        assert "input_schema" in defs[0]

    def test_definitions_cache_invalidation(self):
        reg = ToolRegistry()
        reg.register(_DummyTool())
        d1 = reg.get_definitions()
        reg.register(_ErrorTool())
        d2 = reg.get_definitions()
        assert len(d2) == len(d1) + 1

    def test_execute_success(self):
        reg = ToolRegistry()
        reg.register(_DummyTool())
        result = reg.execute("dummy", {"command": "test"})
        assert result == "ran: test"

    def test_execute_unknown_tool(self):
        reg = ToolRegistry()
        result = reg.execute("nope", {})
        assert "Error" in result
        assert "Unknown tool" in result

    def test_execute_invalid_params(self):
        reg = ToolRegistry()
        reg.register(_DummyTool())
        # command should be string, passing int via wrong type
        result = reg.execute("dummy", "not a dict")
        assert "Error" in result

    def test_execute_tool_exception(self):
        reg = ToolRegistry()
        reg.register(_ErrorTool())
        result = reg.execute("error_tool", {"command": "x"})
        assert "Error" in result
        assert "boom" in result

    def test_hint_appended_on_error(self):
        reg = ToolRegistry()
        result = reg.execute("nope", {})
        assert "Analyze" in result  # _HINT text
