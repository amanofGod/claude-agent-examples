"""FTP assignment tools — check and scan student submissions on an FTP server."""
from __future__ import annotations

import json
import logging
import os
from ftplib import FTP, error_perm, all_errors
from typing import Any

from .base import Tool, tool_parameters
from .schema import StringSchema, BooleanSchema, IntegerSchema, tool_parameters_schema

logger = logging.getLogger(__name__)


# ── Shared FTP helpers ────────────────────────────────────────────


def _get_ftp_config() -> dict[str, Any]:
    """Read FTP configuration from environment variables."""
    host = os.environ.get("FTP_HOST", "")
    port = int(os.environ.get("FTP_PORT", "21"))
    user = os.environ.get("FTP_USER", "")
    password = os.environ.get("FTP_PASSWORD", "")
    base_dir = os.environ.get("FTP_BASE_DIR", "/")
    timeout = int(os.environ.get("FTP_TIMEOUT", "30"))
    encoding = os.environ.get("FTP_ENCODING", "utf-8")
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "base_dir": base_dir,
        "timeout": timeout,
        "encoding": encoding,
    }


def _connect_ftp(cfg: dict[str, Any]) -> FTP | str:
    """Connect and login to FTP. Returns FTP instance or error string."""
    ftp = FTP(encoding=cfg.get("encoding", "utf-8"))
    try:
        ftp.connect(cfg["host"], cfg["port"], timeout=cfg["timeout"])
    except all_errors as e:
        return f"Error: FTP 连接失败 ({cfg['host']}:{cfg['port']}): {e}"
    try:
        ftp.login(cfg["user"], cfg["password"])
    except error_perm as e:
        ftp.close()
        return f"Error: FTP 登录失败: {e}"
    return ftp


def _list_entries(ftp: FTP, path: str) -> list[tuple[str, dict]]:
    """List entries in a directory, preferring mlsd with nlst fallback.

    Returns list of (name, facts_dict). When falling back to nlst,
    facts_dict is empty.
    """
    try:
        return list(ftp.mlsd(path, facts=["type", "modify", "size"]))
    except all_errors:
        logger.debug("mlsd failed for %s, falling back to nlst", path)
        names = ftp.nlst(path)
        result = []
        for full_path in names:
            name = full_path.rsplit("/", 1)[-1] if "/" in full_path else full_path
            result.append((name, {}))
        return result


def _get_file_size(ftp: FTP, path: str, facts: dict) -> int | None:
    """Get file size from facts or via SIZE command. Returns None on failure."""
    # Try mlsd facts first
    size_str = facts.get("size")
    if size_str:
        try:
            return int(size_str)
        except (ValueError, TypeError):
            pass
    # Fallback: FTP SIZE command
    try:
        return ftp.size(path)
    except all_errors:
        return None


def _format_size(size: int | None) -> str:
    if size is None:
        return "大小未知"
    if size == 0:
        return "0 字节（空文件）"
    return f"{size} 字节"


# ── Tool 1: check_ftp_assignment ──────────────────────────────────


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

        ftp_or_err = _connect_ftp(cfg)
        if isinstance(ftp_or_err, str):
            return ftp_or_err
        ftp = ftp_or_err

        try:
            ftp.cwd(search_dir)
        except error_perm:
            ftp.close()
            return f"Error: FTP 目录不存在或无法进入: {search_dir}"

        try:
            entries = _list_entries(ftp, ".")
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
                    sub_entries = _list_entries(ftp, d)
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


# ── Tool 2: scan_ftp_submissions ──────────────────────────────────


def _collect_files(
    ftp: FTP,
    entries: list[tuple[str, dict]],
    keyword_lower: str,
    min_size: int,
) -> list[dict[str, Any]]:
    """Collect files from entries whose name contains the keyword."""
    files = []
    for name, facts in entries:
        if facts.get("type") == "dir":
            continue
        if name in (".", ".."):
            continue
        if keyword_lower not in name.lower():
            continue
        size = _get_file_size(ftp, name, facts)
        files.append({
            "filename": name,
            "size": size,
            "size_display": _format_size(size),
            "modify": facts.get("modify", "N/A"),
        })
    return files


