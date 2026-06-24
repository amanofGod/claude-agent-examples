"""Tests for agent.tools.ftp_courseware — DownloadFtpCoursewareTool with mocked FTP."""
from __future__ import annotations

import json
import os
from ftplib import error_perm
from pathlib import Path
from unittest.mock import MagicMock, patch, mock_open

import pytest

from agent.tools.ftp_courseware import (
    DownloadFtpCoursewareTool,
    _normalize_week,
    _week_matches,
    _is_courseware,
    _safe_filename,
    _fuzzy_match,
)


# ── Week normalization ────────────────────────────────────────────


class TestNormalizeWeek:
    def test_chinese_arabic(self):
        assert _normalize_week("第1周") == 1
        assert _normalize_week("第01周") == 1
        assert _normalize_week("第9周") == 9
        assert _normalize_week("第20周") == 20

    def test_chinese_digit(self):
        assert _normalize_week("第一周") == 1
        assert _normalize_week("第二周") == 2
        assert _normalize_week("第九周") == 9
        assert _normalize_week("第十周") == 10
        assert _normalize_week("第二十周") == 20

    def test_standalone_number(self):
        assert _normalize_week("1") == 1
        assert _normalize_week("01") == 1
        assert _normalize_week("9") == 9
        assert _normalize_week("09") == 9
        assert _normalize_week("20") == 20

    def test_week_n(self):
        assert _normalize_week("week1") == 1
        assert _normalize_week("Week 1") == 1
        assert _normalize_week("week9") == 9
        assert _normalize_week("Week 9") == 9

    def test_week_word(self):
        assert _normalize_week("week one") == 1
        assert _normalize_week("week nine") == 9
        assert _normalize_week("Week Twenty") == 20

    def test_ordinal(self):
        assert _normalize_week("first") == 1
        assert _normalize_week("second") == 2
        assert _normalize_week("ninth") == 9
        assert _normalize_week("twentieth") == 20

    def test_ordinal_week(self):
        assert _normalize_week("first week") == 1
        assert _normalize_week("ninth week") == 9

    def test_class_session(self):
        assert _normalize_week("第一次课") == 1
        assert _normalize_week("第九次课") == 9
        assert _normalize_week("第01次课") == 1

    def test_prefix_text(self):
        assert _normalize_week("云服务第一次课") == 1
        assert _normalize_week("云服务第九周") == 9

    def test_no_match(self):
        assert _normalize_week("期末考试") is None
        assert _normalize_week("课件汇总") is None


class TestWeekMatches:
    def test_matches(self):
        assert _week_matches("第1周", 1) is True
        assert _week_matches("第一周", 1) is True
        assert _week_matches("week1", 1) is True
        assert _week_matches("first", 1) is True

    def test_no_match(self):
        assert _week_matches("第1周", 2) is False
        assert _week_matches("第二周", 1) is False


# ── Helpers ───────────────────────────────────────────────────────


class TestIsCourseware:
    def test_valid_extensions(self):
        for ext in [".ppt", ".pptx", ".pdf", ".doc", ".docx", ".zip", ".rar", ".7z"]:
            assert _is_courseware(f"file{ext}") is True
            assert _is_courseware(f"FILE{ext.upper()}") is True

    def test_invalid_extensions(self):
        assert _is_courseware("file.txt") is False
        assert _is_courseware("file.py") is False
        assert _is_courseware("file.jpg") is False
        assert _is_courseware("noext") is False


class TestSafeFilename:
    def test_normal(self):
        assert _safe_filename("课件.pptx") == "课件.pptx"

    def test_path_traversal(self):
        assert "/" not in _safe_filename("../../../etc/passwd")
        assert "\\" not in _safe_filename("..\\..\\windows")

    def test_null_byte(self):
        assert "\x00" not in _safe_filename("file\x00name")

    def test_empty(self):
        assert _safe_filename("") == "unnamed"
        assert _safe_filename("...") == "unnamed"


