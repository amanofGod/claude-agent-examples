"""Fast path router — bypass LLM for FTP assignment checks.

Two entry points:
1. Full params: host + username + password + base_dir + student_id → direct scan
2. Named config: "查 openstack 作业" → read from .env → direct scan
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class FtpScanParams:
    """Parameters for an FTP assignment scan."""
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

    def missing(self) -> list[str]:
        m = []
        if not self.host: m.append("host")
        if not self.username: m.append("用户名")
        if not self.password: m.append("密码")
        if not self.base_dir: m.append("路径")
        if not self.submitter_keyword: m.append("学号或姓名")
        return m


# ── Chinese path cleaner ─────────────────────────────────────────

def _clean_path(path: str) -> str:
    """Remove abnormal spaces between Chinese characters."""
    cleaned = re.sub(r'([一-鿿])\s+([一-鿿])', r'\1\2', path)
    cleaned = re.sub(r'([一-鿿])\s+([一-鿿])', r'\1\2', cleaned)
    return cleaned


# ── Parameter extraction ─────────────────────────────────────────

_IP_RE = re.compile(r'(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})')

_HOST_PATS = [
    re.compile(r'(?:host|主机|地址|服务器)[\s:：]*' + _IP_RE.pattern, re.I),
    re.compile(r'(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})'),
]
_USER_PATS = [re.compile(r'(?:用户名|账号|user)[\s是:：]*=?\s*([^\s=]\S+)', re.I)]
_PASS_PATS = [re.compile(r'(?:密码|password)[\s是:：]*=?\s*([^\s=]\S+)', re.I)]
_USERPASS_PATS = [
    re.compile(r'(?:用户名)?密码?都是?[\s:：]*(\S+)', re.I),
    re.compile(r'账号密码都是?[\s:：]*(\S+)', re.I),
]
_DIR_PATS = [
    re.compile(r'/(?:\S+/)+(?:\S+)'),  # any path starting with / with multiple segments
    re.compile(r'(?:路径在这里|路径是这个|路径是|目录是|路径|目录)\s*(/\S+?)(?:\s|$)', re.I),
]
_ID_PATS = [
    re.compile(r'(?:学号是|学号|student)[\s是:：]*[:：]?\s*(\d{8,12})', re.I),
    re.compile(r'\b(\d{8,12})\b'),  # bare student ID number
]


def _extract_host(text: str) -> str:
    for p in _HOST_PATS:
        m = p.search(text)
        if m: return m.group(1)
    return ""


def _extract_user_pass(text: str) -> tuple[str, str]:
    for p in _USERPASS_PATS:
        m = p.search(text)
        if m: return m.group(1), m.group(1)
    user = pwd = ""
    for p in _USER_PATS:
        m = p.search(text)
        if m: user = m.group(1); break
    for p in _PASS_PATS:
        m = p.search(text)
        if m: pwd = m.group(1); break
    return user, pwd


def _extract_dir(text: str) -> str:
    for p in _DIR_PATS:
        m = p.search(text)
        if m:
            # Use group 1 if capture group exists, else group 0
            path = (m.group(1) if m.lastindex else m.group(0)).strip()
            path = path.rstrip("，。,.、；;")
            return _clean_path(path)
    return ""


def _extract_student_id(text: str) -> str:
    for p in _ID_PATS:
        m = p.search(text)
        if m: return m.group(1).strip()
    return ""


# ── Intent detection ─────────────────────────────────────────────

_FTP_KEYWORDS = ["查作业", "作业交了", "提交情况", "ftp", "交了没", "交齐", "作业情况", "提交了没"]


def _has_ftp_keyword(text: str) -> bool:
    return any(kw in text.lower() for kw in _FTP_KEYWORDS)


def _has_ftp_fields(text: str) -> bool:
    fields = ["host", "主机", "地址", "用户名", "账号", "密码", "路径", "目录"]
    return sum(1 for f in fields if f in text.lower()) >= 2


def _is_ip(text: str) -> bool:
    return bool(_IP_RE.search(text))


# ── Entry point 1: full params ───────────────────────────────────

def parse_full_params(text: str) -> FtpScanParams | None:
    """Extract all FTP params from user input. Returns FtpScanParams if enough info."""
    if not (_has_ftp_keyword(text) or _has_ftp_fields(text) or _is_ip(text)):
        return None

    host = _extract_host(text)
    username, password = _extract_user_pass(text)
    base_dir = _extract_dir(text)
    student_id = _extract_student_id(text)

    # Also try bare number as student ID (if no explicit "学号" prefix)
    if not student_id:
        m = re.search(r'\b(\d{8,12})\b', text)
        if m and m.group(1) != host.replace(".", ""):
            student_id = m.group(1)

    params = FtpScanParams(
        host=host,
        username=username,
        password=password,
        base_dir=base_dir,
        submitter_keyword=student_id,
    )

    # Need at least host + (user or password) to be a valid FTP request
    if params.host and (params.username or params.password):
        # Fill password from username if "都是"
        if params.username and not params.password:
            params.password = params.username
        if params.password and not params.username:
            params.username = params.password
        return params

    return None


# ── Entry point 2: named config from .env ────────────────────────

_NAMED_CONFIGS = {
    "openstack": "FTP_OPENSTACK",
    "云服务": "FTP_OPENSTACK",
    "2班": "FTP_OPENSTACK",
}


def resolve_named_config(text: str) -> FtpScanParams | None:
    """Try to resolve a named FTP config from .env.

    Triggered by: "查 openstack 作业", "查云服务作业", etc.
    """
    text_lower = text.lower()
    prefix = None

    for keyword, env_prefix in _NAMED_CONFIGS.items():
        if keyword in text_lower:
            prefix = env_prefix
            break

    if not prefix:
        return None

    host = os.environ.get(f"{prefix}_HOST", "")
    if not host:
        return None

    return FtpScanParams(
        host=host,
        port=int(os.environ.get(f"{prefix}_PORT", "21")),
        username=os.environ.get(f"{prefix}_USER", ""),
        password=os.environ.get(f"{prefix}_PASSWORD", ""),
        base_dir=os.environ.get(f"{prefix}_BASE_DIR", "/"),
        encoding=os.environ.get(f"{prefix}_ENCODING", "utf-8"),
        submitter_keyword=os.environ.get(f"{prefix}_STUDENT_ID", ""),
    )


# ── Student ID detection ─────────────────────────────────────────

_STUDENT_PATS = [
    re.compile(r'^\d{8,12}$'),
    re.compile(r'^[一-鿿]{2,4}$'),
    re.compile(r'^\d{8,12}\s+[一-鿿]{2,4}$'),
]


def is_student_id_input(text: str) -> bool:
    """Check if input looks like a student ID or name."""
    text = text.strip()
    if text in ("取消", "算了", "不查了", "cancel"):
        return False
    return any(p.match(text) for p in _STUDENT_PATS)


# ── Short query detection ────────────────────────────────────────

_SHORT_KEYWORDS = ["查作业", "作业交了", "作业交齐", "交了没", "交齐了吗", "查一下作业"]


def is_short_ftp_query(text: str) -> bool:
    """Detect short FTP query without explicit params."""
    return any(kw in text.lower() for kw in _SHORT_KEYWORDS)


# ── Cancel detection ─────────────────────────────────────────────

def is_cancel(text: str) -> bool:
    return text.strip().lower() in ("取消", "算了", "不查了", "cancel", "不用了")


# ── Profile management (simplified) ──────────────────────────────

_PROFILE_PATH = Path(os.environ.get(
    "AGENT_FTP_PROFILE_PATH",
    str(Path.home() / ".config" / "claude-agent" / "ftp_profiles.json"),
))


def save_last_params(params: FtpScanParams) -> None:
    """Save last successful scan params (no password) for future use."""
    data = {
        "host": params.host,
        "port": params.port,
        "username": params.username,
        "base_dir": params.base_dir,
        "encoding": params.encoding,
        "submitter_keyword": params.submitter_keyword,
        "password_rule": "same_as_username" if params.password == params.username else None,
    }
    _PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    _PROFILE_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_last_params() -> FtpScanParams | None:
    """Load last saved scan params."""
    if not _PROFILE_PATH.exists():
        return None
    try:
        data = json.loads(_PROFILE_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("host"):
            return None
        password = ""
        if data.get("password_rule") == "same_as_username":
            password = data.get("username", "")
        elif os.environ.get("FTP_PASSWORD"):
            password = os.environ["FTP_PASSWORD"]
        return FtpScanParams(
            host=data["host"],
            port=data.get("port", 21),
            username=data.get("username", ""),
            password=password,
            base_dir=data.get("base_dir", "/"),
            encoding=data.get("encoding", "utf-8"),
            submitter_keyword=data.get("submitter_keyword", ""),
        )
    except (json.JSONDecodeError, OSError):
        return None
