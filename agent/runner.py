from __future__ import annotations
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from .tools.registry import ToolRegistry

if TYPE_CHECKING:
    from .compactor import Compactor
    from .llm_adapter import CompatClient
    from .memory import MemoryStore
    from .telemetry import TokenTracker

logger = logging.getLogger(__name__)


class AgentRunner:
    def __init__(
        self,
        client: CompatClient,
        model: str,
        registry: ToolRegistry,
        system_prompt: str,
        max_tokens: int = 20000,
        memory_store: MemoryStore | None = None,
        token_tracker: TokenTracker | None = None,
        compactor: Compactor | None = None,
        max_context: int = 200_000,
        compact_threshold: float = 0.7,
        max_turns: int | None = None,
    ):
        self.client = client
        self.model = model
        self.registry = registry
        self.system_prompt = system_prompt
        self.max_tokens = max_tokens
        self.memory_store = memory_store
        self.token_tracker = token_tracker
        self.compactor = compactor
        self.max_context = max_context
        self.compact_threshold = compact_threshold
        self.max_turns = max_turns
        self.recent_turns_limit: int | None = int(os.environ.get("AGENT_RECENT_TURNS_LIMIT", "0")) or None
        self.last_user_visible_markdown: str | None = None

    def step(self, history: list) -> str:
        """Run one full turn (user→...→final-text). Mutates `history` in place."""
        turns = 0
        while True:
            if self.max_turns is not None and turns >= self.max_turns:
                return f"（达到 max_turns={self.max_turns} 上限, 未办妥；history 中已有部分进展）"
            turns += 1

            # Limit history to recent turns to avoid slow LLM calls
            messages = history
            if self.recent_turns_limit and len(history) > self.recent_turns_limit * 2:
                messages = history[-(self.recent_turns_limit * 2):]

            try:
                message = self.client.messages.create(
                    model=self.model,
                    max_tokens=self.max_tokens,
                    system=self.system_prompt,
                    tools=self.registry.get_definitions(),
                    messages=messages,
                )
            except Exception as exc:
                return f"（LLM 调用失败: {exc}）"
            if self.token_tracker:
                self.token_tracker.record(self.model, message.usage)

            # Sanitize content before appending to history:
            # 1. Filter out empty text blocks
            # 2. If nothing remains, add a fallback
            sanitized = [
                b for b in message.content
                if not (getattr(b, "type", None) == "text"
                        and not getattr(b, "text", "").strip())
            ]
            if not sanitized:
                from .llm_adapter import TextBlock
                sanitized = [TextBlock(text="(工具调用完成)")]
            history.append({"role": "assistant", "content": sanitized})

            if message.stop_reason != "tool_use":
                reply = next(
                    (b.text for b in message.content if b.type == "text"),
                    "",
                )
                if not reply:
                    reply = "(模型未返回文本内容)"
                if self.memory_store:
                    self.memory_store.append_history("assistant", reply)
                self._maybe_compact(history)
                return reply

            tool_blocks = [block for block in message.content if block.type == "tool_use"]
            tool_results = self._execute_tool_blocks(tool_blocks)

            # Check for program-generated user_visible_markdown in tool results
            # If present, store it and return directly without LLM rewriting
            for tr in tool_results:
                content_str = tr.get("content", "")
                if isinstance(content_str, str) and "user_visible_markdown" in content_str:
                    try:
                        import json as _json
                        data = _json.loads(content_str)
                        if isinstance(data, dict) and data.get("user_visible_markdown"):
                            self.last_user_visible_markdown = data["user_visible_markdown"]
                            reply = data["user_visible_markdown"]
                            if self.memory_store:
                                self.memory_store.append_history("assistant", reply)
                            return reply
                    except (ValueError, TypeError):
                        pass

            history.append({"role": "user", "content": tool_results})

    def _execute_tool_blocks(self, tool_blocks: list) -> list[dict]:
        """Execute tool_use blocks, parallelizing contiguous safe groups.

        The Anthropic API expects one tool_result per tool_use. We may execute
        independent calls concurrently, but the returned list must preserve the
        original block order.
        """
        results_by_id: dict[str, str] = {}
        i = 0
        while i < len(tool_blocks):
            block = tool_blocks[i]
            tool = self.registry.get(block.name)

            if tool is not None and tool.concurrency_safe:
                group = []
                while i < len(tool_blocks):
                    candidate = tool_blocks[i]
                    candidate_tool = self.registry.get(candidate.name)
                    if candidate_tool is None or not candidate_tool.concurrency_safe:
                        break
                    group.append(candidate)
                    i += 1

                if len(group) > 1:
                    names = ", ".join(b.name for b in group)
                    logger.info("并发执行 %d 个工具: %s", len(group), names)
                    with ThreadPoolExecutor(max_workers=len(group)) as pool:
                        contents = list(pool.map(
                            lambda b: self.registry.execute(b.name, b.input),
                            group,
                        ))
                    for b, content in zip(group, contents):
                        results_by_id[b.id] = content
                else:
                    b = group[0]
                    results_by_id[b.id] = self.registry.execute(b.name, b.input)
                continue

            results_by_id[block.id] = self.registry.execute(block.name, block.input)
            i += 1

        return [
            {
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": results_by_id[block.id],
            }
            for block in tool_blocks
        ]

    def _maybe_compact(self, history: list) -> None:
        if not (self.compactor and self.token_tracker):
            return
        if not self.token_tracker.should_compact(self.max_context, self.compact_threshold):
            return
        history[:] = self.compactor.compact(history)
