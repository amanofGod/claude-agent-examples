"""FTP courseware search and download tool with week normalization and AI fallback."""
from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from ftplib import FTP, error_perm, all_errors
from pathlib import Path
from typing import Any

from .base import Tool, tool_parameters
from .schema import StringSchema, BooleanSchema, IntegerSchema, ArraySchema, tool_parameters_schema

logger = logging.getLogger(__name__)

# ── Week normalization ────────────────────────────────────────────

_CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
    "十一": 11, "十二": 12, "十三": 13, "十四": 14, "十五": 15,
    "十六": 16, "十七": 17, "十八": 18, "十九": 19, "二十": 20,
}

_EN_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
    "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
    "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14,
    "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18,
    "nineteenth": 19, "twentieth": 20,
}

_EN_CARDINALS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20,
}


def _normalize_week(keyword: str) -> int | None:
    """Normalize a week keyword to an integer (1-20).

    Supports: 第1周, 第一周, 1, 01, week1, Week 1, week one, first,
    第一次课, 云服务第一次课, etc.
    """
    s = keyword.strip().lower()

    # Extract number from patterns like "第1周", "第01周", "第十周"
    m = re.search(r"第(\d+)周", s)
    if m:
        return int(m.group(1))

    m = re.search(r"第([零一二三四五六七八九十]+)周", s)
    if m:
        return _CN_DIGITS.get(m.group(1))

    m = re.search(r"第(\d+)次课", s)
    if m:
        return int(m.group(1))

    m = re.search(r"第([零一二三四五六七八九十]+)次课", s)
    if m:
        return _CN_DIGITS.get(m.group(1))

    # "week1", "week 1", "week one"
    m = re.search(r"week\s*(\d+)", s)
    if m:
        return int(m.group(1))

    m = re.search(r"week\s*(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)", s)
    if m:
        return _EN_CARDINALS.get(m.group(1))

    # "first", "second", etc.
    for word, num in _EN_ORDINALS.items():
        if word in s:
            return num

    # "first week", "second week"
    m = re.search(r"(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\s*week", s)
    if m:
        return _EN_ORDINALS.get(m.group(1))

    # Plain number (standalone)
    m = re.fullmatch(r"0?(\d{1,2})", s)
    if m:
        num = int(m.group(1))
        if 1 <= num <= 20:
            return num

    # Chinese digit standalone
    if s in _CN_DIGITS:
        return _CN_DIGITS[s]

    return None


def _week_matches(dir_name: str, week_num: int) -> bool:
    """Check if a directory name matches the given week number."""
    normalized = _normalize_week(dir_name)
    return normalized == week_num


# ── File type filter ──────────────────────────────────────────────

_COURSEWARE_EXTENSIONS = {
    ".ppt", ".pptx", ".pdf", ".doc", ".docx", ".zip", ".rar", ".7z",
}


def _is_courseware(filename: str) -> bool:
    _, ext = os.path.splitext(filename.lower())
    return ext in _COURSEWARE_EXTENSIONS


# ── Safe filename ─────────────────────────────────────────────────

def _safe_filename(name: str) -> str:
    """Sanitize a filename for local storage."""
    # Remove path separators and null bytes
    name = name.replace("/", "_").replace("\\", "_").replace("\x00", "")
    # Remove leading/trailing dots and spaces
    name = name.strip(". ")
    # Limit length
    if len(name) > 200:
        name = name[:200]
    return name or "unnamed"


# ── FTP config resolution ─────────────────────────────────────────


def _resolve_ftp_config(
    host: str | None = None,
    port: int | None = None,
    username: str | None = None,
    password: str | None = None,
    encoding: str | None = None,
    base_dir: str | None = None,
) -> dict[str, Any]:
    """Resolve FTP config from params > env vars."""
    return {
        "host": host or os.environ.get("FTP_HOST", ""),
        "port": port or int(os.environ.get("FTP_PORT", "21")),
        "user": username or os.environ.get("FTP_USER", ""),
        "password": password or os.environ.get("FTP_PASSWORD", ""),
        "encoding": encoding or os.environ.get("FTP_ENCODING", "utf-8"),
        "base_dir": base_dir or os.environ.get("FTP_BASE_DIR", "/"),
        "timeout": int(os.environ.get("FTP_TIMEOUT", "30")),
    }


