"""主窗口：左侧导航 + 页面栈 + 全局状态栏 + 启动流程编排（PRD 2.6）。

启动流程（对应 PRD 2.6 应用启动）：
加载配置 → 连接探测（密钥/密码通道）→ FancySS 环境检测 → 仪表盘数据读取 → 展示。
全部远程操作在 TaskWorker 后台线程执行，UI 永不阻塞（架构约束 4/5）。
同类操作互斥：同一时间只允许一个远程任务（PRD 3.4.7 思想推广到全部操作，
代理启停/重启期间禁用开关与按钮，防止重复提交，PRD 3.2.3）。

页面（2026-11-30 决策）：仪表盘（默认，代理开关所在页）/ 节点管理 / 设置。

密码会话管理（AC014 修订版）：密码认证时密码保留在 MainWindow 会话内存
（self._session_password）并注入 service.set_password()；用户开启「记住密码」
时，密码经 Windows DPAPI 加密保存于 credentials.dat（仅当前 Windows 账户
可解密），启动时自动加载；未开启时密码仅会话内存，不写入任何文件。
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.config import AppConfig, save_config, update_theme_in_file
from app.state import AppState, ConnectionState
from core.fancyss_adapter import SpeedTestSnapshot
from models.node import ProxyState
from services.connection_service import ConnectionService
from ui import icons
from ui.components.nav_sidebar import NavSidebar
from ui.components.widgets import ConfirmDialog, Dot, Toast
from ui.pages.dashboard_page import DashboardPage
from ui.pages.nodes_page import NodesPage
from ui.pages.settings_page import SettingsPage
from ui.theme import T, get_theme_controller
from utils.autostart import (
    AutostartError,
    disable_autostart,
    enable_autostart,
    is_autostart_enabled,
)
from utils.credentials import (
    CredentialError,
    clear_stored_password,
    load_stored_password,
    save_stored_password,
    stored_password_exists,
)
from utils.logger import get_logger
from utils.paths import config_path, credentials_path
from workers.task_worker import TaskWorker

logger = get_logger(__name__)


class MainWindow(QMainWindow):
    """FancySS Controller 主窗口。"""

    def __init__(
        self,
        state: AppState,
        service: ConnectionService,
        first_run_note: str | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.state = state
        self.service = service
        self._first_run_note = first_run_note  # 首运行备注（并入引导卡，不再弹 Toast）
        self._workers: set[TaskWorker] = set()
        self._remote_busy = False
        self._entry_sync_enabled = True  # 进入仪表盘/节点管理时自动同步（截图模式关闭）
        self._session_password = ""      # 密码认证会话内存（AC014 修订版：未见住时仅内存）
        self._last_dashboard = None      # 最近一次仪表盘数据（供操作后局部更新）
        self._test_after_startup = False # 保存后自动测试：重连序列在跑时挂起，结束后补测
        # --- 批量测速轮询（Phase 2）
        self._speed_test_running = False
        self._poll_in_flight = False
        self._poll_failures = 0
        self._missing_progress_polls = 0
        # --- 日志流式轮询
        self._log_poll_in_flight = False

        self.setWindowTitle("FancySS Controller")
        self.setWindowIcon(icons.app_icon())
        self.resize(1280, 860)
        self.setMinimumSize(960, 640)

        central = QWidget()
        central.setObjectName("ContentRoot")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---------------- 左侧导航 + 右侧内容
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self.sidebar = NavSidebar()
        self.sidebar.navSelected.connect(self._on_nav_selected)
        body.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        self.dashboard_page = DashboardPage()
        self.nodes_page = NodesPage()
        self.settings_page = SettingsPage()
        self.stack.addWidget(self.dashboard_page)
        self.stack.addWidget(self.nodes_page)
        self.stack.addWidget(self.settings_page)
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)

        # ---------------- 底部状态栏（跨整窗）
        root.addWidget(self._build_status_bar(), 0)

        self.sidebar.select("dashboard")

        # ---------------- 信号接线
        self.dashboard_page.syncRequested.connect(self._on_refresh)
        self.dashboard_page.restartRequested.connect(self._on_restart_service)
        self.dashboard_page.proxyToggleRequested.connect(self._on_proxy_toggle)
        self.dashboard_page.switchNodeRequested.connect(lambda: self.sidebar.select("nodes"))
        self.dashboard_page.guideGotoSettings.connect(
            lambda: self.sidebar.select("settings")
        )
        self.nodes_page.refreshRequested.connect(self._on_refresh)
        self.nodes_page.batchTestRequested.connect(self._on_start_speed_test)
        self.nodes_page.cancelTestRequested.connect(self._on_cancel_speed_test)
        self.nodes_page.switchRequested.connect(self._on_switch_node)
        self.nodes_page.messageRequested.connect(self._on_page_message)
        self.settings_page.testRequested.connect(self._on_test_connection)
        self.settings_page.saveRequested.connect(self._on_save_settings)
        self.settings_page.themeChanged.connect(self._on_theme_changed)
        self.settings_page.authMethodChanged.connect(self._on_auth_method_changed)
        # 主题切换：ThemeController（浅色/深色/跟随系统）重放各页内联样式
        get_theme_controller(QApplication.instance()).theme_changed.connect(
            self._on_theme_applied
        )
        self.state.connectionStateChanged.connect(lambda _s: self._sync_all())
        self.state.envChanged.connect(lambda _e: self._sync_all())
        self.state.overviewChanged.connect(self._sync_all)

        self.settings_page.load_from_config(self.state.config)
        # --- 开机自启回显：以注册表 Run 项实际状态为准（用户可能经系统设置 /
        #     软件管家在外部禁用；注册表是唯一事实源，config 仅存偏好）
        registered = is_autostart_enabled()
        if registered != self.state.config.application.autostart:
            logger.info(
                "开机自启：注册表实际状态(%s)与配置偏好(%s)不一致，界面按注册表显示",
                registered,
                self.state.config.application.autostart,
            )
        self.settings_page.autostart_toggle.set_checked(registered, emit=False)
        # --- 实时自动保存（2026-12-12 需求：删除「应用更改」按钮后，
        #     所有选项修改即写回 config.yaml；接线须在 load_from_config 之后，
        #     避免回填触发保存）
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.timeout.connect(self._flush_pending_autosave)
        self._autosave_retries = 0
        self.settings_page.host_input.textChanged.connect(self._schedule_autosave)
        self.settings_page.port_input.textChanged.connect(self._schedule_autosave)
        self.settings_page.username_input.textChanged.connect(self._schedule_autosave)
        for row in (self.settings_page.auth_password_row, self.settings_page.auth_key_row):
            row.selected.connect(self._autosave_now)
        self.settings_page.remember_toggle.toggled.connect(self._autosave_now)
        self.settings_page.refresh_interval_select.currentTextChanged.connect(self._autosave_now)
        self.settings_page.autostart_toggle.toggled.connect(self._autosave_now)
        # --- 密码持久化（PRD AC014 修订版：开启「记住密码」时经 DPAPI 加密加载）
        self._load_stored_password()
        # --- 首次使用引导卡初始态（配置不完整即显示）
        self._update_guide()

        # ---------------- 定时刷新（仪表盘只读数据）
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self._on_auto_refresh)
        self._apply_refresh_interval(self.state.config.application.refresh_interval)

        # ---------------- 批量测速轮询定时器
        self._speed_poll_timer = QTimer(self)
        self._speed_poll_timer.setSingleShot(True)
        self._speed_poll_timer.timeout.connect(self._poll_speed_test)

        # ---------------- 日志流式轮询定时器（只读 tail，与状态变更命令并发安全）
        self._log_poll_timer = QTimer(self)
        self._log_poll_timer.setSingleShot(True)
        self._log_poll_timer.timeout.connect(self._poll_log)

        # ---------------- 启动
        QTimer.singleShot(120, self.start_startup_sequence)

    # ======================================================================
    # 状态栏
    # ======================================================================
    def _build_status_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("StatusBar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        bar.setFixedHeight(32)
        self._status_bar_widget = bar
        self._apply_status_bar_style()
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(8)

        self.status_dot = Dot(T["outline_variant"], 8)
        self.status_ssh_label = QLabel("SSH: 未连接")
        self.status_ping_label = QLabel("")
        self.status_center_label = QLabel("")
        self.status_sync_label = QLabel("")

        for label in (
            self.status_ssh_label,
            self.status_ping_label,
            self.status_center_label,
            self.status_sync_label,
        ):
            label.setStyleSheet(
                f"font-family:{T['mono_stack']}; font-size:11px; font-weight:500;"
                f"color:{T['on_surface_variant']}; background:transparent;"
            )
        first_sep = QLabel("|")
        first_sep.setStyleSheet(
            f"color:{T['outline_variant']}; font-family:{T['mono_stack']}; font-size:11px;"
            f"background:transparent;"
        )
        layout.addWidget(self.status_dot)
        layout.addWidget(self.status_ssh_label)
        layout.addWidget(first_sep)
        layout.addWidget(self.status_ping_label)
        layout.addStretch(1)
        layout.addWidget(self.status_center_label)
        layout.addStretch(1)
        layout.addWidget(self.status_sync_label)
        return bar

    def _apply_status_bar_style(self) -> None:
        """状态栏底色/边框（主题切换时重放）。"""
        bar = getattr(self, "_status_bar_widget", None)
        if bar is None:
            return
        bar.setStyleSheet(
            f"QWidget#StatusBar {{ background:{T['surface_container_lowest']};"
            f" border-top:1px solid {T['card_border']}; }}"
        )

    @staticmethod
    def _ssh_channel_label(executable: str) -> str:
        """把探测到的可执行文件路径归一为界面展示用的通道名称（不显示平台路径）。"""
        return executable if "paramiko" in executable else "OpenSSH"

    def _sync_status_bar(self) -> None:
        state = self.state
        connection = state.connection_state
        if connection == ConnectionState.CONNECTED:
            self.status_dot.set_color(T["secondary"])
            channel = state.ssh_executable_display or "OpenSSH"
            self.status_ssh_label.setText(f"SSH: {state.ssh_display} ({channel})")
            self.status_ssh_label.setStyleSheet(
                f"font-family:{T['mono_stack']}; font-size:11px; font-weight:600;"
                f"color:{T['on_surface']}; background:transparent;"
            )
            ping = state.handshake_ms
            self.status_ping_label.setText(f"握手: {ping}ms" if ping is not None else "握手: —")
            self.status_ping_label.setStyleSheet(
                f"font-family:{T['mono_stack']}; font-size:11px; font-weight:600;"
                f"color:{T['secondary']}; background:transparent;"
            )
        elif connection == ConnectionState.CONNECTING:
            self.status_dot.set_color(T["warning_deep"])
            self.status_ssh_label.setText(f"SSH: 正在连接 {state.ssh_display} …")
            self.status_ping_label.setText("")
        else:
            color = T["tertiary_container"] if connection in (
                ConnectionState.FAILED, ConnectionState.TIMEOUT,
            ) else T["outline_variant"]
            self.status_dot.set_color(color)
            if connection == ConnectionState.TIMEOUT:
                text = "SSH: 连接超时"
            elif connection == ConnectionState.FAILED:
                text = "SSH: 连接失败"
            else:
                text = "SSH: 未连接"
            self.status_ssh_label.setText(text)
            self.status_ping_label.setText("")

        env = state.env
        if env is not None and env.version:
            version_text = f"FancySS: v{env.version}"
            if env.schema:
                version_text += f" · schema {env.schema}"
        else:
            version_text = "FancySS: 未检测"
        proxy = state.proxy_state
        if proxy == ProxyState.RUNNING:
            proxy_text, proxy_color = "运行中", T["secondary"]
        elif proxy == ProxyState.STOPPED:
            proxy_text, proxy_color = "已停止", T["tertiary_container"]
        else:
            proxy_text, proxy_color = "状态未知", T["on_surface_variant"]
        self.status_center_label.setText(f"{version_text} | 代理服务: {proxy_text}")
        self.status_center_label.setStyleSheet(
            f"font-family:{T['mono_stack']}; font-size:11px; font-weight:500;"
            f"color:{proxy_color}; background:transparent;"
        )

        interval = self.state.config.application.refresh_interval
        sync = state.last_sync
        self.status_sync_label.setText(
            f"已同步: {sync or '—'}" + (f" | 刷新间隔: {interval}秒" if interval else "")
        )

    # ======================================================================
    # 全局状态 → 页面同步
    # ======================================================================
    def _sync_all(self) -> None:
        if not self.state.connected:
            self._log_poll_timer.stop()  # 连接断开：日志轮询停摆
        self.nodes_page.update_from_state(self.state)
        self.dashboard_page.set_connected(self.state.connected, self.state.config.router.host)
        self._sync_settings_page()
        self._sync_status_bar()
        self._sync_nav_connectivity()
        self._update_guide()

    def _sync_nav_connectivity(self) -> None:
        """侧边栏插件运行状态卡：随「同步状态」刷新（最近一次仪表盘数据的探测）。"""
        dashboard = self._last_dashboard
        self.sidebar.set_connectivity(dashboard.probe if dashboard is not None else None)

    def _sync_settings_page(self) -> None:
        state = self.state
        proxy = state.proxy_state
        if proxy == ProxyState.RUNNING:
            self.settings_page.set_service_pill("代理服务: 运行中", T["secondary"])
        elif proxy == ProxyState.STOPPED:
            self.settings_page.set_service_pill("代理服务: 已停止", T["tertiary_container"])
        elif state.connected:
            self.settings_page.set_service_pill("代理服务: 状态未知", T["outline_variant"])
        else:
            self.settings_page.set_service_pill("路由器未连接", T["outline_variant"])

    # ======================================================================
    # 后台任务基础设施
    # ======================================================================
    def _run_task(self, name: str, fn, on_success=None, on_error=None) -> None:
        worker = TaskWorker(name, fn)
        self._workers.add(worker)
        worker.succeeded.connect(
            lambda result, w=worker, cb=on_success: self._task_ok(w, cb, result)
        )
        worker.failed.connect(
            lambda title, msg, w=worker, cb=on_error: self._task_failed(w, cb, title, msg)
        )
        worker.finished_task.connect(lambda _n, w=worker: self._finish_worker(w))
        worker.start()

    def _task_ok(self, worker: TaskWorker, callback, result) -> None:
        if callback is not None:
            callback(result)

    def _task_failed(self, worker: TaskWorker, callback, title: str, message: str) -> None:
        if callback is not None:
            callback(title, message)

    def _finish_worker(self, worker: TaskWorker) -> None:
        self._workers.discard(worker)
        worker.finished.connect(worker.deleteLater)

    # ======================================================================
    # 启动序列（PRD 2.6）
    # ======================================================================
    def start_startup_sequence(self) -> None:
        if self._remote_busy:
            return
        self._remote_busy = True
        self.state.set_connection_state(ConnectionState.CONNECTING)
        self._sync_status_bar()
        self._run_task(
            "启动序列",
            self.service.startup_sequence,
            on_success=self._on_startup_ok,
            on_error=self._on_startup_error,
        )

    def _on_startup_ok(self, result) -> None:
        self._remote_busy = False
        if self._test_after_startup:
            # 保存触发的重连结束：补上那一次自动 SSH 测试（凭证配置卡左下回显）
            self._test_after_startup = False
            QTimer.singleShot(0, lambda: self._on_test_connection(quiet=True))
        probe, env, dashboard = result
        channel = self._ssh_channel_label(probe.ssh_executable)
        self.state.set_ssh_executable_display(channel)
        self.state.set_connection_state(ConnectionState.CONNECTED, handshake_ms=probe.handshake_ms)
        self.state.set_env(env)
        if dashboard is not None:
            self._last_dashboard = dashboard
            self.state.set_overview(
                node_count=dashboard.overview.node_count,
                current_node_id=dashboard.overview.current_node_id,
                current_node_name=dashboard.overview.current_node_name,
                current_node_protocol=dashboard.overview.current_node_protocol,
                proxy_state=dashboard.status.proxy_state,
                enable_switch=dashboard.status.enable_switch,
            )
            self.state.set_last_sync(datetime.now().strftime("%H:%M:%S"))
            if dashboard.node_view is not None:
                self.nodes_page.set_nodes(dashboard.node_view)
            self.dashboard_page.update_data(
                dashboard, env, self.state.last_sync, host=self.state.config.router.host
            )
        else:
            self.state.set_overview(node_count=None)
        self.nodes_page.set_busy(False)
        self._sync_all()
        if dashboard is not None:
            self._start_log_streaming()
        if not env.supported:
            Toast(
                f"FancySS 环境检测未通过：{env.error or '版本不兼容'}。"
                "已禁用远程操作，可在设置页检查连接。",
                "warning",
                self,
            )
        else:
            Toast(
                f"已连接 {self.state.ssh_display}（握手 {probe.handshake_ms}ms）· "
                f"FancySS v{env.version}",
                "success",
                self,
            )
        logger.info("启动序列完成：连接=OK 环境=%s", env.version or "不可用")

    def _on_startup_error(self, title: str, message: str) -> None:
        self._remote_busy = False
        if self._test_after_startup:
            # 重连失败也补测：失败原因同样回显到凭证配置卡左下
            self._test_after_startup = False
            QTimer.singleShot(0, lambda: self._on_test_connection(quiet=True))
        self.nodes_page.set_busy(False)
        lowered = message.lower()
        if "timeout" in lowered or "超时" in message:
            connection = ConnectionState.TIMEOUT
        else:
            connection = ConnectionState.FAILED
        if "密码" in message:
            # 密码认证但未输入密码：引导到设置页
            self.state.set_last_error(message)
            self.state.set_connection_state(connection)
            self.state.set_env(None)
            self._sync_all()
            Toast(f"{self._friendly_error(message)}（可在设置页输入）", "warning", self)
            logger.warning("启动序列失败（%s）：%s", title, message.splitlines()[0] if message else title)
            return
        self.state.set_last_error(message)
        self.state.set_connection_state(connection)
        self.state.set_env(None)
        self._sync_all()
        Toast(self._friendly_error(message), "error", self)
        logger.warning("启动序列失败（%s）：%s", title, message.splitlines()[0] if message else title)

    @staticmethod
    def _friendly_error(message: str) -> str:
        first_line = message.splitlines()[0] if message else "未知错误"
        return first_line if len(first_line) <= 160 else first_line[:159] + "…"

    # ======================================================================
    # 手动刷新 / 定时刷新（只读仪表盘数据，节点页共用）
    # ======================================================================
    def _on_refresh(self) -> None:
        if not self.state.connected:
            Toast("尚未连接路由器，无法刷新。", "warning", self)
            return
        if self._remote_busy:
            Toast("已有远程操作进行中，请稍候。", "warning", self)
            return
        self._remote_busy = True
        self.nodes_page.set_busy(True, "刷新中…")
        self.dashboard_page.set_busy(True, "正在同步状态…")
        self._run_task(
            "刷新状态",
            self.service.refresh_dashboard,
            on_success=self._on_dashboard_ok,
            on_error=self._on_dashboard_error,
        )

    def _on_auto_refresh(self) -> None:
        if (
            self.state.connected
            and not self._remote_busy
            and not self._speed_test_running
            and self.stack.currentWidget() is self.dashboard_page
        ):
            self._on_refresh()

    def _on_dashboard_ok(self, dashboard) -> None:
        self._remote_busy = False
        self._last_dashboard = dashboard
        self.dashboard_page.set_busy(False)
        self.nodes_page.set_busy(False)
        self.state.set_overview(
            node_count=dashboard.overview.node_count,
            current_node_id=dashboard.overview.current_node_id,
            current_node_name=dashboard.overview.current_node_name,
            current_node_protocol=dashboard.overview.current_node_protocol,
            proxy_state=dashboard.status.proxy_state,
            enable_switch=dashboard.status.enable_switch,
        )
        self.state.set_last_sync(datetime.now().strftime("%H:%M:%S"))
        if dashboard.node_view is not None:
            self.nodes_page.set_nodes(dashboard.node_view)
        self.dashboard_page.update_data(
            dashboard, self.state.env, self.state.last_sync, host=self.state.config.router.host
        )
        self._sync_all()

    def _on_dashboard_error(self, title: str, message: str) -> None:
        self._remote_busy = False
        self.dashboard_page.set_busy(False)
        self.nodes_page.set_busy(False)
        self.nodes_page.mark_stale()
        if "超时" in message or "timeout" in message.lower():
            self.state.set_connection_state(ConnectionState.TIMEOUT)
        else:
            self.state.set_connection_state(ConnectionState.FAILED)
        self.state.set_last_error(message)
        self._sync_all()
        Toast(f"刷新失败：{self._friendly_error(message)}", "error", self)

    def _apply_refresh_interval(self, seconds: int) -> None:
        if seconds > 0:
            self._refresh_timer.start(seconds * 1000)
        else:
            self._refresh_timer.stop()

    # ======================================================================
    # 日志流式轮询（只读 tail；开关代理/重启后立即拉取，其余按固定间隔）
    # ======================================================================
    _LOG_POLL_MS = 3000

    def _start_log_streaming(self) -> None:
        """启动日志流式轮询（连接成功且仪表盘可见时）。

        构造期 sidebar.select 先于定时器创建，此处防御性判空。
        """
        timer = getattr(self, "_log_poll_timer", None)
        if timer is not None:
            timer.start(1500)  # 连接后首次拉取稍快

    def _poll_log(self) -> None:
        """定时拉取 fancyss 日志尾部增量；失败静默（日志为增强信息）。"""
        env = self.state.env
        if (
            not self.state.connected
            or self.stack.currentWidget() is not self.dashboard_page
            or self._log_poll_in_flight
            or env is None
            or not env.supported
        ):
            return  # 环境不可用：读取必失败，停摆避免静默重试风暴
        self._log_poll_in_flight = True
        self._run_task(
            "读取运行日志",
            self.service.read_fancyss_log,
            on_success=self._on_log_poll_ok,
            on_error=self._on_log_poll_error,
        )

    def _on_log_poll_ok(self, text: str) -> None:
        self._log_poll_in_flight = False
        self.dashboard_page.append_log_text(text)
        self._log_poll_timer.start(self._LOG_POLL_MS)

    def _on_log_poll_error(self, title: str, message: str) -> None:
        self._log_poll_in_flight = False
        logger.debug("日志轮询失败（%s）：%s", title, message)
        # 断开/环境变化时由 _sync_all 等守卫停摆，避免风暴式重试
        if self.state.connected:
            self._log_poll_timer.start(self._LOG_POLL_MS)

    # ======================================================================
    # 代理开关 / 重启插件（PRD 3.2.3：操作期间禁用控件，以复核结果为准）
    # ======================================================================
    def _on_proxy_toggle(self, checked: bool) -> None:
        if self._speed_test_running:
            Toast("批量测速进行中，请完成后再操作代理开关。", "warning", self)
            self.dashboard_page.proxy_switch.set_checked(not checked, emit=False)
            return
        if not self.state.connected:
            Toast("尚未连接路由器，无法操作代理开关。", "warning", self)
            self.dashboard_page.proxy_switch.set_checked(not checked, emit=False)
            return
        if self._remote_busy:
            Toast("已有远程操作进行中，请稍候。", "warning", self)
            self.dashboard_page.proxy_switch.set_checked(not checked, emit=False)
            return
        action = "开启" if checked else "停止"
        self._remote_busy = True
        self.dashboard_page.set_busy(True, f"正在{action}代理…")
        fn = self.service.adapter.start_proxy if checked else self.service.adapter.stop_proxy
        self._run_task(
            f"代理{action}",
            fn,
            on_success=lambda status, c=checked: self._on_proxy_ok(status, c),
            on_error=lambda title, msg, c=checked: self._on_proxy_error(title, msg, c),
        )

    def _on_proxy_ok(self, status, checked: bool) -> None:
        self._remote_busy = False
        self.dashboard_page.set_busy(False)
        running = status.proxy_state == ProxyState.RUNNING
        self.state.set_proxy_state(status.proxy_state, status.enable_switch)
        if self._last_dashboard is not None:
            self._last_dashboard.status = status
            self._last_dashboard.probe = None  # 代理状态已变，探测结果待下次同步
            self.dashboard_page.update_data(
                self._last_dashboard, self.state.env, self.state.last_sync
            )
            self._sync_nav_connectivity()
        # 核心修复：开关代理后日志不再等下次同步——立即拉取一次增量
        self._poll_log()
        action = "已开启" if running else "已停止"
        Toast(f"代理服务{action}并复核通过（PID {status.xray_pid or '—'}）", "success", self)
        logger.info("代理开关操作完成：%s（复核 %s）", action, status.proxy_state.value)

    def _on_proxy_error(self, title: str, message: str, checked: bool) -> None:
        self._remote_busy = False
        self.dashboard_page.set_busy(False)
        Toast(f"代理操作失败：{self._friendly_error(message)}", "error", self)
        logger.warning("代理开关失败（%s）：%s", title, message.splitlines()[0] if message else title)
        # 失败后不盲目重试：以路由器实际状态为准恢复 UI（PRD 3.6）
        self._on_refresh()

    def _on_restart_service(self) -> None:
        if self._speed_test_running:
            Toast("批量测速进行中，请完成后再重启插件。", "warning", self)
            return
        if not self.state.connected:
            Toast("尚未连接路由器，无法重启插件。", "warning", self)
            return
        if self._remote_busy:
            Toast("已有远程操作进行中，请稍候。", "warning", self)
            return
        # 重启期间代理会短暂中断：先弹窗确认再执行（PRD 3.2.3）
        dialog = ConfirmDialog(
            "重启插件",
            "确认现在重启 FancySS 插件？重启过程约 15~25 秒，期间代理会短暂中断。",
            confirm_text="重启插件",
            icon_name="restart",
            parent=self,
        )
        if not dialog.exec():
            return
        self._remote_busy = True
        self.dashboard_page.set_busy(True, "正在重启插件…（约 15~25 秒，期间代理短暂中断）")
        Toast("正在重启插件，约 15~25 秒，期间代理短暂中断…", "info", self)
        self._run_task(
            "重启插件",
            self.service.adapter.restart_proxy,
            on_success=self._on_restart_ok,
            on_error=self._on_restart_error,
        )

    def _on_restart_ok(self, status) -> None:
        self._remote_busy = False
        self.dashboard_page.set_busy(False)
        self.state.set_proxy_state(status.proxy_state, status.enable_switch)
        if self._last_dashboard is not None:
            self._last_dashboard.status = status
            self._last_dashboard.probe = None  # 服务刚重启，探测结果待下次同步
            self.dashboard_page.update_data(
                self._last_dashboard, self.state.env, self.state.last_sync
            )
            self._sync_nav_connectivity()
        # 重启过程 15~25 秒：日志立即拉取一次，随后流式轮询持续展示
        self._poll_log()
        Toast(f"代理服务已重启并复核通过（PID {status.xray_pid or '—'}）", "success", self)
        logger.info("代理服务重启完成（PID %s）", status.xray_pid)

    def _on_restart_error(self, title: str, message: str) -> None:
        self._remote_busy = False
        self.dashboard_page.set_busy(False)
        Toast(f"重启失败：{self._friendly_error(message)}", "error", self)
        logger.warning("重启服务失败（%s）：%s", title, message.splitlines()[0] if message else title)
        self._on_refresh()

    # ======================================================================
    # 节点切换（PRD 3.3.3 / 3.6：操作互斥、以实际状态为准、失败后复核）
    # ======================================================================
    def _on_switch_node(self, node_id: str) -> None:
        if not self.state.connected:
            Toast("尚未连接路由器，无法切换节点。", "warning", self)
            return
        if self._remote_busy:
            Toast("已有远程操作进行中，请稍候。", "warning", self)
            return
        if self._speed_test_running:
            Toast("批量测速进行中，请等待完成后再切换节点。", "warning", self)
            return
        self._remote_busy = True
        self.nodes_page.set_busy(True)
        self.nodes_page.set_switching(node_id)
        self._run_task(
            f"切换节点 {node_id}",
            lambda: self.service.switch_node(node_id),
            on_success=self._on_switch_ok,
            on_error=self._on_switch_error,
        )

    def _on_switch_ok(self, result) -> None:
        self._remote_busy = False
        self.nodes_page.set_switching("")
        self.nodes_page.set_busy(False)
        if not result.success:
            # 预检拒绝（节点不存在 / 引用更新失败等）：错误提示 + 刷新实际状态
            # （hy2 速度缺失已由适配层静默补默认值，无需用户介入）
            first_line = (result.message or "未知错误").splitlines()[0]
            Toast(f"节点切换失败：{first_line}", "error", self)
            logger.warning("节点切换被拒绝：%s", result.message)
            self._on_refresh()
            return
        self.nodes_page.update_current_node(result.new_current_id)
        Toast(result.message, "success", self)
        logger.info(
            "节点切换完成：%s（当前 ID %s，回滚=%s）",
            result.message, result.new_current_id, result.rolled_back,
        )
        # 以路由器实际状态刷新仪表盘与节点数据（切换期间代理短暂中断）
        self._on_refresh()

    def _on_switch_error(self, title: str, message: str) -> None:
        self._remote_busy = False
        self.nodes_page.set_switching("")
        self.nodes_page.set_busy(False)
        first_line = message.splitlines()[0] if message else "未知错误"
        Toast(f"节点切换失败：{first_line}", "error", self)
        logger.warning("节点切换失败（%s）：%s", title, message)
        # PRD 3.6：切换失败后不假定当前节点未变化，重新读取实际状态
        self._on_refresh()

    # ======================================================================
    # 批量测速（PRD 3.4：原生 ss_webtest.sh + 轮询进度 + 单一任务互斥）
    # ======================================================================
    def _on_start_speed_test(self) -> None:
        if not self.state.connected:
            Toast("尚未连接路由器，无法启动测速。", "warning", self)
            return
        if self._remote_busy:
            Toast("已有远程操作进行中，请稍候。", "warning", self)
            return
        if self._speed_test_running:
            Toast("已有批量测速任务在进行中。", "warning", self)
            return
        self._remote_busy = True
        self.nodes_page.set_busy(True, "启动测速…")
        self._run_task(
            "启动批量测速",
            self.service.start_speed_test,
            on_success=self._on_speed_start_ok,
            on_error=self._on_speed_start_error,
        )

    def _on_speed_start_ok(self, result) -> None:
        self._remote_busy = False
        self.nodes_page.set_busy(False)
        if not result.started:
            Toast(result.message or "测速任务未能启动。", "warning", self)
            return
        self._speed_test_running = True
        self._poll_failures = 0
        self._missing_progress_polls = 0
        self.nodes_page.begin_speed_test()
        self._speed_poll_timer.start(1600)
        Toast("批量测速已启动，正在后台测试全部节点…", "info", self)
        logger.info("批量测速启动成功，开始轮询进度")

    def _on_speed_start_error(self, title: str, message: str) -> None:
        self._remote_busy = False
        self.nodes_page.set_busy(False)
        first_line = message.splitlines()[0] if message else "未知错误"
        Toast(f"启动测速失败：{first_line}", "error", self)
        logger.warning("启动测速失败（%s）：%s", title, message)

    def _poll_speed_test(self) -> None:
        if not self._speed_test_running:
            return
        if self._poll_in_flight:
            self._speed_poll_timer.start(600)
            return
        self._poll_in_flight = True
        self._run_task(
            "读取测速进度",
            self.service.poll_speed_test,
            on_success=self._on_poll_ok,
            on_error=self._on_poll_error,
        )

    def _on_poll_ok(self, snapshot: SpeedTestSnapshot) -> None:
        self._poll_in_flight = False
        if not self._speed_test_running:
            return
        self._poll_failures = 0
        self.nodes_page.update_speed_snapshot(snapshot)
        if snapshot.running:
            self._missing_progress_polls = 0
            self._speed_poll_timer.start(2000)
            return
        if snapshot.finished:
            self._finish_speed_test(snapshot, True, "")
            return
        # 测速进程刚结束但完成标记尚未落盘：短暂等待，避免误判失败
        self._missing_progress_polls += 1
        if self._missing_progress_polls < 2:
            self._speed_poll_timer.start(1500)
            return
        self._finish_speed_test(
            snapshot,
            False,
            "测速进程已结束，但未检测到完成标记；已保留本次获取到的结果。",
        )

    def _on_poll_error(self, title: str, message: str) -> None:
        self._poll_in_flight = False
        if not self._speed_test_running:
            return
        self._poll_failures += 1
        first_line = message.splitlines()[0] if message else "未知错误"
        logger.warning("读取测速进度失败（第 %d 次）：%s", self._poll_failures, message)
        if self._poll_failures <= 2:
            self.nodes_page.set_speed_test_note(
                f"进度读取失败：{first_line}；正在重试…", "warning"
            )
            self._speed_poll_timer.start(3000)
            return
        self._finish_speed_test(
            SpeedTestSnapshot(),
            False,
            "与路由器的连接中断，测速任务状态未知；已保留此前获取的结果。",
        )
        Toast("读取测速进度失败，任务状态未知，请稍后刷新确认。", "warning", self)

    def _finish_speed_test(
        self,
        snapshot: SpeedTestSnapshot,
        success: bool,
        message: str,
    ) -> None:
        if not self._speed_test_running:
            return
        self._speed_test_running = False
        self._speed_poll_timer.stop()
        self._poll_in_flight = False
        self._missing_progress_polls = 0
        self.nodes_page.finish_speed_test(snapshot, success, message)
        self.nodes_page.set_busy(False)
        if success:
            Toast("批量测速完成，节点延迟已更新。", "success", self)
            logger.info("批量测速完成：%s", message or "结果已合并")
            QTimer.singleShot(400, self._on_refresh)
        else:
            Toast(message or "批量测速已停止。", "warning", self)
            logger.warning("批量测速结束（未确认完成）：%s", message)

    def _on_cancel_speed_test(self) -> None:
        if not self._speed_test_running:
            return
        self._run_task(
            "取消批量测速",
            self.service.cancel_speed_test,
            on_success=self._on_cancel_ok,
            on_error=self._on_cancel_error,
        )

    def _on_cancel_ok(self, result) -> None:
        self.nodes_page.reset_cancel_button()
        if "已取消" in result.message:
            Toast("正在结束测速并整理结果…", "info", self)
            self._speed_poll_timer.start(400)
        else:
            Toast(result.message or "取消请求已发送。", "warning", self)

    def _on_cancel_error(self, title: str, message: str) -> None:
        self.nodes_page.reset_cancel_button()
        first_line = message.splitlines()[0] if message else "未知错误"
        Toast(f"取消测速失败：{first_line}", "error", self)
        logger.warning("取消测速失败（%s）：%s", title, message)

    def _on_page_message(self, text: str, kind: str) -> None:
        Toast(text, kind, self)

    # ======================================================================
    # 认证方式 / 密码会话
    # ======================================================================
    def _load_stored_password(self) -> None:
        """启动时加载已保存的加密凭据（PRD AC014 修订版）。

        仅当密码认证 + 开启「记住密码」时尝试；文件缺失/损坏/目标变更/
        DPAPI 解密失败（如复制到其他 Windows 账户）均静默降级：密码为空，
        由后续连接流程引导用户重新输入（PRD 3.6 边缘情况）。
        """
        cfg = self.state.config
        if cfg.ssh.auth_method != "password" or not cfg.ssh.remember_password:
            return
        try:
            stored = load_stored_password(
                credentials_path(), cfg.router.host, cfg.router.username
            )
        except Exception as exc:  # noqa: BLE001 —— 启动流程不应因凭据文件中断
            logger.warning("已保存凭据读取异常（忽略，需重新输入密码）：%s", exc)
            return
        if stored:
            self._session_password = stored
            self.service.set_password(stored)
            self.settings_page.set_remembered_password(True)
            logger.info("已从本机加密凭据载入密码（DPAPI 解密成功）")
        else:
            self.settings_page.set_remembered_password(False)

    def _update_guide(self) -> None:
        """刷新首次使用引导卡（展示条件按配置完整度判定）：

        - IP / 端口 / 用户名任一为空 → 需要引导（设置页填写基本信息）；
        - 连接成功 → 配置已完成，隐藏（无论记住密码开关状态，
          首次登录在设置页填入密码并连接成功后即视为完成）；
        - 连接进行中 / 尚未发起 → 不预判成败，避免重启后闪现提示
          （密钥认证已配置好、重启连接成功的场景）；
        - 密码认证 + 「记住密码」开启 → 凭据已保存，视为完成，不显示；
        - 密码认证 + 记住密码关闭 + 连接失败 → 显示；
        - 密钥认证 + 连接失败/超时 → 显示（无法连接需提示）。
        """
        cfg = self.state.config
        fields_ok = bool(cfg.router.host) and cfg.router.port and bool(
            cfg.router.username
        )
        if not fields_ok:
            visible = True
        elif self.state.connection_state == ConnectionState.CONNECTED:
            visible = False  # 配置 SSH 成功（含首次登录填入密码连接成功）
        elif self.state.connection_state in (ConnectionState.CONNECTING,
                                             ConnectionState.DISCONNECTED):
            # 连接进行中或尚未发起：不预判成败，避免重启后闪现提示、
            # 连上后才消失（密钥认证重启场景）
            visible = False
        elif cfg.ssh.auth_method == "password":
            visible = not cfg.ssh.remember_password
        else:  # FAILED / TIMEOUT：密钥认证连接失败，需引导
            visible = True
        self.dashboard_page.set_guide_visible(visible)
        if visible and self._first_run_note:
            self.dashboard_page.set_guide_note(self._first_run_note)

    def _on_auth_method_changed(self, method: str) -> None:
        """认证方式切换（仅 UI 预览；保存后生效）。"""
        if (
            method == "password"
            and not self._session_password
            and not self.settings_page.password()
        ):
            Toast(
                "密码认证：请在下方输入 SSH 密码（未开启记住密码时仅本次会话使用）。",
                "info",
                self,
            )

    # ======================================================================
    # 设置页操作
    # ======================================================================
    def _on_test_connection(self, quiet: bool = False) -> None:
        """发起一次后台 SSH 测试连接，结果回显到凭证配置卡左下。

        quiet=True（保存后自动测试）：结果只写左下状态，不叠加 Toast，
        避免与保存提示在同一位置重叠；手动点「测试 SSH 连接」仍完整提示。
        """
        if self._speed_test_running:
            if not quiet:
                Toast("批量测速进行中，请完成后再测试连接。", "warning", self)
            return
        # 密码认证：已输入过密码（含「记住密码」启动时加载的凭据）则不强制重复输入
        has_usable_password = (
            self.settings_page.auth_method == "password"
            and (bool(self.settings_page.password()) or bool(self._session_password))
        )
        error = self.settings_page.validate_form(require_password=not has_usable_password)
        if error:
            if not quiet:
                Toast(f"配置校验未通过：{error}", "warning", self)
            return
        if self._remote_busy:
            if not quiet:
                Toast("已有远程操作进行中，请稍候。", "warning", self)
            return
        temp_config = self.settings_page.collect(self.state.config)
        # 输入框为空时回退到会话密码（含 DPAPI 凭据加载的密码）
        password = (
            (self.settings_page.password() or self._session_password)
            if temp_config.ssh.auth_method == "password"
            else ""
        )
        test_service = ConnectionService(temp_config, password)
        self._remote_busy = True
        self.settings_page.set_busy(True)
        self._run_task(
            "测试连接",
            test_service.test_connection,
            on_success=lambda result: self._on_test_ok(result, quiet),
            on_error=lambda title, message: self._on_test_error(title, message, quiet),
        )

    def _on_test_ok(self, result, quiet: bool = False) -> None:
        self._remote_busy = False
        self.settings_page.set_busy(False)
        probe, _env = result
        # 凭证配置卡左下只回显握手耗时（原型：已连接 (握手 x毫秒)，不带版本）
        message = f"已连接 (握手 {probe.handshake_ms}毫秒)"
        self.settings_page.set_test_result(True, message)
        if not quiet:
            Toast("SSH 连接测试成功", "success", self)

    def _on_test_error(self, title: str, message: str, quiet: bool = False) -> None:
        self._remote_busy = False
        self.settings_page.set_busy(False)
        self.settings_page.set_test_result(False, message)
        if not quiet:
            Toast(f"连接测试失败：{self._friendly_error(message)}", "error", self)

    def _on_save_settings(self) -> None:
        """「保存」按钮：写回配置并自动执行一次 SSH 测试连接（原行为）。"""
        self._persist_settings(reconnect=True, test_after_save=True)

    def _sync_stored_password(self, new_config: AppConfig, entered_password: str) -> str:
        """按「记住密码」开关维护 DPAPI 加密凭据文件，返回提示补充文案（AC014 修订版）。

        - 密码认证 + 开启记住 + 本次输入了密码 → 加密写入 credentials.dat；
        - 密码认证 + 开启记住 + 未输入密码 → 保留既有凭据（若有）；
        - 关闭记住 / 切回密钥认证 → 删除既有凭据文件。
        任何失败不阻断保存流程，降级为提示文案。
        """
        cred_path = credentials_path()
        remember = (
            new_config.ssh.auth_method == "password" and new_config.ssh.remember_password
        )
        try:
            if remember:
                if not entered_password:
                    return ""  # 未输入新密码：保留既有凭据
                save_stored_password(
                    cred_path,
                    new_config.router.host,
                    new_config.router.username,
                    entered_password,
                )
                return "（密码已加密保存，下次启动自动填入）"
            if stored_password_exists(cred_path):
                clear_stored_password(cred_path)
            return ""
        except (CredentialError, OSError) as exc:
            logger.warning("凭据文件维护失败：%s", exc)
            return f"（记住密码操作失败：{exc}）"

    def _sync_autostart(self, enabled: bool) -> str:
        """按「开机自启」开关维护注册表 Run 启动项，返回提示补充文案。

        - 开启：覆盖写入（安装目录迁移/重装后路径自动修复）；
        - 关闭：删除 Run 项值（未注册时幂等成功）；
        - 非 Windows 平台：开启抛错降级为提示，关闭静默成功，均不阻断保存。
        与 _sync_stored_password 同模式：任何失败只返回文案，不拖埸配置落盘。
        """
        try:
            if enabled:
                enable_autostart()
            else:
                disable_autostart()
            return ""
        except AutostartError as exc:
            logger.warning("开机自启注册表维护失败：%s", exc)
            return f"（开机自启设置失败：{exc}）"

    _AUTOSAVE_DEBOUNCE_MS = 600
    _AUTOSAVE_MAX_RETRIES = 5

    def _schedule_autosave(self) -> None:
        """文本三件套（IP / 端口 / 用户名）：防抖后落盘。

        编辑中间态（如 "192.168.1."）不合法，validate_form 会拦下，
        静默跳过写盘（仅日志），不打扰用户继续输入。
        """
        self._autosave_timer.start(self._AUTOSAVE_DEBOUNCE_MS)

    def _autosave_now(self) -> None:
        """离散控件（认证方式 / 记住密码 / 刷新间隔 / 开机自启）：变更即落盘。"""
        self._flush_pending_autosave()

    def _flush_pending_autosave(self) -> None:
        """实时保存统一入口：校验通过后写配置。

        远程操作 / 测速进行中：先由重试定时器继续等待（最多 5 次）；
        仍忙碌则降级为仅写配置文件（allow_while_busy），不触发重连
        序列，避免打断进行中的远端操作。
        """
        if self._remote_busy or self._speed_test_running:
            if self._autosave_retries < self._AUTOSAVE_MAX_RETRIES:
                self._autosave_retries += 1
                self._autosave_timer.start(self._AUTOSAVE_DEBOUNCE_MS)
                logger.info("实时保存：远程操作中，第 %d/%d 次重试", self._autosave_retries, self._AUTOSAVE_MAX_RETRIES)
                return
            logger.warning("实时保存：远程操作持续进行，降级为仅写配置文件（跳过重连）")
            self._autosave_retries = 0
            self._autosave_timer.stop()  # 落盘后停表，避免孤儿定时器在事后触发
            self._persist_settings(reconnect=False, quiet=True, allow_while_busy=True)
            return
        self._autosave_retries = 0
        self._autosave_timer.stop()
        self._persist_settings(reconnect=True, quiet=True)

    def _persist_settings(
        self,
        reconnect: bool,
        quiet: bool = False,
        test_after_save: bool = False,
        allow_while_busy: bool = False,
    ) -> None:
        """校验并写回配置，随后同步会话/凭据/自启/刷新等副作用。

        quiet=True（实时自动保存路径）：校验与忙碌拦截静默跳过，仅日志；
        quiet=False（「保存」按钮路径）：失败弹 Toast。
        reconnect=True 时，router / 认证 / 密码可用性变化会触发重连序列。
        allow_while_busy=True（忙碌重试耗尽兜底）：跳过忙碌检查，保证配置
        写盘，只是不触发重连序列。
        """
        if self._speed_test_running:
            if not quiet:
                Toast("批量测速进行中，暂不能修改连接配置。", "warning", self)
            logger.info("实时保存：批量测速进行中，跳过")
            return
        error = self.settings_page.validate_form()
        if error:
            if not quiet:
                Toast(f"配置校验未通过：{error}", "warning", self)
            else:
                logger.info("实时保存：表单暂不完整（%s），跳过落盘", error)
            return
        if self._remote_busy and not allow_while_busy:
            if not quiet:
                Toast("已有远程操作进行中，请稍候。", "warning", self)
            else:
                logger.info("实时保存：远程操作进行中，稍后由重试定时器兜底")
            return
        # 本次落盘已捕获表单快照：停掉挂起的防抖定时器，避免事后孤儿触发重复写盘
        self._autosave_timer.stop()

        old_config = self.state.config
        new_config = self.settings_page.collect(old_config)
        # 密码仅保存在会话内存，绝不写入 config.yaml（AC014 修订版：
        # 开启「记住密码」时另存为 DPAPI 加密凭据文件，而非配置文件）
        entered_password = (
            self.settings_page.password() if new_config.ssh.auth_method == "password" else ""
        )
        new_password = entered_password
        if new_config.ssh.auth_method == "password" and not new_password and self._session_password:
            new_password = self._session_password  # 保留此前会话中已输入的密码
        # 首次填入可用密码（此前会话无密码）：与网关/端口/认证方式变更同权，
        # 保存后须重连——否则全局连接状态停留在启动失败态（首次登录场景）。
        password_now_available = (
            new_config.ssh.auth_method == "password"
            and bool(new_password)
            and not self._session_password
        )
        try:
            save_config(config_path(), new_config)
        except Exception as exc:  # noqa: BLE001 —— 配置写盘失败需兜底提示
            if not quiet:
                Toast(f"配置保存失败：{exc}", "error", self)
            else:
                logger.error("实时保存：配置写盘失败：%s", exc)
            return

        # --- 凭据文件维护（AC014 修订版：按「记住密码」开关写入/清除）
        notice_extra = self._sync_stored_password(new_config, entered_password)

        # --- 开机自启注册表维护（Phase 3：按开关写入/删除当前用户 Run 项）
        notice_extra += self._sync_autostart(new_config.application.autostart)

        router_changed = (
            old_config.router.host != new_config.router.host
            or old_config.router.port != new_config.router.port
            or old_config.router.username != new_config.router.username
        )
        auth_changed = old_config.ssh.auth_method != new_config.ssh.auth_method
        remember_changed = old_config.ssh.remember_password != new_config.ssh.remember_password
        if remember_changed:
            self.settings_page.set_remembered_password(
                new_config.ssh.remember_password and bool(stored_password_exists(credentials_path()))
            )
        self.state.config = new_config
        self._session_password = new_password
        self.service.set_password(new_password)

        from utils.logger import setup_logging

        setup_logging(
            level=new_config.logging.level,
            max_size_mb=new_config.logging.max_size_mb,
            backup_count=new_config.logging.backup_count,
        )
        self._apply_refresh_interval(new_config.application.refresh_interval)
        notice = "配置已保存。" + notice_extra
        if new_config.ssh.auth_method == "password" and not new_password:
            notice += "（提示：密码认证已启用但尚未输入密码，请先在设置页输入）"
        if not quiet:
            Toast(notice, "success" if "提示" not in notice and "失败" not in notice else "warning", self)
        logger.info(
            "设置已保存（router_changed=%s, auth=%s, has_password=%s, theme=%s, refresh=%ss, autostart=%s）",
            router_changed,
            new_config.ssh.auth_method,
            bool(new_password),
            new_config.application.theme,
            new_config.application.refresh_interval,
            new_config.application.autostart,
        )
        reconnected = reconnect and (
            router_changed or auth_changed or password_now_available
        )
        if reconnected:
            self.service.rebuild(new_config)
            self.service.set_password(new_password)
            Toast("连接配置已变更，正在重新连接…", "info", self)
            self.start_startup_sequence()
        # 保存后自动执行一次 SSH 测试连接（凭证配置卡左下回显结果）：
        # 重连序列正在后台跑时先挂起，待其结束后补测；否则立即测试。
        if test_after_save:
            if reconnected:
                self._test_after_startup = True
            else:
                self._on_test_connection(quiet=True)
        # 保存后刷新引导卡：可能刚填入密码（配置完成即隐藏）
        self._update_guide()

    def _on_theme_changed(self, value: str) -> None:
        """设置页主题分段控件切换：即时应用并持久化 theme 字段。

        主题即选即生效（原型交互）；持久化优先做 theme 行级替换
        （保留用户 config.yaml 中的中文注释与格式），仅在不满足
        行级替换条件时回退全量 save_config。不影响设置页其他
        未保存的表单项。跟随系统（auto）模式下，系统明暗变化时
        由 ThemeController 实时重放。
        """
        if value not in ("light", "dark", "auto"):
            return
        get_theme_controller(QApplication.instance()).set_preference(value)
        try:
            if self.state.config.application.theme != value:
                self.state.config.application.theme = value
                if not update_theme_in_file(config_path(), value):
                    save_config(config_path(), self.state.config)
        except Exception as exc:  # noqa: BLE001 —— 保存失败不应阻断切换
            Toast(f"界面主题已切换，但偏好保存失败：{exc}", "warning", self)
            return
        label = {"light": "浅色", "dark": "深色", "auto": "跟随系统"}.get(value, value)
        Toast(f"界面主题已切换为「{label}」，偏好已保存。", "success", self)
        logger.info("界面主题切换：%s（已写入配置）", value)

    def _on_theme_applied(self, scheme: str) -> None:
        """ThemeController 应用新配色后：重放全部页面与全局状态样式。"""
        self._apply_status_bar_style()
        for target in (self.dashboard_page, self.nodes_page, self.settings_page, self.sidebar):
            retheme = getattr(target, "retheme", None)
            if callable(retheme):
                retheme()
        # 状态驱动样式：状态栏标签 / 设置页状态胶囊
        self._sync_all()

    # ======================================================================
    # 导航
    # ======================================================================
    def _on_nav_selected(self, key: str) -> None:
        index = {"dashboard": 0, "nodes": 1, "settings": 2}.get(key, 0)
        self.stack.setCurrentIndex(index)
        # 日志流式轮询仅随仪表盘页启停（只读轮询，离开页面即停）
        if key == "dashboard":
            self._start_log_streaming()
        else:
            self._log_poll_timer.stop()
        # 每次进入仪表盘/节点管理都同步一次路由器真实状态（2026-12-02 需求）。
        # 后台只读刷新，不阻塞页面切换。
        if key in ("dashboard", "nodes"):
            self._sync_on_page_enter()

    def _sync_on_page_enter(self) -> None:
        """页面进入时的静默同步：仪表盘同步状态，节点管理刷新节点数据。

        静默跳过（不弹提示）的场景：截图模式关闭自动同步、未连接、FancySS
        环境不可用、已有远程操作进行中、批量测速进行中——这些场景分别由
        启动序列、互斥操作回调、测速轮询在完成时写回最新状态。
        """
        if not self._entry_sync_enabled:
            return
        if not self.state.connected or self._remote_busy or self._speed_test_running:
            return
        env = self.state.env
        if env is None or not env.supported:
            return
        self._on_refresh()

    def show_settings(self) -> None:
        self.sidebar.select("settings")

    # ======================================================================
    # 退出
    # ======================================================================
    def closeEvent(self, event) -> None:  # noqa: N802
        if self._speed_test_running:
            box = QMessageBox(self)
            box.setWindowTitle("批量测速仍在运行")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText("批量测速正在路由器上运行。")
            box.setInformativeText(
                "退出客户端不会自动停止路由器上的测速任务。\n"
                "可以先取消测速再退出，或保持测速并关闭窗口。"
            )
            cancel_button = box.addButton("取消测速并退出", QMessageBox.ButtonRole.AcceptRole)
            leave_button = box.addButton("保持测速并退出", QMessageBox.ButtonRole.ActionRole)
            back_button = box.addButton("返回", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(back_button)
            box.exec()
            clicked = box.clickedButton()
            if clicked is back_button:
                event.ignore()
                return
            if clicked is cancel_button:
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    self.service.cancel_speed_test()
                    logger.info("退出前已请求取消批量测速")
                except Exception as exc:  # noqa: BLE001 —— 退出流程不应阻塞
                    logger.warning("退出前取消测速失败：%s", exc)
                finally:
                    QApplication.restoreOverrideCursor()
            self._speed_test_running = False
            self._speed_poll_timer.stop()

        self._refresh_timer.stop()
        self._speed_poll_timer.stop()
        self._log_poll_timer.stop()
        if self._workers:
            logger.info("退出：等待 %d 个后台任务结束…", len(self._workers))
            for worker in list(self._workers):
                worker.wait(1500)
        logger.info("应用退出")
        super().closeEvent(event)

