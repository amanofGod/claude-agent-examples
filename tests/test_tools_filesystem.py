"""Tests for agent.tools.filesystem — file tools and text matching algorithms."""
from __future__ import annotations

import pytest

from agent.tools.filesystem import (
    EditFileTool,
    ReadFileTool,
    WriteFileTool,
    _find_exact,
    _find_matches,
    _find_trimmed,
)


# ── _find_exact ───────────────────────────────────────────────────


class TestFindExact:
    def test_single_match(self):
        m = _find_exact("hello world", "world")
        assert len(m) == 1
        assert m[0] == (6, 11)

    def test_multiple_matches(self):
        m = _find_exact("abc abc abc", "abc")
        assert len(m) == 3

    def test_no_match(self):
        assert _find_exact("hello", "xyz") == []

    def test_empty_old(self):
        # str.find("") returns 0 at every position, so _find_exact matches all
        m = _find_exact("hello", "")
        assert len(m) == len("hello") + 1

    def test_multiline(self):
        content = "line1\nline2\nline3"
        m = _find_exact(content, "line2\n")
        assert len(m) == 1


# ── _find_trimmed ─────────────────────────────────────────────────


class TestFindTrimmed:
    def test_indent_tolerance(self):
        content = "  hello\n  world\n"
        old = "hello\nworld"
        m = _find_trimmed(content, old)
        assert len(m) == 1

    def test_trailing_whitespace(self):
        content = "hello   \nworld  \n"
        old = "hello\nworld"
        m = _find_trimmed(content, old)
        assert len(m) == 1

    def test_no_match(self):
        m = _find_trimmed("abc\ndef\n", "xyz\n")
        assert m == []

    def test_shorter_content(self):
        m = _find_trimmed("ab", "abc\ndef")
        assert m == []

    def test_normalize_quotes(self):
        content = "“hello”\n"
        old = '"hello"'
        m = _find_trimmed(content, old, normalize=True)
        assert len(m) == 1


# ── _find_matches (integration) ───────────────────────────────────


class TestFindMatches:
    def test_exact_first(self):
        m = _find_matches("hello world", "world")
        assert len(m) == 1

    def test_fallback_to_trimmed(self):
        content = "  hello\n  world\n"
        old = "hello\nworld"
        m = _find_matches(content, old)
        assert len(m) == 1


# ── ReadFileTool ──────────────────────────────────────────────────


class TestReadFileTool:
    def test_read_file(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("line1\nline2\nline3\n", encoding="utf-8")
        tool = ReadFileTool(workspace=tmp_path)
        result = tool.execute(path="test.txt")
        assert "line1" in result
        assert "line2" in result

    def test_read_with_offset_limit(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("a\nb\nc\nd\ne\n", encoding="utf-8")
        tool = ReadFileTool(workspace=tmp_path)
        result = tool.execute(path="test.txt", offset=2, limit=2)
        assert "2| b" in result
        assert "3| c" in result
        assert "1| a" not in result

    def test_file_not_found(self, tmp_path):
        tool = ReadFileTool(workspace=tmp_path)
        result = tool.execute(path="nonexistent.txt")
        assert "Error" in result

    def test_binary_file(self, tmp_path):
        f = tmp_path / "test.bin"
        f.write_bytes(b"\x00\x01\x02\xff")
        tool = ReadFileTool(workspace=tmp_path)
        result = tool.execute(path="test.bin")
        assert "Error" in result


# ── WriteFileTool ─────────────────────────────────────────────────


class TestWriteFileTool:
    def test_write_creates_file(self, tmp_path):
        tool = WriteFileTool(workspace=tmp_path)
        result = tool.execute(path="new.txt", content="hello")
        assert "Successfully" in result
        assert (tmp_path / "new.txt").read_text(encoding="utf-8") == "hello"

    def test_write_creates_dirs(self, tmp_path):
        tool = WriteFileTool(workspace=tmp_path)
        result = tool.execute(path="sub/dir/new.txt", content="deep")
        assert "Successfully" in result
        assert (tmp_path / "sub" / "dir" / "new.txt").read_text(encoding="utf-8") == "deep"


# ── EditFileTool ──────────────────────────────────────────────────


class TestEditFileTool:
    def test_simple_replace(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("hello world\n", encoding="utf-8")
        tool = EditFileTool(workspace=tmp_path)
        result = tool.execute(path="test.txt", old_text="hello", new_text="goodbye")
        assert "Successfully" in result
        assert "goodbye world" in (tmp_path / "test.txt").read_text(encoding="utf-8")

    def test_multiple_matches_warning(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("abc abc abc\n", encoding="utf-8")
        tool = EditFileTool(workspace=tmp_path)
        result = tool.execute(path="test.txt", old_text="abc", new_text="xyz")
        assert "Warning" in result or "appears 3 times" in result

    def test_replace_all(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("abc abc abc\n", encoding="utf-8")
        tool = EditFileTool(workspace=tmp_path)
        result = tool.execute(path="test.txt", old_text="abc", new_text="xyz", replace_all=True)
        assert "Successfully" in result
        assert (tmp_path / "test.txt").read_text(encoding="utf-8") == "xyz xyz xyz\n"

    def test_old_text_not_found(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("hello\n", encoding="utf-8")
        tool = EditFileTool(workspace=tmp_path)
        result = tool.execute(path="test.txt", old_text="xyz", new_text="abc")
        assert "Error" in result

    def test_file_not_found(self, tmp_path):
        tool = EditFileTool(workspace=tmp_path)
        result = tool.execute(path="nonexistent.txt", old_text="a", new_text="b")
        assert "Error" in result
