"""路径工具：统一解析项目根目录、配置文件与日志目录。

支持两种运行形态：
- 开发模式：以源码目录为根（main.py 所在目录）。
- 打包模式（PyInstaller）：以可执行文件所在目录为根，
  使 config.yaml / logs/ 与 exe 分离（对应 PRD 4.4 发布结构）。
"""

from __future__ import annotations

import sys
from pathlib import Path

CONFIG_FILE_NAME = "config.yaml"
CREDENTIALS_FILE_NAME = "credentials.dat"
LOG_DIR_NAME = "logs"


def project_root() -> Path:
    """返回应用根目录（源码根或打包后的 exe 目录）。"""
    if getattr(sys, "frozen", False):  # PyInstaller 打包形态
        return Path(sys.executable).resolve().parent
    # utils/paths.py -> 上一级即项目根
    return Path(__file__).resolve().parents[1]


def config_path() -> Path:
    return project_root() / CONFIG_FILE_NAME


def credentials_path() -> Path:
    """SSH 密码加密凭据文件（Windows DPAPI；仅用户开启「记住密码」时存在）。"""
    return project_root() / CREDENTIALS_FILE_NAME


def log_dir() -> Path:
    return project_root() / LOG_DIR_NAME


def ensure_log_dir() -> Path:
    path = log_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path
