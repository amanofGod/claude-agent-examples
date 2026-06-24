"""Tests for agent.memory — MemoryStore round-trip."""
from __future__ import annotations

from pathlib import Path

import pytest

from agent.memory import MemoryStore


@pytest.fixture
def store(tmp_path):
    memory_dir = tmp_path / "memory"
    user_file = tmp_path / "templates" / "USER.md"
    user_file.parent.mkdir(parents=True)
    user_file.write_text("# User\n", encoding="utf-8")
    return MemoryStore(memory_dir=memory_dir, user_file=user_file)


class TestMemoryStore:
    def test_creates_dirs_and_files(self, store: MemoryStore):
        assert store.memory_dir.exists()
        assert store.memory_file.exists()
        assert store.history_file.exists()

    def test_append_and_load_history(self, store: MemoryStore):
        store.append_history("user", "hello")
        store.append_history("assistant", "hi there")
        entries = store.load_unarchived_history()
        assert len(entries) == 2
        assert entries[0]["role"] == "user"
        assert entries[0]["content"] == "hello"
        assert entries[1]["role"] == "assistant"

    def test_compact_marker_filters_history(self, store: MemoryStore):
        store.append_history("user", "before marker")
        store.append_compact_marker()
        store.append_history("user", "after marker")
        entries = store.load_unarchived_history()
        assert len(entries) == 1
        assert entries[0]["content"] == "after marker"

    def test_multiple_compact_markers(self, store: MemoryStore):
        store.append_history("user", "old")
        store.append_compact_marker()
        store.append_history("user", "mid")
        store.append_compact_marker()
        store.append_history("user", "new")
        entries = store.load_unarchived_history()
        assert len(entries) == 1
        assert entries[0]["content"] == "new"

    def test_episode_write_and_read(self, store: MemoryStore):
        store.append_episode("今天做了测试")
        content = store.read_today_episode()
        assert "今天做了测试" in content

    def test_episode_append_accumulates(self, store: MemoryStore):
        store.append_episode("第一段")
        store.append_episode("第二段")
        content = store.read_today_episode()
        assert "第一段" in content
        assert "第二段" in content

    def test_memory_write_and_read(self, store: MemoryStore):
        store.write_memory("重要事实：项目用 Python")
        assert "Python" in store.read_memory()

    def test_memory_overwrite(self, store: MemoryStore):
        store.write_memory("old content")
        store.write_memory("new content")
        content = store.read_memory()
        assert "new content" in content
        assert "old content" not in content

    def test_user_write_and_read(self, store: MemoryStore):
        store.write_user("偏好中文")
        assert "偏好中文" in store.read_user()

    def test_empty_history(self, store: MemoryStore):
        assert store.load_unarchived_history() == []

    def test_read_empty_episode(self, store: MemoryStore):
        assert store.read_today_episode() == ""
