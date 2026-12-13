"""SSH 执行层测试：命令构造（PRD 2.3.3）、错误分类（PRD 3.6）、超时控制。"""

import subprocess
from unittest import mock

import pytest

from app.config import RouterConfig, SshConfig
from core.ssh_client import (
    SshAuthError,
    SshClient,
    SshCommandError,
    SshConnectError,
    SshExecutableError,
    SshHostKeyError,
    SshTimeoutError,
    classify_ssh_failure,
    SSH_EXIT_ERROR,
)


@pytest.fixture()
def ssh_client():
    return SshClient(
        RouterConfig(host="192.168.5.2", port=22, username="admin"),
        SshConfig(executable="ssh", connect_timeout=5, command_timeout=30),
    )


class TestBuildCommand:
    def test_contains_required_options(self, ssh_client):
        argv = ssh_client.build_command("uname -m")
        # 可执行文件会被解析为绝对路径（避免 PATH 差异）
        assert argv[0].lower().endswith("ssh.exe")
        assert "-o" in argv
        assert "BatchMode=yes" in argv  # 禁止交互式密码认证
        assert "ConnectTimeout=5" in argv
        assert argv[argv.index("-p") + 1] == "22"
        assert argv[-2] == "admin@192.168.5.2"
        assert argv[-1] == "uname -m"

    def test_custom_executable_and_port(self, ssh_client, tmp_path):
        exe = tmp_path / "ssh.exe"
        exe.write_bytes(b"")
        ssh_client.ssh_config.executable = str(exe)
        ssh_client.router.port = 2222
        argv = ssh_client.build_command("true")
        assert argv[0] == str(exe)
        assert argv[argv.index("-p") + 1] == "2222"


class TestClassifyFailure:
    def test_auth_error(self):
        cls = classify_ssh_failure(
            "admin@192.168.5.2: Permission denied (publickey,password).", SSH_EXIT_ERROR
        )
        assert cls is SshAuthError

    def test_host_key_rejected(self):
        cls = classify_ssh_failure("Host key verification failed.", SSH_EXIT_ERROR)
        assert cls is SshHostKeyError

    def test_host_key_changed(self):
        cls = classify_ssh_failure(
            "@@@@@ REMOTE HOST IDENTIFICATION HAS CHANGED! @@@@@\nOffending ECDSA key...",
            SSH_EXIT_ERROR,
        )
        assert cls is SshHostKeyError

    def test_connect_timeout(self):
        cls = classify_ssh_failure("ssh: connect to host 192.168.5.2 port 22: Connection timed out", SSH_EXIT_ERROR)
        assert cls is SshConnectError

    def test_connection_refused(self):
        cls = classify_ssh_failure("ssh: connect to host 192.168.5.2 port 22: Connection refused", SSH_EXIT_ERROR)
        assert cls is SshConnectError

    def test_unresolvable(self):
        cls = classify_ssh_failure("ssh: Could not resolve hostname fake.host: Name or service not known", SSH_EXIT_ERROR)
        assert cls is SshConnectError

    def test_remote_command_error(self):
        # 非 SSH 层失败：远程命令自身退出码
        cls = classify_ssh_failure("", 1)
        assert cls is SshCommandError

    def test_none_rc_maps_timeout(self):
        assert classify_ssh_failure("", None) is SshTimeoutError


class TestCheckExecutable:
    def test_missing_executable_raises(self, tmp_path):
        client = SshClient(
            RouterConfig(),
            SshConfig(executable=str(tmp_path / "no-ssh.exe")),
        )
        with pytest.raises(SshExecutableError):
            client.check_executable()


class TestRun:
    def test_success_returns_result(self, ssh_client, monkeypatch):
        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout="aarch64\n", stderr="")
        monkeypatch.setattr(subprocess, "run", mock.Mock(return_value=completed))
        result = ssh_client.run("uname -m")
        assert result.returncode == 0
        assert result.stdout == "aarch64\n"
        assert result.ssh_ok is True

    def test_local_timeout_raises(self, ssh_client, monkeypatch):
        def raise_timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired(cmd="ssh", timeout=30)

        monkeypatch.setattr(subprocess, "run", raise_timeout)
        with pytest.raises(SshTimeoutError):
            ssh_client.run("cat /koolshare/ss/version", timeout=30)

    def test_ssh_channel_error_raises(self, ssh_client, monkeypatch):
        completed = subprocess.CompletedProcess(
            args=[], returncode=SSH_EXIT_ERROR,
            stdout="", stderr="admin@192.168.5.2: Permission denied (publickey,password).",
        )
        monkeypatch.setattr(subprocess, "run", mock.Mock(return_value=completed))
        with pytest.raises(SshAuthError) as excinfo:
            ssh_client.run("true")
        assert "免密" in str(excinfo.value)  # 用户可读的修复提示

    def test_remote_error_allowed_by_default(self, ssh_client, monkeypatch):
        completed = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="cat: can't open '/no/such': No such file"
        )
        monkeypatch.setattr(subprocess, "run", mock.Mock(return_value=completed))
        result = ssh_client.run("cat /no/such", allow_remote_error=True)
        assert result.returncode == 1  # 由调用方复核，不抛异常（Phase 0 原则）

    def test_remote_error_strict_mode(self, ssh_client, monkeypatch):
        completed = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="cat: can't open '/no/such'"
        )
        monkeypatch.setattr(subprocess, "run", mock.Mock(return_value=completed))
        with pytest.raises(SshCommandError):
            ssh_client.run("cat /no/such", allow_remote_error=False)
