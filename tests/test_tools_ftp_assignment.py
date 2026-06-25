"""Tests for agent.tools.ftp_assignment — FTP assignment tools with mocked FTP."""
from __future__ import annotations

from ftplib import error_perm
from unittest.mock import MagicMock, patch

import pytest

import json as _json


def _extract_markdown(result_str):
    """Extract user_visible_markdown from tool JSON output."""
    try:
        data = _json.loads(result_str)
        return data.get("user_visible_markdown", result_str)
    except (ValueError, TypeError):
        return result_str


from agent.tools.ftp_assignment import (
    CheckFtpAssignmentTool,
    ScanFtpSubmissionsTool,
    _list_entries,
    _match_files,
    _get_file_size,
    _format_size,
    _connect_ftp,
    _scan_directory,
)


# ── Pure helpers ──────────────────────────────────────────────────


class TestMatchFiles:
    def test_find_match(self):
        entries = [
            ("2024001_lab01.zip", {"modify": "20260620", "size": "1024"}),
            ("2024002_lab01.zip", {"modify": "20260621", "size": "2048"}),
            ("readme.txt", {}),
        ]
        result = _match_files(entries, "2024001", "lab01")
        assert len(result) == 1
        assert result[0]["filename"] == "2024001_lab01.zip"

    def test_no_match(self):
        assert _match_files([("2024002_lab01.zip", {})], "2024001", "lab01") == []

    def test_case_insensitive(self):
        entries = [("2024001_Lab01.ZIP", {"modify": "20260620"})]
        result = _match_files(entries, "2024001", "lab01")
        assert len(result) == 1

    def test_multiple_matches(self):
        entries = [
            ("2024001_lab01_v1.zip", {}),
            ("2024001_lab01_v2.zip", {}),
            ("2024002_lab01.zip", {}),
        ]
        assert len(_match_files(entries, "2024001", "lab01")) == 2

    def test_empty_entries(self):
        assert _match_files([], "2024001", "lab01") == []


class TestListEntries:
    def test_mlsd_success(self):
        ftp = MagicMock()
        ftp.mlsd.return_value = [
            ("file1.txt", {"type": "file", "modify": "20260620"}),
            ("dir1", {"type": "dir"}),
        ]
        result = _list_entries(ftp, "/test")
        assert len(result) == 2
        assert result[0][0] == "file1.txt"

    def test_mlsd_fallback_to_nlst(self):
        ftp = MagicMock()
        ftp.mlsd.side_effect = error_perm("500 Unknown command")
        ftp.nlst.return_value = ["/test/file1.txt", "/test/file2.txt"]
        result = _list_entries(ftp, "/test")
        assert len(result) == 2
        assert result[0][0] == "file1.txt"
        assert result[0][1] == {}


class TestGetFileSize:
    def test_from_facts(self):
        assert _get_file_size(MagicMock(), "f.txt", {"size": "1024"}) == 1024

    def test_from_ftp_size_command(self):
        ftp = MagicMock()
        ftp.size.return_value = 512
        assert _get_file_size(ftp, "f.txt", {}) == 512

    def test_both_fail(self):
        ftp = MagicMock()
        ftp.size.side_effect = error_perm("550")
        assert _get_file_size(ftp, "f.txt", {}) is None

    def test_invalid_size_string(self):
        ftp = MagicMock()
        ftp.size.return_value = 256
        assert _get_file_size(ftp, "f.txt", {"size": "abc"}) == 256


class TestFormatSize:
    def test_none(self):
        assert _format_size(None) == "大小未知"

    def test_zero(self):
        assert _format_size(0) == "0 字节（空文件）"

    def test_normal(self):
        assert _format_size(1024) == "1024 字节"


class TestConnectFtp:
    @patch("agent.tools.ftp_assignment.FTP")
    def test_success(self, MockFTP):
        cfg = {"host": "ftp.test", "port": 21, "user": "u", "password": "p", "timeout": 10, "encoding": "utf-8"}
        result = _connect_ftp(cfg)
        assert result is MockFTP.return_value

    @patch("agent.tools.ftp_assignment.FTP")
    def test_connect_fail(self, MockFTP):
        cfg = {"host": "ftp.test", "port": 21, "user": "u", "password": "p", "timeout": 10, "encoding": "utf-8"}
        MockFTP.return_value.connect.side_effect = OSError("refused")
        result = _connect_ftp(cfg)
        assert isinstance(result, str)
        assert "连接失败" in result

    @patch("agent.tools.ftp_assignment.FTP")
    def test_login_fail(self, MockFTP):
        cfg = {"host": "ftp.test", "port": 21, "user": "u", "password": "p", "timeout": 10, "encoding": "utf-8"}
        MockFTP.return_value.login.side_effect = error_perm("530")
        result = _connect_ftp(cfg)
        assert isinstance(result, str)
        assert "登录失败" in result


# ── ScanFtpSubmissionsTool ────────────────────────────────────────


