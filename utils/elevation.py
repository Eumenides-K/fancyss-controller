"""启动管理员提权：确保程序以管理员权限运行。

背景：程序需要在可执行文件旁写入 config.yaml / logs/ / credentials.dat，
当 exe 位于受保护目录（如 C:\\Program Files）时普通权限写入会失败，
因此启动时自动以管理员身份重启自身（uac runas）。

- 非管理员启动 → ShellExecuteExW(runas) 拉起提权副本，父进程退出；
- 已是管理员（或非 Windows / API 不可用）→ 原样继续启动；
- FANCYSS_NO_ELEVATE=1（值 1/true，忽略大小写）→ 跳过提权，
  供打包后冒烟测试等无人值守场景使用，避免 UAC 阻断。

ShellExecuteW 约定：返回值 > 32 表示成功（49 = SE_ERR_ACCESSDENIED，
即用户取消了 UAC 弹窗）。提权失败绝不 crash：打印中文提示后退出，
由调用方决定是否继续降级运行。
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys

from utils.logger import get_logger

logger = get_logger(__name__)

ESCAPE_ENV_VAR = "FANCYSS_NO_ELEVATE"
_ESCAPE_TRUTHY = {"1", "true", "yes", "on"}

# ShellExecuteW / ShellExecuteExW 的操作码（verb 之外的坑：SW_SHOWNORMAL=1）
_SW_SHOWNORMAL = 1
# ShellExecuteW 约定：返回值大于 32 视为成功（32 及以下为错误码）
_SE_SUCCESS_THRESHOLD = 32


def is_admin() -> bool:
    """当前进程是否已提权；非 Windows 或 API 不可用时返回 True（不干预）。"""
    if sys.platform != "win32":
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # ctypes / COM 初始化等异常：保守视为可用，不阻断启动
        logger.debug("IsUserAnAdmin 调用失败，按当前权限继续")
        return True


def no_elevate_requested() -> bool:
    """逃生阀 FANCYSS_NO_ELEVATE 是否开启（1/true/yes/on，忽略大小写）。"""
    return (os.environ.get(ESCAPE_ENV_VAR) or "").strip().lower() in _ESCAPE_TRUTHY


def should_elevate(no_elevate: bool, admin: bool) -> bool:
    """纯判定：未逃生且非管理员 → 需要提权重启。"""
    return not no_elevate and not admin


def _quote_command_line(argv: list[str]) -> str:
    """argv → ShellExecuteEx 命令行参数串（0 = 可执行文件本身，不带文件名）。

    subprocess.list2cmdline 会为含空格参数的每个参数加引号；
    重拼 argv[0:1]（可执行文件）单独传给 lpFile 参数，避免双引号转义歧义。
    """
    return subprocess.list2cmdline(argv[1:])


def relaunch_as_admin(argv: list[str]) -> bool:
    """以管理员身份重启自身（保留完整 argv），返回是否成功发起。

    - argv[0] 为可执行文件（打包后为 exe，开发模式用 sys.executable）；
    - argv[1:] 原样透传（含 --screenshot DIR）；
    - 用户取消 UAC → False（由调用方决定提示与退出码）。
    """
    if sys.platform != "win32":
        logger.warning("非 Windows 平台跳过提权重启")
        return False
    try:
        executable = argv[0] if argv else sys.executable
        params = _quote_command_line(argv)
        result = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            executable,
            params,
            None,
            _SW_SHOWNORMAL,
        )
        success = result > _SE_SUCCESS_THRESHOLD
        if success:
            logger.info("已发起管理员提权重启（参数：%s）", params or "（无）")
        else:
            # 常见错误码：SE_ERR_ACCESSDENIED=49（用户取消），SE_ERR_OOM=8 等
            logger.warning("提权请求失败（ShellExecuteW 返回 %d，通常是用户取消了 UAC）", result)
        return success
    except Exception as exc:  # ctypes 异常：不 crash，返回 False
        logger.warning("提权请求异常（%s），按当前权限继续", exc)
        return False


def ensure_admin_or_exit(argv: list[str]) -> None:
    """入口守卫：非管理员且未逃生 → 提权重启后退出当前进程。

    argv 须含可执行文件（sys.argv）。提权副本以管理员身份重新进入 main()；
    若提权失败（或用户在 UAC 取消），打印中文提示并以 exit 1 退出，
    避免非管理员实例在受保护目录下继续运行后失败。
    """
    if should_elevate(no_elevate_requested(), is_admin()):
        logger.info("检测到非管理员权限，尝试提权重启")
        if not relaunch_as_admin(argv):
            print(
                "需要管理员权限才能生成配置文件（config.yaml）。\n"
                "请在 UAC 弹窗中选择「是」以管理员身份运行本程序。",
                file=sys.stderr,
            )
            sys.exit(1)
        sys.exit(0)  # 父进程让位给提权副本
    logger.debug("管理员权限检查通过（is_admin=%s，逃生阀=%s）",
                 is_admin(), no_elevate_requested())
