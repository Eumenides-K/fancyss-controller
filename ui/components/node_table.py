"""节点表格组件（原型：docs/prototype/nodes_fancyss_controller）。

设计说明：
- 使用自绘行控件而非 QTableView：节点名需要 emoji + 名称 + 服务器地址两层排版，
  Fluent 状态徽章/延迟胶囊需要逐行动态配色，自绘行更易精确还原原型；
- 行控件按 node_id 复用，测速轮询时只更新内容不重建，避免表格闪烁；
- 当前节点行使用浅蓝底高亮，状态列显示绿色"已连接"；
- 状态/延迟徽章与协议、已选择标签均为圆角样式（对齐原型）：胶囊类固定高
  ROW_BADGE_HEIGHT 且半径取半高（Qt QSS 半径超半高会退化直角）；协议/已选择
  为浅灰底 4px 小圆角块；
- 延迟列严格区分成功/超时/失败/测速中/未测速，绝不把特殊值 0 显示为 0 ms。
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QGuiApplication, QFont
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from models.node import Node, TestStatus
from models.node_query import NodeStats, PageSlice
from ui import icons
from ui.components.widgets import Card, ElidedLabel, Styled
from ui.fonts import EMOJI_FONT_FAMILY
from ui.theme import APP_FONT_FAMILIES, R_CONTROL, T

# 列宽（与表头保持一致）：名称列自适应剩余宽度
COL_STATUS = 108
COL_PROTOCOL = 96
COL_LATENCY = 120
COL_ACTION = 142

# 行内徽章固定高度（px）：胶囊半径取半高
# （Qt QSS 中 border-radius 超过高度一半会退化为直角，见 widgets.Pill）
ROW_BADGE_HEIGHT = 22
ROW_BADGE_RADIUS = ROW_BADGE_HEIGHT // 2

# 名称开头的国旗/emoji（如 🇺🇸 / 🇭🇰）；拆成独立图标 + 名称两段，贴近原型
_LEADING_EMOJI = re.compile(
    r"^((?:[\U0001F1E6-\U0001F1FF]{2}|[\U0001F300-\U0001FAFF\u2600-\u27BF][\uFE0F]?))\s*"
)


def split_leading_emoji(name: str) -> tuple[str, str]:
    """拆分节点名的开头 emoji 与正文（纯函数，便于测试）。"""
    match = _LEADING_EMOJI.match(name or "")
    if not match:
        return "", name or ""
    return match.group(1), name[match.end():].strip()


def node_state(
    node: Node, current_id: str, proxy_running: bool = True
) -> tuple[str, str]:
    """状态列文案与视觉类型（current/testing/queued/failed/cancelled/standby）。"""
    if node.is_current or (current_id and node.node_id == current_id):
        if proxy_running:
            return "已连接", "current"
        return "已选择", "selected"
    status = node.test_status
    if status is TestStatus.RUNNING:
        return "测速中", "testing"
    if status is TestStatus.QUEUED:
        return "排队中", "queued"
    if status in (TestStatus.TIMEOUT, TestStatus.FAILED, TestStatus.NOT_SUPPORTED):
        return "无法连接", "failed"
    if status is TestStatus.CANCELLED:
        return "已取消", "cancelled"
    return "待命", "standby"


def latency_display(node: Node) -> tuple[str, str]:
    """延迟列文案与视觉类型（fast/medium/slow/timeout/pending/muted）。"""
    status = node.test_status
    if status is TestStatus.SUCCESS and node.latency_ms is not None:
        ms = node.latency_ms
        if ms < 100:
            return f"{ms} ms", "fast"
        if ms <= 250:
            return f"{ms} ms", "medium"
        return f"{ms} ms", "slow"
    if status is TestStatus.RUNNING:
        return "测速中", "running"
    if status is TestStatus.QUEUED:
        return "排队中", "pending"
    if status is TestStatus.TIMEOUT:
        return "超时", "timeout"
    if status is TestStatus.FAILED:
        return "失败", "timeout"
    if status is TestStatus.NOT_SUPPORTED:
        return "不支持", "timeout"
    if status is TestStatus.CANCELLED:
        return "已取消", "muted"
    if status is TestStatus.UNKNOWN:
        return "无结果", "muted"
    return "未测速", "muted"


class _StateBadge(Styled):
    """状态胶囊：圆点 + 文案（固定高 ROW_BADGE_HEIGHT + 半高半径全圆胶囊）。"""

    def __init__(self, text: str = "", kind: str = "standby", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(ROW_BADGE_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 3, 9, 3)
        layout.setSpacing(5)
        self.dot = QLabel()
        self.dot.setFixedSize(6, 6)
        self.label = QLabel(text)
        layout.addWidget(self.dot)
        layout.addWidget(self.label)
        self.set_state(text, kind)

    def set_state(self, text: str, kind: str) -> None:
        self.label.setText(text)
        if kind == "current":
            bg, fg, dot = T["secondary"], T["on_primary"], T["surface_container_lowest"]
            weight = "600"
        elif kind == "selected":
            bg, fg, dot = T["primary_fixed"], T["primary"], T["primary_container"]
            weight = "600"
        elif kind == "testing":
            bg, fg, dot = T["primary_fixed"], T["primary"], T["primary_container"]
            weight = "600"
        elif kind == "queued":
            bg, fg, dot = T["primary_fixed"], T["on_primary_fixed_variant"], T["primary_fixed_dim"]
            weight = "500"
        elif kind == "failed":
            bg, fg, dot = "transparent", T["tertiary_container"], T["tertiary_container"]
            weight = "600"
        elif kind == "cancelled":
            bg, fg, dot = "transparent", T["on_surface_variant"], T["outline"]
            weight = "500"
        else:  # standby
            bg, fg, dot = "transparent", T["on_surface_variant"], T["outline_variant"]
            weight = "500"
        self.setStyleSheet(f"background:{bg}; border-radius:{ROW_BADGE_RADIUS}px;")
        self.dot.setStyleSheet(
            f"background:{dot}; border-radius:3px; min-width:6px; max-width:6px;"
            f"min-height:6px; max-height:6px;"
        )
        self.label.setStyleSheet(
            f"color:{fg}; font-size:11px; font-weight:{weight};"
            f"background:transparent; font-family:{T['font_stack']};"
        )


class _LatencyBadge(Styled):
    """延迟胶囊（绿<100 / 中性 100-250 / 红>250 / 超时失败红 / 未测速灰）。

    固定高 ROW_BADGE_HEIGHT + 半高半径全圆胶囊（Qt QSS 半径超半高退化直角）。
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(ROW_BADGE_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 3, 10, 3)
        layout.setSpacing(5)
        self.dot = QLabel()
        self.dot.setFixedSize(6, 6)
        self.label = QLabel("—")
        layout.addWidget(self.dot)
        layout.addWidget(self.label)
        self.set_latency("—", "muted")

    def set_latency(self, text: str, kind: str) -> None:
        self.label.setText(text)
        styles = {
            "fast": (T["success_bg"], T["success_deep"], T["secondary"]),
            # medium 按 DESIGN.md 用琥珀（100-250ms），与仪表盘 LatencyChip 一致
            "medium": (T["warning_bg"], T["warning_deep"], T["warning_deep"]),
            "slow": (T["danger_bg"], T["danger_deep"], T["danger_deep"]),
            "timeout": (T["error_container"], T["tertiary_container"], T["tertiary_container"]),
            "running": (T["primary_fixed"], T["primary"], T["primary_container"]),
            # pending（排队中）与 running 同为进行中语义，用浅蓝（对齐 _StateBadge.queued）
            "pending": (T["primary_fixed"], T["primary"], T["primary_container"]),
            "muted": ("transparent", T["on_surface_variant"], T["outline_variant"]),
        }
        bg, fg, dot = styles.get(kind, styles["muted"])
        self.setStyleSheet(f"background:{bg}; border-radius:{ROW_BADGE_RADIUS}px;")
        self.dot.setStyleSheet(
            f"background:{dot}; border-radius:3px; min-width:6px; max-width:6px;"
            f"min-height:6px; max-height:6px;"
        )
        self.label.setStyleSheet(
            f"color:{fg}; font-family:{T['mono_stack']}; font-size:11px; font-weight:600;"
            f"background:transparent;"
        )


