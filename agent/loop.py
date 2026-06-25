from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

from .llm_adapter import create_client
from .fast_path import (
    parse_full_params, resolve_named_config, is_short_ftp_query,
    is_student_id_input, is_cancel, FtpScanParams, save_last_params,
    load_last_params,
)
from .env_config import (
    is_env_line, parse_env_line, mask_value,
    format_env_pairs, save_env_file,
)
from .cli_input import CliInput, is_env_paste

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
    CheckFtpAssignmentTool, ScanFtpSubmissionsTool,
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
        self.pending_ftp: FtpScanParams | None = None
        self.cli = CliInput(prompt_str="You > ")

    def _setup_tools(self) -> ToolRegistry:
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
        registry.register(CheckFtpAssignmentTool())
        registry.register(ScanFtpSubmissionsTool())
        self.todos = TodoStore()
        registry.register(UpdateTodosTool(self.todos))
        return registry

    def _setup_team(self) -> None:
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

    def run(self) -> None:
        while True:
            try:
                user_input_obj = self.cli.prompt()
            except (EOFError, KeyboardInterrupt):
                print("\n再见！")
                break

            command = user_input_obj.raw_text.strip()
            if user_input_obj.is_paste:
                print(user_input_obj.display_text)
                # Paste env config → handle directly, skip LLM
                if is_env_paste(command):
                    pairs = {}
                    for line in command.splitlines():
                        parsed = parse_env_line(line.strip())
                        if parsed:
                            pairs[parsed[0]] = parsed[1]
                    if pairs:
                        print(f"检测到 {len(pairs)} 条配置，密码已脱敏处理。")
                        # Auto-write to .env
                        env_path = self.root / ".env"
                        save_env_file(env_path, pairs, merge=True)
                        print(f"已保存到 .env，重启后生效。")
                        print()
                        continue

            # ── Slash commands ─────────────────────────────
            if command == "/team":
                print(self.team.list_all()); print(); continue
            if command == "/inbox":
                print(json.dumps(self.team_bus.read_inbox("lead"), ensure_ascii=False, indent=2)); print(); continue
            if command == "/history":
                n = len(self.memory.load_unarchived_history())
                print(f"未归档轮次: {n}"); print(); continue
            if command == "/compact":
                print("正在压缩历史...")
                try: self.history[:] = self.compactor.compact(self.history); print("压缩完成")
                except Exception as e: print(f"压缩失败: {e}")
                print(); continue

            # ── FTP fast path (no LLM) ────────────────────
            ftp_result = self._try_ftp(command)
            if ftp_result is not None:
                print(ftp_result); print(); continue

            # ── Normal LLM path ───────────────────────────
            self.history.append({"role": "user", "content": command})
            self.memory.append_history("user", command)
            try:
                reply = self.runner.step(self.history)
            except Exception as exc:
                if "timed out" in str(exc).lower() or "timeout" in str(exc).lower():
                    if self.history and self.history[-1].get("role") == "assistant":
                        self.history.pop()
                    reply = "大佬，模型刚才超时了。查作业可以直接把 host/账号/路径/学号发我，我走本地快车道。"
                else:
                    reply = f"（处理出错: {exc}）"
            print(f"副手\U0001f9df‍♂️: {reply}\n")

    def _try_ftp(self, command: str) -> str | None:
        """FTP fast path — no LLM, direct tool call."""

        # Cancel
        if self.pending_ftp and is_cancel(command):
            self.pending_ftp = None
            return "好的大佬，查询已取消。"

        # Confirm: pending task is complete, user says "是/对/查"
        if self.pending_ftp and self.pending_ftp.is_complete():
            if command.strip().lower() in ("是", "对", "查", "好", "ok", "yes", "y", "确认", "直接查"):
                return self._execute_scan(self.pending_ftp)

        # Pending: try to fill missing fields from this input
        if self.pending_ftp and not self.pending_ftp.is_complete():
            # First check if .env has connection params we can fill
            if not self.pending_ftp.host:
                last = load_last_params()
                if last:
                    self.pending_ftp.host = last.host
                    self.pending_ftp.username = last.username
                    self.pending_ftp.password = last.password
                    self.pending_ftp.encoding = last.encoding
                    self.pending_ftp.port = last.port

            # Try parsing this line for any params
            extras = parse_full_params(command)
            if extras:
                if not self.pending_ftp.host and extras.host:
                    self.pending_ftp.host = extras.host
                if not self.pending_ftp.base_dir and extras.base_dir:
                    self.pending_ftp.base_dir = extras.base_dir
                if not self.pending_ftp.submitter_keyword and extras.submitter_keyword:
                    self.pending_ftp.submitter_keyword = extras.submitter_keyword
                if not self.pending_ftp.password and extras.password:
                    self.pending_ftp.password = extras.password
                if not self.pending_ftp.username and extras.username:
                    self.pending_ftp.username = extras.username
                if self.pending_ftp.is_complete():
                    return self._execute_scan(self.pending_ftp)
                return f"已记录，还差: {', '.join(self.pending_ftp.missing())}"

            # Try student ID alone
            if not self.pending_ftp.submitter_keyword and is_student_id_input(command):
                self.pending_ftp.submitter_keyword = command.strip()
                if self.pending_ftp.is_complete():
                    return self._execute_scan(self.pending_ftp)
                return f"学号已记录，还差: {', '.join(self.pending_ftp.missing())}"

            # Try path (contains /)
            if not self.pending_ftp.base_dir and "/" in command:
                # Extract path from natural language
                import re
                m = re.search(r'/?\S*/\S+', command)
                if m:
                    self.pending_ftp.base_dir = m.group(0).strip().rstrip("，。,. ")
                else:
                    self.pending_ftp.base_dir = command.strip()
                if self.pending_ftp.is_complete():
                    return self._execute_scan(self.pending_ftp)
                return f"路径已记录，还差: {', '.join(self.pending_ftp.missing())}"

            # Try student ID from natural text (if not already extracted)
            if not self.pending_ftp.submitter_keyword:
                import re
                m = re.search(r'(?:学号|student)[\s是:：]*(\d{8,12})', command, re.I)
                if not m:
                    m = re.search(r'\b(\d{8,12})\b', command)
                if m:
                    self.pending_ftp.submitter_keyword = m.group(1)
                    if self.pending_ftp.is_complete():
                        return self._execute_scan(self.pending_ftp)
                    return f"学号已记录，还差: {', '.join(self.pending_ftp.missing())}"

        # Entry 1: full params in one line
        params = parse_full_params(command)
        if params is not None:
            if params.is_complete():
                return self._execute_scan(params)
            else:
                self.pending_ftp = params
                return (
                    f"FTP 信息收到：\n"
                    f"  服务器: {params.host}\n"
                    f"  账号: {params.username}\n"
                    f"  路径: {params.base_dir or '未识别'}\n"
                    f"  还差: {', '.join(params.missing())}\n"
                    f"  请补充学号或姓名。"
                )

        # Entry 2: named config ("查 openstack 作业")
        if is_short_ftp_query(command):
            named = resolve_named_config(command)
            if named:
                if named.is_complete():
                    return self._execute_scan(named)
                elif named.submitter_keyword:
                    return self._execute_scan(named)
                else:
                    self.pending_ftp = named
                    return (
                        f"从 .env 读取到配置：\n"
                        f"  服务器: {named.host}\n"
                        f"  账号: {named.username}\n"
                        f"  路径: {named.base_dir}\n"
                        f"  还差学号或姓名，请补充。"
                    )
            # Check last saved params
            last = load_last_params()
            if last:
                self.pending_ftp = last
                if last.submitter_keyword:
                    return (
                        f"上次配置：\n"
                        f"  服务器: {last.host}\n"
                        f"  账号: {last.username}\n"
                        f"  路径: {last.base_dir}\n"
                        f"  匹配: {last.submitter_keyword}\n"
                        f"  回复'是'直接查，或输入新参数重新配置。"
                    )
                else:
                    return (
                        f"上次配置：\n"
                        f"  服务器: {last.host}\n"
                        f"  账号: {last.username}\n"
                        f"  路径: {last.base_dir}\n"
                        f"  请补充学号或姓名。"
                    )
            # No config found but it's an FTP query → set pending so next input is handled
            self.pending_ftp = FtpScanParams()
            return (
                "没有找到 FTP 配置。请提供：\n"
                "  服务器地址（host）、用户名、密码、路径、学号\n"
                "  比如直接发：路径/xxx 学号xxx\n"
                "  或者完整格式：host172.16.3.242 用户名xxx 密码xxx 路径/xxx 学号xxx"
            )

        return None

    def _execute_scan(self, params: FtpScanParams) -> str:
        """Execute FTP scan directly, no LLM."""
        self.pending_ftp = None
        tool = self.registry.get("scan_ftp_submissions")
        if tool is None:
            return "工具不可用"

        print("正在扫描 FTP 作业，请稍候...")

        try:
            result = tool.execute(
                host=params.host,
                username=params.username,
                password=params.password,
                encoding=params.encoding,
                base_dir=params.base_dir,
                submitter_keyword=params.submitter_keyword,
                debug=True,
                recursive=True,
                max_depth=4,
            )
        except Exception as exc:
            return f"扫描失败: {exc}"

        # Save successful params (no password)
        save_last_params(params)

        # Extract user_visible_markdown from tool result
        try:
            data = json.loads(result)
            if isinstance(data, dict) and data.get("user_visible_markdown"):
                return data["user_visible_markdown"]
        except (json.JSONDecodeError, TypeError):
            pass

        return result
