"""Tests for agent.tools.base — parameter casting and validation."""
from __future__ import annotations

import pytest

from agent.tools.base import Tool, _cast_one, _validate_one, tool_parameters
from agent.tools.schema import StringSchema, IntegerSchema, BooleanSchema, tool_parameters_schema


# ── _cast_one ─────────────────────────────────────────────────────


class TestCastOne:
    def test_string_to_int(self):
        assert _cast_one("42", {"type": "integer"}) == 42

    def test_string_to_float(self):
        assert _cast_one("3.14", {"type": "number"}) == 3.14

    def test_string_to_bool_true(self):
        for val in ("true", "1", "yes", "y", "on", "True", "YES"):
            assert _cast_one(val, {"type": "boolean"}) is True

    def test_string_to_bool_false(self):
        for val in ("false", "0", "no", "n", "off", "False", "NO"):
            assert _cast_one(val, {"type": "boolean"}) is False

    def test_bool_passthrough(self):
        assert _cast_one(True, {"type": "boolean"}) is True
        assert _cast_one(False, {"type": "integer"}) is False

    def test_int_to_int(self):
        assert _cast_one(42, {"type": "integer"}) == 42

    def test_float_to_int_if_integer(self):
        assert _cast_one(42.0, {"type": "integer"}) == 42

    def test_float_to_int_if_not_integer(self):
        assert _cast_one(42.5, {"type": "integer"}) == 42.5

    def test_none_passthrough(self):
        assert _cast_one(None, {"type": "string"}) is None

    def test_array_cast_items(self):
        schema = {"type": "array", "items": {"type": "integer"}}
        assert _cast_one(["1", "2", "3"], schema) == [1, 2, 3]

    def test_object_cast_properties(self):
        schema = {
            "type": "object",
            "properties": {
                "count": {"type": "integer"},
                "name": {"type": "string"},
            },
        }
        result = _cast_one({"count": "5", "name": "test", "extra": "keep"}, schema)
        assert result == {"count": 5, "name": "test", "extra": "keep"}

    def test_unconvertible_string_stays(self):
        assert _cast_one("abc", {"type": "integer"}) == "abc"


# ── _validate_one ─────────────────────────────────────────────────


class TestValidateOne:
    def test_valid_string(self):
        _validate_one("hello", {"type": "string"})  # no error

    def test_wrong_type(self):
        with pytest.raises(ValueError, match="expected string"):
            _validate_one(123, {"type": "string"})

    def test_null_on_required(self):
        with pytest.raises(ValueError, match="must not be null"):
            _validate_one(None, {"type": "string"})

    def test_null_allowed(self):
        _validate_one(None, {"type": ["string", "null"]})

    def test_enum_valid(self):
        _validate_one("a", {"type": "string", "enum": ["a", "b"]})

    def test_enum_invalid(self):
        with pytest.raises(ValueError, match="must be one of"):
            _validate_one("c", {"type": "string", "enum": ["a", "b"]})

    def test_min_length(self):
        with pytest.raises(ValueError, match="length >="):
            _validate_one("ab", {"type": "string", "minLength": 3})

    def test_max_length(self):
        with pytest.raises(ValueError, match="length <="):
            _validate_one("abcd", {"type": "string", "maxLength": 3})

    def test_minimum(self):
        with pytest.raises(ValueError, match="must be >="):
            _validate_one(2, {"type": "integer", "minimum": 5})

    def test_maximum(self):
        with pytest.raises(ValueError, match="must be <="):
            _validate_one(10, {"type": "integer", "maximum": 5})

    def test_array_min_items(self):
        with pytest.raises(ValueError, match="must have >="):
            _validate_one([1], {"type": "array", "items": {}, "minItems": 2})

    def test_array_max_items(self):
        with pytest.raises(ValueError, match="must have <="):
            _validate_one([1, 2, 3], {"type": "array", "items": {}, "maxItems": 2})

    def test_object_required_field(self):
        with pytest.raises(ValueError, match="missing required"):
            _validate_one({}, {"type": "object", "required": ["name"]})

    def test_object_nested_validation(self):
        schema = {
            "type": "object",
            "properties": {"count": {"type": "integer", "minimum": 0}},
        }
        with pytest.raises(ValueError, match="must be >="):
            _validate_one({"count": -1}, schema)

    def test_bool_vs_int(self):
        with pytest.raises(ValueError, match="expected integer, got bool"):
            _validate_one(True, {"type": "integer"})


# ── tool_parameters decorator ─────────────────────────────────────


class TestToolParametersDecorator:
    def test_decorator_sets_parameters(self):
        @tool_parameters(tool_parameters_schema(
            command=StringSchema("cmd"),
            timeout=IntegerSchema("t"),
        ))
        class MyTool(Tool):
            name = "test"
            description = "test tool"

            def execute(self, **kwargs):
                return "ok"

        tool = MyTool()
        params = tool.parameters
        assert params["type"] == "object"
        assert "command" in params["properties"]
        assert "timeout" in params["properties"]
        assert params["required"] == ["command", "timeout"]