class _NodeRow(Styled):
    """单行节点（状态 / 名称+服务器 / 协议 / 延迟 / 操作）。"""

    switchRequested = Signal(str)
    copied = Signal(str)

    def __init__(self, node: Node, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.node = node
        self._switch_target = ""
        self._busy = False
        self.setObjectName("NodeRow")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFixedHeight(56)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(0)

        # --- 状态
        self.status_badge = _StateBadge()
        status_cell = self._fixed_cell(layout, COL_STATUS)
        status_cell.addWidget(self.status_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        # --- 名称 + 服务器
        name_cell = QWidget()
        name_cell.setStyleSheet("background:transparent;")
        name_layout = QHBoxLayout(name_cell)
        name_layout.setContentsMargins(0, 0, 8, 0)
        name_layout.setSpacing(8)
        self.emoji_label = QLabel()
        self.emoji_label.setObjectName("NodeEmoji")
        self.emoji_label.setFixedWidth(20)
        self.emoji_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # 专用字体：emoji 优先取内嵌 Noto Color Emoji（Windows 系统字体无
        # 国旗字形）；字体未注册时逐族回退到应用字体栈，行为与旧版一致。
        # 16px 像素尺寸对齐 Noto CBDT 位图 16px strike，保证小尺寸锐利
        emoji_font = QFont()
        emoji_font.setFamilies([EMOJI_FONT_FAMILY, *APP_FONT_FAMILIES])
        emoji_font.setPixelSize(16)
        self.emoji_label.setFont(emoji_font)
        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        self.name_label = ElidedLabel()
        self.name_label.setObjectName("NodeName")
        self.name_label.setStyleSheet(
            f"color:{T['on_surface']}; font-size:13px; font-weight:600; background:transparent;"
        )
        self.server_label = ElidedLabel()
        self.server_label.setObjectName("NodeServer")
        self.server_label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-family:{T['mono_stack']};"
            f"font-size:11px; font-weight:400; background:transparent;"
        )
        text_col.addWidget(self.name_label)
        text_col.addWidget(self.server_label)
        name_layout.addWidget(self.emoji_label, 0, Qt.AlignmentFlag.AlignVCenter)
        name_layout.addLayout(text_col, 1)
        layout.addWidget(name_cell, 1)

        # --- 协议（原型：浅灰底小圆角标签）
        self.protocol_label = QLabel()
        self.protocol_label.setStyleSheet(
            f"color:{T['on_surface']}; font-family:{T['mono_stack']};"
            f"font-size:11px; font-weight:500; background:{T['surface_container']};"
            f"border-radius:4px; padding:2px 6px;"
        )
        protocol_cell = self._fixed_cell(layout, COL_PROTOCOL)
        protocol_cell.addWidget(self.protocol_label, 0, Qt.AlignmentFlag.AlignVCenter)

        # --- 延迟
        self.latency_badge = _LatencyBadge()
        latency_cell = self._fixed_cell(layout, COL_LATENCY)
        latency_cell.addWidget(self.latency_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        # --- 操作
        action_cell = QWidget()
        action_cell.setStyleSheet("background:transparent;")
        action_layout = QHBoxLayout(action_cell)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.setSpacing(6)
        action_layout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.selected_label = QLabel("已选择")
        self.selected_label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; font-weight:600;"
            f"background:{T['surface_container']}; border-radius:4px; padding:3px 10px;"
        )
        self.switch_button = QPushButton("切换")
        self.switch_button.setObjectName("RowSwitchButton")
        self.switch_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.switch_button.clicked.connect(self._on_switch_clicked)
        self._style_switch_button()
        self.more_button = QPushButton()
        self.more_button.setObjectName("RowMoreButton")
        self.more_button.setIcon(icons.icon("more-vert", T["on_surface_variant"], 16))
        self.more_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_button.clicked.connect(self._show_menu)
        action_layout.addWidget(self.selected_label)
        action_layout.addWidget(self.switch_button)
        action_layout.addWidget(self.more_button)
        action_cell.setFixedWidth(COL_ACTION)
        layout.addWidget(action_cell, 0)

        self.update_node(
            node, current_id="", switch_target="", busy=False, proxy_running=False
        )

    def _style_switch_button(self) -> None:
        """切换按钮样式（行内样式表）。

        必须行内而非仅依赖应用级 QSS：按钮的祖先控件（action_cell 等）带
        裸声明行内样式（如 background:transparent），Qt 会把祖先行内规则
        应用于后代并压过应用级按钮规则——实测应用级
        QPushButton#RowSwitchButton:hover 的蓝色底与白字完全不生效，
        表现为浅色主题下 hover 时"切换"白字落在行的浅灰 hover 底上不可见。
        行内样式表优先级最高，常态/悬停/按下/禁用四态一次写全，主题切换由
        _apply_theme() 重放。
        """
        self.switch_button.setStyleSheet(
            f"""
            QPushButton {{
                background: {T['surface_container']};
                color: {T['on_surface']};
                font-size: 11px;
                font-weight: 600;
                font-family: {T['font_stack']};
                border: none;
                border-radius: {R_CONTROL}px;
                padding: 0 10px;
                min-height: 26px;
                min-width: 52px;
            }}
            QPushButton:hover {{
                background: {T['primary_container']};
                color: {T['on_primary']};
            }}
            QPushButton:pressed {{
                background: {T['primary_pressed']};
                color: {T['on_primary']};
            }}
            QPushButton:disabled {{
                background: {T['surface_container_low']};
                color: {T['text_disabled']};
            }}
            """
        )

    def _apply_theme(self) -> None:
        """重放静态样式（名称/服务器/协议/已选标签 + 切换按钮 + 更多按钮图标）。"""
        self._style_switch_button()
        self.name_label.setStyleSheet(
            f"color:{T['on_surface']}; font-size:13px; font-weight:600; background:transparent;"
        )
        self.server_label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-family:{T['mono_stack']};"
            f"font-size:11px; font-weight:400; background:transparent;"
        )
        self.protocol_label.setStyleSheet(
            f"color:{T['on_surface']}; font-family:{T['mono_stack']};"
            f"font-size:11px; font-weight:500; background:{T['surface_container']};"
            f"border-radius:4px; padding:2px 6px;"
        )
        self.selected_label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; font-weight:600;"
            f"background:{T['surface_container']}; border-radius:4px; padding:3px 10px;"
        )
        self.more_button.setIcon(icons.icon("more-vert", T["on_surface_variant"], 16))

    def retheme(self) -> None:
        """主题切换：静态样式重放（状态/延迟胶囊由 update_node 数据层重放）。"""
        self._apply_theme()

    @staticmethod
    def _fixed_cell(layout: QHBoxLayout, width: int) -> QHBoxLayout:
        cell = QWidget()
        cell.setStyleSheet("background:transparent;")
        cell.setFixedWidth(width)
        cell_layout = QHBoxLayout(cell)
        cell_layout.setContentsMargins(0, 0, 0, 0)
        cell_layout.setSpacing(0)
        cell_layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(cell, 0)
        return cell_layout

    # ------------------------------------------------------------------ 更新
    def update_node(
        self,
        node: Node,
        current_id: str,
        switch_target: str = "",
        busy: bool = False,
        proxy_running: bool = True,
    ) -> None:
        self.node = node
        self._switch_target = switch_target
        self._busy = busy

        emoji, name = split_leading_emoji(node.name)
        self.emoji_label.setText(emoji)
        self.emoji_label.setVisible(bool(emoji))
        self.name_label.setText(name)
        server_text = f"{node.server}:{node.port}" if node.server and node.port else (node.server or "")
        self.server_label.setText(server_text or "未提供服务器地址")
        self.server_label.setVisible(bool(server_text))

        self.protocol_label.setText(node.protocol_label or node.protocol or "未知")

        state_text, state_kind = node_state(node, current_id, proxy_running)
        self.status_badge.set_state(state_text, state_kind)
        latency_text, latency_kind = latency_display(node)
        self.latency_badge.set_latency(latency_text, latency_kind)

        is_current = bool(current_id) and node.node_id == current_id
        target_name = "NodeRowCurrent" if is_current else "NodeRow"
        if self.objectName() != target_name:
            self.setObjectName(target_name)
            self.style().unpolish(self)
            self.style().polish(self)
        self.selected_label.setVisible(is_current)
        self.switch_button.setVisible(not is_current)
        if not is_current:
            if switch_target == node.node_id:
                self.switch_button.setText("切换中…")
                self.switch_button.setEnabled(False)
            else:
                self.switch_button.setText("切换")
                self.switch_button.setEnabled(not busy)

    # ------------------------------------------------------------------ 交互
    def _on_switch_clicked(self) -> None:
        if self.node is not None and self.switch_button.isEnabled():
            self.switchRequested.emit(self.node.node_id)

    def _show_menu(self) -> None:
        menu = QMenu(self)
        copy_name = menu.addAction("复制节点名称")
        copy_server = menu.addAction("复制服务器地址")
        copy_id = menu.addAction("复制节点 ID")
        if not self.node.server:
            copy_server.setEnabled(False)
        chosen = menu.exec(self.more_button.mapToGlobal(QPoint(0, self.more_button.height() + 2)))
        if chosen is None:
            return
        if chosen is copy_name:
            QGuiApplication.clipboard().setText(self.node.name)
            self.copied.emit("已复制节点名称")
        elif chosen is copy_server:
            address = f"{self.node.server}:{self.node.port}" if self.node.port else self.node.server
            QGuiApplication.clipboard().setText(address)
            self.copied.emit("已复制服务器地址")
        elif chosen is copy_id:
            QGuiApplication.clipboard().setText(self.node.node_id)
            self.copied.emit("已复制节点 ID")