def _connect(cfg: dict[str, Any]) -> FTP | str:
    ftp = FTP(encoding=cfg.get("encoding", "utf-8"))
    try:
        ftp.connect(cfg["host"], cfg["port"], timeout=cfg["timeout"])
    except all_errors as e:
        return f"Error: FTP 连接失败: {e}"
    try:
        ftp.login(cfg["user"], cfg["password"])
    except error_perm as e:
        ftp.close()
        return f"Error: 登录失败，请检查账号密码: {e}"
    return ftp


def _list_dir(ftp: FTP, path: str) -> list[tuple[str, dict]]:
    """List directory, prefer mlsd, fallback nlst."""
    try:
        return list(ftp.mlsd(path, facts=["type", "size"]))
    except all_errors:
        names = ftp.nlst(path)
        result = []
        for full_path in names:
            name = full_path.rsplit("/", 1)[-1] if "/" in full_path else full_path
            result.append((name, {}))
        return result


# ── Search logic ──────────────────────────────────────────────────


def _fuzzy_match(name: str, keyword: str) -> bool:
    """Case-insensitive substring match."""
    return keyword.lower() in name.lower()


def _search_at_level(
    entries: list[tuple[str, dict]],
    keyword: str,
    match_type: str = "fuzzy",
    week_num: int | None = None,
) -> list[tuple[str, dict]]:
    """Filter entries by keyword. Returns matching (name, facts) pairs."""
    results = []
    for name, facts in entries:
        if name in (".", ".."):
            continue
        if match_type == "week" and week_num is not None:
            if _week_matches(name, week_num):
                results.append((name, facts))
        elif match_type == "fuzzy":
            if _fuzzy_match(name, keyword):
                results.append((name, facts))
    return results


def _collect_courseware(
    ftp: FTP,
    path: str,
    recursive: bool,
    max_depth: int,
    current_depth: int = 0,
) -> list[dict[str, Any]]:
    """Collect courseware files from a directory."""
    files = []
    if current_depth >= max_depth:
        return files

    try:
        entries = _list_dir(ftp, ".")
    except all_errors:
        return files

    for name, facts in entries:
        if name in (".", ".."):
            continue
        entry_type = facts.get("type", "")

        if entry_type == "file" or (entry_type == "" and "." in name):
            if _is_courseware(name):
                size_str = facts.get("size")
                size = int(size_str) if size_str else None
                files.append({
                    "name": name,
                    "path": f"{path}/{name}",
                    "type": "file",
                    "size": size,
                })
        elif entry_type == "dir" and recursive:
            try:
                ftp.cwd(name)
                sub_path = f"{path}/{name}"
                files.extend(_collect_courseware(ftp, sub_path, recursive, max_depth, current_depth + 1))
                ftp.cwd("..")
            except error_perm:
                continue

    return files


# ── Main tool ─────────────────────────────────────────────────────


