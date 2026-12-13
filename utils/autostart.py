"""开机自启（PRD application.autostart 落地实现，Phase 3）。

方案：Windows 当前用户注册表自启动项
    HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Run
- 仅写 HKCU（当前用户）：无需管理员权限，卸载应用时不留机器级残留；
- 注册值固定名 FancySS Controller，类型 REG_SZ，内容为启动命令
  （带引号的可执行路径，规避安装路径含空格的解析歧义）；
- PyInstaller 打包形态（sys.frozen）：直接注册 exe 完整路径；
  开发形态：注册 "<pythonw|python>" "<项目根>/main.py"（pythonw 优先，
  登录时无控制台窗口）；
- 开启时始终覆盖写 → 安装目录迁移 / 重装后，下次保存设置即自动修复路径；
- 非 Windows 平台（macOS 分发用）守卫：模块可正常导入、异常类型存在，
  enable 抛 AutostartError、disable 静默成功（幂等清理语义）、查询返回
  False——设置保存流程不被阻断，降级为提示文案（与 credentials.py 的
  DPAPI 平台守卫同模式，PyInstaller macOS 包可正常启动）。

config.yaml 的 application.autostart 仅保存用户偏好（UI 回显用），
实际生效与否以注册表 Run 项为唯一事实源（用户可能经系统设置 /
软件管家在外部禁用，启动时按注册表状态回显开关）。
"""

from __future__ import annotations

import sys
from pathlib import Path

from utils.logger import get_logger

logger = get_logger(__name__)

# 注册表 Run 键路径与值名（值名与 APP_NAME 保持一致）
RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_RUN_NAME = "FancySS Controller"


class AutostartError(Exception):
    """开机自启设置失败（面向用户的异常）。"""


if sys.platform == "win32":
    import winreg

    AUTOSTART_SUPPORTED = True
else:  # macOS / 其他平台：注册表机制不存在，模块照常导入（防止启动崩溃）
    AUTOSTART_SUPPORTED = False


# ---------------------------------------------------------------------------
# 启动命令构建（按运行形态）
# ---------------------------------------------------------------------------

def _startup_command() -> str:
    """构建注册表 Run 项的启动命令（带引号，防路径空格）。

    - 打包形态（sys.frozen，PyInstaller）：exe 自身完整路径；
    - 开发形态：pythonw（无控制台，优先）或 python 解释器 + main.py。
    """
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    # utils/autostart.py -> 上一级即项目根（与 utils/paths.py 同判定）
    root = Path(__file__).resolve().parents[1]
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    if pythonw.is_file():
        python = pythonw
    return f'"{python}" "{root / "main.py"}"'


# ---------------------------------------------------------------------------
# 注册表底层读写（单点封装，便于测试注入）
# ---------------------------------------------------------------------------

def _write_run_value(name: str, command: str) -> None:
    """写入（覆盖）Run 项值；失败抛 OSError。"""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command)


def _delete_run_value(name: str) -> None:
    """删除 Run 项值；失败抛 OSError。"""
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
    ) as key:
        winreg.DeleteValue(key, name)


def _read_run_value(name: str) -> str | None:
    """读取 Run 项值；不存在返回 None；其他读取失败降级为 None（只读探测不应抛错）。"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, name)
            return str(value)
    except FileNotFoundError:
        return None
    except OSError as exc:
        logger.warning("读取自启动注册表项失败（按未启用处理）：%s", exc)
        return None


# ---------------------------------------------------------------------------
# 上层 API（UI / 编排层调用）
# ---------------------------------------------------------------------------

def is_autostart_supported() -> bool:
    """当前平台是否支持注册表自启动（仅 Windows）。"""
    return AUTOSTART_SUPPORTED


def is_autostart_enabled() -> bool:
    """开机自启是否已注册（按 Run 项值名判定；永不抛错）。"""
    if not AUTOSTART_SUPPORTED:
        return False
    return _read_run_value(APP_RUN_NAME) is not None


def current_autostart_command() -> str | None:
    """当前注册表中的启动命令（诊断 / 日志用；未注册返回 None）。"""
    if not AUTOSTART_SUPPORTED:
        return None
    return _read_run_value(APP_RUN_NAME)


def enable_autostart() -> None:
    """注册开机自启（当前用户 Run 项，覆盖写以自动修复路径）。

    非 Windows 平台或注册表写入失败时抛 AutostartError。
    """
    if not AUTOSTART_SUPPORTED:
        raise AutostartError("当前平台暂不支持开机自启")
    command = _startup_command()
    try:
        _write_run_value(APP_RUN_NAME, command)
    except OSError as exc:
        raise AutostartError(f"注册表写入失败：{exc}") from exc
    logger.info("已注册开机自启（HKCU Run）：%s -> %s", APP_RUN_NAME, command)


def disable_autostart() -> None:
    """取消开机自启（删除 Run 项值；未注册时静默成功，幂等）。

    非 Windows 平台直接静默返回（无注册项可清理，不阻断保存流程）；
    值不存在视为已关闭；仅注册表访问异常向上抛 AutostartError。
    """
    if not AUTOSTART_SUPPORTED:
        return
    try:
        _delete_run_value(APP_RUN_NAME)
    except FileNotFoundError:
        return  # 本就未注册（或已被外部清理），幂等成功
    except OSError as exc:
        raise AutostartError(f"注册表删除失败：{exc}") from exc
    logger.info("已取消开机自启（HKCU Run）：%s", APP_RUN_NAME)
