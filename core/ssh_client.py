"""SSH 执行层（PRD 2.3.1 / 2.3.3 / Phase 0 交付物 02 §7 实测结论）。

双通道设计：
- 密钥认证：SshClient，调用 Windows 系统 OpenSSH 客户端（subprocess）；
- 密码认证：ParamikoSshClient，基于 paramiko SSH2 库。

设计要点：
- 密钥通道固定附加 `-o BatchMode=yes`（禁止交互式密码认证）与 `-o ConnectTimeout=<t>`；
- Host Key 校验：OpenSSH 通道沿用系统默认策略；paramiko 通道复用 ~/.ssh/known_hosts
  并以 RejectPolicy 拒绝未知主机密钥；
- 每次操作独立连接，不维持长连接；命令级超时由本地控制
  （busybox 无可用 timeout 语法，Phase 0 §7）；
- 认证、连接、HostKey、超时分别映射为独立异常类型，供 UI 精确提示；
- 线程安全：无共享可变状态，可被多个后台任务并发调用
  （业务互斥由上层 services 负责，PRD 3.4.7）。

两个客户端类实现相同接口（run / probe），上层业务（FancySSAdapter）无感知。

Phase 0 关键经验：部分远程命令（后台化 nohup、含 kill 的 stop 等）stdout
会丢失或为空 —— 本层不假设"有输出/返回 0 即成功"，成功与否由适配层的
状态复核决定。
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.config import RouterConfig, SshConfig
from utils.logger import get_logger

logger = get_logger(__name__)

# OpenSSH 客户端在 SSH 层面失败时的退出码（区别于远程命令自身退出码）
SSH_EXIT_ERROR = 255


class SshError(Exception):
    """SSH 执行失败基类。message 面向用户展示。"""


class SshExecutableError(SshError):
    """未找到 ssh 可执行文件。"""


class SshAuthError(SshError):
    """认证失败（免密配置问题）。"""


class SshConnectError(SshError):
    """连接失败（不可达 / 拒绝）。"""


class SshHostKeyError(SshError):
    """Host Key 校验失败。"""


class SshTimeoutError(SshError):
    """本地命令超时（含 ConnectTimeout 场景）。"""


class SshCommandError(SshError):
    """远程命令以非零退出码结束（SSH 通道本身正常）。"""


@dataclass
class SshResult:
    """一次远程命令执行的结果快照。"""

    command: str
    returncode: Optional[int]   # None 表示本地超时被终止
    stdout: str
    stderr: str
    timed_out: bool = False
    duration_ms: int = 0

    @property
    def ssh_ok(self) -> bool:
        """SSH 通道是否正常完成（区别于远程命令自身的退出码）。"""
        return not self.timed_out and self.returncode not in (None, SSH_EXIT_ERROR)


def classify_ssh_failure(stderr: str, returncode: Optional[int]) -> type[SshError]:
    """根据 OpenSSH 客户端的 stderr 文本与退出码归类 SSH 层失败。

    纯函数，便于单元测试。文本匹配基于 OpenSSH 标准错误消息。
    """
    text = (stderr or "").lower()

    if "permission denied" in text or "no more authentication methods" in text:
        return SshAuthError
    if "host key verification failed" in text or (
        "host identification has changed" in text
        or "offending key" in text
        or "man-in-the-middle" in text
    ):
        return SshHostKeyError
    if "connection timed out" in text or "timed out" in text:
        return SshConnectError
    if (
        "connection refused" in text
        or "no route to host" in text
        or "network is unreachable" in text
        or "unreachable" in text
        or "could not resolve hostname" in text
    ):
        return SshConnectError
    if "closed by remote host" in text or "connection reset" in text:
        return SshConnectError
    if returncode is None:
        return SshTimeoutError
    if returncode == SSH_EXIT_ERROR:
        return SshConnectError
    return SshCommandError


class SshClient:
    """基于 subprocess 的 SSH 命令执行器（每次调用独立连接）。"""

    def __init__(self, router: RouterConfig, ssh_config: SshConfig) -> None:
        self.router = router
        self.ssh_config = ssh_config
        self._executable: Optional[Path] = None

    # ------------------------------------------------------------------ 可执行文件
    def check_executable(self) -> Path:
        """定位并校验 ssh 可执行文件；找不到时抛出 SshExecutableError。"""
        if self._executable is not None and self._executable.exists():
            return self._executable
        target = self.ssh_config.executable
        resolved = shutil.which(target) or (target if Path(target).exists() else None)
        if not resolved:
            raise SshExecutableError(
                "未找到 OpenSSH 客户端。请在「设置」页配置 ssh 可执行文件的完整路径，"
                "或安装系统 OpenSSH 客户端。"
            )
        exe = Path(resolved)
        if not exe.is_file():
            raise SshExecutableError(f"SSH 可执行文件不存在：{exe}")
        self._executable = exe
        logger.debug("SSH 可执行文件：%s", exe)
        return exe

    # ------------------------------------------------------------------ 命令构造
    def build_command(self, remote_command: str) -> list[str]:
        """构造完整 ssh 参数列表（供测试与日志展示）。"""
        exe = str(self.check_executable())
        return [
            exe,
            "-o", "BatchMode=yes",
            "-o", f"ConnectTimeout={self.ssh_config.connect_timeout}",
            "-p", str(self.router.port),
            f"{self.router.username}@{self.router.host}",
            remote_command,
        ]

    # ------------------------------------------------------------------ 执行
    def run(
        self,
        remote_command: str,
        timeout: Optional[int] = None,
        allow_remote_error: bool = True,
    ) -> SshResult:
        """执行一条远程命令并返回结果。

        - timeout：本地 subprocess 超时（秒），默认取配置 command_timeout；
        - allow_remote_error=True：远程命令非零退出码不抛异常（返回结果由调用方复核，
          对应 Phase 0“以实际状态为准”原则）；False 时抛出 SshCommandError；
        - SSH 通道级失败（255/超时）总是抛出对应异常。
        """
        argv = self.build_command(remote_command)
        effective_timeout = timeout if timeout is not None else self.ssh_config.command_timeout
        logger.debug("SSH 执行：%s（超时 %ss）", remote_command, effective_timeout)

        start = time.monotonic()
        try:
            completed = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=effective_timeout,
                check=False,
                # GUI 形态（PyInstaller windowed）下调用子进程不闪控制台窗口
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            duration = int((time.monotonic() - start) * 1000)
            raise SshTimeoutError(
                f"远程命令超时（>{effective_timeout}s）：{_brief(remote_command)}\n"
                "请检查路由器负载或网络状况。"
            ) from exc
        except OSError as exc:
            raise SshExecutableError(f"无法启动 SSH 客户端：{exc}") from exc

        duration = int((time.monotonic() - start) * 1000)
        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
        rc = completed.returncode

        result = SshResult(
            command=remote_command,
            returncode=rc,
            stdout=stdout,
            stderr=stderr,
            duration_ms=duration,
        )
        logger.debug(
            "SSH 完成 rc=%s 耗时=%dms stdout=%dB stderr=%dB",
            rc, duration, len(stdout), len(stderr),
        )

        if rc == SSH_EXIT_ERROR or (rc != 0 and stderr and _looks_like_channel_error(stderr)):
            error_cls = classify_ssh_failure(stderr, rc)
            raise error_cls(_ssh_error_message(error_cls, stderr, self.router))

        if rc != 0 and not allow_remote_error:
            raise SshCommandError(
                f"远程命令失败（退出码 {rc}）：{_brief(remote_command)}\n{stderr.strip()}"
            )
        return result

    # ------------------------------------------------------------------ 快捷方式
    def probe(self, timeout: Optional[int] = None) -> int:
        """连通性探测：执行 `true`，返回握手耗时（毫秒）。失败抛出对应异常。"""
        start = time.monotonic()
        self.run("true", timeout=timeout or 10, allow_remote_error=False)
        return int((time.monotonic() - start) * 1000)


def _brief(command: str, limit: int = 60) -> str:
    text = command.replace("\n", " ").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _looks_like_channel_error(stderr: str) -> bool:
    """判断 stderr 是否属于 SSH 通道错误（而非远程命令自身的输出）。"""
    markers = (
        "ssh:", "permission denied", "connection refused", "connection timed out",
        "connection reset", "no route to host", "network is unreachable",
        "could not resolve hostname", "host key verification failed",
        "identification has changed", "offending key", "unreachable",
    )
    lowered = stderr.lower()
    return any(marker in lowered for marker in markers)


def _ssh_error_message(error_cls: type[SshError], stderr: str, router: RouterConfig) -> str:
    target = f"{router.username}@{router.host}:{router.port}"
    detail = stderr.strip().splitlines()
    first = next((line for line in detail if line.strip()), "")
    if error_cls is SshAuthError:
        return (
            f"SSH 认证失败（{target}）：请检查本机 OpenSSH 免密配置"
            f"（~/.ssh 密钥与路由器授权）。\n{first}"
        )
    if error_cls is SshHostKeyError:
        return (
            f"SSH 主机密钥校验失败（{target}）：已中止连接。\n"
            f"若路由器重装过固件，请确认后再更新 known_hosts。\n{first}"
        )
    if error_cls is SshConnectError:
        return (
            f"无法连接路由器（{target}）：请确认路由器已开机、IP 正确且 SSH 服务已启用。\n{first}"
        )
    if error_cls is SshTimeoutError:
        return f"SSH 连接超时（{target}）：{first}"
    return f"SSH 执行失败（{target}）：{first}"


# =====================================================================
# 密码认证通道（paramiko）
# =====================================================================
class SshDependencyError(SshError):
    """缺少 paramiko 依赖（密码认证不可用）。"""


class ParamikoSshClient:
    """基于 paramiko 的 SSH 命令执行器（密码认证通道，每次调用独立连接）。

    与 SshClient 实现相同接口：run(remote_command, timeout, allow_remote_error)
    → SshResult；probe() → 握手毫秒数。

    安全设计：
    - 密码通过 password_provider 延迟获取（会话内存，不落盘、不进日志）；
    - Host Key 复用 ~/.ssh/known_hosts，RejectPolicy 拒绝未知主机；
    - 仅密码认证，禁用 agent / 本地密钥探测，避免凭据歧义。
    """

    def __init__(
        self,
        router: RouterConfig,
        ssh_config: SshConfig,
        password_provider=None,
    ) -> None:
        self.router = router
        self.ssh_config = ssh_config
        self._password_provider = password_provider or (lambda: "")

    # ------------------------------------------------------------- 依赖
    @staticmethod
    def _import_paramiko():
        try:
            import paramiko  # 延迟导入：密钥认证用户无需安装
        except ImportError as exc:
            raise SshDependencyError(
                "密码认证需要 paramiko 库，请先安装：pip install paramiko"
            ) from exc
        return paramiko

    # ------------------------------------------------------------- 密码
    def _get_password(self) -> str:
        password = self._password_provider() or ""
        if not password:
            raise SshAuthError(
                "已选择密码认证但尚未输入密码：请在设置页输入 SSH 密码后再试。"
            )
        return password

    # ------------------------------------------------------------- 执行
    def run(
        self,
        remote_command: str,
        timeout: Optional[int] = None,
        allow_remote_error: bool = True,
    ) -> SshResult:
        paramiko = self._import_paramiko()
        effective_timeout = (
            timeout if timeout is not None else self.ssh_config.command_timeout
        )
        logger.debug("SSH(paramiko) 执行：%s（超时 %ss）", _brief(remote_command), effective_timeout)

        password = self._get_password()
        client = paramiko.SSHClient()
        client.load_system_host_keys()
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        target = f"{self.router.username}@{self.router.host}:{self.router.port}"
        start = time.monotonic()
        try:
            client.connect(
                hostname=self.router.host,
                port=self.router.port,
                username=self.router.username,
                password=password,
                allow_agent=False,
                look_for_keys=False,
                timeout=self.ssh_config.connect_timeout,
                banner_timeout=self.ssh_config.connect_timeout,
                auth_timeout=self.ssh_config.connect_timeout,
            )
            stdin, stdout, stderr = client.exec_command(
                remote_command, timeout=effective_timeout
            )
            channel = stdout.channel
            deadline = time.monotonic() + effective_timeout
            while not channel.exit_status_ready():
                if time.monotonic() > deadline:
                    raise SshTimeoutError(
                        f"远程命令超时（>{effective_timeout}s）：{_brief(remote_command)}"
                    )
                time.sleep(0.05)
            rc = channel.recv_exit_status()
            out = stdout.read().decode("utf-8", errors="replace")
            err = stderr.read().decode("utf-8", errors="replace")
        except SshError:
            raise
        except paramiko.AuthenticationException as exc:
            raise SshAuthError(
                f"SSH 密码认证失败（{target}）：请检查用户名与密码是否正确。\n{exc}"
            ) from exc
        except paramiko.BadHostKeyException as exc:
            raise SshHostKeyError(
                f"SSH 主机密钥不匹配（{target}）：已中止连接。\n"
                f"若路由器重装过固件，请确认后再更新 known_hosts。\n{exc}"
            ) from exc
        except Exception as exc:  # noqa: BLE001 —— paramiko/socket 异常统一归类
            message = str(exc).lower()
            if "timed out" in message or "timeout" in message:
                raise SshTimeoutError(
                    f"SSH 连接超时（{target}）：{exc}"
                ) from exc
            if "not found in known_hosts" in message or "host key" in message:
                raise SshHostKeyError(
                    f"SSH 主机密钥校验失败（{target}）：未知主机，已拒绝连接。\n"
                    f"请先用 ssh 命令登录一次以记录主机密钥。"
                ) from exc
            raise SshConnectError(
                f"无法连接路由器（{target}）：请确认路由器已开机、IP 正确且 SSH 服务已启用。\n{exc}"
            ) from exc
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001 —— 关闭失败不影响结果
                pass

        duration = int((time.monotonic() - start) * 1000)
        result = SshResult(
            command=remote_command,
            returncode=rc,
            stdout=out,
            stderr=err,
            duration_ms=duration,
        )
        logger.debug(
            "SSH(paramiko) 完成 rc=%s 耗时=%dms stdout=%dB stderr=%dB",
            rc, duration, len(out), len(err),
        )
        if rc != 0 and not allow_remote_error:
            raise SshCommandError(
                f"远程命令失败（退出码 {rc}）：{_brief(remote_command)}\n{err.strip()}"
            )
        return result

    # ------------------------------------------------------------- 快捷方式
    def probe(self, timeout: Optional[int] = None) -> int:
        start = time.monotonic()
        self.run("true", timeout=timeout or 10, allow_remote_error=False)
        return int((time.monotonic() - start) * 1000)