class TestFuzzyMatch:
    def test_match(self):
        assert _fuzzy_match("周瑞平", "周瑞平") is True
        assert _fuzzy_match("周瑞平老师", "周瑞平") is True
        assert _fuzzy_match("云服务企业解决方案", "云服务") is True

    def test_no_match(self):
        assert _fuzzy_match("张三", "周瑞平") is False


# ── Tool tests ────────────────────────────────────────────────────


def _make_cfg():
    return {
        "host": "ftp.test", "port": 21,
        "user": "testuser", "password": "SECRET_PWD",
        "base_dir": "/", "timeout": 10, "encoding": "gbk",
    }


class TestDryRun:
    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_dry_run_lists_candidates(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list, \
             patch("agent.tools.ftp_courseware._collect_courseware") as mock_collect:
            # Stage 1: teacher dir
            mock_list.side_effect = [
                [("周瑞平", {"type": "dir"}), ("张三", {"type": "dir"})],
                [("云服务", {"type": "dir"}), ("网络管理", {"type": "dir"})],
                [("第1周", {"type": "dir"}), ("第2周", {"type": "dir"})],
            ]
            mock_collect.return_value = [
                {"name": "课件.pptx", "path": "/周瑞平/云服务/第1周/课件.pptx", "type": "file", "size": 1024},
            ]

            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(
                teacher_keyword="周瑞平", course_keyword="云服务",
                week_keyword="第1周", dry_run=True,
            ))

        assert result["status"] == "dry_run"
        assert len(result["matched_files"]) == 1
        assert result["matched_files"][0]["name"] == "课件.pptx"


class TestWeekNormalizationInTool:
    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_first_week_matches(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list, \
             patch("agent.tools.ftp_courseware._collect_courseware") as mock_collect:
            mock_list.side_effect = [
                [("周瑞平", {"type": "dir"})],
                [("云服务", {"type": "dir"})],
                [("first", {"type": "dir"}), ("second", {"type": "dir"})],
            ]
            mock_collect.return_value = [{"name": "slide.pdf", "path": "/t/c/first/slide.pdf", "type": "file", "size": 100}]

            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(
                teacher_keyword="周瑞平", course_keyword="云服务",
                week_keyword="first", dry_run=True,
            ))

        assert result["status"] == "dry_run"
        assert len(result["matched_files"]) == 1

    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_week_one_matches(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list, \
             patch("agent.tools.ftp_courseware._collect_courseware") as mock_collect:
            mock_list.side_effect = [
                [("周瑞平", {"type": "dir"})],
                [("云服务", {"type": "dir"})],
                [("week one", {"type": "dir"})],
            ]
            mock_collect.return_value = [{"name": "a.pdf", "path": "/t/c/week one/a.pdf", "type": "file", "size": 50}]

            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(
                teacher_keyword="周瑞平", course_keyword="云服务",
                week_keyword="week one", dry_run=True,
            ))

        assert result["status"] == "dry_run"

    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_ninth_week_matches(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list, \
             patch("agent.tools.ftp_courseware._collect_courseware") as mock_collect:
            mock_list.side_effect = [
                [("周瑞平", {"type": "dir"})],
                [("云服务", {"type": "dir"})],
                [("第九周", {"type": "dir"}), ("第十周", {"type": "dir"})],
            ]
            mock_collect.return_value = [{"name": "w9.pdf", "path": "/t/c/第九周/w9.pdf", "type": "file", "size": 200}]

            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(
                teacher_keyword="周瑞平", course_keyword="云服务",
                week_keyword="第九周", dry_run=True,
            ))

        assert result["status"] == "dry_run"
        assert len(result["matched_files"]) == 1


