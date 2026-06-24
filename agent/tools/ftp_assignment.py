"""FTP assignment checker — verify student submissions on an FTP server."""
from __future__ import annotations

import logging
import os
from ftplib import FTP, error_perm, all_errors
from typing import Any

from .base import Tool, tool_parameters
from .schema import StringSchema, BooleanSchema, tool_parameters_schema

logger = logging.getLogger(__name__)


def _get_ftp_config() -> dict[str, Any]:
    """Read FTP configuration from environment variables."""
    host = os.environ.get("FTP_HOST", "")
    port = int(os.environ.get("FTP_PORT", "21"))
    user = os.environ.get("FTP_USER", "")
    password = os.environ.get("FTP_PASSWORD", "")
    base_dir = os.environ.get("FTP_BASE_DIR", "/")
    timeout = int(os.environ.get("FTP_TIMEOUT", "30"))
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "base_dir": base_dir,
        "timeout": timeout,
    }


def _list_files(ftp: FTP, path: str) -> list[tuple[str, dict]]:
    """List files in a directory, preferring mlsd with nlst fallback.

    Returns list of (filename, facts_dict). When falling back to nlst,
    facts_dict is empty (no metadata available).
    """
    try:
        return list(ftp.mlsd(path, facts=["type", "modify", "size"]))
    except all_errors:
        # mlsd not supported or failed, fallback to nlst
        logger.debug("mlsd failed for %s, falling back to nlst", path)
        names = ftp.nlst(path)
        result = []
        for full_path in names:
            name = full_path.rsplit("/", 1)[-1] if "/" in full_path else full_path
            result.append((name, {}))
        return result


def _match_files(
    entries: list[tuple[str, dict]],
    student_id: str,
    assignment_keyword: str,
) -> list[dict[str, str]]:
    """Filter entries by student_id AND assignment_keyword in filename."""
    sid_lower = student_id.lower()
    kw_lower = assignment_keyword.lower()
    matches = []
    for name, facts in entries:
        name_lower = name.lower()
        if sid_lower in name_lower and kw_lower in name_lower:
            matches.append({
                "filename": name,
                "modify": facts.get("modify", "N/A"),
                "size": facts.get("size", "N/A"),
            })
    return matches


@tool_parameters(tool_parameters_schema(
    student_id=StringSchema("学号，用于匹配文件名中的学号部分"),
    assignment_keyword=StringSchema("作业关键词，用于匹配文件名中的作业标识（如 lab01、hw2）"),
    remote_dir=StringSchema("FTP 上的搜索目录（默认使用 FTP_BASE_DIR 环境变量）", nullable=True),
    recursive=BooleanSchema("是否递归搜索子目录（默认 false）", nullable=True),
))
class CheckFtpAssignmentTool(Tool):
    name = "check_ftp_assignment"
    description = (
        "检查学生是否在 FTP 服务器上提交了指定作业。"
        "根据学号和作业关键词匹配文件名，返回匹配的文件列表和元信息。"
    )
    read_only = True

    def execute(
        self,
        student_id: str,
        assignment_keyword: str,
        remote_dir: str | None = None,
        recursive: bool | None = None,
        **kwargs: Any,
    ) -> str:
        if not student_id.strip():
            return "Error: student_id 不能为空"
        if not assignment_keyword.strip():
            return "Error: assignment_keyword 不能为空"

        cfg = _get_ftp_config()
        if not cfg["host"]:
            return "Error: FTP_HOST 环境变量未设置"
        if not cfg["user"]:
            return "Error: FTP_USER 环境变量未设置"

        search_dir = remote_dir or cfg["base_dir"]
        do_recursive = bool(recursive)

        ftp = FTP()
        try:
            ftp.connect(cfg["host"], cfg["port"], timeout=cfg["timeout"])
        except all_errors as e:
            return f"Error: FTP 连接失败 ({cfg['host']}:{cfg['port']}): {e}"

        try:
            ftp.login(cfg["user"], cfg["password"])
        except error_perm as e:
            ftp.close()
            return f"Error: FTP 登录失败: {e}"

        try:
            ftp.cwd(search_dir)
        except error_perm:
            ftp.close()
            return f"Error: FTP 目录不存在或无法进入: {search_dir}"

        try:
            entries = _list_files(ftp, ".")
        except all_errors as e:
            ftp.close()
            return f"Error: FTP 列出目录失败: {e}"

        matches = _match_files(entries, student_id, assignment_keyword)

        if do_recursive:
            dirs = [name for name, facts in entries if facts.get("type") == "dir"]
            for d in dirs:
                if d in (".", ".."):
                    continue
                try:
                    sub_entries = _list_files(ftp, d)
                    for name, facts in sub_entries:
                        full_name = f"{d}/{name}"
                        name_lower = name.lower()
                        if student_id.lower() in name_lower and assignment_keyword.lower() in name_lower:
                            matches.append({
                                "filename": full_name,
                                "modify": facts.get("modify", "N/A"),
                                "size": facts.get("size", "N/A"),
                            })
                except all_errors:
                    continue

        ftp.close()

        if not matches:
            return (
                f"未找到匹配文件。\n"
                f"搜索路径: {search_dir}\n"
                f"学号: {student_id}\n"
                f"作业关键词: {assignment_keyword}\n"
                f"递归: {do_recursive}"
            )

        lines = [
            f"找到 {len(matches)} 个匹配文件：",
            f"搜索路径: {search_dir}",
            "",
        ]
        for m in matches:
            lines.append(f"  - {m['filename']}  (修改时间: {m['modify']}, 大小: {m['size']})")
        return "\n".join(lines)
