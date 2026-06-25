from __future__ import annotations
import json
import logging
from threading import Lock
from typing import TYPE_CHECKING, Callable

from .base import Tool
from .registry import ToolRegistry
from .schema import StringSchema, tool_parameters_schema
from .agent_result import AgentResult

if TYPE_CHECKING:
    from ..llm_adapter import CompatClient
    from ..runner import AgentRunner
    from ..subagents.registry import SubagentRegistry
    from ..subagents.spec import SubagentSpec

logger = logging.getLogger(__name__)


def _wrap_if_has_structured_output(text: str) -> str:
    """If subagent result contains [FTP_SCAN_RESULT], wrap it in
    user_visible_markdown JSON so the main runner outputs it directly."""
    if "[FTP_SCAN_RESULT]" in text and "[/FTP_SCAN_RESULT]" in text:
        return json.dumps({
            "user_visible_markdown": text,
            "source": "subagent_dispatch",
        }, ensure_ascii=False)
    return text


class DispatchSubagentTool(Tool):
    """派遣预设身份的子代理。子代理拥有独立 history, 跑完只回传一段
    总结文本, 主 agent 的 history 中只多一条 tool_result。"""

    name = "dispatch_subagent"
    exclusive = False

    @property
    def concurrency_safe(self) -> bool:
        # 每次派遣都有独立 history / ToolRegistry / AgentRunner。若主模型在同一帧
        # 发出多个 dispatch_subagent, runner 可以并行等待它们完成, 再按原顺序回填结果。
        return True

    def __init__(
        self,
        *,
        client: CompatClient,
        model: str,
        parent_registry: ToolRegistry,
        subagent_registry: SubagentRegistry,
        runner_factory: Callable[..., AgentRunner],
    ):
        self._client = client
        self._model = model
        self._parent_registry = parent_registry
        self._subagent_registry = subagent_registry
        self._runner_factory = runner_factory   # 注入: spec, sub_registry -> AgentRunner
        self._counter = 0
        self._counter_lock = Lock()

    @property
    def description(self) -> str:
        return (
            "派遣一个小弟去单独办差。这是同步调用，工具会等待小弟办完再返回结果。"
            "小弟有自己独立的上下文, 办完只回传一段文字总结, 不污染主上下文。"
            "适用于: 扫描 FTP 作业、抓取并阅读多个网页、"
            "批量执行命令并整理输出、需要试错的探索性搜索、跨多文件查找等。"
            "拿到结果后必须把结果原样传递给用户，不能只说'已派出去了'就结束。\n\n"
            "可用 agent_type:\n"
            f"{self._subagent_registry.describe()}"
        )

    @property
    def parameters(self) -> dict:
        return tool_parameters_schema(
            agent_type=StringSchema(
                "子代理类型, 必须是 description 中列出的可用类型之一",
                enum=self._subagent_registry.names(include_aliases=True),
            ),
            task=StringSchema(
                "交代给小太监的差事, 写清要做什么、希望返回什么格式的总结"
            ),
            purpose=StringSchema(
                "一句话用途标签, 仅用于终端打印",
                nullable=True,
            ),
        )

    def execute(self, *, agent_type: str, task: str, purpose: str | None = None) -> str:
        spec = self._subagent_registry.get(agent_type)
        if spec is None:
            return (
                f"Error: unknown subagent '{agent_type}'. "
                f"Available: {self._subagent_registry.names(include_aliases=True)}"
            )

        # 子 registry: 从父 registry 借出白名单 Tool 实例 (Tool 多为无状态, 共享指针即可)
        sub_registry = ToolRegistry()
        for tool_name in spec.tool_names:
            tool = self._parent_registry.get(tool_name)
            if tool is not None:
                sub_registry.register(tool)

        runner = self._runner_factory(spec=spec, sub_registry=sub_registry)

        with self._counter_lock:
            self._counter += 1
            counter = self._counter

        label = (purpose or task)[:60]
        logger.info("派遣小太监 #%d · %s: %s", counter, spec.name, label)

        history: list = [{"role": "user", "content": task}]
        try:
            final = runner.step(history)
        except Exception as exc:
            logger.warning("subagent %s raised: %s", agent_type, exc)
            return f"Error: subagent '{agent_type}' raised: {exc}"

        logger.info("小太监回禀: %d 字, history %d 条", len(final), len(history))

        # Structured passthrough: if the subagent runner captured
        # user_visible_markdown from a tool result, wrap it in AgentResult.
        if runner.last_user_visible_markdown:
            result = AgentResult(
                agent=spec.name,
                agent_display_name=spec.name,
                task=task[:100],
                status="ok",
                summary="子代理完成",
                user_visible_markdown=runner.last_user_visible_markdown,
            )
            return result.to_json()

        # Check if final text is already an AgentResult JSON
        if final.strip().startswith("{"):
            try:
                data = json.loads(final)
                if isinstance(data, dict) and data.get("user_visible_markdown"):
                    return final
            except (json.JSONDecodeError, TypeError):
                pass

        # Wrap plain text in AgentResult
        result = AgentResult(
            agent=spec.name,
            agent_display_name=spec.name,
            task=task[:100],
            status="ok",
            summary=final[:100],
            user_visible_markdown=final,
        )
        return result.to_json()
