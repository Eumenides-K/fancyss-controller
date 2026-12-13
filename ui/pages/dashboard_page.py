"""仪表盘页（原型：docs/prototype/fancyss_controller · 2026-11-30 新版）。

页面结构（自上而下）：
1. 页头：仪表盘标题 + 守护进程状态徽章；
   右侧「同步状态」「重启插件」按钮；
2. 首次使用引导卡（凭据未配置时显示：配置说明 + 「前往设置」按钮，
   连接成功后隐藏）；
3. 三张统计卡：代理核心（开关）、当前活动节点、路由器（CPU/内存进度条）；
4. 日志面板：FancySS 运行日志尾部（只读），文本可拖选复制（Ctrl+C）、
   级别过滤、复制输出、清空视图。

2026-12-02 依据用户反馈移除：可关闭信息提示条、代理核心卡底部状态行
（守护进程健康 / 查看核心日志）、节点卡「节点 ID」标签、路由器卡插件版本脚注；
移除后的空白由现有内容拉伸填充（信息行均布 / 指标块均分 / 日志面板吸高），
同步时间仅保留在主窗口状态栏。

2026-12-02（节点卡布局调整）：「切换节点」按钮自底部右下角上移至
节点名称行右端（名称与按钮同行垂直居中，中心线严格一致）；底部操作区
随之移除，协议/服务器迷你统计框加高填满卡身剩余空白（首尾弹性使内容
垂直居中，对齐路由器卡指标块的填充方式）。

数据映射原则（数据真实性优先，不虚构原型中的示例数据）：
- 原型「实时下载/上传」无对应 fancyss 接口 → 以「协议 / 服务器」迷你统计框代替；
- 原型「GFWList 模式 / TPROXY / DNS 重定向」为示例数据 → 以实际可读的
  代理进程 PID、SOCKS 端口监听、Web 开关键代替（Phase 0 验证接口）；
- 路由器卡 CPU 负载 / 内存占用来自 Linux 标准 /proc 接口（只读）；
- 日志来自 /tmp/upload/ss_log.txt（Phase 0 交付物 01 §2.2）。
代理开关 / 重启插件会真实调用 fancyss 原生链路并复核（PRD 3.2.3）。
"""

from __future__ import annotations

import re

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from services.connection_service import DashboardData
from ui import icons
from ui.components.widgets import (
    Card,
    LatencyChip,
    MiniProgressBar,
    Pill,
    Spinner,
    Styled,
    ToggleSwitch,
)
from ui.theme import T

# fancyss 日志中视为"错误"的特征（红徽章 + 过滤用）
_LOG_ERROR_MARKERS = ("错误", "失败", "✗", "已完全关闭", "自动关闭")
# fancyss ss_log 时间戳格式："【20261201 11:00:43】" （日期 时间）
_LOG_TIME_PREFIX = re.compile(
    r"^【?(?:\d{8}\s+)?(\d{1,2}:\d{2}:\d{2})】?"
)


def _mono_style(color: str | None = None, size: int = 11, weight: int = 500) -> str:
    # color 用 None 表示"跟随当前主题的 on_surface"：写 T 默认值会在定义时
    # 求值并冻结为主题导入时的浅色（深色模式下仪表盘文字变黑的隐患）
    color = T["on_surface"] if color is None else color
    return (
        f"font-family:{T['mono_stack']}; font-size:{size}px; font-weight:{weight};"
        f"color:{color}; background:transparent;"
    )


def parse_log_entries(text: str) -> list[tuple[str, bool, str]]:
    """解析 fancyss ss_log 原文为 (时间, 是否错误, 正文) 列表（纯函数）。

    fancy ss 日志行格式（Phase 0 交付物 01 §2.2 实测）：
    `【20261201 11:00:43】: 内容`（日期 时间 + 正文）。
    """
    entries: list[tuple[str, bool, str]] = []
    for line in text.splitlines():
        line = line.rstrip()
        if not line.strip():
            continue
        stripped = line.strip()
        is_error = any(marker in stripped for marker in _LOG_ERROR_MARKERS)
        match = _LOG_TIME_PREFIX.match(stripped)
        if match:
            time_part = match.group(1)
            content = stripped[match.end():].strip(" 】:")
        else:
            time_part = ""
            content = stripped
        entries.append((time_part, is_error, content or stripped))
    return entries


class _InfoRow(QWidget):
    """浅灰信息块中的单行：左标签 + 右值（原型：路由引擎/运行时间/DNS 行）。"""

    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("background:transparent;")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.label = QLabel(label)
        self.value = QLabel("—")
        self._value_color: str | None = None
        self._apply_theme()
        layout.addWidget(self.label)
        layout.addStretch(1)
        layout.addWidget(self.value)

    def _apply_theme(self) -> None:
        self.label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; background:transparent;"
        )
        self.value.setStyleSheet(_mono_style(self._value_color or T["on_surface"]))

    def set_value(self, text: str, color: str | None = None) -> None:
        self._value_color = color
        self.value.setText(text)
        self.value.setStyleSheet(_mono_style(color or T["on_surface"]))

    def retheme(self) -> None:
        self._apply_theme()


