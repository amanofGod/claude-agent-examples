"""FTP assignment tools — check and scan student submissions on an FTP server."""
from __future__ import annotations

import json
import logging
import os
from ftplib import FTP, error_perm, all_errors
from pathlib import Path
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

    Three strategies:
    1. Direct file matches in this directory.
    2. Student personal subdirectory whose name matches the keyword.
    3. Recursive search into ALL subdirectories (for nested structures).

    Returns a structured dict with raw_dir_name, raw_dir_path, matched_files, etc.
    """
    result: dict[str, Any] = {
        "raw_dir_name": dir_name,
        "raw_dir_path": dir_path,
        "status": "not_found",
        "matched_by": None,
        "matched_files": [],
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
        result["matched_files"] = [
            {
                "raw_file_name": f["filename"],
                "raw_file_path": f"{dir_path}/{f['filename']}",
                "file_size": f["size"],
                "file_size_display": _format_size(f["size"]),
                "modify": f.get("modify", "N/A"),
            }
            for f in direct_files
        ]
        result["matched_by"] = "file_name"
        if all(f["size"] is not None and f["size"] < min_size for f in direct_files):
            result["status"] = "empty_file"
        else:
            result["status"] = "submitted"
        return result

    # Strategy 2: student personal subdirectory (name matches keyword)
    subdirs = [
        (name, facts) for name, facts in entries
        if facts.get("type") == "dir" and name not in (".", "..")
        and keyword_lower in name.lower()
    ]

    if subdirs:
        sub_name, _ = subdirs[0]
        sub_path = f"{dir_path}/{sub_name}"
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

        sub_files = []
        for name, facts in sub_entries:
            if facts.get("type") == "dir":
                continue
            if name in (".", ".."):
                continue
            size = _get_file_size(ftp, name, facts)
            sub_files.append({
                "raw_file_name": name,
                "raw_file_path": f"{sub_path}/{name}",
                "file_size": size,
                "file_size_display": _format_size(size),
                "modify": facts.get("modify", "N/A"),
            })

        if sub_files:
            result["matched_files"] = sub_files
            result["matched_by"] = "directory_name"
            if all(f["file_size"] is not None and f["file_size"] < min_size for f in sub_files):
                result["status"] = "empty_file"
            else:
                result["status"] = "submitted"
        else:
            result["status"] = "empty_dir"
            result["matched_by"] = "directory_name"
            result["error"] = f"学生目录 {sub_name} 存在但无文件"
        return result

    # Strategy 3: recursive into ALL subdirectories (for nested structures
    # like "16/多节点部署OPENSTACK/2340231121-xxx.docx")
    all_subdirs = [
        (name, facts) for name, facts in entries
        if facts.get("type") == "dir" and name not in (".", "..")
    ]

    nested_files = []
    nested_dirs_scanned = []
    for sub_name, _ in all_subdirs:
        sub_path = f"{dir_path}/{sub_name}"
        try:
            ftp.cwd(sub_name)
        except error_perm:
            continue
        nested_dirs_scanned.append(sub_name)

        try:
            sub_entries = _list_entries(ftp, ".")
        except all_errors:
            ftp.cwd("..")
            continue

        for name, facts in sub_entries:
            if facts.get("type") == "dir" or name in (".", ".."):
                continue
            if keyword_lower not in name.lower():
                continue
            size = _get_file_size(ftp, name, facts)
            nested_files.append({
                "raw_file_name": name,
                "raw_file_path": f"{sub_path}/{name}",
                "file_size": size,
                "file_size_display": _format_size(size),
                "modify": facts.get("modify", "N/A"),
            })
        ftp.cwd("..")

    if nested_files:
        result["matched_files"] = nested_files
        result["matched_by"] = "nested_directory"
        result["scanned_nested_dirs"] = nested_dirs_scanned
        if all(f["file_size"] is not None and f["file_size"] < min_size for f in nested_files):
            result["status"] = "empty_file"
        else:
            result["status"] = "submitted"
    else:
        result["scanned_nested_dirs"] = nested_dirs_scanned

    return result


def _format_file_size(size_bytes: int | None) -> str:
    """Format file size from bytes to human-readable (B / KB / MB)."""
    if size_bytes is None:
        return "?"
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.0f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def _natural_sort_key(name: str):
    """Sort key for natural ordering: 3, 4, 5.1, 5.2, 7.1, 7.2, 8, 9, 10, 11."""
    import re
    parts = re.split(r'(\d+)', name)
    return [int(p) if p.isdigit() else p for p in parts]


_MATCHED_BY_LABELS = {
    "file_name": "文件名匹配",
    "directory_name": "目录名匹配",
    "nested_directory": "嵌套目录匹配",
}


def format_ftp_scan_result(scan_data: dict) -> str:
    """Format scan result into user-friendly markdown.

    - No [FTP_SCAN_RESULT] tags visible to user
    - No full FTP paths (only filenames)
    - Natural-sorted directories
    - Human-readable file sizes
    - Multi-file directory detail section
    """
    scan_path = scan_data.get("searched_base_dir", "?")
    keyword = scan_data.get("submitter_keyword", "?")
    dirs = scan_data.get("results", [])

    # Natural sort
    dirs_sorted = sorted(dirs, key=lambda d: _natural_sort_key(d.get("raw_dir_name", "")))

    # Stats
    submitted = [d for d in dirs_sorted if d.get("status") == "submitted"]
    empty = [d for d in dirs_sorted if d.get("status") in ("empty_file", "empty_dir")]
    not_found = [d for d in dirs_sorted if d.get("status") == "not_found"]
    errors = [d for d in dirs_sorted if d.get("status") == "error"]
    total_files = sum(len(d.get("matched_files", [])) for d in dirs_sorted)

    # Build header
    lines = [
        "【查数东回报】",
        "",
        f"差事：扫描 FTP 作业提交情况",
        f"扫描路径：{scan_path}",
        f"匹配关键词：{keyword}",
        "",
    ]

    # Summary
    if not_found:
        lines.append(f"结果：{len(submitted)}/{len(dirs_sorted)} 个目录找到提交，{len(not_found)} 个未找到")
    else:
        lines.append(f"结果：{len(dirs_sorted)} 个目录已全部找到提交")
    lines.extend([
        f"- 实际扫描目录：{len(dirs_sorted)} 个",
        f"- 已提交目录：{len(submitted)} 个",
        f"- 未提交目录：{len(not_found)} 个",
        f"- 空提交目录：{len(empty)} 个",
        f"- 匹配文件：{total_files} 个",
        "",
    ])

    # Table: submitted directories
    if submitted:
        lines.append("### 已提交目录")
        lines.append("")
        lines.append("| 目录 | 状态 | 匹配方式 | 文件 |")
        lines.append("|---|---|---|---|")
        for d in submitted:
            raw_name = d.get("raw_dir_name", "?")
            matched_by = _MATCHED_BY_LABELS.get(d.get("matched_by"), "-")
            files = d.get("matched_files", [])

            if len(files) == 1:
                f = files[0]
                fname = f.get("raw_file_name", "?")
                fsize = _format_file_size(f.get("file_size"))
                file_col = f"{fname}（{fsize}）"
            elif len(files) > 1:
                file_col = f"{len(files)} 个文件，见下方详情"
            else:
                file_col = "-"

            lines.append(f"| {raw_name} | 已提交 | {matched_by} | {file_col} |")
        lines.append("")

    # Multi-file detail section
    multi_dirs = [d for d in submitted if len(d.get("matched_files", [])) > 1]
    if multi_dirs:
        lines.append("### 多文件目录详情")
        lines.append("")
        for d in multi_dirs:
            raw_name = d.get("raw_dir_name", "?")
            nested = d.get("scanned_nested_dirs", [])
            if nested:
                lines.append(f"**{raw_name} / {'、'.join(nested)}**")
            else:
                lines.append(f"**{raw_name}**")
            for f in d.get("matched_files", []):
                fname = f.get("raw_file_name", "?")
                fsize = _format_file_size(f.get("file_size"))
                lines.append(f"- {fname}（{fsize}）")
            lines.append("")

    # Not found
    if not_found:
        lines.append("### 未提交目录")
        lines.append("")
        for d in not_found:
            raw_name = d.get("raw_dir_name", "?")
            lines.append(f"- {raw_name}")
        lines.append("")

    # Errors
    if errors:
        lines.append("### 读取失败")
        lines.append("")
        for d in errors:
            raw_name = d.get("raw_dir_name", "?")
            err = d.get("error", "未知错误")
            lines.append(f"- {raw_name}: {err}")
        lines.append("")

    # Conclusion
    if not not_found and not empty:
        lines.append(f"结论：大佬，这个路径下 {len(dirs_sorted)} 个作业目录都找到了你的提交，未发现缺交。")
    elif not_found:
        lines.append(f"结论：大佬，{len(not_found)} 个目录没找到你的提交：{'、'.join(d.get('raw_dir_name', '?') for d in not_found)}")
    elif empty:
        lines.append(f"结论：大佬，{len(empty)} 个目录有异常（空文件或空目录），需要确认。")

    return "\n".join(lines)


@tool_parameters(tool_parameters_schema(
    submitter_keyword=StringSchema(
        "提交者关键词，如姓名（小郭）、全名（郭润炜）或学号（2340231121），用于匹配文件名"
    ),
    course=StringSchema(
        "课程名称或别名，从已保存的课程配置中读取 FTP 连接信息。"
        "提供后将忽略 host/username/password/base_dir 参数。",
        nullable=True,
    ),
    host=StringSchema("FTP 主机（默认读 .env）", nullable=True),
    username=StringSchema("FTP 用户名（默认读 .env）", nullable=True),
    password=StringSchema("FTP 密码（默认读 .env）", nullable=True),
    encoding=StringSchema("FTP 编码（默认读 .env）", nullable=True),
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
    debug=BooleanSchema(
        "调试模式，保存原始扫描结果到 data/debug/ftp_scan_raw.json（默认 false）",
        nullable=True,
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
        host: str | None = None,
        username: str | None = None,
        password: str | None = None,
        encoding: str | None = None,
        base_dir: str | None = None,
        expected_assignments: str | None = None,
        max_depth: int | None = None,
        min_size_bytes: int | None = None,
        debug: bool | None = None,
        **kwargs: Any,
    ) -> str:
        if not submitter_keyword.strip():
            return "Error: submitter_keyword 不能为空"

        # Resolve config: explicit params > course profile > env vars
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
            # Try explicit params first
            if host and username and password:
                cfg = {
                    "host": host,
                    "port": int(os.environ.get("FTP_PORT", "21")),
                    "user": username,
                    "password": password,
                    "encoding": encoding or os.environ.get("FTP_ENCODING", "utf-8"),
                    "timeout": int(os.environ.get("FTP_TIMEOUT", "30")),
                }
            else:
                cfg = _get_ftp_config()
            if not cfg.get("host"):
                return "Error: FTP_HOST 环境变量未设置，或使用 host 参数指定"
            if not cfg.get("user"):
                return "Error: FTP_USER 环境变量未设置，或使用 username 参数指定"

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

        # Build structured scan data
        scan_data = {
            "searched_base_dir": search_base,
            "submitter_keyword": submitter_keyword,
            "results": results,
        }

        # Debug: save raw scan data
        do_debug = debug if debug is not None else False
        if do_debug:
            debug_dir = Path("data/debug")
            debug_dir.mkdir(parents=True, exist_ok=True)
            debug_path = debug_dir / "ftp_scan_raw.json"
            debug_path.write_text(
                json.dumps(scan_data, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )

        # Format output using programmatic formatter (no LLM fabrication)
        formatted = format_ftp_scan_result(scan_data)

        # Completeness check
        if expected_list:
            from ..ftp_profiles import check_completeness
            comp = check_completeness(results, expected_list, [submitter_keyword])
            formatted += "\n\n── 交齐检查 ──\n"
            formatted += f"预期作业: {comp['total_expected']} 项\n"
            formatted += f"已交: {comp['submitted_count']} 项\n"
            formatted += f"缺失: {comp['missing_count']} 项\n"
            if comp["missing_items"]:
                formatted += f"缺失清单: {', '.join(comp['missing_items'])}\n"
            if comp["extra_items"]:
                formatted += f"额外提交: {', '.join(comp['extra_items'])}\n"
            if comp["missing_count"] == 0:
                formatted += "结论: ✓ 全部交齐\n"
            else:
                formatted += f"结论: ✗ 还差 {comp['missing_count']} 项\n"

        if do_debug:
            formatted += f"\n(debug: 原始数据已保存到 {debug_path})"

        # Build final output: structured JSON with user_visible_markdown
        # The runner checks for user_visible_markdown and outputs it directly
        # without letting the LLM rewrite it.
        output_data = {
            "scan_path": search_base,
            "submitter_keyword": submitter_keyword,
            "scanned_assignment_dirs_count": len(results),
            "user_visible_markdown": formatted,
            "debug_saved": do_debug,
        }

        # Save debug tool result
        if do_debug:
            debug_dir = Path("data/debug")
            debug_dir.mkdir(parents=True, exist_ok=True)
            (debug_dir / "ftp_tool_result.json").write_text(
                json.dumps(output_data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        return json.dumps(output_data, ensure_ascii=False)
