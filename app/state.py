"""应用共享状态（UI 各页面与主窗口之间的单一事实来源）。

连接状态定义遵循 PRD 2.3.4：DISCONNECTED / CONNECTING / CONNECTED / FAILED / TIMEOUT。
所有远程操作的结果都以路由器真实状态为准写入此处，UI 通过 Qt 信号感知变化。
"""

from __future__ import annotations

from enum import Enum

from PySide6.QtCore import QObject, Signal

from app.config import AppConfig
from core.fancyss_adapter import FancyssEnv
from models.node import ProxyState


class ConnectionState(Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    FAILED = "failed"
    TIMEOUT = "timeout"


class AppState(QObject):
    """全局状态中心：连接状态、环境检测结果、节点概览、最近同步时间。"""

    connectionStateChanged = Signal(object)   # ConnectionState
    envChanged = Signal(object)               # FancyssEnv | None
    overviewChanged = Signal()                 # 节点数/当前节点/代理状态等
    lastErrorChanged = Signal(str)

    def __init__(self, config: AppConfig, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self._connection_state = ConnectionState.DISCONNECTED
        self._handshake_ms: int | None = None
        self._env: FancyssEnv | None = None

        # 节点概览（Phase 1 为只读概要；Phase 2 接入完整节点管理）
        self._node_count: int | None = None
        self._current_node_id: str = ""
        self._current_node_name: str = ""
        self._current_node_protocol: str = ""

        self._proxy_state: ProxyState | None = None
        self._enable_switch: bool | None = None
        self._last_sync: str = ""
        self._last_error: str = ""

        self._ssh_executable_display: str = ""

    # ------------------------------------------------------------------ 连接
    @property
    def connection_state(self) -> ConnectionState:
        return self._connection_state

    def set_connection_state(self, state: ConnectionState, handshake_ms: int | None = None) -> None:
        changed = state != self._connection_state
        self._connection_state = state
        if handshake_ms is not None:
            self._handshake_ms = handshake_ms
        elif state not in (ConnectionState.CONNECTED, ConnectionState.CONNECTING):
            self._handshake_ms = None
        if changed or handshake_ms is not None:
            self.connectionStateChanged.emit(state)

    @property
    def connected(self) -> bool:
        return self._connection_state == ConnectionState.CONNECTED

    @property
    def handshake_ms(self) -> int | None:
        return self._handshake_ms

    @property
    def ssh_display(self) -> str:
        router = self.config.router
        return f"{router.username}@{router.host}:{router.port}"

    @property
    def ssh_executable_display(self) -> str:
        return self._ssh_executable_display

    def set_ssh_executable_display(self, value: str) -> None:
        self._ssh_executable_display = value

    # ------------------------------------------------------------------ 环境
    @property
    def env(self) -> FancyssEnv | None:
        return self._env

    def set_env(self, env: FancyssEnv | None) -> None:
        self._env = env
        self.envChanged.emit(env)

    # ------------------------------------------------------------------ 概览
    def set_overview(
        self,
        node_count: int | None,
        current_node_id: str = "",
        current_node_name: str = "",
        current_node_protocol: str = "",
        proxy_state: ProxyState | None = None,
        enable_switch: bool | None = None,
    ) -> None:
        self._node_count = node_count
        self._current_node_id = current_node_id
        self._current_node_name = current_node_name
        self._current_node_protocol = current_node_protocol
        self._proxy_state = proxy_state
        self._enable_switch = enable_switch
        self.overviewChanged.emit()

    @property
    def node_count(self) -> int | None:
        return self._node_count

    @property
    def current_node_id(self) -> str:
        return self._current_node_id

    @property
    def current_node_name(self) -> str:
        return self._current_node_name

    @property
    def current_node_protocol(self) -> str:
        return self._current_node_protocol

    @property
    def proxy_state(self) -> ProxyState | None:
        return self._proxy_state

    @property
    def enable_switch(self) -> bool | None:
        return self._enable_switch

    def set_proxy_state(self, proxy_state: ProxyState | None, enable_switch: bool | None = None) -> None:
        self._proxy_state = proxy_state
        if enable_switch is not None:
            self._enable_switch = enable_switch
        self.overviewChanged.emit()

    # ------------------------------------------------------------------ 其它
    @property
    def last_sync(self) -> str:
        return self._last_sync

    def set_last_sync(self, value: str) -> None:
        self._last_sync = value
        self.overviewChanged.emit()

    @property
    def last_error(self) -> str:
        return self._last_error

    def set_last_error(self, value: str) -> None:
        self._last_error = value
        self.lastErrorChanged.emit(value)
