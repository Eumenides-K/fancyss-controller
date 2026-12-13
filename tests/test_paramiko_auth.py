"""密码认证通道（paramiko）与连接服务双通道选型测试（全部 mock，不触网络）。

覆盖：
- ParamikoSshClient：密码缺失提示、成功执行、认证失败/未知主机/超时异常映射、
  远程命令非零退出码（宽松/严格模式）；
- ConnectionService：按 auth_method 构建对应通道、密码延迟读取、rebuild 保持密码；
- RouterMetrics 属性（load_pct / uptime_text）。
"""

import json
from unittest import mock

import pytest

from app.config import AppConfig, RouterConfig, SshConfig
from core.fancyss_adapter import RouterMetrics, parse_router_metrics_output
from core.ssh_client import (
    ParamikoSshClient,
    SshAuthError,
    SshCommandError,
    SshConnectError,
    SshHostKeyError,
    SshTimeoutError,
    SshDependencyError,
)


def make_paramiko_client(password: str = "secret") -> ParamikoSshClient:
    return ParamikoSshClient(
        RouterConfig(host="192.168.5.2", port=22, username="admin"),
        SshConfig(auth_method="password", connect_timeout=5, command_timeout=30),
        password_provider=lambda: password,
    )


class _FakeChannel:
    def __init__(self, exit_code: int = 0) -> None:
        self._exit_code = exit_code

    def exit_status_ready(self) -> bool:
        return True

    def recv_exit_status(self) -> int:
        return self._exit_code


class _FakeFile:
    def __init__(self, text: str) -> None:
        self._text = text

    def read(self) -> bytes:
        return self._text.encode("utf-8")


class _FakeStdStream:
    def __init__(self, text: str, exit_code: int = 0) -> None:
        self.channel = _FakeChannel(exit_code)
        self._file = _FakeFile(text)

    def read(self) -> bytes:
        return self._file.read()


class _FakeSSHClient:
    """paramiko.SSHClient 的替身（默认成功路径）。"""

    instances: list["_FakeSSHClient"] = []
    default_stdout: str = ""
    default_stderr: str = ""
    default_exit_code: int = 0

    def __init__(self) -> None:
        self.closed = False
        self.connect_kwargs: dict | None = None
        self.exec_command_args: tuple | None = None
        self.stdout_text = type(self).default_stdout
        self.stderr_text = type(self).default_stderr
        self.exit_code = type(self).default_exit_code
        type(self).instances.append(self)

    def load_system_host_keys(self) -> None:  # noqa: D102
        pass

    def set_missing_host_key_policy(self, policy) -> None:  # noqa: D102
        pass

    def connect(self, **kwargs) -> None:  # noqa: D102
        self.connect_kwargs = kwargs

    def exec_command(self, command, timeout=None):  # noqa: D102
        self.exec_command_args = (command, timeout)
        return (
            _FakeStdStream(""),
            _FakeStdStream(self.stdout_text, self.exit_code),
            _FakeStdStream(self.stderr_text),
        )

    def close(self) -> None:  # noqa: D102
        self.closed = True


class _FakeParamikoModule:
    """paramiko 模块替身。"""

    def __init__(self) -> None:
        self.SSHClient = _FakeSSHClient
        self.RejectPolicy = object
        self._last_instance: _FakeSSHClient | None = None

        class AuthenticationException(Exception):
            pass

        class BadHostKeyException(Exception):
            pass

        class SSHException(Exception):
            pass

        self.AuthenticationException = AuthenticationException
        self.BadHostKeyException = BadHostKeyException
        self.SSHException = SSHException


@pytest.fixture()
def fake_paramiko(monkeypatch):
    module = _FakeParamikoModule()
    original_import = ParamikoSshClient.__dict__["_import_paramiko"]
    monkeypatch.setattr(ParamikoSshClient, "_import_paramiko", staticmethod(lambda: module))
    _FakeSSHClient.instances = []
    module._original_import = original_import
    return module


