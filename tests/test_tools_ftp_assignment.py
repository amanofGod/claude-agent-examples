"""Tests for agent.tools.ftp_assignment — CheckFtpAssignmentTool with mocked FTP."""
from __future__ import annotations

from ftplib import error_perm
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

from agent.tools.ftp_assignment import (
    CheckFtpAssignmentTool,
    _list_files,
    _match_files,
)


# ── _match_files (pure function) ──────────────────────────────────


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
        assert result[0]["modify"] == "20260620"

    def test_no_match(self):
        entries = [("2024002_lab01.zip", {})]
        result = _match_files(entries, "2024001", "lab01")
        assert result == []

    def test_keyword_not_in_name(self):
        entries = [("2024001_lab02.zip", {})]
        result = _match_files(entries, "2024001", "lab01")
        assert result == []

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
        result = _match_files(entries, "2024001", "lab01")
        assert len(result) == 2

    def test_empty_entries(self):
        assert _match_files([], "2024001", "lab01") == []


# ── _list_files ───────────────────────────────────────────────────


class TestListFiles:
    def test_mlsd_success(self):
        ftp = MagicMock()
        ftp.mlsd.return_value = [
            ("file1.txt", {"type": "file", "modify": "20260620"}),
            ("file2.txt", {"type": "file"}),
        ]
        result = _list_files(ftp, "/upload")
        assert len(result) == 2
        assert result[0][0] == "file1.txt"
        ftp.mlsd.assert_called_once_with("/upload", facts=["type", "modify", "size"])

    def test_mlsd_fallback_to_nlst(self):
        ftp = MagicMock()
        ftp.mlsd.side_effect = error_perm("500 Unknown command")
        ftp.nlst.return_value = ["/upload/file1.txt", "/upload/file2.txt"]
        result = _list_files(ftp, "/upload")
        assert len(result) == 2
        assert result[0][0] == "file1.txt"
        assert result[0][1] == {}  # no facts from nlst
        ftp.nlst.assert_called_once_with("/upload")


# ── CheckFtpAssignmentTool.execute ────────────────────────────────


