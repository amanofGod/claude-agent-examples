from __future__ import annotations
import logging
import subprocess

from .base import Tool, tool_parameters
from .schema import StringSchema, tool_parameters_schema

logger = logging.getLogger(__name__)


@tool_parameters(tool_parameters_schema(
    command=StringSchema("要执行的 shell 命令"),
))
class RunCommand(Tool):
    name = "run_command"
    description = "在终端执行一条 shell 命令并返回输出"
    exclusive = True

    def execute(self, command: str) -> str:
        logger.info("执行命令: %s", command)
        try:
            result = subprocess.run(
                command, shell=True, capture_output=True, text=True, timeout=60,
            )
        except subprocess.TimeoutExpired:
            return f"Error: 命令超时（60s）: {command}"
        except Exception as e:
            return f"Error: 命令执行失败: {e}"

        parts = []
        if result.stdout:
            parts.append(result.stdout)
        if result.stderr:
            parts.append(f"[stderr]\n{result.stderr}")
        if result.returncode != 0:
            parts.append(f"[exit code: {result.returncode}]")

        output = "\n".join(parts) if parts else "(无输出)"
        logger.debug("命令输出: %s", output[:200])
        return output