class TestPasswordMissing:
    def test_missing_password_raises_friendly(self, fake_paramiko):
        client = make_paramiko_client(password="")
        with pytest.raises(SshAuthError) as excinfo:
            client.run("true")
        assert "尚未输入密码" in str(excinfo.value)
        assert "设置页" in str(excinfo.value)


class TestSuccessPath:
    def test_run_returns_result(self, fake_paramiko):
        client = make_paramiko_client()
        instance = fake_paramiko.SSHClient()  # 预创建（将在 run 内被再次实例化）
        result = client.run("cat /koolshare/ss/version", timeout=10)
        # run 内部新建的实例
        used = _FakeSSHClient.instances[-1]
        assert used.connect_kwargs is not None
        assert used.connect_kwargs["username"] == "admin"
        assert used.connect_kwargs["password"] == "secret"
        assert used.connect_kwargs["allow_agent"] is False
        assert used.connect_kwargs["look_for_keys"] is False
        assert result.returncode == 0
        assert result.ssh_ok is True

    def test_probe_returns_ms(self, fake_paramiko):
        client = make_paramiko_client()
        ms = client.probe()
        assert ms >= 0


class TestExceptionMapping:
    def test_auth_failure(self, fake_paramiko, monkeypatch):
        client = make_paramiko_client()

        def fail(self, **kwargs):
            raise fake_paramiko.AuthenticationException("Authentication failed.")

        monkeypatch.setattr(_FakeSSHClient, "connect", fail)
        with pytest.raises(SshAuthError) as excinfo:
            client.run("true")
        assert "密码认证失败" in str(excinfo.value)

    def test_unknown_host_key(self, fake_paramiko, monkeypatch):
        client = make_paramiko_client()

        def fail(self, **kwargs):
            raise fake_paramiko.SSHException("Server not found in known_hosts")

        monkeypatch.setattr(_FakeSSHClient, "connect", fail)
        with pytest.raises(SshHostKeyError):
            client.run("true")

    def test_bad_host_key(self, fake_paramiko, monkeypatch):
        client = make_paramiko_client()

        def fail(self, **kwargs):
            raise fake_paramiko.BadHostKeyException("mismatch")

        monkeypatch.setattr(_FakeSSHClient, "connect", fail)
        with pytest.raises(SshHostKeyError):
            client.run("true")

    def test_connect_timeout(self, fake_paramiko, monkeypatch):
        client = make_paramiko_client()

        def fail(self, **kwargs):
            raise fake_paramiko.SSHException("timed out")

        monkeypatch.setattr(_FakeSSHClient, "connect", fail)
        with pytest.raises(SshTimeoutError):
            client.run("true")

    def test_unreachable(self, fake_paramiko, monkeypatch):
        client = make_paramiko_client()

        def fail(self, **kwargs):
            raise OSError("No route to host")

        monkeypatch.setattr(_FakeSSHClient, "connect", fail)
        with pytest.raises(SshConnectError) as excinfo:
            client.run("true")
        assert "无法连接路由器" in str(excinfo.value)

    def test_remote_error_allowed_by_default(self, fake_paramiko):
        """远程命令非零退出码默认不抛异常（以复核为准，Phase 0 原则）。"""
        client = make_paramiko_client()
        _FakeSSHClient.default_exit_code = 1
        try:
            result = client.run("cat /no/such", allow_remote_error=True)
            assert result.returncode == 1
        finally:
            _FakeSSHClient.default_exit_code = 0

    def test_remote_error_strict(self, fake_paramiko):
        client = make_paramiko_client()
        _FakeSSHClient.default_exit_code = 1
        try:
            with pytest.raises(SshCommandError):
                client.run("cat /no/such", allow_remote_error=False)
        finally:
            _FakeSSHClient.default_exit_code = 0

    def test_missing_dependency(self, fake_paramiko, monkeypatch):
        """paramiko 未安装时（sys.modules 值为 None → ImportError）映射为依赖异常。"""
        import sys

        client = make_paramiko_client()
        # 撤销 fixture 替换，恢复真实 _import_paramiko 后注入 None 触发 ImportError
        monkeypatch.setattr(
            ParamikoSshClient, "_import_paramiko", fake_paramiko._original_import
        )
        monkeypatch.setitem(sys.modules, "paramiko", None)
        with pytest.raises(SshDependencyError) as excinfo:
            client.run("true")
        assert "paramiko" in str(excinfo.value)


