"""Tests for agent.compactor — extraction, message flattening, and compaction."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agent.compactor import Compactor, _extract, _messages_to_text
from agent.memory import MemoryStore


# ── _extract ──────────────────────────────────────────────────────


class TestExtract:
    def test_extract_tag(self):
        text = "<episode>今天做了测试</episode>"
        assert _extract("episode", text) == "今天做了测试"

    def test_extract_multiline(self):
        text = "<updated_memory>\n# 标题\n内容\n</updated_memory>"
        result = _extract("updated_memory", text)
        assert "# 标题" in result
        assert "内容" in result

    def test_extract_missing_tag(self):
        assert _extract("episode", "no tags here") is None

    def test_extract_empty_tag(self):
        assert _extract("episode", "<episode></episode>") == ""

    def test_extract_with_surrounding_text(self):
        text = "blah blah <episode>found it</episode> more stuff"
        assert _extract("episode", text) == "found it"

    def test_extract_no_greedy(self):
        text = "<episode>a</episode><episode>b</episode>"
        # Should match first non-greedy
        assert _extract("episode", text) == "a"


# ── _messages_to_text ─────────────────────────────────────────────


class TestMessagesToText:
    def test_user_text(self):
        msgs = [{"role": "user", "content": "hello"}]
        result = _messages_to_text(msgs)
        assert "[user] hello" in result

    def test_assistant_text(self):
        msgs = [{"role": "assistant", "content": "hi"}]
        result = _messages_to_text(msgs)
        assert "[assistant] hi" in result

    def test_tool_use_block(self):
        msgs = [{"role": "assistant", "content": [
            SimpleNamespace(type="tool_use", name="read_file"),
        ]}]
        result = _messages_to_text(msgs)
        assert "tool_call" in result
        assert "read_file" in result

    def test_tool_result_block(self):
        msgs = [{"role": "user", "content": [
            SimpleNamespace(type="tool_result", content="file data"),
        ]}]
        result = _messages_to_text(msgs)
        assert "tool_result" in result
        assert "file data" in result

    def test_tool_result_list_content(self):
        msgs = [{"role": "user", "content": [
            SimpleNamespace(type="tool_result", content=[
                SimpleNamespace(type="text", text="part1"),
                SimpleNamespace(type="text", text="part2"),
            ]),
        ]}]
        result = _messages_to_text(msgs)
        assert "part1" in result

    def test_empty_messages(self):
        assert _messages_to_text([]) == ""


# ── Compactor.compact ─────────────────────────────────────────────


class TestCompactor:
    @pytest.fixture
    def mock_env(self, tmp_path):
        memory_dir = tmp_path / "memory"
        user_file = tmp_path / "templates" / "USER.md"
        user_file.parent.mkdir(parents=True)
        user_file.write_text("# User\n", encoding="utf-8")
        store = MemoryStore(memory_dir=memory_dir, user_file=user_file)

        client = MagicMock()
        # Mock LLM response
        resp = MagicMock()
        resp.content = [
            SimpleNamespace(type="text", text=(
                "<episode>今天的摘要</episode>"
                "<updated_memory>\n# 新记忆\n更新后的内容\n</updated_memory>"
                "<updated_user>\n# 用户偏好\n</updated_user>"
            )),
        ]
        client.messages.create.return_value = resp

        compactor = Compactor(client=client, model="test", memory_store=store)
        return compactor, store, client

    def test_compact_short_history_returns_as_is(self, mock_env):
        compactor, store, client = mock_env
        history = [{"role": "user", "content": "hi"}]
        result = compactor.compact(history)
        assert result == history
        client.messages.create.assert_not_called()

    def test_compact_writes_episode_and_memory(self, mock_env):
        compactor, store, client = mock_env
        # Build history with more than K entries
        history = [{"role": "user", "content": f"msg {i}"} for i in range(15)]
        result = compactor.compact(history)
        # Should keep last K=10
        assert len(result) == 10
        # Check memory was updated
        assert "新记忆" in store.read_memory()
        assert "今天的摘要" in store.read_today_episode()

    def test_compact_handles_llm_failure(self, mock_env):
        compactor, store, client = mock_env
        client.messages.create.side_effect = RuntimeError("API down")
        history = [{"role": "user", "content": f"msg {i}"} for i in range(15)]
        # Should not crash, just return recent
        result = compactor.compact(history)
        assert len(result) == 10