class TestNonCoursewareSkipped:
    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_non_courseware_skipped(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list, \
             patch("agent.tools.ftp_courseware._collect_courseware") as mock_collect:
            mock_list.side_effect = [
                [("周瑞平", {"type": "dir"})],
                [("云服务", {"type": "dir"})],
                [("第1周", {"type": "dir"})],
            ]
            # Only .pptx is courseware, .txt is not
            mock_collect.return_value = [
                {"name": "课件.pptx", "path": "/t/c/w1/课件.pptx", "type": "file", "size": 100},
            ]

            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(
                teacher_keyword="周瑞平", course_keyword="云服务",
                week_keyword="第1周", dry_run=True,
            ))

        assert len(result["matched_files"]) == 1
        assert result["matched_files"][0]["name"] == "课件.pptx"


class TestDownload:
    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_download_file(self, mock_cfg, mock_connect, tmp_path):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        def fake_retrbinary(cmd, callback):
            callback(b"fake content")

        ftp.retrbinary = fake_retrbinary

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list, \
             patch("agent.tools.ftp_courseware._collect_courseware") as mock_collect:
            mock_list.side_effect = [
                [("周瑞平", {"type": "dir"})],
                [("云服务", {"type": "dir"})],
                [("第1周", {"type": "dir"})],
            ]
            mock_collect.return_value = [
                {"name": "slide.pptx", "path": "/周瑞平/云服务/第1周/slide.pptx", "type": "file", "size": 100},
            ]

            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(
                teacher_keyword="周瑞平", course_keyword="云服务",
                week_keyword="第1周", dry_run=False,
                local_dir=str(tmp_path / "dl"),
            ))

        assert result["status"] == "downloaded"
        assert len(result["downloaded_files"]) == 1

    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_file_exists_no_overwrite(self, mock_cfg, mock_connect, tmp_path):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        def fake_retrbinary(cmd, callback):
            callback(b"fake")

        ftp.retrbinary = fake_retrbinary

        # Pre-create the file
        dl_dir = tmp_path / "dl"
        dl_dir.mkdir()
        (dl_dir / "slide.pptx").write_bytes(b"existing")

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list, \
             patch("agent.tools.ftp_courseware._collect_courseware") as mock_collect:
            mock_list.side_effect = [
                [("周瑞平", {"type": "dir"})],
                [("云服务", {"type": "dir"})],
                [("第1周", {"type": "dir"})],
            ]
            mock_collect.return_value = [
                {"name": "slide.pptx", "path": "/周瑞平/云服务/第1周/slide.pptx", "type": "file", "size": 100},
            ]

            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(
                teacher_keyword="周瑞平", course_keyword="云服务",
                week_keyword="第1周", dry_run=False,
                local_dir=str(dl_dir),
            ))

        assert result["status"] == "downloaded"
        assert len(result["skipped_files"]) == 1


