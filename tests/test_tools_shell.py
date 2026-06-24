"""Tests for agent.tools.shell — RunCommand with mocked subprocess."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from agent.tools.shell import RunCommand


class TestRunCommand:
    @patch("agent.tools.shell.subprocess.run")
    def test_success_with_stdout(self, mock_run):
        mock_run.return_value = SimpleNamespace(
            stdout="output line\n", stderr="", returncode=0,
        )
        tool = RunCommand()
        result = tool.execute(command="echo hello")
        assert "output line" in result
        assert "exit code" not in result

    @patch("agent.tools.shell.subprocess.run")
    def test_nonzero_exit_code(self, mock_run):
        mock_run.return_value = SimpleNamespace(
            stdout="", stderr="not found", returncode=127,
        )
        tool = RunCommand()
        result = tool.execute(command="badcmd")
        assert "not found" in result
        assert "exit code: 127" in result

    @patch("agent.tools.shell.subprocess.run")
    def test_stdout_and_stderr_both_present(self, mock_run):
        mock_run.return_value = SimpleNamespace(
            stdout="data\n", stderr="warning\n", returncode=0,
        )
        tool = RunCommand()
        result = tool.execute(command="somecmd")
        assert "data" in result
        assert "warning" in result

    @patch("agent.tools.shell.subprocess.run")
    def test_timeout(self, mock_run):
        import subprocess
        mock_run.side_effect = subprocess.TimeoutExpired(cmd="sleep", timeout=60)
        tool = RunCommand()
        result = tool.execute(command="sleep 999")
        assert "Error" in result
        assert "超时" in result

    @patch("agent.tools.shell.subprocess.run")
    def test_generic_exception(self, mock_run):
        mock_run.side_effect = OSError("permission denied")
        tool = RunCommand()
        result = tool.execute(command="secret")
        assert "Error" in result

    @patch("agent.tools.shell.subprocess.run")
    def test_no_output(self, mock_run):
        mock_run.return_value = SimpleNamespace(
            stdout="", stderr="", returncode=0,
        )
        tool = RunCommand()
        result = tool.execute(command="true")
        assert "无输出" in result
