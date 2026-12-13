"""节点管理页（原型：docs/prototype/nodes_fancyss_controller）。

Phase 2 功能：
- 节点列表（状态 / 节点名称 / 协议 / 延迟 / 操作，不含丢包率列）；
- 当前节点识别与高亮；
- 节点切换（后台执行，操作期间互斥）；
- 批量测速（fancyss 原生 ss_webtest.sh，实时进度、取消、结果合并）；
- 搜索、协议筛选、延迟/名称排序、分页；
- 与仪表盘共享当前节点/代理状态（由 MainWindow 统一同步）。

数据真实性：所有节点、延迟、状态均来自路由器实际接口；无测速结果显示
"未测速"或"无结果"，绝不虚构 0 ms。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.fancyss_adapter import FancyssEnv, NodeView, SpeedTestSnapshot
from models.node import Node, ProxyState, TestStatus, is_terminal_test_status
from models.node_query import (
    DEFAULT_PAGE_SIZE,
    DEFAULT_SORT,
    SORT_LATENCY_ASC,
    SORT_LATENCY_DESC,
    SORT_NAME,
    compute_progress,
    filter_nodes,
    latency_stats,
    paginate,
    protocol_options,
    sort_nodes,
)
from ui import icons
from ui.components.node_table import NodeTableCard
from ui.components.widgets import (
    Card,
    ElidedLabel,
    MiniProgressBar,
    Pill,
    SelectBox,
    Spinner,
    StatusPill,
    Styled,
)
from ui.theme import T


class NodesPage(QWidget):
    """节点管理页。"""

    refreshRequested = Signal()
    batchTestRequested = Signal()
    cancelTestRequested = Signal()
    switchRequested = Signal(str)
    messageRequested = Signal(str, str)   # (文本, 类型)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("NodesPage")

        self._nodes: list[Node] = []
        self._ordered_ids: list[str] = []
        self._current_id = ""
        self._last_test_time = ""
        self._sort_key = DEFAULT_SORT
        self._page = 1
        self._page_size = DEFAULT_PAGE_SIZE
        self._busy = False
        self._switch_target = ""
        self._speed_running = False
        self._connected = False
        self._proxy_running = False
        self._env: Optional[FancyssEnv] = None
        self._stale = False
        self._empty_title = "暂无节点数据"
        self._empty_description = "路由器未返回节点，请检查 FancySS 配置或订阅状态。"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(12)

        layout.addWidget(self._build_header(), 0)
        layout.addWidget(self._build_toolbar(), 0)
        self.progress_panel = self._build_progress_panel()
        self.progress_panel.hide()
        layout.addWidget(self.progress_panel, 0)
        self.table_card = NodeTableCard()
        self.table_card.switchRequested.connect(self._on_switch_requested)
        self.table_card.pageChanged.connect(self._on_page_changed)
        self.table_card.copied.connect(lambda text: self.messageRequested.emit(text, "success"))
        layout.addWidget(self.table_card, 1)

        self._refresh_view()

    # ==================================================================
    # 页头
    # ==================================================================
    def _build_header(self) -> QWidget:
        header = QWidget()
        layout = QVBoxLayout(header)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title = QLabel("节点管理")
        title.setObjectName("DisplayTitle")
        self.count_pill = Pill("节点同步中…")
        title_row.addWidget(title, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(self.count_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch(1)
        layout.addLayout(title_row)

        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self.subtitle = ElidedLabel("配置出站代理节点，监控延迟并切换活动接入点。")
        self.subtitle.setObjectName("Caption")
        self.subtitle.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:12px; background:transparent;"
        )
        bottom.addWidget(self.subtitle, 1)
        self.current_node_pill = StatusPill("当前节点: —", T["outline_variant"])
        self.current_node_pill.setFixedWidth(250)
        self.version_chip = self._build_version_chip()
        bottom.addWidget(self.current_node_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        bottom.addWidget(self.version_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(bottom)
        return header

    def _build_version_chip(self) -> QWidget:
        """版本徽章（原型：浅灰胶囊 + 小图标，如 Smart DNS v1.2）。

        固定高 26px + 半径 13px 胶囊（Qt QSS 半径超半高会退化直角）。
        """
        chip = Styled()
        chip.setFixedHeight(26)
        chip.setFixedWidth(160)
        chip_layout = QHBoxLayout(chip)
        chip_layout.setContentsMargins(10, 0, 10, 0)
        chip_layout.setSpacing(6)
        icon_label = QLabel()
        self._version_icon = icon_label
        icon_label.setPixmap(icons.icon("tune", T["on_surface_variant"], 14).pixmap(14, 14))
        self.version_label = QLabel("FancySS 未检测")
        self.version_label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; font-weight:500;"
            f"font-family:{T['mono_stack']}; background:transparent;"
        )
        chip_layout.addWidget(icon_label)
        chip_layout.addWidget(self.version_label)
        chip.setStyleSheet(
            f"background:{T['surface_container']}; border-radius:13px;"
        )
        return chip

    # ==================================================================
    # 工具栏
    # ==================================================================
    def _build_toolbar(self) -> QWidget:
        card = Card()
        body = card.add_body(margins=(16, 12, 16, 12), spacing=8)
        row = QHBoxLayout()
        row.setSpacing(8)

        self.batch_button = QPushButton(" 批量测速")
        self.batch_button.setObjectName("PrimaryButton")
        self.batch_button.setIcon(icons.icon("speed", "#ffffff", 16))
        self.batch_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.batch_button.setEnabled(False)
        self.batch_button.clicked.connect(self._on_batch_clicked)

        self.refresh_button = QPushButton(" 刷新")
        self.refresh_button.setObjectName("StandardButton")
        self.refresh_button.setIcon(icons.icon("refresh", T["on_surface_variant"], 16))
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.setEnabled(False)
        self.refresh_button.clicked.connect(self.refreshRequested.emit)

        row.addWidget(self.batch_button)
        row.addWidget(self.refresh_button)
        row.addStretch(1)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText("搜索节点...")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setFixedWidth(160)
        self.search_input.textChanged.connect(lambda _text: self._on_filter_changed())
        self._search_action = self.search_input.addAction(
            icons.icon("search", T["on_surface_variant"], 15),
            QLineEdit.ActionPosition.LeadingPosition,
        )

        self.protocol_filter = SelectBox()
        self.protocol_filter.setFixedWidth(100)
        self.protocol_filter.set_items([("全部协议", "all")], current="all")
        self.protocol_filter.currentTextChanged.connect(lambda _v: self._on_filter_changed())

        self.sort_selector = SelectBox()
        self.sort_selector.setFixedWidth(150)
        self.sort_selector.set_leading_icon("swap-vert")
        self.sort_selector.set_items(
            [
                ("延迟 (低→高)", SORT_LATENCY_ASC),
                ("延迟 (高→低)", SORT_LATENCY_DESC),
                ("名称 (A-Z)", SORT_NAME),
            ],
            current=self._sort_key,
        )
        self.sort_selector.currentTextChanged.connect(self._on_sort_changed)

        row.addWidget(self.search_input)
        row.addWidget(self.protocol_filter)
        row.addWidget(self.sort_selector)
        body.addLayout(row)
        return card

    # ==================================================================
    # 测速进度面板
    # ==================================================================
    def _build_progress_panel(self) -> QWidget:
        card = Card()
        body = card.add_body(margins=(16, 12, 16, 12), spacing=10)

        top = QHBoxLayout()
        top.setSpacing(12)
        icon_box = Styled()
        self.progress_panel_icon_box = icon_box
        icon_box.setFixedSize(30, 30)
        icon_box.setStyleSheet(f"background:{T['primary_fixed']}; border-radius:8px;")
        icon_layout = QHBoxLayout(icon_box)
        icon_layout.setContentsMargins(0, 0, 0, 0)
        self.spinner = Spinner(22)
        self.done_icon = QLabel()
        self.done_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.done_icon.hide()
        icon_layout.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignCenter)
        icon_layout.addWidget(self.done_icon, 0, Qt.AlignmentFlag.AlignCenter)
        top.addWidget(icon_box, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.progress_title = QLabel("正在批量测速...")
        self.progress_title.setObjectName("BodyStrong")
        self.progress_percent = QLabel("0%")
        self.progress_percent.setStyleSheet(
            f"color:{T['primary']}; font-family:{T['mono_stack']};"
            f"font-size:11px; font-weight:600; background:transparent;"
        )
        title_row.addWidget(self.progress_title)
        title_row.addWidget(self.progress_percent)
        title_row.addStretch(1)
        text_col.addLayout(title_row)
        self.progress_caption = QLabel(
            "fancyss 原生测速 · 独立 wt-xray 实例，不影响主代理"
        )
        self._progress_caption_last: tuple[str, str] = (
            "fancyss 原生测速 · 独立 wt-xray 实例，不影响主代理",
            "normal",
        )
        self.progress_caption.setObjectName("Caption")
        self._set_caption_color("normal")
        self.progress_caption.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        text_col.addWidget(self.progress_caption)
        top.addLayout(text_col, 1)

        self.metric_tested = Pill(
            "已测: 0/0", T["surface_container"], T["on_surface"], bold=False
        )
        self.metric_success = Pill(
            "成功: 0", T["secondary_fixed"], T["on_secondary_fixed_variant"], bold=False
        )
        self.metric_failed = Pill(
            "失败: 0", T["error_container"], T["tertiary_container"], bold=False
        )
        self.metric_queued = Pill(
            "排队: 0", T["surface_container_high"], T["on_surface_variant"], bold=False
        )
        metrics = QHBoxLayout()
        metrics.setSpacing(6)
        for metric in (
            self.metric_tested,
            self.metric_success,
            self.metric_failed,
            self.metric_queued,
        ):
            metrics.addWidget(metric)
        top.addLayout(metrics)

        self.cancel_button = QPushButton(" 取消测速")
        self.cancel_button.setObjectName("CompactButton")
        self.cancel_button.setIcon(icons.icon("stop", T["on_surface_variant"], 13))
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.clicked.connect(self._on_cancel_clicked)
        top.addWidget(self.cancel_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.close_progress_button = QPushButton()
        self.close_progress_button.setObjectName("SubtleButton")
        self.close_progress_button.setFixedSize(28, 26)
        self.close_progress_button.setIcon(icons.icon("cancel", T["on_surface_variant"], 14))
        self.close_progress_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_progress_button.clicked.connect(lambda: self.progress_panel.hide())
        self.close_progress_button.hide()
        top.addWidget(self.close_progress_button, 0, Qt.AlignmentFlag.AlignVCenter)
        body.addLayout(top)

        self.progress_bar = MiniProgressBar()
        self.progress_bar.set_percent(0)
        body.addWidget(self.progress_bar)
        return card

    # ==================================================================
    # 主题切换
    # ==================================================================
    def retheme(self) -> None:
        """主题切换：重放工具栏/页头/进度面板静态样式，并重刷表格数据层。"""
        self.subtitle.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:12px; background:transparent;"
        )
        # 版本徽章
        self._version_icon.setPixmap(
            icons.icon("tune", T["on_surface_variant"], 14).pixmap(14, 14)
        )
        self.version_label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; font-weight:500;"
            f"font-family:{T['mono_stack']}; background:transparent;"
        )
        self.version_chip.setStyleSheet(
            f"background:{T['surface_container']}; border-radius:13px;"
        )
        # 工具栏图标（按钮文案/底色走全局 QSS）
        self.refresh_button.setIcon(
            icons.icon(
                "refresh",
                T["text_disabled"] if self._busy else T["on_surface_variant"],
                16,
            )
        )
        self._search_action.setIcon(icons.icon("search", T["on_surface_variant"], 15))
        self.protocol_filter.retheme()
        self.sort_selector.retheme()
        # 测速进度面板
        self.progress_panel_icon_box.setStyleSheet(
            f"background:{T['primary_fixed']}; border-radius:8px;"
        )
        self.progress_percent.setStyleSheet(
            f"color:{T['primary']}; font-family:{T['mono_stack']};"
            f"font-size:11px; font-weight:600; background:transparent;"
        )
        caption, kind = self._progress_caption_last
        self.progress_caption.setText(caption)
        self._set_caption_color(kind)
        self.cancel_button.setIcon(icons.icon("stop", T["on_surface_variant"], 13))
        self.close_progress_button.setIcon(
            icons.icon("cancel", T["on_surface_variant"], 14)
        )
        # 指标徽章/计数徽章（Pill 构造色固化）；对齐原型：已测 surface-container、排队 surface-container-high
        self.metric_tested.set_colors(T["surface_container"], T["on_surface"])
        self.metric_success.set_colors(
            T["secondary_fixed"], T["on_secondary_fixed_variant"]
        )
        self.metric_failed.set_colors(T["error_container"], T["tertiary_container"])
        self.metric_queued.set_colors(T["surface_container_high"], T["on_surface_variant"])
        self.count_pill.set_colors(T["primary_fixed"], T["primary"])
        # 表格（静态样式 + 数据层徽章重放）
        self.table_card.retheme()
        self._update_header()
        self._refresh_view(reorder=False)

    def _set_caption_color(self, kind: str) -> None:
        """进度说明文案颜色（normal/warning）。"""
        color = T["warning_deep"] if kind == "warning" else T["on_surface_variant"]
        self.progress_caption.setStyleSheet(
            f"color:{color}; font-size:12px; background:transparent;"
        )

    # ==================================================================
    # 数据设置
    # ==================================================================
    def set_nodes(self, view: NodeView) -> None:
        """用一次节点读取结果刷新页面（保留筛选/排序/页码）。"""
        previous = {
            node.node_id: (node.test_status, node.latency_ms) for node in self._nodes
        }
        self._nodes = list(view.nodes)
        self._current_id = view.current_node_id
        self._stale = False
        if view.last_test_time:
            self._last_test_time = view.last_test_time
        if self._speed_running:
            # 测速过程中刷新：保留已到达终态的节点结果，避免快照回退
            for node in self._nodes:
                prev = previous.get(node.node_id)
                if prev is None:
                    continue
                prev_status, prev_latency = prev
                if is_terminal_test_status(prev_status) and not is_terminal_test_status(
                    node.test_status
                ):
                    node.test_status, node.latency_ms = prev_status, prev_latency
        self._update_protocol_options()
        self._refresh_view(reorder=not self._speed_running)

    def update_current_node(self, node_id: str) -> None:
        """切换成功后立即更新当前节点标识（随后由主窗口刷新复核）。"""
        self._current_id = node_id
        for node in self._nodes:
            node.is_current = node.node_id == node_id
        self._refresh_view(reorder=False)

    @property
    def nodes(self) -> list[Node]:
        return list(self._nodes)

    def current_node_id(self) -> str:
        return self._current_id

    def node_by_id(self, node_id: str) -> Optional[Node]:
        for node in self._nodes:
            if node.node_id == node_id:
                return node
        return None

    def _update_protocol_options(self) -> None:
        current = self.protocol_filter.current_value() or "all"
        options = protocol_options(self._nodes)
        values = {value for _text, value in options}
        if current not in values:
            current = "all"
        self.protocol_filter.set_items(options, current=current)

    # ==================================================================
    # 视图刷新
    # ==================================================================
    def _refresh_view(self, reorder: bool = True) -> None:
        filtered = filter_nodes(
            self._nodes,
            self.search_input.text() if hasattr(self, "search_input") else "",
            self.protocol_filter.current_value() if hasattr(self, "protocol_filter") else "all",
        )
        if reorder:
            ordered = sort_nodes(filtered, self._sort_key)
            self._ordered_ids = [node.node_id for node in ordered]
        else:
            by_id = {node.node_id: node for node in self._nodes}
            filtered_ids = {node.node_id for node in filtered}
            ordered = [
                by_id[node_id]
                for node_id in self._ordered_ids
                if node_id in by_id and node_id in filtered_ids
            ]
            known = {node.node_id for node in ordered}
            ordered.extend(node for node in filtered if node.node_id not in known)

        page = paginate(ordered, self._page, self._page_size)
        self._page = page.page
        stats = latency_stats(ordered)

        if not self._connected:
            empty_title, empty_desc = "未连接路由器", "请先在设置页检查连接配置，连接成功后即可管理节点。"
        elif not self._nodes:
            empty_title, empty_desc = "暂无节点数据", "路由器未返回节点，请检查 FancySS 配置或订阅状态。"
        elif not ordered:
            empty_title, empty_desc = "未找到匹配的节点", "试试更换关键词，或把协议筛选恢复为「全部」。"
        else:
            empty_title, empty_desc = "暂无节点数据", "路由器未返回节点。"
        self._empty_title, self._empty_description = empty_title, empty_desc
        self.table_card.set_empty_hint(empty_title, empty_desc)

        self.table_card.set_content(
            page,
            current_id=self._current_id,
            stats=stats,
            switch_target=self._switch_target,
            busy=self._busy or self._speed_running,
            proxy_running=self._proxy_running,
        )
        self._update_header()
        self._update_buttons()

    def _update_header(self) -> None:
        count = len(self._nodes)
        if not self._connected and count == 0:
            self.count_pill.setText("节点未同步")
        elif not self._connected:
            self.count_pill.setText(f"已缓存 {count} 个节点")
        elif count:
            self.count_pill.setText(f"已配置 {count} 个节点")
        else:
            self.count_pill.setText("暂无节点")

        current_name = ""
        for node in self._nodes:
            if node.node_id == self._current_id:
                current_name = node.name
                break
        if current_name and self._connected:
            display_name = current_name
            if len(display_name) > 14:
                display_name = display_name[:14] + "…"
            self.current_node_pill.set_state(f"当前节点: {display_name}", T["secondary"])
        elif not self._connected:
            self.current_node_pill.set_state("当前节点: —", T["outline_variant"])
        elif self._connected:
            self.current_node_pill.set_state("当前节点: 无", T["outline_variant"])

        env = self._env
        if env is not None and env.version:
            verified = " ✓" if env.version_verified else ""
            self.version_label.setText(f"FancySS v{env.version}{verified}")
        elif self._connected:
            self.version_label.setText("FancySS 不可用")
        else:
            self.version_label.setText("FancySS 未检测")

        subtitle = "配置出站代理节点，监控延迟并切换活动接入点。"
        if self._stale:
            subtitle = "节点数据可能已过期（上次刷新失败），请点击「刷新」重试。"
        elif self._last_test_time:
            subtitle += f"  上次测速: {self._last_test_time}"
        self.subtitle.setText(subtitle)

    def _update_buttons(self) -> None:
        supported = self._env is not None and self._env.supported
        idle = not self._busy and not self._speed_running
        self.refresh_button.setEnabled(self._connected and not self._busy)
        self.batch_button.setEnabled(self._connected and supported and idle)
        if self._speed_running:
            self.batch_button.setText(" 测速进行中")
        elif self._busy:
            self.batch_button.setText(" 批量测速")
        else:
            self.batch_button.setText(" 批量测速")
        self.search_input.setEnabled(bool(self._nodes))
        self.protocol_filter.setEnabled(bool(self._nodes))
        self.sort_selector.setEnabled(bool(self._nodes))

    # ==================================================================
    # 状态同步（MainWindow 调用）
    # ==================================================================
    def update_from_state(self, state) -> None:
        self._connected = state.connected
        proxy_running = getattr(state, "proxy_state", None) == ProxyState.RUNNING
        proxy_changed = proxy_running != self._proxy_running
        self._proxy_running = proxy_running
        self._env = state.env
        current_changed = False
        if state.current_node_id and state.current_node_id != self._current_id:
            self._current_id = state.current_node_id
            for node in self._nodes:
                node.is_current = node.node_id == self._current_id
            current_changed = True
        self._update_header()
        self._update_buttons()
        # 连接状态/当前节点/代理运行状态变化可能改变行高亮或空状态提示
        if current_changed or proxy_changed or not self._nodes:
            self._refresh_view(reorder=False)

    def set_busy(self, busy: bool, busy_text: str = "") -> None:
        """远程操作进行中：禁用刷新/测速/切换，防止重复提交（PRD 3.6）。"""
        self._busy = busy
        if busy:
            self.refresh_button.setIcon(icons.icon("refresh", T["text_disabled"], 16))
            if busy_text:
                self.refresh_button.setText(f" {busy_text}")
        else:
            self.refresh_button.setIcon(icons.icon("refresh", T["on_surface_variant"], 16))
            self.refresh_button.setText(" 刷新")
        self._update_buttons()
        self.table_card.update_rows(
            self._visible_nodes(),
            self._current_id,
            self._switch_target,
            busy or self._speed_running,
            self._proxy_running,
        )

    def set_switching(self, node_id: str = "") -> None:
        self._switch_target = node_id
        self._refresh_view(reorder=False)

    def mark_stale(self) -> None:
        """刷新失败：保留旧数据，但明确提示数据可能过期（PRD 3.3.4）。"""
        self._stale = True
        self._update_header()
        self._update_buttons()

    def _visible_nodes(self) -> list[Node]:
        filtered = filter_nodes(
            self._nodes,
            self.search_input.text(),
            self.protocol_filter.current_value(),
        )
        arranged = {node.node_id: node for node in filtered}
        ordered = [
            arranged[node_id] for node_id in self._ordered_ids if node_id in arranged
        ]
        known = {node.node_id for node in ordered}
        ordered.extend(node for node in filtered if node.node_id not in known)
        return paginate(ordered, self._page, self._page_size).nodes

    # ==================================================================
    # 交互
    # ==================================================================
    def _on_filter_changed(self) -> None:
        self._page = 1
        self._refresh_view(reorder=True)

    def _on_sort_changed(self, value: str) -> None:
        self._sort_key = value or SORT_LATENCY_ASC
        self._page = 1
        self._refresh_view(reorder=True)

    def _on_page_changed(self, page: int) -> None:
        self._page = page
        self._refresh_view(reorder=False)

    def _on_batch_clicked(self) -> None:
        if self._speed_running:
            self.messageRequested.emit("已有批量测速任务在进行中。", "warning")
            return
        if self._busy:
            self.messageRequested.emit("已有远程操作进行中，请稍候。", "warning")
            return
        self.batchTestRequested.emit()

    def _on_cancel_clicked(self) -> None:
        self.cancel_button.setEnabled(False)
        self.cancel_button.setText(" 正在取消…")
        self.cancelTestRequested.emit()

    def _on_switch_requested(self, node_id: str) -> None:
        if self._speed_running:
            self.messageRequested.emit("批量测速进行中，请等待完成后再切换节点。", "warning")
            return
        if self._busy:
            self.messageRequested.emit("已有远程操作进行中，请稍候。", "warning")
            return
        if node_id == self._current_id:
            self.messageRequested.emit("目标节点已是当前节点，无需切换。", "info")
            return
        self.switchRequested.emit(node_id)

    # ==================================================================
    # 测速流程
    # ==================================================================
    def begin_speed_test(self) -> None:
        """测速任务已确认启动：清空旧延迟并进入进度态。"""
        self._speed_running = True
        for node in self._nodes:
            node.test_status = TestStatus.QUEUED
            node.latency_ms = None
        self.progress_panel.show()
        self.spinner.show()
        self.spinner.start()
        self.done_icon.hide()
        self.progress_title.setText("正在批量测速...")
        self.progress_percent.setText("0%")
        self.progress_caption.setText(
            "fancyss 原生测速 · 独立 wt-xray 实例，不影响主代理"
        )
        self._progress_caption_last = (
            "fancyss 原生测速 · 独立 wt-xray 实例，不影响主代理",
            "normal",
        )
        self._set_caption_color("normal")
        self.progress_bar.set_percent(0)
        self._set_metrics(compute_progress(self._nodes))
        self.cancel_button.setVisible(True)
        self.cancel_button.setEnabled(True)
        self.cancel_button.setText(" 取消测速")
        self.close_progress_button.hide()
        self._refresh_view(reorder=False)

    def update_speed_snapshot(self, snapshot: SpeedTestSnapshot) -> None:
        """轮询到新快照：合并结果并更新进度（不改变当前排序顺序）。"""
        if not self._speed_running:
            return
        Node.merge_webtest_results(
            self._nodes, snapshot.results, preserve_terminal=True
        )
        if snapshot.last_finished_at:
            self._last_test_time = snapshot.last_finished_at
        progress = compute_progress(self._nodes)
        self._set_metrics(progress)
        self.progress_percent.setText(f"{progress.percent}%")
        self.progress_bar.set_percent(progress.percent)
        self.progress_caption.setText(
            f"已完成 {progress.tested}/{progress.total} 个节点 · "
            "fancyss 原生测速，不影响主代理"
        )
        self._progress_caption_last = (
            self.progress_caption.text(),
            "normal",
        )
        self._update_header()
        self._refresh_view(reorder=False)

    def finish_speed_test(
        self,
        snapshot: SpeedTestSnapshot,
        success: bool = True,
        message: str = "",
    ) -> None:
        """测速结束（完成 / 取消 / 状态未知）：定格进度并恢复交互。"""
        self._speed_running = False
        Node.merge_webtest_results(
            self._nodes, snapshot.results, preserve_terminal=True
        )
        # 测速结束时仍未取得终态的节点按"无结果"处理，避免停留在"排队中"
        for node in self._nodes:
            if node.test_status in (
                TestStatus.QUEUED,
                TestStatus.RUNNING,
                TestStatus.NOT_TESTED,
            ):
                node.test_status = TestStatus.UNKNOWN
                node.latency_ms = None
        if snapshot.last_finished_at:
            self._last_test_time = snapshot.last_finished_at
        progress = compute_progress(self._nodes)
        self._set_metrics(progress)
        self.progress_percent.setText(f"{progress.percent}%")
        self.progress_bar.set_percent(progress.percent)
        self.spinner.stop()
        self.spinner.hide()
        self.done_icon.show()
        caption_text = (
            message
            or f"已更新 {progress.success} 个节点的延迟，失败/超时 {progress.failed} 个。"
        )
        self._progress_caption_last = (caption_text, "normal")
        self._set_caption_color("normal")
        if success:
            self.done_icon.setPixmap(
                icons.icon("check-circle", T["secondary"], 22).pixmap(22, 22)
            )
            self.progress_title.setText("批量测速完成")
            self.progress_caption.setText(
                message
                or f"已更新 {progress.success} 个节点的延迟，失败/超时 {progress.failed} 个。"
            )
        else:
            self.done_icon.setPixmap(
                icons.icon("alert", T["warning_deep"], 22).pixmap(22, 22)
            )
            self.progress_title.setText("批量测速已停止")
            self.progress_caption.setText(
                message or "已保留本次已获取的结果；可稍后重新测速。"
            )
        self.cancel_button.hide()
        self.close_progress_button.show()
        self._refresh_view(reorder=True)

    def set_speed_test_note(self, text: str, kind: str = "info") -> None:
        """测速轮询异常提示（保留已获取结果，PRD 3.6）。"""
        self.progress_caption.setText(text)
        self._progress_caption_last = (text, kind)
        self._set_caption_color(kind)

    def reset_cancel_button(self) -> None:
        self.cancel_button.setEnabled(True)
        self.cancel_button.setText(" 取消测速")

    def _set_metrics(self, progress) -> None:
        self.metric_tested.setText(f"已测: {progress.tested}/{progress.total}")
        self.metric_success.setText(f"成功: {progress.success}")
        self.metric_failed.setText(f"失败: {progress.failed}")
        self.metric_queued.setText(f"排队: {progress.remaining}")

    @property
    def speed_test_running(self) -> bool:
        return self._speed_running

    def scroll_to_top(self) -> None:
        self.table_card.scroll.verticalScrollBar().setValue(0)