# ---------------------------------------------------------------------------
# ConnectionService 双通道选型
# ---------------------------------------------------------------------------
class TestConnectionServiceChannels:
    def test_key_auth_builds_subprocess_client(self):
        from services.connection_service import ConnectionService

        config = AppConfig()
        config.ssh.auth_method = "key"
        service = ConnectionService(config)
        assert isinstance(service.ssh_client, __import__(
            "core.ssh_client", fromlist=["SshClient"]
        ).SshClient)
        assert isinstance(service.adapter.ssh, type(service.ssh_client))

    def test_password_auth_builds_paramiko_client(self):
        from services.connection_service import ConnectionService

        config = AppConfig()
        config.ssh.auth_method = "password"
        service = ConnectionService(config, password="pw123")
        assert isinstance(service.ssh_client, ParamikoSshClient)
        assert service.using_password_auth is True
        assert service.has_password is True

    def test_password_provider_reads_latest_value(self):
        from services.connection_service import ConnectionService

        config = AppConfig()
        config.ssh.auth_method = "password"
        service = ConnectionService(config, password="")
        assert service.has_password is False
        service.set_password("new-pass")
        assert service.has_password is True

    def test_rebuild_preserves_password(self):
        from services.connection_service import ConnectionService

        config = AppConfig()
        config.ssh.auth_method = "password"
        service = ConnectionService(config, password="keep-me")
        new_config = AppConfig()
        new_config.ssh.auth_method = "password"
        new_config.router.host = "10.0.0.9"
        service.rebuild(new_config)
        assert service.has_password is True  # 密码仍在会话内存


# ---------------------------------------------------------------------------
# RouterMetrics
# ---------------------------------------------------------------------------
class TestRouterMetrics:
    MEMINFO = (
        "MemTotal:         513160 kB\n"
        "MemFree:           65536 kB\n"
        "MemAvailable:     230922 kB\n"
    )

    def test_parse_full_output(self):
        metrics = parse_router_metrics_output(
            loadavg="0.42 0.35 0.31 2/150 3220",
            cores_text="4",
            meminfo=self.MEMINFO,
            uptime_text="410352.45 1234567.89",
        )
        assert metrics.load1 == pytest.approx(0.42)
        assert metrics.cores == 4
        assert metrics.mem_total_mb == 501
        assert metrics.mem_used_pct == int((513160 - 230922) * 100 / 513160)
        assert metrics.uptime_seconds == pytest.approx(410352.45)
        assert metrics.load_pct == int(0.42 / 4 * 100)  # 10%
        # 410352.45s = 4天17小时59分12秒
        assert metrics.uptime_text == "4天 17小时 59分"

    def test_parse_degraded_output(self):
        """字段异常时降级为默认值，不抛异常。"""
        metrics = parse_router_metrics_output(
            loadavg="garbage", cores_text="x", meminfo="", uptime_text=""
        )
        assert metrics.load1 == 0.0
        assert metrics.cores == 1
        assert metrics.mem_total_mb == 0
        assert metrics.load_pct == 0
        assert metrics.uptime_text == "0分 0秒"

    def test_load_pct_capped(self):
        metrics = RouterMetrics(load1=99.0, cores=4)
        assert metrics.load_pct == 100

    def test_uptime_formats(self):
        assert RouterMetrics(uptime_seconds=120).uptime_text == "2分 0秒"
        assert RouterMetrics(uptime_seconds=7265).uptime_text == "2小时 1分 5秒"