class _MetricBar(QWidget):
    """标签行 + 进度条（原型：CPU/内存占用）。"""

    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addStretch(1)  # 首尾弹性：被拉伸时标签行+进度条整体垂直居中
        head = QHBoxLayout()
        head.setSpacing(8)
        self.label = QLabel(label)
        self.value = QLabel("—")
        self._apply_theme()
        head.addWidget(self.label)
        head.addStretch(1)
        head.addWidget(self.value)
        layout.addLayout(head)
        self.bar = MiniProgressBar()
        layout.addWidget(self.bar)
        layout.addStretch(1)

    def _apply_theme(self) -> None:
        self.label.setStyleSheet(
            f"color:{T['on_surface']}; font-size:11px; background:transparent;"
        )
        self.value.setStyleSheet(_mono_style(color=T["primary"], weight=600))

    def set_value(self, value_text: str, percent: int) -> None:
        self.value.setText(value_text)
        self.bar.set_percent(percent)

    def retheme(self) -> None:
        self._apply_theme()
        self.bar.retheme()  # 重放轨道底色


class _MiniStatBox(QWidget):
    """迷你统计框（原型：实时下载/上传；此处承载协议/服务器实数据）。

    icon_color_key 传颜色令牌键（如 "primary_container"），retheme 时按当前主题取色。
    """

    def __init__(
        self,
        icon_name: str,
        caption: str,
        icon_color_key: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._icon_name = icon_name
        self._icon_color_key = icon_color_key
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)
        layout.addStretch(1)  # 首尾弹性：统计框被拉伸填高时内容整体垂直居中
        head = QHBoxLayout()
        head.setSpacing(6)
        self.icon_label = QLabel()
        self.caption_label = QLabel(caption)
        head.addWidget(self.icon_label)
        head.addWidget(self.caption_label)
        head.addStretch(1)
        from ui.components.widgets import SparkBars

        self.spark = SparkBars()
        head.addWidget(self.spark)
        layout.addLayout(head)
        self.value = QLabel("—")
        self.value.setWordWrap(False)
        layout.addWidget(self.value)
        layout.addStretch(1)
        self._apply_theme()

    def _apply_theme(self) -> None:
        icon_color = T[self._icon_color_key]
        self.setStyleSheet(
            f"background:{T['surface_container_low']}; border-radius:8px;"
        )
        self.icon_label.setPixmap(
            icons.icon(self._icon_name, icon_color, 14).pixmap(14, 14)
        )
        self.caption_label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; background:transparent;"
        )
        self.spark.set_color(icon_color)
        self.value.setStyleSheet(
            f"font-family:{T['mono_stack']}; font-size:13px; font-weight:600;"
            f"color:{T['on_surface']}; background:transparent;"
        )

    def set_value(self, text: str) -> None:
        self.value.setText(text)

    def retheme(self) -> None:
        self._apply_theme()