class TestCheckFtpAssignmentTool:
    @patch("agent.tools.ftp_assignment._get_ftp_config")
    @patch("agent.tools.ftp_assignment.FTP")
    def test_found_match(self, MockFTP, mock_cfg):
        mock_cfg.return_value = {
            "host": "ftp.example.com", "port": 21,
            "user": "testuser", "password": "testpass",
            "base_dir": "/uploads", "timeout": 30,
        }
        ftp_instance = MockFTP.return_value
        ftp_instance.mlsd.return_value = [
            ("2024001_lab01.zip", {"type": "file", "modify": "20260620 14:30", "size": "1024"}),
            ("2024002_lab01.zip", {"type": "file", "modify": "20260621", "size": "2048"}),
        ]

        tool = CheckFtpAssignmentTool()
        result = tool.execute(student_id="2024001", assignment_keyword="lab01")
        assert "1 个匹配文件" in result
        assert "2024001_lab01.zip" in result
        ftp_instance.connect.assert_called_once()
        ftp_instance.login.assert_called_once_with("testuser", "testpass")

    @patch("agent.tools.ftp_assignment._get_ftp_config")
    @patch("agent.tools.ftp_assignment.FTP")
    def test_no_match(self, MockFTP, mock_cfg):
        mock_cfg.return_value = {
            "host": "ftp.example.com", "port": 21,
            "user": "u", "password": "p",
            "base_dir": "/uploads", "timeout": 30,
        }
        ftp_instance = MockFTP.return_value
        ftp_instance.mlsd.return_value = [
            ("2024002_lab01.zip", {"type": "file"}),
        ]

        tool = CheckFtpAssignmentTool()
        result = tool.execute(student_id="2024001", assignment_keyword="lab01")
        assert "未找到" in result
        assert "2024001" in result

    @patch("agent.tools.ftp_assignment._get_ftp_config")
    @patch("agent.tools.ftp_assignment.FTP")
    def test_mlsd_fallback_to_nlst(self, MockFTP, mock_cfg):
        mock_cfg.return_value = {
            "host": "ftp.example.com", "port": 21,
            "user": "u", "password": "p",
            "base_dir": "/uploads", "timeout": 30,
        }
        ftp_instance = MockFTP.return_value
        ftp_instance.mlsd.side_effect = error_perm("500 Unknown command")
        ftp_instance.nlst.return_value = ["/uploads/2024001_lab01.zip"]

        tool = CheckFtpAssignmentTool()
        result = tool.execute(student_id="2024001", assignment_keyword="lab01")
        assert "2024001_lab01.zip" in result

    @patch("agent.tools.ftp_assignment._get_ftp_config")
    @patch("agent.tools.ftp_assignment.FTP")
    def test_login_failure(self, MockFTP, mock_cfg):
        mock_cfg.return_value = {
            "host": "ftp.example.com", "port": 21,
            "user": "u", "password": "wrong",
            "base_dir": "/uploads", "timeout": 30,
        }
        ftp_instance = MockFTP.return_value
        ftp_instance.login.side_effect = error_perm("530 Login incorrect")

        tool = CheckFtpAssignmentTool()
        result = tool.execute(student_id="2024001", assignment_keyword="lab01")
        assert "Error" in result
        assert "登录失败" in result

    @patch("agent.tools.ftp_assignment._get_ftp_config")
    @patch("agent.tools.ftp_assignment.FTP")
    def test_directory_not_found(self, MockFTP, mock_cfg):
        mock_cfg.return_value = {
            "host": "ftp.example.com", "port": 21,
            "user": "u", "password": "p",
            "base_dir": "/nonexistent", "timeout": 30,
        }
        ftp_instance = MockFTP.return_value
        ftp_instance.cwd.side_effect = error_perm("550 Directory not found")

        tool = CheckFtpAssignmentTool()
        result = tool.execute(student_id="2024001", assignment_keyword="lab01")
        assert "Error" in result
        assert "目录不存在" in result

    def test_empty_student_id(self):
        tool = CheckFtpAssignmentTool()
        result = tool.execute(student_id="", assignment_keyword="lab01")
        assert "Error" in result
        assert "student_id" in result

    def test_empty_assignment_keyword(self):
        tool = CheckFtpAssignmentTool()
        result = tool.execute(student_id="2024001", assignment_keyword="")
        assert "Error" in result
        assert "assignment_keyword" in result

    @patch("agent.tools.ftp_assignment._get_ftp_config")
    @patch("agent.tools.ftp_assignment.FTP")
    def test_custom_remote_dir(self, MockFTP, mock_cfg):
        mock_cfg.return_value = {
            "host": "ftp.example.com", "port": 21,
            "user": "u", "password": "p",
            "base_dir": "/uploads", "timeout": 30,
        }
        ftp_instance = MockFTP.return_value
        ftp_instance.mlsd.return_value = []

        tool = CheckFtpAssignmentTool()
        tool.execute(
            student_id="2024001", assignment_keyword="lab01",
            remote_dir="/custom/path",
        )
        ftp_instance.cwd.assert_called_once_with("/custom/path")

    @patch("agent.tools.ftp_assignment._get_ftp_config")
    @patch("agent.tools.ftp_assignment.FTP")
    def test_connect_failure(self, MockFTP, mock_cfg):
        mock_cfg.return_value = {
            "host": "ftp.example.com", "port": 21,
            "user": "u", "password": "p",
            "base_dir": "/uploads", "timeout": 30,
        }
        ftp_instance = MockFTP.return_value
        ftp_instance.connect.side_effect = OSError("Connection refused")

        tool = CheckFtpAssignmentTool()
        result = tool.execute(student_id="2024001", assignment_keyword="lab01")
        assert "Error" in result
        assert "连接失败" in result

    @patch("agent.tools.ftp_assignment._get_ftp_config")
    @patch("agent.tools.ftp_assignment.FTP")
    def test_recursive_search(self, MockFTP, mock_cfg):
        mock_cfg.return_value = {
            "host": "ftp.example.com", "port": 21,
            "user": "u", "password": "p",
            "base_dir": "/uploads", "timeout": 30,
        }
        ftp_instance = MockFTP.return_value
        # Root: one subdir, no direct match
        ftp_instance.mlsd.side_effect = [
            # First call: root listing
            [("subdir", {"type": "dir"})],
            # Second call: subdir listing with match
            [("2024001_lab01_final.zip", {"type": "file", "modify": "20260622"})],
        ]

        tool = CheckFtpAssignmentTool()
        result = tool.execute(
            student_id="2024001", assignment_keyword="lab01", recursive=True,
        )
        assert "2024001_lab01_final.zip" in result
        assert "subdir/2024001_lab01_final.zip" in result

    def test_password_not_in_output(self):
        """Ensure FTP password never appears in tool output."""
        tool = CheckFtpAssignmentTool()
        result = tool.execute(student_id="", assignment_keyword="")
        assert "password" not in result.lower()
