"""日志系统：控制台 + 滚动文件双通道（PRD 3.5.3）。

- 文件：logs/fancyss-controller.log，UTF-8，按大小滚动。
- 不记录任何密码、私钥等认证材料（本项目本身不持有凭据）。
- level / max_size_mb / backup_count 由 config.yaml 的 logging 段提供。
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from utils.paths import ensure_log_dir

LOG_FILE_NAME = "fancyss-controller.log"
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_configured = False


def setup_logging(level: str = "INFO", max_size_mb: int = 10, backup_count: int = 5) -> None:
    """初始化全局日志。可重复调用（重载配置后调整级别）。"""
    global _configured

    root = logging.getLogger()
    log_dir = ensure_log_dir()
    file_path = log_dir / LOG_FILE_NAME

    if not _configured:
        root.setLevel(logging.DEBUG)
        formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

        file_handler = RotatingFileHandler(
            file_path,
            maxBytes=max(1, max_size_mb) * 1024 * 1024,
            backupCount=max(0, backup_count),
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)

        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(formatter)
        root.addHandler(console)
        _configured = True
    else:
        # 已初始化：仅按新配置调整滚动参数
        for handler in root.handlers:
            if isinstance(handler, RotatingFileHandler):
                handler.maxBytes = max(1, max_size_mb) * 1024 * 1024
                handler.backupCount = max(0, backup_count)

    resolved = _resolve_level(level)
    for handler in root.handlers:
        handler.setLevel(resolved)


def _resolve_level(level: str) -> int:
    mapping = {
        "DEBUG": logging.DEBUG,
        "INFO": logging.INFO,
        "WARNING": logging.WARNING,
        "WARN": logging.WARNING,
        "ERROR": logging.ERROR,
        "CRITICAL": logging.CRITICAL,
    }
    return mapping.get(str(level).strip().upper(), logging.INFO)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
