"""通用后台任务 Worker（PRD 架构约束 4：所有耗时操作均在后台线程执行）。

用法：
    worker = TaskWorker("环境检测", service.detect_environment)
    worker.succeeded.connect(...)   # 携带返回值
    worker.failed.connect(...)      # 携带 (错误标题, 用户可读消息)
    worker.start()

Worker 生命周期由 MainWindow 通过 _workers 集合托管，防止被 GC 提前回收。
"""

from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QThread, Signal

from utils.logger import get_logger

logger = get_logger(__name__)


class TaskWorker(QThread):
    """在线程中执行一个无参可调用对象，通过信号回传结果或异常。"""

    succeeded = Signal(object)      # 任务返回值
    failed = Signal(str, str)       # (错误类型标题, 面向用户的消息)
    finished_task = Signal(str)     # 任务名（无论成败）

    def __init__(self, name: str, fn: Callable[[], Any], parent=None) -> None:
        super().__init__(parent)
        self._name = name
        self._fn = fn

    def run(self) -> None:  # noqa: D102（QThread 线程体）
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001 —— 后台任务需兜底一切异常
            detail = "".join(traceback.format_exception_only(type(exc), exc)).strip()
            logger.error("[%s] 后台任务失败：%s\n%s", self._name, exc, traceback.format_exc())
            self.failed.emit(type(exc).__name__, f"{exc}" or detail)
        else:
            logger.debug("[%s] 后台任务完成", self._name)
            self.succeeded.emit(result)
        finally:
            self.finished_task.emit(self._name)