def _make_scan_cfg():
    return {
        "host": "ftp.test", "port": 21,
        "user": "upload_2728", "password": "SECRET_PASSWORD_XYZ",
        "base_dir": "/班级", "timeout": 10, "encoding": "utf-8",
    }


class TestScanFtpSubmissionsTool:
    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_submitted_and_not_found(self, mock_cfg, mock_connect):
        """Two assignment dirs: one has match, one doesn't."""
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        # First cwd: base dir; then _list_entries returns 2 subdirs
        # After _list_entries, the tool calls cwd(base+subdir) then _scan_directory
        # _scan_directory calls _list_entries again for each subdir
        call_count = {"n": 0}

        def list_side_effect(ftp_arg, path):
            call_count["n"] += 1
            if call_count["n"] == 1:
                # Top-level listing
                return [
                    ("lab01", {"type": "dir"}),
                    ("lab02", {"type": "dir"}),
                ]
            elif call_count["n"] == 2:
                # lab01 contents
                return [
                    ("小郭_lab01.zip", {"type": "file", "size": "2048", "modify": "20260620"}),
                ]
            else:
                # lab02 contents — no match
                return [
                    ("其他人_lab02.zip", {"type": "file", "size": "1024"}),
                ]

        with patch("agent.tools.ftp_assignment._list_entries", side_effect=list_side_effect):
            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="小郭")
        md = _extract_markdown(result)

        assert "找到提交" in md or "已提交" in md
        assert "未找到" in md or "未提交" in md
        assert "lab01" in md
        assert "lab02" in md
        assert "小郭_lab01.zip" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_empty_file_detected(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_assignment._list_entries") as mock_list:
            mock_list.side_effect = [
                # Top-level
                [("hw01", {"type": "dir"})],
                # hw01 contents — file with size 0
                [("小郭_hw01.pdf", {"type": "file", "size": "0", "modify": "20260622"})],
            ]
            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="小郭", min_size_bytes=1)
        md = _extract_markdown(result)

        assert "异常" in md or "空" in md
        assert "异常" in md or "空" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_chinese_directory_path(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_assignment._list_entries") as mock_list:
            mock_list.side_effect = [
                [("实验1", {"type": "dir"})],
                [("小郭_实验1.docx", {"type": "file", "size": "512"})],
            ]
            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="小郭")
        md = _extract_markdown(result)

        assert "找到提交" in md or "已提交" in md
        assert "实验1" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_chinese_submitter_keyword(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_assignment._list_entries") as mock_list:
            mock_list.side_effect = [
                [("作业1", {"type": "dir"})],
                [("郭润炜_作业1.zip", {"type": "file", "size": "4096"})],
            ]
            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="郭润炜")
        md = _extract_markdown(result)

        assert "找到提交" in md or "已提交" in md
        assert "郭润炜_作业1.zip" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_mlsd_with_size(self, mock_cfg, mock_connect):
        """mlsd returns size directly, no need for ftp.size()."""
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_assignment._list_entries") as mock_list:
            mock_list.side_effect = [
                [("hw01", {"type": "dir"})],
                [("student_hw01.zip", {"type": "file", "size": "8192", "modify": "20260620"})],
            ]
            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="student")
        md = _extract_markdown(result)

        assert "8 KB" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_nlst_fallback_with_ftp_size(self, mock_cfg, mock_connect):
        """mlsd fails, nlst fallback, ftp.size() used for size."""
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp
        ftp.size.return_value = 1024

        call_count = {"n": 0}

        def list_side_effect(ftp_arg, path):
            call_count["n"] += 1
            if call_count["n"] == 1:
                return [("hw01", {"type": "dir"})]
            else:
                # nlst fallback — no facts
                return [("student_hw01.zip", {})]

        with patch("agent.tools.ftp_assignment._list_entries", side_effect=list_side_effect):
            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="student")
        md = _extract_markdown(result)

        assert "1 KB" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_directory_unreadable(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_assignment._list_entries") as mock_list:
            mock_list.side_effect = [
                [("hw01", {"type": "dir"}), ("hw02", {"type": "dir"})],
                error_perm("550 Permission denied"),
                [("student_hw02.zip", {"type": "file", "size": "512"})],
            ]
            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="student")
        md = _extract_markdown(result)

        assert "读取失败" in md or "error" in md
        assert "找到提交" in md or "已提交" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_password_not_in_output(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_assignment._list_entries") as mock_list:
            mock_list.side_effect = [
                [("hw01", {"type": "dir"})],
                [("student_hw01.zip", {"type": "file", "size": "100"})],
            ]
            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="student")
        md = _extract_markdown(result)

        assert "password" not in md.lower()
        assert mock_cfg.return_value["password"] not in md

    def test_empty_keyword(self):
        tool = ScanFtpSubmissionsTool()
        result = tool.execute(submitter_keyword="")
        md = _extract_markdown(result)
        assert "Error" in md
        assert "submitter_keyword" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_connect_failure(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_scan_cfg()
        mock_connect.return_value = "Error: FTP 连接失败: refused"

        tool = ScanFtpSubmissionsTool()
        result = tool.execute(submitter_keyword="student")
        md = _extract_markdown(result)
        assert "Error" in md
        assert "连接失败" in result

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_no_subdirs(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_assignment._list_entries") as mock_list:
            mock_list.return_value = [("readme.txt", {"type": "file"})]
            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="student")
        md = _extract_markdown(result)

        assert "没有子文件夹" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_size_unknown_when_both_fail(self, mock_cfg, mock_connect):
        """mlsd has no size and ftp.size() also fails → 大小未知."""
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp
        ftp.size.side_effect = error_perm("550")

        with patch("agent.tools.ftp_assignment._list_entries") as mock_list:
            mock_list.side_effect = [
                [("hw01", {"type": "dir"})],
                [("student_hw01.zip", {"type": "file"})],  # no size in facts
            ]
            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="student", min_size_bytes=0)
        md = _extract_markdown(result)

        assert "?" in md
        assert "找到提交" in md or "已提交" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_student_personal_subdirectory(self, mock_cfg, mock_connect):
        """Files inside a student-named subdirectory (e.g. "2340231121 郭润炜/")
        should be detected, not reported as not_found."""
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_assignment._list_entries") as mock_list, \
             patch("agent.tools.ftp_assignment._get_file_size") as mock_size:
            # Top-level: two assignment dirs
            # 第1周: no direct file match, but has student subdir
            # 第2周: direct file match
            mock_list.side_effect = [
                # Top-level listing
                [("第1周", {"type": "dir"}), ("第2周", {"type": "dir"})],
                # 第1周: no direct file, but has student subdir
                [("2340231121 郭润炜", {"type": "dir"})],
                # Inside student subdir: one file
                [("实验报告.docx", {"type": "file", "size": "5000", "modify": "20260620"})],
                # 第2周: direct file match
                [("2340231121-郭润炜-实验2.docx", {"type": "file", "size": "3000", "modify": "20260621"})],
            ]
            mock_size.side_effect = [5000, 3000]

            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="郭润炜", min_size_bytes=1)
        md = _extract_markdown(result)

        assert "全部找到" in md or "找到提交" in md
        assert "实验报告.docx" in md
        assert "→" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_student_subdir_empty(self, mock_cfg, mock_connect):
        """Student personal subdirectory exists but is empty → empty_dir status."""
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_assignment._list_entries") as mock_list:
            mock_list.side_effect = [
                # Top-level
                [("第1周", {"type": "dir"})],
                # 第1周: no direct file, has student subdir
                [("2340231121 郭润炜", {"type": "dir"})],
                # Student subdir: empty
                [],
            ]
            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="郭润炜")
        md = _extract_markdown(result)

        assert "异常" in md or "异常" in md or "空" in md
        assert "异常" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_student_subdir_keyword_match(self, mock_cfg, mock_connect):
        """Student subdir matched by student ID (not full name)."""
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_assignment._list_entries") as mock_list, \
             patch("agent.tools.ftp_assignment._get_file_size") as mock_size:
            mock_list.side_effect = [
                [("第1周", {"type": "dir"})],
                [("2340231121 郭润炜", {"type": "dir"})],
                [("实验报告.docx", {"type": "file"})],
            ]
            mock_size.return_value = 2048

            tool = ScanFtpSubmissionsTool()
            result = tool.execute(submitter_keyword="2340231121", min_size_bytes=1)
        md = _extract_markdown(result)

        assert "找到提交" in md or "已提交" in md
        assert "→" in md


# ── CheckFtpAssignmentTool (existing, regression) ─────────────────


class TestCheckFtpAssignmentTool:
    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_found_match(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp
        ftp.mlsd.return_value = [
            ("2024001_lab01.zip", {"type": "file", "modify": "20260620", "size": "1024"}),
        ]

        tool = CheckFtpAssignmentTool()
        result = tool.execute(student_id="2024001", assignment_keyword="lab01")
        md = _extract_markdown(result)
        assert "1 个匹配文件" in md
        assert "2024001_lab01.zip" in md

    @patch("agent.tools.ftp_assignment._connect_ftp")
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    def test_no_match(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_scan_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp
        ftp.mlsd.return_value = [("2024002_lab01.zip", {"type": "file"})]

        tool = CheckFtpAssignmentTool()
        result = tool.execute(student_id="2024001", assignment_keyword="lab01")
        md = _extract_markdown(result)
        assert "未找到" in md

    def test_empty_student_id(self):
        tool = CheckFtpAssignmentTool()
        assert "Error" in tool.execute(student_id="", assignment_keyword="lab01")

    def test_empty_assignment_keyword(self):
        tool = CheckFtpAssignmentTool()
        assert "Error" in tool.execute(student_id="2024001", assignment_keyword="")