def _scan_directory(
    ftp: FTP,
    dir_name: str,
    dir_path: str,
    keyword: str,
    min_size: int,
) -> dict:
    """Scan a single assignment directory for matching submissions.

    Supports two structures:
    1. Files directly in the assignment directory matching the keyword.
    2. A student personal subdirectory (e.g. "2340231121 郭润炜") whose name
       matches the keyword, then files inside that subdirectory.

    Returns a dict with status, matched_by, and file list.
    """
    result: dict[str, Any] = {
        "directory": dir_name,
        "status": "not_found",
        "matched_by": None,
        "files": [],
    }
    try:
        entries = _list_entries(ftp, ".")
    except all_errors as e:
        result["status"] = "error"
        result["error"] = f"无法读取目录: {e}"
        return result

    keyword_lower = keyword.lower()

    # Strategy 1: direct file matches
    direct_files = _collect_files(ftp, entries, keyword_lower, min_size)
    if direct_files:
        result["files"] = direct_files
        result["matched_by"] = "file_name"
        if all(f["size"] is not None and f["size"] < min_size for f in direct_files):
            result["status"] = "empty_file"
        else:
            result["status"] = "submitted"
        return result

    # Strategy 2: student personal subdirectory
    subdirs = [
        (name, facts) for name, facts in entries
        if facts.get("type") == "dir" and name not in (".", "..")
        and keyword_lower in name.lower()
    ]

    if subdirs:
        # Use the first matching subdirectory
        sub_name, _ = subdirs[0]
        try:
            ftp.cwd(sub_name)
        except error_perm:
            result["status"] = "error"
            result["error"] = f"无法进入子目录: {sub_name}"
            return result

        try:
            sub_entries = _list_entries(ftp, ".")
        except all_errors as e:
            result["status"] = "error"
            result["error"] = f"无法读取子目录: {e}"
            return result

        # Collect all files in the student directory (not filtering by keyword)
        sub_files = []
        for name, facts in sub_entries:
            if facts.get("type") == "dir":
                continue
            if name in (".", ".."):
                continue
            size = _get_file_size(ftp, name, facts)
            sub_files.append({
                "filename": f"{sub_name}/{name}",
                "size": size,
                "size_display": _format_size(size),
                "modify": facts.get("modify", "N/A"),
            })

        if sub_files:
            result["files"] = sub_files
            result["matched_by"] = "directory_name"
            if all(f["size"] is not None and f["size"] < min_size for f in sub_files):
                result["status"] = "empty_file"
            else:
                result["status"] = "submitted"
        else:
            # Student directory exists but is empty
            result["status"] = "empty_dir"
            result["matched_by"] = "directory_name"
            result["error"] = f"学生目录 {sub_name} 存在但无文件"

    return result


