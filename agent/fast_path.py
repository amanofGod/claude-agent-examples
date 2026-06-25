"""Fast path router — bypass LLM for obvious FTP assignment scan requests."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class PendingFtpTask:
    """Incomplete FTP scan request waiting for submitter_keyword."""
    host: str = ""
    port: int = 21
    username: str = ""
    password: str = ""
    base_dir: str = ""
    encoding: str = "gbk"
    submitter_keyword: str = ""

    def is_complete(self) -> bool:
        return bool(self.host and self.username and self.password
                    and self.base_dir and self.submitter_keyword)

    def missing_fields(self) -> list[str]:
        missing = []
        if not self.host:
            missing.append("host")
        if not self.username:
            missing.append("username")
        if not self.password:
            missing.append("password")
        if not self.base_dir:
            missing.append("base_dir")
        if not self.submitter_keyword:
            missing.append("学号或姓名")
        return missing

    def to_debug_dict(self) -> dict:
        """Return dict safe for debug output (password masked)."""
        return {
            "host": self.host,
            "port": self.port,
            "username": self.username,
            "password": "******" if self.password else "",
            "base_dir": self.base_dir,
            "encoding": self.encoding,
            "submitter_keyword": self.submitter_keyword,
        }


# ── Chinese path cleaner ─────────────────────────────────────────

def _clean_chinese_path(path: str) -> str:
    """Remove abnormal spaces between Chinese characters.

    '管 理平台' → '管理平台'
    but 'New York' stays unchanged.
    """
    # Match: Chinese char + space + Chinese char → remove space
    cleaned = re.sub(r'([一-鿿])\s+([一-鿿])', r'\1\2', path)
    # Repeat to handle consecutive cases like "管 理 平 台"
    cleaned = re.sub(r'([一-鿿])\s+([一-鿿])', r'\1\2', cleaned)
    return cleaned


# ── Parameter extraction ─────────────────────────────────────────

_IP_PATTERN = re.compile(r'(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})')

# Patterns for extracting FTP parameters from natural language
_HOST_PATTERNS = [
    re.compile(r'(?:host|主机|地址|FTP地址是?|服务器)[\s:：]*' + _IP_PATTERN.pattern, re.IGNORECASE),
    re.compile(r'(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})'),  # bare IP
]

_USER_PATTERNS = [
    re.compile(r'(?:用户名|账号|user(?:name)?)[\s是:：]*(\S+)', re.IGNORECASE),
]

_PASS_PATTERNS = [
    re.compile(r'(?:密码|password)[\s是:：]*(\S+)', re.IGNORECASE),
]

_USERPASS_SAME_PATTERNS = [
    re.compile(r'(?:用户名)?密码?都是?[\s:：]*(\S+)', re.IGNORECASE),
    re.compile(r'账号密码都是?[\s:：]*(\S+)', re.IGNORECASE),
]

_DIR_PATTERNS = [
    re.compile(r'(?:路径是这个|路径是|目录是)\s*(/\S+.*?)$', re.IGNORECASE),
    re.compile(r'(?:路径|目录|base_dir|basepath)[\s是:：这个]*(/\S+.*?)$', re.IGNORECASE),
]

# Patterns for detecting "this is a student ID" input
_STUDENT_ID_PATTERNS = [
    re.compile(r'^\d{8,12}$'),  # pure number, 8-12 digits
    re.compile(r'^[一-鿿]{2,4}$'),  # 2-4 Chinese chars (name)
    re.compile(r'^\d{8,12}\s+[一-鿿]{2,4}$'),  # "2340231121 郭润炜"
    re.compile(r'^[一-鿿]{2,4}\s+\d{8,12}$'),  # "郭润炜 2340231121"
]


def _extract_host(text: str) -> str:
    for pat in _HOST_PATTERNS:
        m = pat.search(text)
        if m:
            return m.group(1)
    return ""


def _extract_user_pass(text: str) -> tuple[str, str]:
    """Extract username and password. Returns (user, password)."""
    # Check "用户名密码都是 X" pattern first
    for pat in _USERPASS_SAME_PATTERNS:
        m = pat.search(text)
        if m:
            val = m.group(1)
            return val, val

    user = ""
    password = ""

    for pat in _USER_PATTERNS:
        m = pat.search(text)
        if m:
            user = m.group(1)
            break

    for pat in _PASS_PATTERNS:
        m = pat.search(text)
        if m:
            password = m.group(1)
            break

    return user, password


def _extract_dir(text: str) -> str:
    for pat in _DIR_PATTERNS:
        m = pat.search(text)
        if m:
            path = m.group(1).strip()
            # Clean trailing punctuation
            path = path.rstrip("，。,.、；;")
            # Clean Chinese spaces
            path = _clean_chinese_path(path)
            return path
    return ""


def _is_student_id_input(text: str) -> bool:
    """Check if input looks like a student ID or name (for pending task)."""
    text = text.strip()
    # Exclude cancel commands
    if is_cancel_command(text):
        return False
    return any(pat.match(text) for pat in _STUDENT_ID_PATTERNS)


# ── FTP intent detection ─────────────────────────────────────────

_FTP_KEYWORDS = [
    "查作业", "作业交了", "提交情况", "ftp", "FTP",
    "交了没", "交齐", "作业情况", "提交了没",
]

_FTP_FIELD_INDICATORS = [
    "host", "主机", "地址", "用户名", "账号", "user",
    "密码", "password", "路径", "目录", "base_dir",
]


def is_ftp_scan_request(text: str) -> bool:
    """Detect if user input is an FTP assignment scan request."""
    text_lower = text.lower()

    # Has FTP-related keyword
    has_keyword = any(kw in text_lower for kw in _FTP_KEYWORDS)

    # Has at least 2 FTP field indicators
    field_count = sum(1 for fi in _FTP_FIELD_INDICATORS if fi in text_lower)

    # Has an IP address
    has_ip = bool(_IP_PATTERN.search(text))

    # Decision: keyword + (fields >= 2 or IP)
    if has_keyword and (field_count >= 2 or has_ip):
        return True

    # Also match: has IP + has user/password patterns (even without keyword)
    if has_ip and field_count >= 2:
        return True

    return False


# ── Main parsing function ────────────────────────────────────────


def parse_ftp_request(text: str) -> PendingFtpTask | None:
    """Try to extract FTP parameters from user input.

    Returns PendingFtpTask if this looks like an FTP request, None otherwise.
    """
    if not is_ftp_scan_request(text):
        return None

    host = _extract_host(text)
    username, password = _extract_user_pass(text)
    base_dir = _extract_dir(text)

    task = PendingFtpTask(
        host=host,
        username=username,
        password=password,
        base_dir=base_dir,
    )

    # Only return if we got at least host + (user or password)
    if task.host and (task.username or task.password):
        return task

    return None


def fill_student_keyword(pending: PendingFtpTask, text: str) -> PendingFtpTask:
    """Fill submitter_keyword from a short user input (student ID/name)."""
    pending.submitter_keyword = text.strip()
    return pending


def is_cancel_command(text: str) -> bool:
    """Check if user wants to cancel the pending task."""
    text = text.strip().lower()
    return text in ("取消", "算了", "不查了", "cancel", "取消查询", "不用了")
