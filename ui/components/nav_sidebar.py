"""左侧导航栏（原型：240px 固定宽度、图标 + 文本、白色选中卡片、左侧主蓝指示条）。

结构：
- 导航项：仪表盘 / 节点管理 / 设置（Fluent 风格：透明底、悬停浅白、选中白卡片）；
- 底部插件运行状态卡：国外连接 / 国内连接（开启 IPv6 代理时多一行国外IPv6）/
  检测时间（数据来自 statusctl/status-tool 原生探测链路，随仪表盘同步状态刷新）。
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui import icons
from ui.components.widgets import Styled
from ui.theme import T


class _StatusRow(QWidget):
    """插件运行状态卡中的单行：左标签 + 右状态值（✓ 延迟 / X / —）。

    颜色随状态变化（成功绿/失败红/未知灰），主题切换时按当前状态重放。
    """

    def __init__(self, label_text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("background:transparent;")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.label = QLabel(label_text)
        self.value = QLabel("—")
        self._ok: bool | None = None
        self._apply_theme()
        layout.addWidget(self.label)
        layout.addStretch(1)
        layout.addWidget(self.value)

    def _apply_theme(self) -> None:
        self.label.setStyleSheet(
            f"color:{T['on_surface_variant']}; font-size:11px; background:transparent;"
        )
        if self._ok is True:
            color = T["secondary"]
        elif self._ok is False:
            color = T["tertiary_container"]
        else:
            color = T["on_surface_variant"]
        self.value.setStyleSheet(
            f"color:{color}; font-size:11px; font-weight:600;"
            f"font-family:{T['mono_stack']}; background:transparent;"
        )

    def set_result(self, ok: bool | None, value_text: str) -> None:
        self._ok = ok
        self.value.setText(value_text)
        self._apply_theme()

    def retheme(self) -> None:
        self._apply_theme()


class NavItem(QPushButton):
    """导航项：图标 + 文本 + 选中指示条。"""

    def __init__(self, icon_name: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("NavItem")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(40)
        self.setIconSize(QSize(19, 19))
        self._icon_name = icon_name
        self._indicator = QLabel(self)
        self._indicator.setFixedSize(3, 18)
        self._indicator.setStyleSheet(
            f"background:{T['primary_container']}; border-radius:1px;"
        )
        self._indicator.hide()
        self._apply_icon(False)

    def _apply_icon(self, checked: bool) -> None:
        color = T["primary"] if checked else T["on_surface_variant"]
        self.setIcon(icons.icon(self._icon_name, color, 19))

    def set_checked_visual(self, checked: bool) -> None:
        self._apply_icon(checked)
        self._indicator.setVisible(checked)
        self._position_indicator()

    def retheme(self) -> None:
        """主题切换：重放选中指示条与图标（保持当前选中态）。"""
        self._indicator.setStyleSheet(
            f"background:{T['primary_container']}; border-radius:1px;"
        )
        self._apply_icon(self.isChecked())

    def _position_indicator(self) -> None:
        self._indicator.move(0, max(0, (self.height() - self._indicator.height()) // 2))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._position_indicator()


class NavSidebar(QWidget):
    """左侧导航：导航项 + 底部插件运行状态卡。

    信号 navSelected(str) 携带页面键（"dashboard" / "nodes" / "settings"）。
    """

    navSelected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("NavSidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(240)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 12, 10, 12)
        root.setSpacing(6)

        # --- 导航项
        self._items: dict[str, NavItem] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for key, icon_name, text in (
            ("dashboard", "grid", "仪表盘"),
            ("nodes", "server", "节点管理"),
            ("settings", "settings", "设置"),
        ):
            item = NavItem(icon_name, text, self)
            self._group.addButton(item)
            self._items[key] = item
            root.addWidget(item)
            item.toggled.connect(lambda checked, k=key: self._on_toggled(k, checked))

        root.addStretch(1)

        # --- 底部插件运行状态卡（国外连接 / 国内连接 / 检测时间；
        #     开启 IPv6 代理时自动显示国外IPv6 行，显示格式对齐 Web 控制台）
        card = Styled(self)
        card.setObjectName("NavInfoCard")
        self._info_card = card
        self._info_card_style = (
            f"QWidget#NavInfoCard {{ background:{T['surface_container_lowest']};"
            f" border:1px solid {T['card_border']}; border-radius:8px; }}"
        )
        card.setStyleSheet(self._info_card_style)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 10, 12, 10)
        card_layout.setSpacing(7)
        self._status_rows: list[_StatusRow] = []
        self.row_foreign = self._status_row(card_layout, "国外连接")
        self.row_foreign6 = self._status_row(card_layout, "国外IPv6")
        self.row_foreign6.hide()  # 仅开启 IPv6 代理的 payload 出现国外IPv6 行时显示
        self.row_china = self._status_row(card_layout, "国内连接")
        divider = QWidget()
        divider.setFixedHeight(1)
        self._divider = divider
        divider.setStyleSheet(f"background:{T['card_border']};")
        card_layout.addWidget(divider)
        self.row_time = self._status_row(card_layout, "检测时间")
        root.addWidget(card)

    def _status_row(self, layout: QVBoxLayout, label_text: str) -> _StatusRow:
        row = _StatusRow(label_text, self)
        self._status_rows.append(row)
        layout.addWidget(row)
        return row

    @staticmethod
    def _probe_value(ok: bool | None, latency_ms: int | None) -> str:
        """格式化单行状态值（对齐 Web 控制台：✓ + 延迟 / X / —）。"""
        if ok is None:
            return "—"
        if not ok:
            return "X"
        return f"✓ {latency_ms} ms" if latency_ms is not None else "✓"

    def set_connectivity(self, probe) -> None:
        """用一次探测结果刷新插件运行状态卡（probe: ConnectivityProbe | None）。"""
        if probe is None:
            for row in self._status_rows:
                row.set_result(None, "—")
            self.row_foreign6.hide()
            return
        self.row_foreign.set_result(
            probe.foreign_ok, self._probe_value(probe.foreign_ok, probe.foreign_latency_ms)
        )
        self.row_china.set_result(
            probe.china_ok, self._probe_value(probe.china_ok, probe.china_latency_ms)
        )
        if probe.ipv6_mode:
            self.row_foreign6.set_result(
                probe.foreign6_ok,
                self._probe_value(probe.foreign6_ok, probe.foreign6_latency_ms),
            )
            self.row_foreign6.show()
        else:
            self.row_foreign6.hide()
        self.row_time.set_result(None, probe.timestamp or "—")

    def retheme(self) -> None:
        """主题切换：重放信息卡/分隔线/各信息行/导航项样式。"""
        self._info_card_style = (
            f"QWidget#NavInfoCard {{ background:{T['surface_container_lowest']};"
            f" border:1px solid {T['card_border']}; border-radius:8px; }}"
        )
        self._info_card.setStyleSheet(self._info_card_style)
        self._divider.setStyleSheet(f"background:{T['card_border']};")
        for row in self._status_rows:
            row.retheme()
        for item in self._items.values():
            item.retheme()

    def _on_toggled(self, key: str, checked: bool) -> None:
        if checked:
            for k, item in self._items.items():
                item.set_checked_visual(k == key)
            self.navSelected.emit(key)

    def select(self, key: str) -> None:
        """程序化切换选中页（会触发 navSelected 信号，由主窗口去重）。"""
        item = self._items.get(key)
        if item is not None:
            item.setChecked(True)