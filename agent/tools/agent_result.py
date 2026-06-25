"""Unified AgentResult protocol for structured subagent output.

Every subagent tool should return a JSON string matching this schema.
The runner detects `user_visible_markdown` and outputs it directly.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class AgentResult:
    """Standard result structure for all subagent outputs."""
    agent: str = ""                     # agent id, e.g. "chashudong"
    agent_display_name: str = ""        # display name, e.g. "查数东"
    task: str = ""                      # task description
    status: str = "ok"                  # ok / partial / need_input / error
    summary: str = ""                   # one-line summary
    facts: list[dict] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)  # file paths
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    next_actions: list[str] = field(default_factory=list)
    documents: list[dict] = field(default_factory=list)  # for yuedanghui
    checked_facts: list[dict] = field(default_factory=list)  # for zhangfang
    duplicates: list[str] = field(default_factory=list)
    low_confidence: list[dict] = field(default_factory=list)
    missing_info: list[str] = field(default_factory=list)
    resume_files: list[str] = field(default_factory=list)  # for resumejie
    used_facts: list[dict] = field(default_factory=list)
    pipeline: list[dict] = field(default_factory=list)  # for chuanlingrong
    user_visible_markdown: str = ""     # what the user sees

    def to_json(self) -> str:
        """Serialize to JSON string with user_visible_markdown."""
        data = {}
        for k, v in asdict(self).items():
            if v:  # skip empty lists/strings
                data[k] = v
        return json.dumps(data, ensure_ascii=False)


def make_agent_markdown(
    agent_name: str,
    task: str,
    summary: str,
    sections: list[tuple[str, str]] | None = None,
    warnings: list[str] | None = None,
    next_actions: list[str] | None = None,
) -> str:
    """Generate user-visible markdown from structured fields.

    Args:
        agent_name: Display name, e.g. "查数东"
        task: What was done
        summary: One-line result
        sections: List of (title, content) pairs
        warnings: Warning messages
        next_actions: Suggested next steps
    """
    lines = [
        f"【{agent_name}回报】",
        "",
        f"差事：{task}",
        "",
        f"结果：{summary}",
    ]

    if sections:
        for title, content in sections:
            lines.append("")
            lines.append(title)
            lines.append(content)

    if warnings:
        lines.append("")
        lines.append("问题：")
        for w in warnings:
            lines.append(f"- {w}")

    if next_actions:
        lines.append("")
        lines.append("下一步：")
        for a in next_actions:
            lines.append(f"- {a}")

    return "\n".join(lines)