class TestErrorHandling:
    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_login_failure(self, mock_cfg, mock_connect):
        cfg = _make_cfg()
        cfg["host"] = "ftp.test"
        mock_cfg.return_value = cfg
        mock_connect.return_value = "Error: 登录失败，请检查账号密码: 530"

        tool = DownloadFtpCoursewareTool()
        result = tool.execute(teacher_keyword="周瑞平")
        assert "Error" in result
        assert "登录失败" in result

    def test_missing_host(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("FTP_HOST", None)
            os.environ.pop("FTP_USER", None)
            os.environ.pop("FTP_PASSWORD", None)
            tool = DownloadFtpCoursewareTool()
            result = tool.execute(teacher_keyword="周瑞平")
            assert "Error" in result

    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_directory_not_found(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp
        ftp.cwd.side_effect = error_perm("550")

        tool = DownloadFtpCoursewareTool()
        result = tool.execute(base_dir="/nonexistent", teacher_keyword="周瑞平")
        assert "Error" in result


class TestPasswordSafety:
    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_password_not_in_output(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp
        ftp.login.side_effect = error_perm("530")

        tool = DownloadFtpCoursewareTool()
        result = tool.execute(teacher_keyword="周瑞平")
        assert "SECRET_PWD" not in result
        assert "password" not in result.lower()


class TestNeedAiResolution:
    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_teacher_not_found(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list:
            mock_list.return_value = [
                ("张三", {"type": "dir"}),
                ("李四", {"type": "dir"}),
            ]
            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(teacher_keyword="周瑞平"))

        assert result["status"] == "need_ai_resolution"
        assert result["missing_stage"] == "teacher"
        assert len(result["candidates"]) == 2

    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_course_not_found(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list:
            mock_list.side_effect = [
                [("周瑞平", {"type": "dir"})],
                [("网络管理", {"type": "dir"}), ("数据库", {"type": "dir"})],
            ]
            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(
                teacher_keyword="周瑞平", course_keyword="云服务",
            ))

        assert result["status"] == "need_ai_resolution"
        assert result["missing_stage"] == "course"

    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_week_not_found(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list:
            mock_list.side_effect = [
                [("周瑞平", {"type": "dir"})],
                [("云服务", {"type": "dir"})],
                [("期末考试", {"type": "dir"}), ("课件汇总", {"type": "dir"})],
            ]
            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(
                teacher_keyword="周瑞平", course_keyword="云服务",
                week_keyword="第1周",
            ))

        assert result["status"] == "need_ai_resolution"
        assert result["missing_stage"] == "week"

    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_candidates_max_50(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list:
            # 60 candidates
            mock_list.return_value = [(f"dir{i}", {"type": "dir"}) for i in range(60)]
            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(teacher_keyword="不存在"))

        assert len(result["candidates"]) == 50

    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_candidates_no_password(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list:
            mock_list.return_value = [("dir1", {"type": "dir"})]
            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(teacher_keyword="不存在"))

        result_str = json.dumps(result)
        assert "SECRET_PWD" not in result_str


class TestAiResolvedPaths:
    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_resolved_paths_continue_search(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_courseware._collect_courseware") as mock_collect:
            mock_collect.return_value = [
                {"name": "课件.pptx", "path": "/周瑞平/云服务/第1周/课件.pptx", "type": "file", "size": 100},
            ]
            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(
                ai_resolved_paths=json.dumps(["/周瑞平/云服务/第1周"]),
                dry_run=True,
            ))

        assert result["status"] == "dry_run"
        assert len(result["matched_files"]) == 1

    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_resolved_path_not_found(self, mock_cfg, mock_connect):
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        def cwd_side_effect(path):
            if "不存在" in path:
                raise error_perm("550")

        ftp.cwd.side_effect = cwd_side_effect

        tool = DownloadFtpCoursewareTool()
        result = json.loads(tool.execute(
            ai_resolved_paths=json.dumps(["/不存在的路径"]),
            dry_run=True,
        ))

        assert len(result["warnings"]) > 0
        assert "不存在" in result["warnings"][0]


class TestCourseKeywordMatch:
    @patch("agent.tools.ftp_courseware._connect")
    @patch("agent.tools.ftp_courseware._resolve_ftp_config")
    def test_partial_course_match(self, mock_cfg, mock_connect):
        """Course dir named '云服务企业解决方案' should match keyword '云服务'."""
        mock_cfg.return_value = _make_cfg()
        ftp = MagicMock()
        mock_connect.return_value = ftp

        with patch("agent.tools.ftp_courseware._list_dir") as mock_list, \
             patch("agent.tools.ftp_courseware._collect_courseware") as mock_collect:
            mock_list.side_effect = [
                [("周瑞平", {"type": "dir"})],
                [("云服务企业解决方案", {"type": "dir"}), ("网络管理", {"type": "dir"})],
                [("第1周", {"type": "dir"})],
            ]
            mock_collect.return_value = [{"name": "a.pdf", "path": "/t/云服务企业解决方案/第1周/a.pdf", "type": "file", "size": 50}]

            tool = DownloadFtpCoursewareTool()
            result = json.loads(tool.execute(
                teacher_keyword="周瑞平", course_keyword="云服务",
                week_keyword="第1周", dry_run=True,
            ))

        assert result["status"] == "dry_run"