class NodeTableCard(Card):
    """节点表格卡片：表头 + 可滚动行区域 + 页脚统计/分页。"""

    switchRequested = Signal(str)
    pageChanged = Signal(int)
    copied = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: dict[str, _NodeRow] = {}
        self._page_node_ids: list[str] = []
        self._page = 1
        self._total_pages = 1
        self._switch_target = ""
        self._busy = False
        self._current_id = ""
        self._empty_title = "暂无节点数据"
        self._empty_description = "路由器未返回节点，请检查 FancySS 配置或订阅状态。"

        body = self.add_body(margins=(0, 0, 0, 0), spacing=0)
        self.body_layout = body

        # --- 表头
        header = Styled()
        header.setObjectName("TableHeaderRow")
        header.setFixedHeight(36)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 0, 16, 0)
        header_layout.setSpacing(0)
        self._header_label(header_layout, "状态", COL_STATUS)
        self._header_label(header_layout, "节点名称", 0, stretch=True, left_padding=28)
        self._header_label(header_layout, "协议", COL_PROTOCOL)
        self._header_label(header_layout, "延迟", COL_LATENCY)
        self._header_label(header_layout, "操作", COL_ACTION, align_right=True)
        body.addWidget(header, 0)

        # --- 行区域
        self.scroll = QScrollArea()
        self.scroll.setObjectName("NodeTableScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(
            f"QScrollArea#NodeTableScroll {{ background:{T['surface_container_lowest']}; border:none; }}"
            f"QScrollArea#NodeTableScroll > QWidget > QWidget {{ background:{T['surface_container_lowest']}; }}"
        )
        self.body_container = QWidget()
        self.body_container.setObjectName("NodeTableBody")
        self.rows_layout = QVBoxLayout(self.body_container)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(0)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(self.body_container)
        body.addWidget(self.scroll, 1)

        # 空状态（覆盖在滚动区上方的独立控件，行存在时隐藏）
        self.empty_state = self._build_empty()
        body.addWidget(self.empty_state, 1)
        self.empty_state.hide()

        # --- 页脚
        footer = Styled()
        footer.setObjectName("TableFooter")
        footer.setFixedHeight(44)
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(16, 0, 12, 0)
        footer_layout.setSpacing(8)
        self.stats_label = ElidedLabel("共 0 个节点")
        self.stats_label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-family:{T['mono_stack']};"
            f"font-size:11px; font-weight:500; background:transparent;"
        )
        footer_layout.addWidget(self.stats_label, 1)

        self.pagination = QHBoxLayout()
        self.pagination.setSpacing(2)
        self.prev_button = QPushButton()
        self.prev_button.setObjectName("PageArrow")
        self.prev_button.setIcon(icons.icon("chevron-left", T["on_surface_variant"], 14))
        self.prev_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_button.clicked.connect(lambda: self._go_relative(-1))
        self.next_button = QPushButton()
        self.next_button.setObjectName("PageArrow")
        self.next_button.setIcon(icons.icon("chevron-right", T["on_surface_variant"], 14))
        self.next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_button.clicked.connect(lambda: self._go_relative(1))
        self.page_buttons: list[QPushButton] = []
        self.pagination.addWidget(self.prev_button)
        self.page_buttons_box = QHBoxLayout()
        self.page_buttons_box.setSpacing(2)
        self.pagination.addLayout(self.page_buttons_box)
        self.pagination.addWidget(self.next_button)
        footer_layout.addLayout(self.pagination)
        body.addWidget(footer, 0)

    @staticmethod
    def _header_label(
        layout: QHBoxLayout,
        text: str,
        width: int,
        stretch: bool = False,
        align_right: bool = False,
        left_padding: int = 0,
    ) -> None:
        label = QLabel(text)
        label.setObjectName("TableHeader")
        if align_right:
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        else:
            label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if width:
            label.setFixedWidth(width)
        if left_padding:
            label.setContentsMargins(left_padding, 0, 0, 0)
        layout.addWidget(label, 1 if stretch else 0)

    def _build_empty(self) -> QWidget:
        from ui.components.widgets import EmptyState

        return EmptyState(
            self._empty_title,
            self._empty_description,
            icon_name="server",
        )

    # ------------------------------------------------------------------ 数据
    def set_empty_hint(self, title: str, description: str) -> None:
        self._empty_title = title
        self._empty_description = description
        self.empty_state.set_texts(title, description)

    def retheme(self) -> None:
        """主题切换：重放滚动区/页脚静态样式与各行静态样式。

        状态/延迟胶囊颜色由页面层随后的数据刷新（update_node）重放。
        """
        self.scroll.setStyleSheet(
            f"QScrollArea#NodeTableScroll {{ background:{T['surface_container_lowest']}; border:none; }}"
            f"QScrollArea#NodeTableScroll > QWidget > QWidget {{ background:{T['surface_container_lowest']}; }}"
        )
        self.stats_label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-family:{T['mono_stack']};"
            f"font-size:11px; font-weight:500; background:transparent;"
        )
        self.prev_button.setIcon(icons.icon("chevron-left", T["on_surface_variant"], 14))
        self.next_button.setIcon(icons.icon("chevron-right", T["on_surface_variant"], 14))
        for row in self._rows.values():
            row.retheme()
        self.empty_state.retheme()
        super().retheme()  # Card 头部图标

    def set_content(
        self,
        page: PageSlice,
        current_id: str,
        stats: NodeStats,
        switch_target: str = "",
        busy: bool = False,
        proxy_running: bool = True,
    ) -> None:
        """更新表格内容；同一页节点集合不变时只刷新行内容（避免闪烁）。"""
        self._switch_target = switch_target
        self._busy = busy
        self._current_id = current_id
        self._page = page.page
        self._total_pages = page.total_pages
        node_ids = [node.node_id for node in page.nodes]

        if node_ids != self._page_node_ids:
            self._rebuild_rows(page.nodes, current_id, proxy_running)
            self.scroll.verticalScrollBar().setValue(0)
        else:
            for node in page.nodes:
                row = self._rows.get(node.node_id)
                if row is not None:
                    row.update_node(
                        node, current_id, switch_target, busy, proxy_running
                    )

        has_rows = bool(page.nodes)
        self.scroll.setVisible(has_rows)
        self.empty_state.setVisible(not has_rows)
        if not has_rows:
            self.empty_state.set_texts(self._empty_title, self._empty_description)

        self._update_footer(page, stats)
        self._update_pagination(page)

    def _rebuild_rows(
        self, nodes: Iterable[Node], current_id: str, proxy_running: bool
    ) -> None:
        # 清空旧行（保留末尾 stretch）
        while self.rows_layout.count() > 1:
            item = self.rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._rows.clear()
        self._page_node_ids = []
        for node in nodes:
            row = _NodeRow(node)
            row.switchRequested.connect(self.switchRequested.emit)
            row.copied.connect(self.copied.emit)
            row.update_node(
                node, current_id, self._switch_target, self._busy, proxy_running
            )
            self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
            self._rows[node.node_id] = row
            self._page_node_ids.append(node.node_id)

    def update_rows(
        self,
        nodes: Iterable[Node],
        current_id: str,
        switch_target: str = "",
        busy: bool = False,
        proxy_running: bool = True,
    ) -> None:
        """只更新当前可见行（测速轮询用，不改变顺序）。"""
        self._switch_target = switch_target
        self._busy = busy
        self._current_id = current_id
        for node in nodes:
            row = self._rows.get(node.node_id)
            if row is not None:
                row.update_node(
                    node, current_id, switch_target, busy, proxy_running
                )

    # ------------------------------------------------------------------ 页脚
    def _update_footer(self, page: PageSlice, stats: NodeStats) -> None:
        if page.total_items == 0:
            text = "共 0 个节点"
        elif page.total_pages == 1:
            text = f"显示 {page.total_items} 个节点"
        else:
            text = (
                f"显示 {page.total_items} 个节点中的第 "
                f"{page.start_index}-{page.end_index} 个"
            )
        if stats.fastest is not None:
            name = stats.fastest.name
            if len(name) > 22:
                name = name[:21] + "…"
            text += f"  |  最快节点: {name} ({stats.fastest.latency_ms} ms)"
        else:
            text += "  |  最快节点: —"
        if stats.average_ms is not None:
            text += f"  |  平均延迟: {stats.average_ms} ms"
        else:
            text += "  |  平均延迟: —"
        self.stats_label.setText(text)

    def _update_pagination(self, page: PageSlice) -> None:
        for button in self.page_buttons:
            self.page_buttons_box.removeWidget(button)
            button.deleteLater()
        self.page_buttons.clear()
        # 同时清掉上一轮生成的省略号标签（它们不在 page_buttons 列表中）
        while self.page_buttons_box.count():
            item = self.page_buttons_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.prev_button.setEnabled(page.page > 1)
        self.next_button.setEnabled(page.page < page.total_pages)
        for number in self._page_numbers(page.page, page.total_pages):
            if number == 0:
                ellipsis = QLabel("…")
                ellipsis.setStyleSheet(
                    f"color:{T['on_surface_variant']}; font-size:11px; background:transparent;"
                )
                ellipsis.setFixedWidth(16)
                ellipsis.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.page_buttons_box.addWidget(ellipsis)
                continue
            button = QPushButton(str(number))
            button.setObjectName("PageButton")
            button.setCheckable(True)
            button.setChecked(number == page.page)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, n=number: self.pageChanged.emit(n))
            self.page_buttons_box.addWidget(button)
            self.page_buttons.append(button)

    @staticmethod
    def _page_numbers(current: int, total: int) -> list[int]:
        """生成页码序列；0 表示省略号。最多展示 7 个位置。"""
        if total <= 7:
            return list(range(1, total + 1))
        if current <= 4:
            return [1, 2, 3, 4, 5, 0, total]
        if current >= total - 3:
            return [1, 0, total - 4, total - 3, total - 2, total - 1, total]
        return [1, 0, current - 1, current, current + 1, 0, total]

    def _go_relative(self, delta: int) -> None:
        target = self._page + delta
        if 1 <= target <= self._total_pages:
            self.pageChanged.emit(target)

    @property
    def row_count(self) -> int:
        return len(self._rows)