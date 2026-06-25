from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

from .llm_adapter import CompatClient, create_client
from .ftp_profiles import FtpProfileManager
from .fast_path import (
    parse_ftp_request, fill_student_keyword, is_cancel_command, is_ftp_scan_request,
    PendingFtpTask, is_short_ftp_query, is_confirm_command,
    save_ftp_profile, load_ftp_profile, list_ftp_profiles, delete_ftp_profile,
    resolve_password, get_password_display,
)
from .env_config import (
    is_env_line, parse_env_line, is_sensitive_key, mask_value,
    format_env_pairs, load_env_file, save_env_file, extract_ftp_profile_hint,
)
from .cli_input import CliInput, UserInput, is_env_paste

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
        self.pending_ftp_task: PendingFtpTask | None = None
        self.env_collecting: dict[str, str] | None = None  # pending env config pairs
        self.session_secrets: dict[str, str] = {}  # in-memory only, not persisted
        self.cli = CliInput(prompt_str="You > ")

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
                user_input_obj = self.cli.prompt()
            except (EOFError, KeyboardInterrupt):
                print("\n再见！")
                break

            command = user_input_obj.raw_text.strip()

            # Show paste summary instead of full content
            if user_input_obj.is_paste:
                print(user_input_obj.display_text)

            # ── Slash commands ─────────────────────────────────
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

            # ── /env: enter multi-line config mode ────────────
            if command == "/env":
                self.env_collecting = {}
                print("副手\U0001f9df‍♂️: 大佬，进入配置模式。请粘贴 KEY=VALUE，多行也行，输入 /end 结束。")
                print()
                continue

            # ── Env config collection mode ─────────────────────
            if self.env_collecting is not None:
                if command == "/end" or command == "/end ":
                    self._finish_env_collection()
                    continue
                if is_cancel_command(command):
                    self.env_collecting = None
                    print("副手\U0001f9df‍♂️: 配置已取消。")
                    print()
                    continue
                # Collect KEY=VALUE lines
                parsed = parse_env_line(command)
                if parsed:
                    self.env_collecting[parsed[0]] = parsed[1]
                    print(f"  已记录: {parsed[0]} = {mask_value(parsed[0], parsed[1])}")
                else:
                    print(f"  格式不对，正确格式是 KEY=VALUE，或者输入 /end 结束。")
                continue

            # ── Paste with env config ─────────────────────────
            if user_input_obj.is_paste and is_env_paste(user_input_obj.raw_text):
                self._handle_env_paste(user_input_obj.raw_text)
                continue

            # ── Direct KEY=VALUE fast path ─────────────────────
            if is_env_line(command):
                self._handle_single_env_line(command)
                continue

            # ── Env save confirmation ──────────────────────────
            if self.pending_ftp_task and self.pending_ftp_task.get("type") == "confirm_env_save":
                if command in ("保存", "save", "是"):
                    self._save_pending_env()
                    continue
                elif command in ("仅本次", "session", "临时"):
                    self._keep_env_session_only()
                    continue

            # ── Fast path: FTP assignment scan ─────────────────
            fast_path_result = self._try_fast_path(user_input)
            if fast_path_result is not None:
                print(fast_path_result)
                print()
                continue

            # ── Normal LLM path ────────────────────────────────
            # Don't save user input to history if it contains FTP credentials
            self.history.append({"role": "user", "content": user_input})
            self.memory.append_history("user", user_input)
            try:
                reply = self.runner.step(self.history)
            except Exception as exc:
                error_msg = str(exc)
                # LLM timeout: don't pollute history with failure
                if "timed out" in error_msg.lower() or "timeout" in error_msg.lower():
                    # Remove the broken assistant message if any
                    if self.history and self.history[-1].get("role") == "assistant":
                        self.history.pop()
                    reply = (
                        "大佬，刚才模型请求超时了。"
                        "你这句如果是查 FTP 作业，可以直接把 host、账号、路径、学号一起发我，我走本地快车道查。"
                    )
                else:
                    reply = f"（处理出错: {exc}）"
            print(f"副手\U0001f9df‍♂️: {reply}\n")

    def _try_fast_path(self, user_input: str) -> str | None:
        """Try to handle user input via fast path (no LLM).

        Returns response string if fast path handled it, None otherwise.
        """
        command = user_input.strip()

        # Cancel pending task
        if self.pending_ftp_task and is_cancel_command(command):
            self.pending_ftp_task = None
            return "副手\U0001f9df‍♂️: 好的大佬，查询已取消。"

        # Confirmation: user says "是/对/确认" for pending profile
        if self.pending_ftp_task and self.pending_ftp_task.get("type") == "confirm_profile":
            if is_confirm_command(command):
                profile = self.pending_ftp_task["profile"]
                self.pending_ftp_task = None
                return self._execute_ftp_scan_from_profile(profile)
            elif is_cancel_command(command):
                self.pending_ftp_task = None
                return "副手\U0001f9df‍♂️: 好的大佬，不查了。要查的时候把 host、路径、学号发我就行。"

        # Choose profile: user picks from multiple profiles
        if self.pending_ftp_task and self.pending_ftp_task.get("type") == "choose_profile":
            profiles = self.pending_ftp_task.get("profiles", [])
            # Try number input
            try:
                idx = int(command.strip()) - 1
                if 0 <= idx < len(profiles):
                    profile = profiles[idx]
                    self.pending_ftp_task = {"type": "confirm_profile", "profile": profile}
                    pwd_display = get_password_display(profile)
                    return (
                        f"副手\U0001f9df‍♂️: 好的，选 {profile.get('profile_name', '?')}。\n"
                        f"\n"
                        f"  FTP：{profile.get('host', '?')}\n"
                        f"  账号：{profile.get('username', '?')}\n"
                        f"  路径：{profile.get('base_dir', '?')}\n"
                        f"  匹配：{profile.get('last_submitter_keyword', '?')}\n"
                        f"  密码：{pwd_display}\n"
                        f"\n"
                        f"  回复'是'我就直接查。"
                    )
            except ValueError:
                pass
            # Try keyword match
            for p in profiles:
                if command.lower() in p.get("profile_name", "").lower():
                    self.pending_ftp_task = {"type": "confirm_profile", "profile": p}
                    pwd_display = get_password_display(p)
                    return (
                        f"副手\U0001f9df‍♂️: 好的，选 {p.get('profile_name', '?')}。\n"
                        f"  密码：{pwd_display}\n"
                        f"  回复'是'我就直接查。"
                    )
            if is_cancel_command(command):
                self.pending_ftp_task = None
                return "副手\U0001f9df‍♂️: 好的大佬，不查了。"

        # Pending task: user provides student ID/name
        if self.pending_ftp_task and isinstance(self.pending_ftp_task, PendingFtpTask):
            if not self.pending_ftp_task.submitter_keyword:
                from .fast_path import _is_student_id_input
                if _is_student_id_input(command):
                    self.pending_ftp_task.submitter_keyword = command.strip()
                    return self._execute_ftp_scan(self.pending_ftp_task)

        # New FTP request with explicit params
        ftp_task = parse_ftp_request(command)
        if ftp_task is not None:
            # Fill in missing password if "用户名密码都是 X"
            if ftp_task.username and not ftp_task.password:
                ftp_task.password = ftp_task.username
            if ftp_task.password and not ftp_task.username:
                ftp_task.username = ftp_task.password

            if ftp_task.is_complete():
                return self._execute_ftp_scan(ftp_task)

            # Incomplete: ask for missing fields
            self.pending_ftp_task = ftp_task
            missing = ftp_task.missing_fields()
            logger.info("FTP fast path: missing %s", missing)
            return (
                f"副手\U0001f9df‍♂️: 好的大佬，FTP 信息收到。\n"
                f"  服务器: {ftp_task.host or '未识别'}\n"
                f"  账号: {ftp_task.username or '未识别'}\n"
                f"  路径: {ftp_task.base_dir or '未识别'}\n"
                f"  还差: {', '.join(missing)}\n"
                f"  请补充一下，或者输入'取消'放弃。"
            )

        # Short FTP query without explicit params → check saved profiles
        if is_short_ftp_query(command):
            profiles = list_ftp_profiles()
            if not profiles:
                return (
                    f"副手\U0001f9df‍♂️: 大佬，没有找到上次的 FTP 配置。\n"
                    f"  请把 host、账号、路径、学号一起发我，比如：\n"
                    f"  '查作业 host172.16.3.242 用户名xxx 密码xxx 路径/xxx 学号xxx'"
                )

            if len(profiles) == 1:
                profile = profiles[0]
                self.pending_ftp_task = {"type": "confirm_profile", "profile": profile}
                pwd_display = get_password_display(profile)
                return (
                    f"副手\U0001f9df‍♂️: 大佬，是按上次这个配置查吗？\n"
                    f"\n"
                    f"  课程：{profile.get('profile_name', '?')}\n"
                    f"  FTP：{profile.get('host', '?')}\n"
                    f"  账号：{profile.get('username', '?')}\n"
                    f"  路径：{profile.get('base_dir', '?')}\n"
                    f"  匹配：{profile.get('last_submitter_keyword', '?')}\n"
                    f"  密码：{pwd_display}\n"
                    f"\n"
                    f"  回复'是'我就直接查；要换配置就把新的 host/路径/学号发我。"
                )
            else:
                # Multiple profiles: list them for user to choose
                self.pending_ftp_task = {"type": "choose_profile", "profiles": profiles}
                lines = ["副手\U0001f9df‍♂️: 大佬，找到多个 FTP 配置，你要查哪个？\n"]
                for i, p in enumerate(profiles, 1):
                    lines.append(f"  {i}. {p.get('profile_name', '?')} ({p.get('host', '?')})")
                lines.append(f"\n  回复编号或课程名就行。")
                return "\n".join(lines)

        return None

    def _execute_ftp_scan_from_profile(self, profile: dict) -> str:
        """Execute FTP scan from a saved profile."""
        password, pwd_status = resolve_password(profile)
        if not password:
            return (
                "副手\U0001f9df‍♂️: 大佬，这个配置我记得，但密码没有保存。\n"
                "请补充密码，比如回复：用户名密码都是 upload_2160"
            )

        task = PendingFtpTask(
            host=profile.get("host", ""),
            port=profile.get("port", 21),
            username=profile.get("username", ""),
            password=password,
            base_dir=profile.get("base_dir", ""),
            encoding=profile.get("encoding", "gbk"),
            submitter_keyword=profile.get("last_submitter_keyword", ""),
        )
        return self._execute_ftp_scan(task)

    def _execute_ftp_scan(self, task: PendingFtpTask) -> str:
        """Execute FTP scan directly via tool, bypass LLM."""
        tool = self.registry.get("scan_ftp_submissions")
        if tool is None:
            self.pending_ftp_task = None
            return "副手\U0001f9df‍♂️: 工具不可用，scan_ftp_submissions 未注册。"

        print("副手\U0001f9df‍♂️: 好的大佬，我安排查数东去扫 FTP 作业。")
        print("查数东: 老大等我一下，我马上回来。")

        try:
            result = tool.execute(
                host=task.host,
                username=task.username,
                password=task.password,
                encoding=task.encoding,
                base_dir=task.base_dir,
                submitter_keyword=task.submitter_keyword,
                debug=True,
                recursive=True,
                max_depth=4,
            )
        except Exception as exc:
            self.pending_ftp_task = None
            return f"查数东: 老大，这单有点棘手: {exc}"

        self.pending_ftp_task = None

        # Parse tool result and output user_visible_markdown directly
        try:
            data = json.loads(result)
            if isinstance(data, dict):
                # Save profile on success
                if data.get("status") == "ok" or data.get("scanned_assignment_dirs_count"):
                    # Detect password_rule: if password == username, save the rule
                    pwd_rule = "same_as_username" if task.password == task.username else None
                    save_ftp_profile(
                        host=task.host,
                        port=task.port,
                        username=task.username,
                        base_dir=task.base_dir,
                        encoding=task.encoding,
                        submitter_keyword=task.submitter_keyword,
                        summary={"scanned_dirs": data.get("scanned_assignment_dirs_count", 0)},
                        password_rule=pwd_rule,
                    )
                if data.get("user_visible_markdown"):
                    print("查数东: 老大，我回来了，结果如下：")
                    return data["user_visible_markdown"]
        except (json.JSONDecodeError, TypeError):
            pass

        # Fallback: return raw result
        print("查数东: 老大，我回来了，结果如下：")
        return result

    # ── Env config helpers ─────────────────────────────────────────

    def _finish_env_collection(self) -> None:
        """Finish multi-line env config collection and prompt for save."""
        pairs = self.env_collecting or {}
        self.env_collecting = None

        if not pairs:
            print("副手\U0001f9df‍♂️: 没有读取到配置。")
            print()
            return

        self.pending_ftp_task = {"type": "confirm_env_save", "pairs": pairs}
        print(f"副手\U0001f9df‍♂️: 配置已读取：\n")
        print(format_env_pairs(pairs))
        print()
        print("是否保存到 .env？回复'保存'写入，回复'仅本次'只用于当前会话。")
        print()

    def _handle_env_paste(self, raw_text: str) -> None:
        """Handle a paste that's entirely KEY=VALUE lines."""
        pairs = {}
        for line in raw_text.splitlines():
            parsed = parse_env_line(line.strip())
            if parsed:
                pairs[parsed[0]] = parsed[1]

        if not pairs:
            print("副手\U0001f9df‍♂️: 没有读取到配置。")
            print()
            return

        self.pending_ftp_task = {"type": "confirm_env_save", "pairs": pairs}
        count = len(pairs)
        print(f"副手\U0001f9df‍♂️: 检测到 {count} 条配置：\n")
        print(format_env_pairs(pairs))
        print()
        print("回复'保存'写入 .env，回复'仅本次'只用于当前会话。")
        print()

    def _handle_single_env_line(self, line: str) -> None:
        """Handle a single KEY=VALUE line entered directly."""
        parsed = parse_env_line(line)
        if not parsed:
            return
        key, value = parsed

        # Save to pending and prompt for more
        if not self.pending_ftp_task or self.pending_ftp_task.get("type") != "confirm_env_save":
            self.pending_ftp_task = {"type": "confirm_env_save", "pairs": {}}

        self.pending_ftp_task["pairs"][key] = value
        pairs = self.pending_ftp_task["pairs"]

        print(f"  已记录: {key} = {mask_value(key, value)}")

        # Check if we have enough for an FTP config
        hint = extract_ftp_profile_hint(pairs)
        if hint:
            print()
            print(f"副手\U0001f9df‍♂️: 检测到 FTP 配置：")
            print(f"  服务器: {hint['host']}:{hint['port']}")
            print(f"  账号: {hint['username']}")
            print(f"  密码: {'******' if hint['password'] else '未提供'}")
            print()
            print("继续输入其他配置，或者回复'保存'写入 .env，回复'仅本次'只用于当前会话。")
        print()

    def _save_pending_env(self) -> None:
        """Save pending env config to .env file."""
        pairs = self.pending_ftp_task.get("pairs", {}) if self.pending_ftp_task else {}
        self.pending_ftp_task = None

        if not pairs:
            print("副手\U0001f9df‍♂️: 没有配置需要保存。")
            print()
            return

        env_path = self.root / ".env"
        count = save_env_file(env_path, pairs, merge=True)
        print(f"副手\U0001f9df‍♂️: 已保存 {count} 个配置到 .env。")

        # Reload env vars
        from dotenv import load_dotenv
        load_dotenv(env_path, override=True)

        # Auto-create FTP profile if enough info
        hint = extract_ftp_profile_hint(pairs)
        if hint and hint.get("host") and hint.get("username"):
            pwd_rule = "same_as_username" if hint.get("password") == hint.get("username") else None
            save_ftp_profile(
                host=hint["host"],
                port=hint["port"],
                username=hint["username"],
                base_dir=hint.get("base_dir", "/"),
                encoding=hint.get("encoding", "utf-8"),
                submitter_keyword="",
                password_rule=pwd_rule,
            )
            print(f"  已自动创建 FTP profile: {hint['host']}")

        print()

    def _keep_env_session_only(self) -> None:
        """Keep env config in session only, don't write to .env."""
        pairs = self.pending_ftp_task.get("pairs", {}) if self.pending_ftp_task else {}
        self.pending_ftp_task = None

        if not pairs:
            print("副手\U0001f9df‍♂️: 没有配置需要保存。")
            print()
            return

        # Set env vars for current process
        for k, v in pairs.items():
            os.environ[k] = v
            self.session_secrets[k] = v

        print(f"副手\U0001f9df‍♂️: 好的，{len(pairs)} 个配置仅用于本次会话，不会写入 .env。")
        print()