@tool_parameters(tool_parameters_schema(
    teacher_keyword=StringSchema("老师姓名关键词，如'周瑞平'", nullable=True),
    course_keyword=StringSchema("课程关键词，如'云服务'", nullable=True),
    week_keyword=StringSchema(
        "周次关键词，如'第1周'/'第一周'/'1'/'week1'/'first'/'第一次课'等。"
        "支持中文数字、阿拉伯数字、英文序数/基数。",
        nullable=True,
    ),
    host=StringSchema("FTP 主机（默认读 .env）", nullable=True),
    port=IntegerSchema("FTP 端口（默认 21）", nullable=True),
    username=StringSchema("FTP 用户名（默认读 .env）", nullable=True),
    password=StringSchema("FTP 密码（默认读 .env）", nullable=True),
    encoding=StringSchema("FTP 编码（默认读 .env）", nullable=True),
    base_dir=StringSchema("FTP 搜索起始目录（默认读 .env 或 /）", nullable=True),
    local_dir=StringSchema("本地下载目录（默认 data/downloads/courseware）"),
    recursive=BooleanSchema("是否递归搜索子目录（默认 true）", nullable=True),
    dry_run=BooleanSchema("仅列出候选文件，不下载（默认 true）", nullable=True),
    max_depth=IntegerSchema("最大递归深度（默认 4）", minimum=1, maximum=10, nullable=True),
    ai_resolved_paths=StringSchema(
        "AI 判断的候选路径，JSON 数组字符串。仅在上一次返回 need_ai_resolution 时使用。",
        nullable=True,
    ),
))
class DownloadFtpCoursewareTool(Tool):
    name = "download_ftp_courseware"
    description = (
        "搜索并下载 FTP 上的课件。支持按老师、课程、周次模糊匹配。"
        "周次支持多种格式（第1周/第一周/1/week1/first/第一次课等）。"
        "dry_run=True 时只列候选不下载。"
        "规则匹配失败时返回 need_ai_resolution，附带候选目录供 AI 判断。"
    )
    read_only = True  # dry_run is read-only; download writes locally but not to FTP

    def execute(
        self,
        teacher_keyword: str | None = None,
        course_keyword: str | None = None,
        week_keyword: str | None = None,
        host: str | None = None,
        port: int | None = None,
        username: str | None = None,
        password: str | None = None,
        encoding: str | None = None,
        base_dir: str | None = None,
        local_dir: str = "data/downloads/courseware",
        recursive: bool | None = None,
        dry_run: bool | None = None,
        max_depth: int | None = None,
        ai_resolved_paths: str | None = None,
        **kwargs: Any,
    ) -> str:
        do_recursive = recursive if recursive is not None else True
        do_dry_run = dry_run if dry_run is not None else True
        depth = max_depth if max_depth is not None else 4

        cfg = _resolve_ftp_config(host, port, username, password, encoding, base_dir)
        if not cfg["host"]:
            return "Error: 未指定 FTP 主机，请传入 host 参数或设置 FTP_HOST 环境变量"
        if not cfg["user"]:
            return "Error: 未指定 FTP 用户名，请传入 username 参数或设置 FTP_USER 环境变量"
        if not cfg["password"]:
            return "Error: 未指定 FTP 密码，请传入 password 参数或设置 FTP_PASSWORD 环境变量"

        # Parse ai_resolved_paths
        resolved_paths: list[str] = []
        if ai_resolved_paths:
            try:
                parsed = json.loads(ai_resolved_paths)
                if isinstance(parsed, list):
                    resolved_paths = [str(p) for p in parsed]
            except (json.JSONDecodeError, TypeError):
                return "Error: ai_resolved_paths 必须是 JSON 数组字符串"

        ftp_or_err = _connect(cfg)
        if isinstance(ftp_or_err, str):
            return ftp_or_err
        ftp = ftp_or_err

        search_base = cfg["base_dir"]
        try:
            ftp.cwd(search_base)
        except error_perm:
            ftp.close()
            return f"Error: 无法进入目录 {search_base}"

        result: dict[str, Any] = {
            "status": "ok",
            "searched_base_dir": search_base,
            "matched_files": [],
            "downloaded_files": [],
            "skipped_files": [],
            "warnings": [],
        }

        # If ai_resolved_paths provided, search those paths directly
        if resolved_paths:
            all_files = []
            for rp in resolved_paths:
                full_rp = rp if rp.startswith("/") else f"{search_base}/{rp}"
                try:
                    ftp.cwd("/")
                    ftp.cwd(full_rp)
                except error_perm:
                    result["warnings"].append(f"AI 建议的路径不存在: {rp}")
                    continue
                files = _collect_courseware(ftp, full_rp, do_recursive, depth)
                all_files.extend(files)
            ftp.close()

            if not all_files:
                result["status"] = "no_files_found"
                result["warnings"].append("AI 建议的路径中未找到课件文件")
                return json.dumps(result, ensure_ascii=False, indent=2)

            result["matched_files"] = all_files
            if do_dry_run:
                result["status"] = "dry_run"
            else:
                self._download_files(ftp, cfg, all_files, local_dir, result)
            return json.dumps(result, ensure_ascii=False, indent=2)

        # Stage 1: Match teacher
        current_path = search_base
        entries = _list_dir(ftp, ".")

        if teacher_keyword:
            teacher_matches = _search_at_level(entries, teacher_keyword, "fuzzy")
            if not teacher_matches:
                result["status"] = "need_ai_resolution"
                result["missing_stage"] = "teacher"
                result["target_description"] = f"老师: {teacher_keyword}"
                result["current_path"] = current_path
                result["candidates"] = [
                    {"name": n, "type": f.get("type", "dir"), "size": f.get("size")}
                    for n, f in entries if n not in (".", "..")
                ][:50]
                result["safe_message"] = f"未找到包含'{teacher_keyword}'的老师目录，请从候选中选择"
                ftp.close()
                return json.dumps(result, ensure_ascii=False, indent=2)

            # Use first match
            teacher_dir = teacher_matches[0][0]
            current_path = f"{current_path}/{teacher_dir}"
            try:
                ftp.cwd(teacher_dir)
            except error_perm:
                result["status"] = "error"
                result["warnings"].append(f"无法进入老师目录: {teacher_dir}")
                ftp.close()
                return json.dumps(result, ensure_ascii=False, indent=2)
            entries = _list_dir(ftp, ".")

        # Stage 2: Match course
        if course_keyword:
            course_matches = _search_at_level(entries, course_keyword, "fuzzy")
            if not course_matches:
                result["status"] = "need_ai_resolution"
                result["missing_stage"] = "course"
                result["target_description"] = f"课程: {course_keyword}"
                result["current_path"] = current_path
                result["candidates"] = [
                    {"name": n, "type": f.get("type", "dir"), "size": f.get("size")}
                    for n, f in entries if n not in (".", "..")
                ][:50]
                result["safe_message"] = f"未找到包含'{course_keyword}'的课程目录，请从候选中选择"
                ftp.close()
                return json.dumps(result, ensure_ascii=False, indent=2)

            course_dir = course_matches[0][0]
            current_path = f"{current_path}/{course_dir}"
            try:
                ftp.cwd(course_dir)
            except error_perm:
                result["status"] = "error"
                result["warnings"].append(f"无法进入课程目录: {course_dir}")
                ftp.close()
                return json.dumps(result, ensure_ascii=False, indent=2)
            entries = _list_dir(ftp, ".")

        # Stage 3: Match week
        if week_keyword:
            week_num = _normalize_week(week_keyword)
            if week_num is None:
                result["warnings"].append(f"无法解析周次关键词: {week_keyword}，将使用模糊匹配")
                week_matches = _search_at_level(entries, week_keyword, "fuzzy")
            else:
                week_matches = _search_at_level(entries, week_keyword, "week", week_num)

            if not week_matches:
                result["status"] = "need_ai_resolution"
                result["missing_stage"] = "week"
                result["target_description"] = f"周次: {week_keyword} (归一化: {week_num})"
                result["current_path"] = current_path
                result["candidates"] = [
                    {"name": n, "type": f.get("type", "dir"), "size": f.get("size")}
                    for n, f in entries if n not in (".", "..")
                ][:50]
                result["safe_message"] = f"未找到匹配'{week_keyword}'的周次目录，请从候选中选择"
                ftp.close()
                return json.dumps(result, ensure_ascii=False, indent=2)

            # Collect files from all matching week dirs
            all_files = []
            for week_dir, _ in week_matches:
                week_path = f"{current_path}/{week_dir}"
                try:
                    ftp.cwd(week_dir)
                except error_perm:
                    result["warnings"].append(f"无法进入周次目录: {week_dir}")
                    continue
                files = _collect_courseware(ftp, week_path, do_recursive, depth)
                all_files.extend(files)
                ftp.cwd("..")

            if not all_files:
                # Week dir exists but no courseware inside — try collecting at current level
                for week_dir, _ in week_matches:
                    week_path = f"{current_path}/{week_dir}"
                    try:
                        ftp.cwd(week_dir)
                    except error_perm:
                        continue
                    # Maybe files are directly in the week dir
                    try:
                        week_entries = _list_dir(ftp, ".")
                        for name, facts in week_entries:
                            if name in (".", ".."):
                                continue
                            if facts.get("type") == "file" and _is_courseware(name):
                                size_str = facts.get("size")
                                all_files.append({
                                    "name": name,
                                    "path": f"{week_path}/{name}",
                                    "type": "file",
                                    "size": int(size_str) if size_str else None,
                                })
                    except all_errors:
                        pass
                    ftp.cwd("..")

            if not all_files:
                result["status"] = "need_ai_resolution"
                result["missing_stage"] = "file"
                result["target_description"] = f"周次 {week_keyword} 下的课件文件"
                result["current_path"] = current_path
                # List what's inside the week dirs
                candidates = []
                for week_dir, _ in week_matches:
                    try:
                        ftp.cwd(week_dir)
                        sub = _list_dir(ftp, ".")
                        for n, f in sub:
                            if n not in (".", ".."):
                                candidates.append({"name": f"{week_dir}/{n}", "type": f.get("type", "?"), "size": f.get("size")})
                        ftp.cwd("..")
                    except error_perm:
                        pass
                result["candidates"] = candidates[:50]
                result["safe_message"] = f"周次目录下未找到课件文件，请从候选中判断"
                ftp.close()
                return json.dumps(result, ensure_ascii=False, indent=2)

            result["matched_files"] = all_files
        else:
            # No week filter — collect all courseware at current level
            all_files = _collect_courseware(ftp, current_path, do_recursive, depth)
            if not all_files:
                result["status"] = "no_files_found"
                result["warnings"].append(f"在 {current_path} 下未找到课件文件")
                ftp.close()
                return json.dumps(result, ensure_ascii=False, indent=2)
            result["matched_files"] = all_files

        ftp.close()

        if do_dry_run:
            result["status"] = "dry_run"
        else:
            self._download_files(ftp, cfg, result["matched_files"], local_dir, result)

        return json.dumps(result, ensure_ascii=False, indent=2)

    def _download_files(
        self,
        ftp: FTP,
        cfg: dict[str, Any],
        files: list[dict],
        local_dir: str,
        result: dict,
    ) -> None:
        """Download files from FTP to local directory."""
        local_path = Path(local_dir)
        local_path.mkdir(parents=True, exist_ok=True)

        # Reconnect for download
        ftp_or_err = _connect(cfg)
        if isinstance(ftp_or_err, str):
            result["status"] = "error"
            result["warnings"].append(f"下载时重新连接失败: {ftp_or_err}")
            return
        ftp = ftp_or_err

        for f in files:
            safe_name = _safe_filename(f["name"])
            target = local_path / safe_name

            # Avoid overwrite
            if target.exists():
                stem = target.stem
                suffix = target.suffix
                i = 1
                while target.exists():
                    target = local_path / f"{stem}_{i}{suffix}"
                    i += 1
                result["skipped_files"].append({
                    "name": f["name"],
                    "reason": f"本地已存在，保存为 {target.name}",
                })

            try:
                ftp.cwd("/")
                ftp.cwd(str(Path(f["path"]).parent))
                with open(target, "wb") as fp:
                    ftp.retrbinary(f"RETR {f['name']}", fp.write)
                result["downloaded_files"].append({
                    "name": f["name"],
                    "local_path": str(target),
                    "size": f.get("size"),
                })
            except all_errors as e:
                result["warnings"].append(f"下载失败 {f['name']}: {e}")

        ftp.close()
        result["status"] = "downloaded" if result["downloaded_files"] else "download_failed"