@tool_parameters(tool_parameters_schema(
    submitter_keyword=StringSchema(
        "提交者关键词，如姓名（小郭）、全名（郭润炜）或学号（2340231121），用于匹配文件名"
    ),
    course=StringSchema(
        "课程名称或别名，从已保存的课程配置中读取 FTP 连接信息。"
        "提供后将忽略 base_dir 参数，使用课程配置中的路径和账号。",
        nullable=True,
    ),
    base_dir=StringSchema(
        "FTP 上的班级根目录（未指定 course 时使用，或覆盖课程配置的路径）",
        nullable=True,
    ),
    expected_assignments=StringSchema(
        "应交作业清单，JSON 数组字符串，如 '[\"第1周\",\"第2周\",\"第3周\"]'。"
        "提供后会对比已提交目录，输出缺失项。也可从课程配置中自动读取。",
        nullable=True,
    ),
    max_depth=IntegerSchema(
        "最大递归深度（默认 3）", minimum=1, maximum=10, nullable=True,
    ),
    min_size_bytes=IntegerSchema(
        "文件最小字节数，低于此值视为空文件（默认 1）", minimum=0, nullable=True,
    ),
))
class ScanFtpSubmissionsTool(Tool):
    name = "scan_ftp_submissions"
    description = (
        "扫描 FTP 班级目录下所有作业文件夹，检查某个学生的提交情况。"
        "自动遍历每个子目录，按关键词匹配文件名，返回每个作业的提交状态和文件大小。"
        "适用于：检查某学生是否交完所有作业、发现空文件或未提交的作业。"
        "可通过 course 参数使用已保存的课程配置。"
    )
    read_only = True

    def __init__(self, profile_manager=None):
        self._pm = profile_manager

    def execute(
        self,
        submitter_keyword: str,
        course: str | None = None,
        base_dir: str | None = None,
        expected_assignments: str | None = None,
        max_depth: int | None = None,
        min_size_bytes: int | None = None,
        **kwargs: Any,
    ) -> str:
        if not submitter_keyword.strip():
            return "Error: submitter_keyword 不能为空"

        # Resolve config: course profile > env vars
        cfg = None
        course_info = ""
        resolved_expected: list[str] = []
        if course and self._pm:
            resolved = self._pm.resolve_connection(course)
            if isinstance(resolved, str):
                return resolved
            cfg = resolved
            # Override base_dir if not explicitly set
            if base_dir is None:
                base_dir = resolved["base_path"]
            crs = self._pm.resolve_course(course)
            if crs:
                course_info = f"课程: {crs.get('subject', course)}"
                resolved_expected = crs.get("expected_assignments", [])

        # Parse expected_assignments: param > course profile
        expected_list: list[str] = []
        if expected_assignments:
            try:
                parsed = json.loads(expected_assignments)
                if isinstance(parsed, list):
                    expected_list = [str(x) for x in parsed]
            except (json.JSONDecodeError, TypeError):
                # Treat as comma-separated
                expected_list = [x.strip() for x in expected_assignments.split(",") if x.strip()]
        elif resolved_expected:
            expected_list = resolved_expected

        if cfg is None:
            cfg = _get_ftp_config()
            if not cfg["host"]:
                return "Error: FTP_HOST 环境变量未设置，或使用 course 参数指定课程配置"
            if not cfg["user"]:
                return "Error: FTP_USER 环境变量未设置，或使用 course 参数指定课程配置"

        search_base = base_dir or cfg.get("base_path") or cfg.get("base_dir", "/")
        depth = max_depth if max_depth is not None else 3
        min_size = min_size_bytes if min_size_bytes is not None else 1

        ftp_or_err = _connect_ftp(cfg)
        if isinstance(ftp_or_err, str):
            return ftp_or_err
        ftp = ftp_or_err

        # Enter base directory
        try:
            ftp.cwd(search_base)
        except error_perm:
            ftp.close()
            return f"Error: FTP 目录不存在或无法进入: {search_base}"

        # List assignment subdirectories
        try:
            top_entries = _list_entries(ftp, ".")
        except all_errors as e:
            ftp.close()
            return f"Error: FTP 列出目录失败: {e}"

        subdirs = [
            name for name, facts in top_entries
            if facts.get("type") == "dir" and name not in (".", "..")
        ]

        if not subdirs:
            ftp.close()
            return f"目录 {search_base} 下没有子文件夹，无法扫描作业。"

        # Scan each assignment directory
        results: list[dict] = []
        for d in sorted(subdirs):
            if depth <= 1:
                # At max depth, scan files in current dir only
                try:
                    ftp.cwd(search_base)
                    ftp.cwd(d)
                except error_perm:
                    results.append({
                        "directory": d,
                        "status": "error",
                        "error": "无法进入子目录",
                        "files": [],
                    })
                    continue
                results.append(_scan_directory(ftp, d, f"{search_base}/{d}", submitter_keyword, min_size))
            else:
                # Recurse into subdirectory
                try:
                    ftp.cwd(search_base)
                    ftp.cwd(d)
                except error_perm:
                    results.append({
                        "directory": d,
                        "status": "error",
                        "error": "无法进入子目录",
                        "files": [],
                    })
                    continue
                results.append(_scan_directory(ftp, d, f"{search_base}/{d}", submitter_keyword, min_size))

        ftp.close()

        # Build summary
        submitted = [r for r in results if r["status"] == "submitted"]
        empty = [r for r in results if r["status"] in ("empty_file", "empty_dir")]
        not_found = [r for r in results if r["status"] == "not_found"]
        errors = [r for r in results if r["status"] == "error"]

        lines = [
            f"FTP 作业提交扫描报告",
        ]
        if course_info:
            lines.append(course_info)
        lines.extend([
            f"关键词: {submitter_keyword}",
            f"扫描路径: {search_base}",
            f"扫描目录数: {len(results)}",
            "",
            f"── 汇总 ──",
            f"已提交: {len(submitted)}",
            f"异常/空: {len(empty)}",
            f"未提交: {len(not_found)}",
            f"读取失败: {len(errors)}",
            "",
        ])

        # Detail: submitted
        if submitted:
            lines.append("── 已提交 ──")
            for r in submitted:
                for f in r["files"]:
                    matched = r.get("matched_by", "")
                    lines.append(
                        f"  ✓ {r['directory']}/{f['filename']}"
                        f"  ({f['size_display']}, 修改: {f['modify']}"
                        f"{', 匹配: ' + matched if matched else ''})"
                    )
            lines.append("")

        # Detail: empty / abnormal
        if empty:
            lines.append("── 异常/空提交（需要确认）──")
            for r in empty:
                if r["files"]:
                    for f in r["files"]:
                        lines.append(
                            f"  ⚠ {r['directory']}/{f['filename']}  ({f['size_display']})"
                        )
                else:
                    lines.append(f"  ⚠ {r['directory']}: {r.get('error', '目录为空')}")
            lines.append("")

        # Detail: not found
        if not_found:
            lines.append("── 未提交 ──")
            for r in not_found:
                lines.append(f"  ✗ {r['directory']}")
            lines.append("")

        # Detail: errors
        if errors:
            lines.append("── 读取失败 ──")
            for r in errors:
                lines.append(f"  ! {r['directory']}: {r.get('error', '未知错误')}")
            lines.append("")

        # Completeness check
        if expected_list:
            from ..ftp_profiles import check_completeness
            comp = check_completeness(results, expected_list, [submitter_keyword])
            lines.append("── 交齐检查 ──")
            lines.append(f"预期作业: {comp['total_expected']} 项")
            lines.append(f"已交: {comp['submitted_count']} 项")
            lines.append(f"缺失: {comp['missing_count']} 项")
            if comp["missing_items"]:
                lines.append(f"缺失清单: {', '.join(comp['missing_items'])}")
            if comp["extra_items"]:
                lines.append(f"额外提交: {', '.join(comp['extra_items'])}")
            if comp["missing_count"] == 0:
                lines.append("结论: ✓ 全部交齐")
            else:
                lines.append(f"结论: ✗ 还差 {comp['missing_count']} 项")
            lines.append("")
        else:
            lines.append("── 交齐检查 ──")
            lines.append("未设置预期作业清单，无法判断是否交齐。")
            lines.append("请提供 expected_assignments 或在课程配置中设置。")
            lines.append("")

        return "\n".join(lines)
