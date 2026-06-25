from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

from .llm_adapter import CompatClient, create_client
from .ftp_profiles import FtpProfileManager

from .compactor import Compactor
from .context import ContextBuilder
from .memory import MemoryStore
from .runner import AgentRunner
from .skills import SkillsLoader
from .subagents import SubagentRegistry
from .team import MessageBus, TeammateManager
from .telemetry import TokenTracker
from .tools import (
    LoadSkill, RunCommand, ToolRegistry, WebFetch,
    ReadFileTool, WriteFileTool, EditFileTool, GlobTool, GrepTool,
    TodoStore, UpdateTodosTool, DispatchSubagentTool,
    CheckFtpAssignmentTool, ScanFtpSubmissionsTool, ManageFtpProfilesTool,
    DownloadFtpCoursewareTool,
    ScanMaterialsTool, ReadDocumentTool, ReadImageTextTool,
    ExtractResumeFactsTool, BuildProfileDbTool, GenerateResumeTool,
)
from .tools.team import (
    SpawnTeammateTool, ListTeammatesTool, SendMessageTool, ReadInboxTool,
    BroadcastTool,
)

logger = logging.getLogger(__name__)


class AgentLoop:
    def __init__(self, root: Path | None = None,
                 model: str | None = None):
        load_dotenv()
        self.root = root or Path(__file__).parent.parent

        self.client = create_client()
        self.model = model or os.environ.get("MIMO_model_name", "mimo-v2.5-pro")

        self.memory = MemoryStore(
            memory_dir=self.root / "memory",
            user_file=self.root / "templates" / "USER.md",
        )
        self.token_tracker = TokenTracker(self.root / "memory" / "tokens.jsonl")
        self.compactor = Compactor(self.client, self.model, self.memory)

        self.skills = SkillsLoader(self.root / "skills")
        self.ctx = ContextBuilder(self.root / "templates", self.skills, memory=self.memory)

        self.registry = self._setup_tools()
        self._setup_team()
        self._setup_subagents()

        self._run_startup_compaction()

        system_prompt = self.ctx.build_system_prompt()
        logger.debug("System Prompt:\n%s", system_prompt)

        self.runner = AgentRunner(
            client=self.client,
            model=self.model,
            registry=self.registry,
            system_prompt=system_prompt,
            memory_store=self.memory,
            token_tracker=self.token_tracker,
            compactor=self.compactor,
        )
        self.history: list = []

    def _setup_tools(self) -> ToolRegistry:
        """Register built-in tools and return the registry."""
        workspace = self.root
        registry = ToolRegistry()
        registry.register(RunCommand())
        registry.register(WebFetch())
        registry.register(LoadSkill(self.skills))
        registry.register(ReadFileTool(workspace))
        registry.register(WriteFileTool(workspace))
        registry.register(EditFileTool(workspace))
        registry.register(GlobTool(workspace))
        registry.register(GrepTool(workspace))

        self.ftp_profiles = FtpProfileManager()
        registry.register(CheckFtpAssignmentTool())
        registry.register(ScanFtpSubmissionsTool(profile_manager=self.ftp_profiles))
        registry.register(ManageFtpProfilesTool(profile_manager=self.ftp_profiles))
        registry.register(DownloadFtpCoursewareTool())

        registry.register(ScanMaterialsTool())
        registry.register(ReadDocumentTool())
        registry.register(ReadImageTextTool())
        registry.register(ExtractResumeFactsTool())
        registry.register(BuildProfileDbTool())
        registry.register(GenerateResumeTool())

        self.todos = TodoStore()
        registry.register(UpdateTodosTool(self.todos))
        return registry

    def _setup_team(self) -> None:
        """Set up message bus, team manager, and register team tools."""
        self.team_bus = MessageBus(self.root / ".team" / "inbox")

        def _make_teammate_tools(sender: str):
            return [
                SendMessageTool(self.team_bus, sender=sender),
                ReadInboxTool(self.team_bus, reader=sender),
            ]

        self.team = TeammateManager(
            team_dir=self.root / ".team",
            bus=self.team_bus,
            client=self.client,
            model=self.model,
            workspace=self.root,
            parent_registry=self.registry,
            teammate_tool_factory=_make_teammate_tools,
        )
        self.registry.register(SpawnTeammateTool(self.team))
        self.registry.register(ListTeammatesTool(self.team))
        self.registry.register(SendMessageTool(self.team_bus, sender="lead"))
        self.registry.register(ReadInboxTool(self.team_bus, reader="lead"))
        self.registry.register(BroadcastTool(self.team_bus, self.team, sender="lead"))

    def _setup_subagents(self) -> None:
        """Set up subagent registry and register dispatch tool (must be last)."""
        subagent_registry = SubagentRegistry(
            self.root / "templates" / "subagents",
            skills_loader=self.skills,
        )

        def _make_subagent_runner(*, spec, sub_registry):
            return AgentRunner(
                client=self.client,
                model=self.model,
                registry=sub_registry,
                system_prompt=spec.system_prompt,
                max_tokens=2000,
                memory_store=None,
                token_tracker=None,
                compactor=None,
                max_turns=spec.max_turns,
            )

        self.registry.register(DispatchSubagentTool(
            client=self.client,
            model=self.model,
            parent_registry=self.registry,
            subagent_registry=subagent_registry,
            runner_factory=_make_subagent_runner,
        ))

    def _run_startup_compaction(self) -> None:
        """No-op: startup compaction removed for fast boot. Use /compact."""
        pass

    def _repair_history(self, history: list) -> int:
        """Repair broken assistant messages in history (no LLM call)."""
        from .llm_adapter import TextBlock
        fixed = 0
        for msg in history:
            if msg.get("role") != "assistant":
                continue
            content = msg.get("content")
            # Case 1: content is empty string
            if content == "":
                msg["content"] = [TextBlock(text="(工具调用完成)")]
                fixed += 1
            # Case 2: content is empty list
            elif isinstance(content, list) and len(content) == 0:
                msg["content"] = [TextBlock(text="(工具调用完成)")]
                fixed += 1
            # Case 3: content is list with only empty text blocks
            elif isinstance(content, list):
                has_meaningful = any(
                    getattr(b, "type", None) == "tool_use"
                    or (getattr(b, "type", None) == "text" and getattr(b, "text", "").strip())
                    for b in content
                )
                if not has_meaningful:
                    msg["content"] = [TextBlock(text="(工具调用完成)")]
                    fixed += 1
        return fixed

    def run(self) -> None:
        # Lightweight startup history repair (no LLM)
        unarchived = self.memory.load_unarchived_history()
        if unarchived:
            fixed = self._repair_history(unarchived)
            if fixed > 0:
                logger.info("Startup: repaired %d broken history entries", fixed)
            uncount = len(unarchived)
            if uncount > 0:
                logger.info("Startup: %d unarchived turns (use /compact to archive)", uncount)

        while True:
            try:
                user_input = input("You > ")
            except (EOFError, KeyboardInterrupt):
                print("\n再见！")
                break
            command = user_input.strip()

            if command == "/team":
                print(self.team.list_all())
                print()
                continue
            if command == "/inbox":
                print(json.dumps(self.team_bus.read_inbox("lead"), ensure_ascii=False, indent=2))
                print()
                continue
            if command == "/history":
                unarchived = self.memory.load_unarchived_history()
                print(f"未归档轮次: {len(unarchived)}")
                if len(unarchived) > 10:
                    print("建议输入 /compact 压缩历史")
                print()
                continue
            if command == "/compact":
                print("正在压缩历史...")
                try:
                    self.history[:] = self.compactor.compact(self.history)
                    print("压缩完成")
                except Exception as exc:
                    print(f"压缩失败: {exc}")
                print()
                continue
            if command == "/repair-history":
                fixed = self._repair_history(self.history)
                print(f"已修复 {fixed} 条损坏的 history 条目")
                print()
                continue

            self.history.append({"role": "user", "content": user_input})
            self.memory.append_history("user", user_input)
            try:
                reply = self.runner.step(self.history)
            except Exception as exc:
                reply = f"（处理出错: {exc}）"
            print(f"副手\U0001f9df‍♂️: {reply}\n")