class DashboardPage(QWidget):
    """仪表盘页。"""

    syncRequested = Signal()
    restartRequested = Signal()
    proxyToggleRequested = Signal(bool)
    switchNodeRequested = Signal()          # 跳转节点管理页
    guideGotoSettings = Signal()            # 首次使用引导卡「前往设置」

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DashboardPage")

        scroll = QScrollArea(self)
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("ContentRoot")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        scroll.setWidget(content)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)

        layout.addWidget(self._build_header())
        self._last_render: tuple | None = None
        # 首次使用引导卡：凭据未配置时显示在页头与统计卡之间（连接成功后隐藏）
        self._guide_card = self._build_guide_card()
        self._guide_card.hide()
        layout.addWidget(self._guide_card)
        cards = QHBoxLayout()
        cards.setSpacing(14)
        cards.addWidget(self._build_proxy_card(), 1)
        cards.addWidget(self._build_node_card(), 1)
        cards.addWidget(self._build_router_card(), 1)
        layout.addLayout(cards)
        layout.addWidget(self._build_log_panel(), 1)
        self._apply_static_theme(after_build=True)

    # ---------------------------------------------------------------- 主题
    def _apply_static_theme(self, after_build: bool = False) -> None:
        """重放静态装饰样式与图标（构造完成时与主题切换时各一次）。"""
        self.sync_button.setIcon(icons.icon("refresh", T["on_surface_variant"], 16))
        # 代理核心卡
        self.proxy_icon_box.setPixmap(
            icons.icon("shield", T["primary"], 19).pixmap(19, 19)
        )
        self.proxy_icon_box.setStyleSheet(
            f"background:{T['primary_fixed']}; border-radius:8px;"
        )
        self.proxy_title_label.setStyleSheet(
            f"font-size:15px; font-weight:600; color:{T['on_surface']}; background:transparent;"
        )
        self.proxy_subtitle.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; background:transparent;"
        )
        self.proxy_info_block.setStyleSheet(
            f"background:{T['surface_container_low']}; border-radius:8px;"
        )
        for row in (self.row_process, self.row_uptime, self.row_socks):
            row.retheme()
        # 当前节点卡
        self.node_badge.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; font-weight:600;"
            f"background:{T['surface_container']}; border-radius:4px; padding:2px 8px;"
        )
        self.node_name.setStyleSheet(
            f"font-size:15px; font-weight:600; color:{T['on_surface']}; background:transparent;"
        )
        self.node_protocol.setStyleSheet(_mono_style(color=T["on_surface_variant"]))
        self.stat_protocol.retheme()
        self.stat_server.retheme()
        # 路由器卡
        self.router_icon_box.setPixmap(
            icons.icon("router", T["on_surface"], 19).pixmap(19, 19)
        )
        self.router_icon_box.setStyleSheet(
            f"background:{T['surface_container']}; border-radius:8px;"
        )
        self.router_name.setStyleSheet(
            f"font-size:15px; font-weight:600; color:{T['on_surface']}; background:transparent;"
        )
        self.router_host.setStyleSheet(_mono_style(color=T["on_surface_variant"]))
        self.router_chip.set_colors("transparent", T["on_surface_variant"])
        self.cpu_bar.retheme()
        self.mem_bar.retheme()
        # 日志面板
        self.log_panel_header.setStyleSheet(
            f"background:{T['surface_container_low']}; border-bottom:1px solid {T['card_border']};"
        )
        self.log_panel_icon.setPixmap(
            icons.icon("terminal", T["primary"], 18).pixmap(18, 18)
        )
        self.log_filter_label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; background:transparent;"
        )
        self.log_filter.retheme()
        self.log_copy_button.setIcon(icons.icon("copy", T["on_surface_variant"], 14))
        self.log_clear_button.setIcon(
            icons.icon("clear-all", T["on_surface_variant"], 16)
        )
        self.log_view.setStyleSheet(
            f"QTextBrowser#LogView {{ background:{T['surface']}; border:none;"
            f" color:{T['on_surface']};"
            f" selection-background-color:{T['primary_container']};"
            f" selection-color:{T['on_primary']}; }}"
        )
        # 状态驱动的胶囊/标签：无数据时重放初始默认态；有数据时由 update_data 重放
        if not after_build:
            self.daemon_pill.set_colors("transparent", T["on_surface_variant"])
            self.node_latency_chip.set_latency(None)
            self.log_live_pill.set_colors("transparent", T["on_surface_variant"])
            self._render_log()
        # 首次使用引导卡
        self._apply_guide_theme()

    def _apply_guide_theme(self) -> None:
        """引导卡静态样式重放（构造完成与主题切换时各一次）。"""
        self.guide_icon_box.setPixmap(
            icons.icon("key", T["primary"], 20).pixmap(20, 20)
        )
        self.guide_icon_box.setStyleSheet(
            f"background:{T['primary_fixed']}; border-radius:8px;"
        )
        self.guide_title.setStyleSheet(
            f"font-size:14px; font-weight:600; color:{T['on_surface']}; background:transparent;"
        )
        self.guide_desc.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:12px; background:transparent;"
        )
        self.guide_note.setStyleSheet(
            f"color:{T['primary']}; font-size:12px; background:transparent;"
        )

    def retheme(self) -> None:
        """主题切换：重放静态样式；已有数据时重放数据层视觉（不改动交互态）。"""
        keep_enabled = self.proxy_switch.isEnabled()
        self._apply_static_theme()
        render = self._last_render
        if render is not None:
            data, env, last_sync, host = render
            self.update_data(data, env, last_sync, host)
            self.proxy_switch.setEnabled(keep_enabled)

    # ---------------------------------------------------------------- 页头
    def _build_header(self) -> QWidget:
        header = QWidget()
        layout = QHBoxLayout(header)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title = QLabel("仪表盘")
        title.setObjectName("DisplayTitle")
        self.daemon_pill = Pill("状态未知", "transparent", T["on_surface_variant"])
        title_row.addWidget(title, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(self.daemon_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch(1)
        layout.addLayout(title_row, 1)

        self.sync_button = QPushButton(" 同步状态")
        self.sync_button.setObjectName("StandardButton")
        self.sync_button.setIcon(icons.icon("refresh", T["on_surface_variant"], 16))
        self.sync_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sync_button.clicked.connect(self.syncRequested.emit)
        self.restart_button = QPushButton(" 重启插件")
        self.restart_button.setObjectName("PrimaryButton")
        self.restart_button.setIcon(icons.icon("restart", "#ffffff", 16))
        self.restart_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.restart_button.clicked.connect(self.restartRequested.emit)
        layout.addWidget(self.sync_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.restart_button, 0, Qt.AlignmentFlag.AlignVCenter)
        return header

    # ---------------------------------------------------------------- 首次使用引导卡
    def _build_guide_card(self) -> QWidget:
        """凭据未配置时的引导卡：说明去哪里配、怎么配，含「前往设置」按钮。"""
        card = Card()
        body = card.add_body(margins=(16, 12, 16, 12), spacing=8)
        row = QHBoxLayout()
        row.setSpacing(14)

        icon_box = QLabel()
        self.guide_icon_box = icon_box
        icon_box.setFixedSize(36, 36)
        icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_box.setStyleSheet(f"background:{T['primary_fixed']}; border-radius:8px;")

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        title = QLabel("首次使用：请先配置连接凭据")
        self.guide_title = title
        title.setStyleSheet(
            f"font-size:14px; font-weight:600; color:{T['on_surface']}; background:transparent;"
        )
        desc = QLabel(
            "连接路由器前，请在「设置」页完成 SSH 认证配置："
            "密码认证（输入路由器 SSH 密码，可开启「记住密码」）"
            "或密钥认证（使用系统 OpenSSH 免密配置）。"
            "配置后点击「测试 SSH 连接」验证，连接成功即自动开始同步。"
        )
        self.guide_desc = desc
        desc.setWordWrap(True)
        desc.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:12px; background:transparent;"
        )
        self.guide_note = QLabel("")
        self.guide_note.setWordWrap(True)
        self.guide_note.setStyleSheet(
            f"color:{T['primary']}; font-size:12px; background:transparent;"
        )
        text_col.addWidget(title)
        text_col.addWidget(desc)
        text_col.addWidget(self.guide_note)
        row.addWidget(icon_box, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(text_col, 1)

        goto_button = QPushButton("前往设置")
        self.guide_button = goto_button
        goto_button.setObjectName("PrimaryButton")
        goto_button.setMinimumHeight(30)
        goto_button.setCursor(Qt.CursorShape.PointingHandCursor)
        goto_button.clicked.connect(self.guideGotoSettings.emit)
        row.addWidget(goto_button, 0, Qt.AlignmentFlag.AlignTop)
        body.addLayout(row)
        return card

    def set_guide_visible(self, visible: bool) -> None:
        """引导卡显示 / 隐藏（凭据未配置时显示，连接成功后隐藏）。"""
        self._guide_card.setVisible(visible)

    def set_guide_note(self, note: str) -> None:
        """首运行备注（网关探测结果等）。note 为空时隐藏备注行。"""
        self.guide_note.setText(note)
        self.guide_note.setVisible(bool(note))

    # ---------------------------------------------------------------- 代理核心卡
    def _build_proxy_card(self) -> QWidget:
        card = Card()
        card.setMinimumWidth(250)
        # 原型卡高自适应内容、三卡由行布局拉平等高（约 198px），不用固定 252px 产生大片留白
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        body = card.add_body(margins=(14, 12, 14, 12), spacing=10)

        head = QHBoxLayout()
        head.setSpacing(10)
        icon_box = QLabel(self)
        self.proxy_icon_box = icon_box
        icon_box.setPixmap(icons.icon("shield", T["primary"], 19).pixmap(19, 19))
        icon_box.setFixedSize(32, 32)
        icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_box.setStyleSheet(
            f"background:{T['primary_fixed']}; border-radius:8px;"
        )
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title = QLabel("代理核心")
        self.proxy_title_label = title
        self.proxy_subtitle = QLabel("FancySS 代理服务")
        self.proxy_subtitle.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; background:transparent;"
        )
        title_col.addWidget(title)
        title_col.addWidget(self.proxy_subtitle)
        head.addWidget(icon_box)
        head.addLayout(title_col)
        head.addStretch(1)
        self.proxy_switch = ToggleSwitch(large=True)
        self.proxy_switch.setEnabled(False)
        self.proxy_switch.toggled.connect(self.proxyToggleRequested.emit)
        head.addWidget(self.proxy_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        body.addLayout(head)
        # head 与 info 块紧凑相邻（mb-2.5=10px）；底部状态行移除后由 info 块填满卡身

        info_block = Styled()
        self.proxy_info_block = info_block
        info_block.setStyleSheet(
            f"background:{T['surface_container_low']}; border-radius:8px;"
        )
        info_layout = QVBoxLayout(info_block)
        info_layout.setContentsMargins(10, 8, 10, 8)
        info_layout.setSpacing(6)
        self.row_process = _InfoRow("代理进程")
        self.row_uptime = _InfoRow("系统运行时长")
        self.row_socks = _InfoRow("SOCKS 端口")
        for row in (self.row_process, self.row_uptime, self.row_socks):
            info_layout.addWidget(row, 1)  # 三行均分浅灰块高度，行内容垂直居中
        body.addWidget(info_block, 1)      # 浅灰信息块拉伸填满剩余卡身
        return card

    # ---------------------------------------------------------------- 当前节点卡
    def _build_node_card(self) -> QWidget:
        card = Card()
        card.setMinimumWidth(250)
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        body = card.add_body(margins=(14, 12, 14, 12), spacing=8)

        head = QHBoxLayout()
        badge = QLabel("当前活动节点")
        self.node_badge = badge
        badge.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; font-weight:600;"
            f"background:{T['surface_container']}; border-radius:4px; padding:2px 8px;"
        )
        self.node_latency_chip = LatencyChip()
        head.addWidget(badge)
        head.addStretch(1)
        head.addWidget(self.node_latency_chip)
        body.addLayout(head)

        # 标题区：名称行 = 节点名称 + 「切换节点」按钮（均垂直居中，中心线严格一致），
        # 协议副行紧随名称下方（spacing 2，保持与原两行名称块的紧凑关系）
        title_block = QVBoxLayout()
        title_block.setSpacing(2)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        self.node_name = QLabel("—")
        self.node_name.setStyleSheet(
            f"font-size:15px; font-weight:600; color:{T['on_surface']}; background:transparent;"
        )
        self.node_name.setWordWrap(True)
        name_row.addWidget(self.node_name, 0, Qt.AlignmentFlag.AlignVCenter)
        name_row.addStretch(1)
        switch_button = QPushButton("切换节点")
        switch_button.setObjectName("StandardButton")
        switch_button.setFixedHeight(26)
        switch_button.setStyleSheet(
            f"QPushButton#StandardButton {{ min-height:26px; font-size:11px; }}"
        )
        switch_button.setCursor(Qt.CursorShape.PointingHandCursor)
        switch_button.clicked.connect(self.switchNodeRequested.emit)
        name_row.addWidget(switch_button, 0, Qt.AlignmentFlag.AlignVCenter)
        title_block.addLayout(name_row)
        self.node_protocol = QLabel("")
        self.node_protocol.setStyleSheet(_mono_style(color=T["on_surface_variant"]))
        self.node_protocol.setWordWrap(True)
        title_block.addWidget(self.node_protocol)
        body.addLayout(title_block)

        # 协议/服务器迷你统计框：底部操作区上移后拉伸填满卡身剩余空白
        stats = QHBoxLayout()
        stats.setSpacing(8)
        self.stat_protocol = _MiniStatBox("layers", "协议", "primary_container")
        self.stat_server = _MiniStatBox("globe", "服务器", "secondary")
        stats.addWidget(self.stat_protocol, 1)
        stats.addWidget(self.stat_server, 1)
        body.addLayout(stats, 1)
        return card

    # ---------------------------------------------------------------- 路由器卡
    def _build_router_card(self) -> QWidget:
        card = Card()
        card.setMinimumWidth(250)
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        body = card.add_body(margins=(14, 12, 14, 12), spacing=10)

        head = QHBoxLayout()
        head.setSpacing(10)
        icon_box = QLabel(self)
        self.router_icon_box = icon_box
        icon_box.setPixmap(icons.icon("router", T["on_surface"], 19).pixmap(19, 19))
        icon_box.setFixedSize(32, 32)
        icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_box.setStyleSheet(
            f"background:{T['surface_container']}; border-radius:8px;"
        )
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        self.router_name = QLabel("—")
        self.router_name.setStyleSheet(
            f"font-size:15px; font-weight:600; color:{T['on_surface']}; background:transparent;"
        )
        self.router_host = QLabel("")
        self.router_host.setStyleSheet(_mono_style(color=T["on_surface_variant"]))
        title_col.addWidget(self.router_name)
        title_col.addWidget(self.router_host)
        head.addWidget(icon_box)
        head.addLayout(title_col)
        head.addStretch(1)
        # 原型：硬件属性小标签（浅灰底 4px 圆角块，如“四核 ARM64”）
        self.router_chip = Pill(
            "—", "transparent", T["on_surface_variant"], radius=4
        )
        head.addWidget(self.router_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        body.addLayout(head)

        # 指标区块（占位高度，避免数据未到时跳动）
        self.cpu_bar = _MetricBar("CPU 负载 (1 分钟)")
        self.mem_bar = _MetricBar("内存占用")
        self.cpu_bar.bar.set_percent(0)
        self.mem_bar.bar.set_percent(0)
        # 底部版本脚注移除后：两块指标均分卡片剩余高度（内容各自垂直居中）
        body.addWidget(self.cpu_bar, 1)
        body.addWidget(self.mem_bar, 1)
        return card

    # ---------------------------------------------------------------- 日志面板
    def _build_log_panel(self) -> QWidget:
        card = Card()
        body = card.add_body(margins=(0, 0, 0, 0), spacing=0)

        header = Styled(self)
        self.log_panel_header = header
        header.setStyleSheet(
            f"background:{T['surface_container_low']}; border-bottom:1px solid {T['card_border']};"
        )
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(14, 8, 14, 8)
        header_layout.setSpacing(8)
        icon_label = QLabel(self)
        self.log_panel_icon = icon_label
        icon_label.setPixmap(icons.icon("terminal", T["primary"], 18).pixmap(18, 18))
        title = QLabel("FancySS 运行日志")
        title.setObjectName("CardTitle")
        self.log_live_pill = Pill("等待同步", "transparent", T["on_surface_variant"])
        header_layout.addWidget(icon_label)
        header_layout.addWidget(title)
        header_layout.addWidget(self.log_live_pill)
        header_layout.addStretch(1)

        from ui.components.widgets import SelectBox

        filter_label = QLabel("过滤:")
        self.log_filter_label = filter_label
        filter_label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; background:transparent;"
        )
        self.log_filter = SelectBox()
        self.log_filter.setFixedWidth(128)
        self.log_filter.setMinimumHeight(26)
        self.log_filter.set_items(
            [("全部", "all"), ("仅 ERROR", "error")], current="all"
        )
        self.log_filter.currentTextChanged.connect(lambda _v: self._render_log())
        copy_button = QPushButton(" 复制输出")
        copy_button.setObjectName("StandardButton")
        copy_button.setMinimumHeight(26)
        copy_button.setStyleSheet(
            f"QPushButton#StandardButton {{ min-height:26px; font-size:11px; }}"
        )
        copy_button.setIcon(icons.icon("copy", T["on_surface_variant"], 14))
        self.log_copy_button = copy_button
        copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_button.clicked.connect(self._copy_log)
        clear_button = QPushButton()
        self.log_clear_button = clear_button
        clear_button.setObjectName("SubtleButton")
        clear_button.setFixedSize(28, 26)
        clear_button.setIcon(icons.icon("clear-all", T["on_surface_variant"], 16))
        clear_button.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_button.clicked.connect(self._clear_log_view)
        header_layout.addWidget(filter_label)
        header_layout.addWidget(self.log_filter)
        header_layout.addWidget(copy_button)
        header_layout.addWidget(clear_button)
        body.addWidget(header)

        # QTextBrowser 单控件承载整段日志：原生支持鼠标拖选与 Ctrl+C 选中复制
        # （原逐行 QLabel 无法跨行选择）；行内色彩（时间灰、级别徽章、正文）
        # 由 _render_log 的 QTextCharFormat 提供，等宽字体下按字符列对齐。
        self.log_view = QTextBrowser()
        self.log_view.setObjectName("LogView")
        self.log_view.setOpenLinks(False)
        self.log_view.setOpenExternalLinks(False)
        self.log_view.setUndoRedoEnabled(False)
        self.log_view.setTabChangesFocus(True)
        self.log_view.setFrameShape(QTextBrowser.Shape.NoFrame)
        self.log_view.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.log_view.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.log_view.setMinimumHeight(190)
        self.log_view.setViewportMargins(14, 10, 14, 10)
        self.log_view.setStyleSheet(
            f"QTextBrowser#LogView {{ background:{T['surface']}; border:none;"
            f" color:{T['on_surface']};"
            f" selection-background-color:{T['primary_container']};"
            f" selection-color:{T['on_primary']}; }}"
        )
        mono = QFont("Microsoft YaHei")
        mono.setPixelSize(11)
        self.log_view.document().setDefaultFont(mono)
        # 日志流式跟随：用户在底部时新行到达自动置底；上翻阅读时不抢滚动条，
        # 回到底部恢复跟随（valueChanged 更新跟随标志）。
        self._log_scroll_follow = True
        self.log_view.verticalScrollBar().valueChanged.connect(
            self._update_log_scroll_follow
        )
        # 日志始终定位最新一行：渲染后布局在事件循环中分多步定形，打开程序时
        # 页面首显/布局完成都可能晚于单次定时器，滚动范围（range）此时才就绪。
        # 跟随 rangeChanged 置底，保证任何范围定形时机都自动滑到最底部。
        self.log_view.verticalScrollBar().rangeChanged.connect(
            self._scroll_log_to_bottom
        )
        body.addWidget(self.log_view, 1)
        return card

    # ---------------------------------------------------------------- 数据更新
    def update_data(self, data: DashboardData, env, last_sync: str = "", host: str = ""    ) -> None:
        """用一次后台任务读取的仪表盘数据刷新整页。

        last_sync 保留为既有调用约定；同步时间展示在主窗口状态栏。
        """
        status = data.status
        overview = data.overview

        # --- 页头守护进程徽章
        from models.node import ProxyState

        if status.proxy_state == ProxyState.RUNNING:
            self.daemon_pill.set_colors(T["secondary_fixed"], T["secondary"])
            self.daemon_pill.setText("守护进程在线")
        elif status.proxy_state == ProxyState.STOPPED:
            self.daemon_pill.set_colors(T["error_container"], T["tertiary_container"])
            self.daemon_pill.setText("守护进程已停止")
        else:
            self.daemon_pill.set_colors("transparent", T["on_surface_variant"])
            self.daemon_pill.setText("状态未知")

        # --- 代理核心卡
        self.proxy_switch.setEnabled(True)
        self.proxy_switch.set_checked(
            status.proxy_state == ProxyState.RUNNING, emit=False
        )
        self.proxy_subtitle.setText(
            "服务运行中" if status.proxy_state == ProxyState.RUNNING else "服务已停止"
        )
        if status.xray_pid:
            self.row_process.set_value(f"xray (PID {status.xray_pid})")
        else:
            self.row_process.set_value("未运行", T["tertiary_container"])
        if status.socks_listening:
            self.row_socks.set_value(
                f"127.0.0.1:{23456} (LISTEN)", T["primary"]
            )
        else:
            self.row_socks.set_value("未监听", T["tertiary_container"])

        # --- 当前节点卡
        self.node_name.setText(overview.current_node_name or "未选择节点")
        protocol_text = (
            f"{overview.current_node_protocol} · {overview.current_node_server}"
            if overview.current_node_protocol
            else "—"
        )
        self.node_protocol.setText(protocol_text)
        self.node_latency_chip.set_latency(overview.current_node_latency_ms)
        self.stat_protocol.set_value(overview.current_node_protocol or "—")
        self.stat_server.set_value(overview.current_node_server or "—")

        # --- 路由器卡
        self.router_name.setText(env.product if env and env.product else "未知型号")
        self.router_host.setText(host or "")
        if env and env.arch:
            self.router_chip.set_colors(T["surface_container"], T["on_surface_variant"])
        if data.metrics and env and env.arch:
            self.router_chip.setText(f"{env.arch} · {data.metrics.cores} 核")
        elif env and env.arch:
            self.router_chip.setText(env.arch)
        else:
            self.router_chip.setText("—")
        if data.metrics:
            self.row_uptime.set_value(data.metrics.uptime_text)
            self.cpu_bar.set_value(f"{data.metrics.load1:.2f}", data.metrics.load_pct)
            self.mem_bar.set_value(
                f"{data.metrics.mem_used_pct}% ({data.metrics.mem_used_mb} MB)",
                data.metrics.mem_used_pct,
            )
        else:
            self.row_uptime.set_value("—")
            self.cpu_bar.set_value("—", 0)
            self.mem_bar.set_value("—", 0)

        # --- 日志
        self._apply_log_text(data.log_text, data.log_available)
        # 保存本次入参：主题切换时重放（retheme）
        self._last_render = (data, env, last_sync, host)

    # ---------------------------------------------------------------- 日志操作
    def _update_log_scroll_follow(self, value: int) -> None:
        """滚动位置变化：到达最底部恢复跟随，否则停止跟随（上翻阅读时不抢滚动条）。"""
        bar = self.log_view.verticalScrollBar()
        self._log_scroll_follow = value >= bar.maximum()

    def _scroll_log_to_bottom(self) -> None:
        """日志面板滚动到最底部（最新一行），仅在跟随状态生效。

        兼作 rangeChanged 槽：布局定形 / 页面首显 / 窗口尺寸变化都会更新
        滚动范围，跟随置底使「实时日志始终定位最新行」在打开程序时即成立。
        """
        if not getattr(self, "_log_scroll_follow", True):
            return
        bar = self.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _parse_log_lines(self) -> list[tuple[str, bool, str]]:
        return parse_log_entries(getattr(self, "_log_text", ""))

    # 日志条目缓存上限：渲染仅取最近 60 行，缓存留足余量（复制输出取完整文本）
    _LOG_ENTRY_CAP = 500

    def _set_log_text(self, text: str, available: bool) -> None:
        """整段替换日志基线（完整同步 / 主题重放 / 轮转重建）。"""
        self._log_text = text
        self._log_entries = parse_log_entries(text)[: self._LOG_ENTRY_CAP]
        self.log_live_pill.setText("已同步" if available else "暂无日志")
        if available:
            self.log_live_pill.set_colors(T["secondary_fixed"], T["secondary"])
        else:
            self.log_live_pill.set_colors("transparent", T["on_surface_variant"])
        self._render_log()

    def _apply_log_text(self, text: str, available: bool) -> None:
        """update_data 的日志入口：以一次完整读取结果整段重置基线。"""
        self._set_log_text(text, available)

    def append_log_text(self, new_text: str) -> None:
        """流式增量入口（轮询拉取）：只并入新增行，无变化不重绘。

        新文本以旧基线为前缀（文件尾部增长）→ 仅渲染新增条目；
        否则（路由器重启清空 /tmp、日志截断）→ 整段重建基线。
        渲染仍走 _render_log：最近 60 行过滤展示，滚动行为一致。
        """
        if not new_text.strip():
            return
        old_lines = getattr(self, "_log_text", "").splitlines()
        new_lines = new_text.splitlines()
        if old_lines and new_lines[: len(old_lines)] == old_lines:
            appended = new_lines[len(old_lines):]
            if not appended:
                return  # 无新增：不重绘、不闪烁
            self._log_text = new_text
            fresh = parse_log_entries("\n".join(appended))
            entries = getattr(self, "_log_entries", [])
            self._log_entries = (entries + fresh)[: self._LOG_ENTRY_CAP]
        else:
            self._set_log_text(new_text, True)
            return
        self._render_log()

    def _render_log(self) -> None:
        """重建日志文本文档（QTextCursor + 字符格式，支持拖选复制）。

        列对齐：等宽字体下时间列对齐；徽章只含级别字样（不留尾部空格在底色内），
        徽章外接一个空格后接正文。
        """
        entries = getattr(self, "_log_entries", None)
        if entries is None:  # 直接调用（测试 / 未走增量路径）时回退解析
            entries = self._parse_log_lines()
        if self.log_filter is not None and self.log_filter.current_value() == "error":
            entries = [entry for entry in entries if entry[1]]

        doc = self.log_view.document()
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.removeSelectedText()

        time_fmt = QTextCharFormat()
        time_fmt.setForeground(QColor(T["on_surface_variant"]))
        info_fmt = QTextCharFormat()
        info_fmt.setBackground(QColor(T["primary_fixed"]))
        info_fmt.setForeground(QColor(T["primary"]))
        info_fmt.setFontWeight(QFont.Weight.DemiBold)
        error_fmt = QTextCharFormat()
        error_fmt.setBackground(QColor(T["error_container"]))
        error_fmt.setForeground(QColor(T["tertiary_container"]))
        error_fmt.setFontWeight(QFont.Weight.DemiBold)
        content_fmt = QTextCharFormat()
        content_fmt.setForeground(QColor(T["on_surface"]))
        # 行高固定 20px（对齐原逐行 QLabel 的行高），块间无附加间距
        block_fmt = QTextBlockFormat()
        block_fmt.setTopMargin(0)
        block_fmt.setBottomMargin(0)
        block_fmt.setLineHeight(
            20, int(QTextBlockFormat.LineHeightTypes.FixedHeight.value)
        )

        if not entries:
            cursor.setBlockFormat(block_fmt)
            cursor.insertText(
                "暂无日志（/tmp/upload/ss_log.txt 为空或不存在）", time_fmt
            )
        else:
            show = entries[-60:]  # 展示最近 60 行
            for index, (time_part, is_error, content) in enumerate(show):
                if index:
                    cursor.insertBlock()
                cursor.setBlockFormat(block_fmt)
                cursor.insertText(f"[{time_part or '--:--:--'}] ", time_fmt)
                if is_error:
                    cursor.insertText("[ERROR]", error_fmt)
                else:
                    cursor.insertText("[INFO]", info_fmt)
                cursor.insertText(" ", content_fmt)
                cursor.insertText(content, content_fmt)
        cursor.endEditBlock()
        # 实时日志始终定位到最新一行（rangeChanged 槽负责布局定形后的置底，
        # 此处立即置底一次并留 singleShot 兜底，覆盖已可见的即时刷新）
        self._scroll_log_to_bottom()
        QTimer.singleShot(0, self._scroll_log_to_bottom)

    def _copy_log(self) -> None:
        text = getattr(self, "_log_text", "")
        if not text.strip():
            return
        QGuiApplication.clipboard().setText(text)

    def _clear_log_view(self) -> None:
        self._log_text = ""
        self._log_entries = []
        self._render_log()
        self.log_live_pill.setText("已清空显示")
        self.log_live_pill.set_colors("transparent", T["on_surface_variant"])

    # ---------------------------------------------------------------- 状态控制
    def set_busy(self, busy: bool, busy_text: str = "") -> None:
        """远程操作进行中：禁用开关与按钮（PRD 3.2.3 / 3.6）。"""
        self.proxy_switch.setEnabled(not busy)
        self.restart_button.setEnabled(not busy)
        self.sync_button.setEnabled(not busy)
        if busy and busy_text:
            self.daemon_pill.setText(busy_text)
            self.daemon_pill.set_colors(
                T["warning_bg"], T["warning_deep"]
            )

    def set_connected(self, connected: bool, host: str = "") -> None:
        """连接状态变化时的占位展示。"""
        if not connected:
            self.daemon_pill.setText("SSH 未连接")
            self.daemon_pill.set_colors("transparent", T["on_surface_variant"])
            self.proxy_switch.setEnabled(False)
        if host:
            self.router_host.setText(host)
