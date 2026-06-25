"""Shared structured output utilities for tools.

Pattern: tool returns JSON with `user_visible_markdown` field.
Runner detects this and outputs directly without LLM rewriting.
"""
from __future__ import annotations

import json
from typing import Any


def tool_result_with_markdown(markdown: str, **extra_fields) -> str:
    """Wrap a program-generated markdown string in the standard tool result JSON.

    Args:
        markdown: The user-visible text, generated programmatically.
        **extra_fields: Additional fields to include in the JSON (e.g. debug info).

    Returns:
        JSON string with `user_visible_markdown` field.
    """
    data = {"user_visible_markdown": markdown}
    data.update(extra_fields)
    return json.dumps(data, ensure_ascii=False)


def format_size(size_bytes: int | None) -> str:
    """Format file size from bytes to human-readable (B / KB / MB)."""
    if size_bytes is None:
        return "?"
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.0f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def natural_sort_key(name: str) -> list:
    """Sort key for natural ordering: 3, 4, 5.1, 5.2, 7.1, 7.2, 8, 9, 10, 11."""
    import re
    parts = re.split(r'(\d+)', name)
    return [int(p) if p.isdigit() else p for p in parts]


def is_structured_result(text: str) -> bool:
    """Check if a string is a JSON with user_visible_markdown."""
    if not text.startswith("{"):
        return False
    try:
        data = json.loads(text)
        return isinstance(data, dict) and "user_visible_markdown" in data
    except (json.JSONDecodeError, TypeError):
        return False


def extract_markdown(text: str) -> str:
    """Extract user_visible_markdown from a structured result, or return text as-is."""
    if not text.startswith("{"):
        return text
    try:
        data = json.loads(text)
        if isinstance(data, dict) and data.get("user_visible_markdown"):
            return data["user_visible_markdown"]
    except (json.JSONDecodeError, TypeError):
        pass
    return text
