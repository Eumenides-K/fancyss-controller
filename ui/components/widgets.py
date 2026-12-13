"""通用 UI 组件库：按 docs/prototype 视觉规范实现的原生控件。

组件清单（对应原型元素）：
- Card            白色圆角卡片（Layer 1：白底 + 1px 边框 + 轻投影），支持标题头
- Pill            圆角徽章（计数、版本、状态等；胶囊或小圆角块）
- StatusPill      带状态圆点的状态指示（"当前活动节点"等），无边框透明背景
- Dot             状态圆点
- LatencyChip     延迟指示徽章（绿 <100ms / 琥珀 100-250ms / 红 >250ms 或超时）
- SelectBox       原型中的 select（只读输入框 + 弹出菜单 + 右侧箭头）
- SegmentedBar    分段选择（界面主题）
- ToggleSwitch    Fluent 拨动开关（开机自启）
- Spinner         旋转加载圆环（测速进度面板）
- EmptyState      空状态占位
- Toast           页面级浮动提示（操作成功 / 失败反馈）
- ConfirmDialog   程序风格确认弹窗（无边框圆角卡片 + 主/次按钮，2026-12-05 新增）
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui import icons
from ui.theme import PILL_HEIGHT, R_CONTROL, R_PILL, T


def _qss_border(color: str, alpha_pct: int) -> str:
    """把 hex 令牌色转成 QSS 的 rgba(...) 串（QSS 不支持 #RRGGBBAA）。"""
    from PySide6.QtGui import QColor

    c = QColor(color)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {alpha_pct}%)"


def retheme_icon(label, icon_name: str, color: str, size: int) -> None:
    """按当前主题色重画 QLabel 图标（retheme 时统一重放）。"""
    label.setPixmap(icons.icon(icon_name, color, size).pixmap(size, size))


class Styled(QWidget):
    """带 WA_StyledBackground 的容器基类。

    Qt 默认不为纯 QWidget 绘制 QSS 背景/边框，必须显式开启该属性，
    否则卡片、导航栏等容器的背景色会全部丢失。
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)


class ElidedLabel(QLabel):
    """单行省略标签：空间不足时用 … 截断，避免表格/卡片文字溢出。

    QLabel 原生不会做省略号处理；节点名称、服务器地址等长度不可控，
    统一用该控件保证布局稳定。
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full_text = text or ""
        super().setText(self._full_text)
        self.update()

    def full_text(self) -> str:
        return self._full_text

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._full_text:
            super().paintEvent(event)
            return
        from PySide6.QtWidgets import QStyleOptionFrame

        option = QStyleOptionFrame()
        self.initStyleOption(option)
        painter = QPainter(self)
        painter.setFont(self.font())
        metrics = painter.fontMetrics()
        elided = metrics.elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, max(0, self.contentsRect().width())
        )
        painter.setPen(option.palette.color(self.foregroundRole()))
        painter.drawText(
            self.contentsRect(),
            int(self.alignment().value),
            elided,
        )
        painter.end()

# ---------------------------------------------------------------------------
# 卡片
# ---------------------------------------------------------------------------


class Card(Styled):
    """白色圆角卡片（原型：bg-surface-container-lowest rounded-xl shadow-sm）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(16)
        shadow.setOffset(0, 2)
        shadow.setColor(QColor(0, 0, 0, 38))
        self.setGraphicsEffect(shadow)
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(0)
        self._header: Optional[QWidget] = None
        self._body: Optional[QWidget] = None
        # 头部图标引用：(图标容器, 图标名, 颜色令牌键, 尺寸)，主题切换时重画
        self._header_icons: list[tuple[QLabel, str, str, int]] = []

    def add_header(self, icon_name: str, title: str, trailing_icon: str = "") -> QHBoxLayout:
        """添加卡片头（灰底 + 图标 + 标题），返回头部右侧可用布局。"""
        self._header = Styled(self)
        self._header.setObjectName("CardHeader")
        header_layout = QHBoxLayout(self._header)
        header_layout.setContentsMargins(16, 10, 16, 10)
        header_layout.setSpacing(8)
        icon_label = QLabel(self._header)
        icon_label.setPixmap(icons.icon(icon_name, T["primary"], 20).pixmap(20, 20))
        icon_label.setFixedSize(QSize(20, 20))
        self._header_icons.append((icon_label, icon_name, "primary", 20))
        title_label = QLabel(title, self._header)
        title_label.setObjectName("CardTitle")
        header_layout.addWidget(icon_label)
        header_layout.addWidget(title_label)
        header_layout.addStretch(1)
        if trailing_icon:
            trailing_label = QLabel(self._header)
            trailing_label.setPixmap(icons.icon(trailing_icon, T["on_surface_variant"], 18).pixmap(18, 18))
            trailing_label.setFixedSize(QSize(18, 18))
            self._header_icons.append((trailing_label, trailing_icon, "on_surface_variant", 18))
            header_layout.addWidget(trailing_label)
        self._root.addWidget(self._header, 0)  # 卡片头不随拉伸变高
        return header_layout

    def retheme(self) -> None:
        """主题切换：重画卡片头部图标（正文走全局 QSS）。"""
        for label, icon_name, color_key, size in self._header_icons:
            retheme_icon(label, icon_name, T[color_key], size)

    def add_body(self, margins: tuple[int, int, int, int] = (16, 16, 16, 16), spacing: int = 8) -> QVBoxLayout:
        """添加卡片主体容器，返回其垂直布局。"""
        self._body = QWidget(self)
        layout = QVBoxLayout(self._body)
        layout.setContentsMargins(*margins)
        layout.setSpacing(spacing)
        self._root.addWidget(self._body, 1)  # 额外空间进入主体，头部保持紧凑
        return layout


# ---------------------------------------------------------------------------
# 徽章 / 胶囊
# ---------------------------------------------------------------------------


class Pill(QLabel):
    """圆角徽章（原型 rounded-full 胶囊 / rounded 小圆角块）。

    bg/fg 默认取当前主题的 primary_fixed/primary。radius 缺省为半高胶囊。

    Qt QSS 关键限制：border-radius 超过控件高度一半时圆角整体失效
    （退化为直角，与 CSS 的自动钳制不同），因此徽章必须固定高度，
    且半径 ≤ 高度的一半；胶囊样式取“固定高 20px + 半径 10px”（PILL_HEIGHT / R_PILL）。
    """

    def __init__(
        self,
        text: str = "",
        bg: str | None = None,
        fg: str | None = None,
        mono: bool = True,
        bold: bool = True,
        radius: int | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._mono = mono
        # radius=None → 半高胶囊；显式传 radius 用于原型中的小圆角块（如 4px）
        self._radius = R_PILL if radius is None else radius
        self.setFixedHeight(PILL_HEIGHT)
        bg = T["primary_fixed"] if bg is None else bg
        fg = T["primary"] if fg is None else fg
        font_family = T["mono_stack"] if mono else T["font_stack"]
        weight = "600" if bold else "400"
        size = 11 if mono else 12
        self.setStyleSheet(
            f"background:{bg}; color:{fg}; border-radius:{self._radius}px; padding:2px 10px;"
            f"font-family:{font_family}; font-size:{size}px; font-weight:{weight};"
        )
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_colors(self, bg: str, fg: str) -> None:
        font_family = T["mono_stack"] if self._mono else T["font_stack"]
        self.setStyleSheet(
            f"background:{bg}; color:{fg}; border-radius:{self._radius}px; padding:2px 10px;"
            f"font-family:{font_family}; font-size:{11 if self._mono else 12}px; font-weight:600;"
        )


class Dot(QLabel):
    """状态圆点。"""

    def __init__(
        self, color: str | None = None, diameter: int = 8, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._diameter = diameter
        self.setFixedSize(diameter, diameter)
        self.set_color(T["secondary"] if color is None else color)

    def set_color(self, color: str) -> None:
        self.setStyleSheet(
            f"background:{color}; border-radius:{self._diameter // 2}px; min-width:{self._diameter}px;"
            f"min-height:{self._diameter}px; max-width:{self._diameter}px; max-height:{self._diameter}px;"
        )


class StatusPill(Styled):
    """状态圆点 + 文本（原型：当前活动节点 / 后台服务运行中）；无边框透明背景。"""

    def __init__(self, text: str = "", dot_color: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(6)
        dot_color = T["secondary"] if dot_color is None else dot_color
        self.dot = Dot(dot_color, 8)
        self.label = QLabel(text)
        self.label.setStyleSheet(
            f"font-family:{T['mono_stack']}; font-size:11px; font-weight:600;"
            f"color:{T['on_surface']}; background:transparent;"
        )
        layout.addWidget(self.dot)
        layout.addWidget(self.label)
        # text_color 用 None 表示"跟随当前主题的 on_surface"：若在签名默认值
        # 里写 T["on_surface"]，Python 会在类定义时求值并永久冻结为浅色黑
        # （深色模式下文字为黑不可见的根因）
        self._last_state: tuple[str, str, str | None] = (text, dot_color, None)
        self._apply_bg()

    def _apply_bg(self) -> None:
        # 2026-12-02 反馈：去掉白底胶囊容器与描边，仅保留状态圆点 + 文本。
        self.setStyleSheet("background:transparent; border:none;")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

    def set_state(
        self, text: str, dot_color: str, text_color: str | None = None
    ) -> None:
        self._last_state = (text, dot_color, text_color)
        self._apply_bg()  # 背景同步重放：主题切换后由全局状态刷新驱动，不残留旧主题底
        self._apply_state()

    def _apply_state(self) -> None:
        text, dot_color, text_color = self._last_state
        self.label.setText(text)
        self.label.setStyleSheet(
            f"font-family:{T['mono_stack']}; font-size:11px; font-weight:600;"
            f"color:{text_color or T['on_surface']}; background:transparent;"
        )
        self.dot.set_color(dot_color)

    def retheme(self) -> None:
        """主题切换：重放胶囊背景与最近一次状态。"""
        self._apply_bg()
        self._apply_state()


class LatencyChip(QLabel):
    """延迟指示徽章（DESIGN.md：绿 <100 / 琥珀 100-250 / 红 >250 或超时）。

    固定高 PILL_HEIGHT + 半径 R_PILL 胶囊
    （Qt QSS 半径超半高会退化为直角，见 Pill 说明）。
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(PILL_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_latency(self, latency_ms: Optional[int], timed_out: bool = False) -> None:
        if timed_out:
            self._apply(T["danger_bg"], T["danger_deep"], "超时")
        elif latency_ms is None:
            self._apply(T["surface_container_high"], T["on_surface_variant"], "未测速")
        elif latency_ms < 100:
            self._apply(T["success_bg"], T["success_deep"], f"{latency_ms} ms")
        elif latency_ms <= 250:
            self._apply(T["warning_bg"], T["warning_deep"], f"{latency_ms} ms")
        else:
            self._apply(T["danger_bg"], T["danger_deep"], f"{latency_ms} ms")

    def _apply(self, bg: str, fg: str, text: str) -> None:
        self.setText(text)
        self.setStyleSheet(
            f"background:{bg}; color:{fg}; border-radius:{R_PILL}px; padding:2px 10px;"
            f"font-family:{T['mono_stack']}; font-size:11px; font-weight:600;"
        )


# ---------------------------------------------------------------------------
# 选择控件
# ---------------------------------------------------------------------------


class SelectBox(QLineEdit):
    """原型中的 <select>：只读输入框 + 右侧箭头 + 弹出菜单选择。

    信号 currentTextChanged(str) 在用户选择后发射。
    """

    currentTextChanged = Signal(str)

    def __init__(self, placeholder: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setText(placeholder)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._items: list[tuple[str, str]] = []  # (显示文本, 保存值)
        self._value: str = ""
        self._trailing_icon_name = ""
        self._arrow = QLabel(self)
        self._arrow.setPixmap(icons.icon("chevron-down", T["on_surface_variant"], 14).pixmap(14, 14))
        self._arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._trailing_icon: QLabel | None = None
        self._sync_arrow()

    def set_leading_icon(self, icon_name: str) -> None:
        """左侧小图标（如排序的上下箭头）。"""
        self._trailing_icon_name = icon_name
        self._trailing_icon = QLabel(self)
        self._trailing_icon.setPixmap(icons.icon(icon_name, T["on_surface_variant"], 14).pixmap(14, 14))
        self._trailing_icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._sync_arrow()

    def retheme(self) -> None:
        """主题切换：重画箭头与前置图标。"""
        retheme_icon(self._arrow, "chevron-down", T["on_surface_variant"], 14)
        if self._trailing_icon is not None and self._trailing_icon_name:
            retheme_icon(
                self._trailing_icon, self._trailing_icon_name, T["on_surface_variant"], 14
            )

    def set_items(self, items: list[tuple[str, str]], current: str = "") -> None:
        self._items = list(items)
        self._value = current
        if not current and items:
            self._value = items[0][1]
            self.setText(items[0][0])
            return
        for text, value in items:
            if value == current:
                self.setText(text)
                return

    def current_value(self) -> str:
        """当前选中项的保存值（未匹配时返回空串）。"""
        return self._value

    def mousePressEvent(self, event) -> None:  # noqa: N802（Qt 命名）
        if event.button() == Qt.MouseButton.LeftButton:
            self._popup()
        super().mousePressEvent(event)

    def _popup(self) -> None:
        if not self._items:
            return
        menu = QMenu(self)
        for text, value in self._items:
            action = menu.addAction(text)
            action.setData(value)
            action.setCheckable(True)
            action.setChecked(value == self._value)
        menu.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # 弹出菜单宽度与控件一致，避免长选项被截断
        menu.setMinimumWidth(self.width())
        global_pos = self.mapToGlobal(QPoint(0, self.height() + 4))
        chosen = menu.exec(global_pos)
        if chosen is not None:
            for text, value in self._items:
                if value == chosen.data():
                    self.setText(text)
                    self._value = value
                    self.currentTextChanged.emit(value)
                    break

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_arrow()

    def _sync_arrow(self) -> None:
        if not self._arrow:
            return
        arrow_size = 14
        if self._trailing_icon is not None:
            self._trailing_icon.move(10, (self.height() - arrow_size) // 2)
            self._arrow.move(self.width() - arrow_size - 10, (self.height() - arrow_size) // 2)
        else:
            self._arrow.move(self.width() - arrow_size - 10, (self.height() - arrow_size) // 2)
        if self._trailing_icon is not None:
            self.setTextMargins(30, 0, arrow_size + 20, 0)
        else:
            self.setTextMargins(12, 0, arrow_size + 18, 0)


class SegmentedBar(Styled):
    """分段选择（原型：界面主题 浅色/深色/跟随系统）。"""

    currentChanged = Signal(str)

    def __init__(self, items: list[tuple[str, str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SegmentedBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(0)
        self._buttons: dict[str, QPushButton] = {}
        for text, value in items:
            button = QPushButton(text)
            button.setObjectName("SegmentButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, v=value: self.select(v, emit=True))
            layout.addWidget(button)
            self._buttons[value] = button
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def select(self, value: str, emit: bool = False) -> None:
        for key, button in self._buttons.items():
            button.setChecked(key == value)
        if emit:
            self.currentChanged.emit(value)


class ToggleSwitch(Styled):
    """Fluent 拨动开关。

    - 小号（默认）：设置页 40×20 轨道 + 16px 滑块；
    - 大号（large=True）：仪表盘代理核心卡 44×24 轨道 + 20px 滑块。
    开关态配色（原型仪表盘 proxySwitch 规格）：关闭 = 浅灰轨道
    `bg-surface-container-high` + 白滑块（软阴影 + 细描边保证轮廓可见）；
    开启 = 主色蓝轨 `bg-primary-container` + 白滑块。
    支持禁用态（操作进行中禁用，禁用时半透明）。
    """

    toggled = Signal(bool)

    def __init__(
        self,
        checked: bool = False,
        large: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._track_w, self._track_h = (44, 24) if large else (40, 20)
        self._thumb = 20 if large else 16
        self._margin = 2
        self._travel = self._track_w - self._thumb - 2 * self._margin
        self.setFixedSize(self._track_w, self._track_h)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._checked = checked
        self._thumb_x = self._travel + self._margin if checked else float(self._margin)
        self._animation = QPropertyAnimation(self, b"thumbX")
        self._animation.setDuration(150)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._update_stylesheet()

    def _update_stylesheet(self) -> None:
        # 原型规格：关闭态为浅灰轨道 bg-surface-container-high + 白滑块；
        # 在卡片上补 1px 灰描边（≈Win11 原生拨动开关关闭态）。
        radius = self._track_h // 2
        track = (
            T["primary_container"] if self._checked else T["surface_container_high"]
        )
        border = (
            "transparent" if self._checked else _qss_border(T["track_border"], 45)
        )
        self.setStyleSheet(
            f"background:{track}; border-radius:{radius}px;"
            f"border:1px solid {border};"
        )

    def retheme(self) -> None:
        """主题切换：重放轨道样式。"""
        self._update_stylesheet()

    def _get_thumb_x(self) -> float:
        return self._thumb_x

    def _set_thumb_x(self, value: float) -> None:
        self._thumb_x = value
        self.update()

    # Qt 元对象属性：QPropertyAnimation 仅识别 Property 注册的属性，
    # 纯 Python @property 对其不可见（会报 non-existing property 警告且动画无效）
    thumbX = Property(float, _get_thumb_x, _set_thumb_x)

    def is_checked(self) -> bool:
        return self._checked

    def set_checked(self, checked: bool, emit: bool = True) -> None:
        if checked == self._checked:
            return
        self._checked = checked
        self._start_animation()
        self._update_stylesheet()
        if emit:
            self.toggled.emit(checked)

    def _start_animation(self) -> None:
        target = (
            self._travel + self._margin if self._checked else float(self._margin)
        )
        self._animation.stop()
        self._animation.setStartValue(self._thumb_x)
        self._animation.setEndValue(target)
        self._animation.start()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self.set_checked(not self._checked)
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            painter.setOpacity(0.45)
        # 垂直居中：margin 2px（轨道边框画在轨道内部，不占滑块空间）
        offset = (self._track_h - self._thumb) / 2
        rect = QRectF(
            self._thumb_x, float(offset), float(self._thumb), float(self._thumb)
        )
        # 白滑块下方 1px 软阴影（原型 after:shadow 等效），灰轨/蓝轨上均有立体感
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 38))
        painter.drawEllipse(rect.translated(0.0, 1.0))
        # 白色滑块；关闭态白贴浅灰轨道对比弱，补 1px 灰描边保证轮廓可见
        painter.setBrush(QColor("#ffffff"))
        if self._checked:
            painter.drawEllipse(rect)
        else:
            pen_color = QColor(T["track_border"])
            pen_color.setAlpha(150)
            painter.setPen(QPen(pen_color, 1.0))
            painter.drawEllipse(rect)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._update_stylesheet()


# ---------------------------------------------------------------------------
# 加载 / 空态 / 提示
# ---------------------------------------------------------------------------


class MiniProgressBar(QWidget):
    """6px 迷你进度条（原型：路由器卡 CPU/内存占用，轨道 surface-container）。

    color=None（默认）时进度颜色随主题令牌 primary_container 变化。
    """

    def __init__(self, color: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._color: str | None = color
        self._percent = 0
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._apply()

    def set_percent(self, percent: int) -> None:
        self._percent = max(0, min(100, int(percent)))
        self._apply()

    def retheme(self) -> None:
        """主题切换：重放轨道底色。"""
        self._apply()

    def _apply(self) -> None:
        self.setStyleSheet(
            f"background:{T['surface_container']}; border-radius:3px;"
        )
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._color or T["primary_container"]))
        width = int(self.width() * self._percent / 100)
        if width > 0:
            painter.drawRoundedRect(
                QRectF(0, 0, float(width), float(self.height())), 3.0, 3.0
            )


class SparkBars(QWidget):
    """三根递增竖条装饰（原型：节点卡迷你统计框内的柱状装饰）。

    color=None 时用当前主题主色（主题切换自动跟随）。"""

    def __init__(self, color: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color: str | None = color
        self.setFixedSize(18, 14)

    def set_color(self, color: str | None) -> None:
        self._color = color
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._color or T["primary"]))
        heights = (6, 10, 14)
        for index, height in enumerate(heights):
            x = 2 + index * 6
            painter.drawRoundedRect(
                QRectF(float(x), float(14 - height), 3.0, float(height)), 1.0, 1.0
            )


class Spinner(QWidget):
    """旋转加载圆环（原型测速进度面板：浅蓝底圆 + 主蓝旋转弧）。"""

    def __init__(self, diameter: int = 28, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(diameter, diameter)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._tick)

    def _tick(self) -> None:
        self._angle = (self._angle + 30) % 360
        self.update()

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(T["primary_fixed"]))
        painter.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 8, 8)
        pen = QPen(QColor(T["primary"]))
        pen.setWidth(2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        margin = 7
        rect = QRectF(margin, margin, self.width() - 2 * margin, self.height() - 2 * margin)
        painter.drawArc(rect, -self._angle * 16, 100 * 16)


class EmptyState(QWidget):
    """空状态占位（数据库图标 + 标题 + 说明）。"""

    def __init__(
        self,
        title: str,
        description: str,
        hint: str = "",
        icon_name: str = "database",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 36, 32, 36)
        layout.setSpacing(8)

        self._icon_name = icon_name
        self._icon_label = QLabel()
        self._icon_label.setPixmap(icons.icon(icon_name, T["outline_variant"], 44).pixmap(44, 44))
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("BodyStrong")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.desc_label = QLabel(description)
        self.desc_label.setObjectName("Caption")
        self.desc_label.setWordWrap(True)
        self.desc_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint_label: QLabel | None = None

        layout.addWidget(self._icon_label, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.title_label)
        layout.addWidget(self.desc_label)
        if hint:
            self._hint_label = QLabel(hint)
            self._hint_label.setStyleSheet(
                f"color:{T['text_disabled']}; font-size:12px; background:transparent;"
            )
            self._hint_label.setWordWrap(True)
            self._hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(self._hint_label)

    def set_texts(self, title: str, description: str) -> None:
        """更新空状态文案（筛选无结果 / 未连接等场景复用同一控件）。"""
        self.title_label.setText(title)
        self.desc_label.setText(description)

    def retheme(self) -> None:
        """主题切换：重放占位图标与提示行样式。"""
        retheme_icon(self._icon_label, self._icon_name, T["outline_variant"], 44)
        if self._hint_label is not None:
            self._hint_label.setStyleSheet(
                f"color:{T['text_disabled']}; font-size:12px; background:transparent;"
            )


class Toast(QWidget):
    """页面右上角浮动提示（成功 / 失败 / 信息），自动消失。"""

    def __init__(self, text: str, kind: str = "info", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        colors = {
            "success": (T["success_bg"], T["success_deep"], "check-circle"),
            "error": (T["error_container"], T["on_error_container"], "error-circle"),
            "warning": (T["warning_bg"], T["warning_deep"], "alert"),
            "info": (T["primary_fixed"], T["primary"], "info"),
        }
        bg, fg, icon_name = colors.get(kind, colors["info"])
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # 浮动提示仅保留淡色底与圆角，不加描边（避免看起来像文本框）
        self.setStyleSheet(
            f"background:{bg}; color:{fg}; border-radius:8px;"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 16, 8)
        layout.setSpacing(8)
        icon_label = QLabel()
        icon_label.setPixmap(icons.icon(icon_name, fg, 16).pixmap(16, 16))
        text_label = QLabel(text)
        text_label.setWordWrap(True)
        text_label.setStyleSheet(f"color:{fg}; font-size:12px; background:transparent;")
        layout.addWidget(icon_label)
        layout.addWidget(text_label)
        self.adjustSize()

        screen = parent.window() if parent is not None else None
        if screen is not None:
            self.setParent(screen)
            x = screen.width() - self.width() - 24
            self.move(x, 16)
        self.show()
        QTimer.singleShot(4200, self.deleteLater)
        self.raise_()

    def adjust_width(self, max_width: int = 420) -> None:
        self.setMaximumWidth(max_width)
        self.setMinimumWidth(min(self.sizeHint().width(), max_width))


# ---------------------------------------------------------------------------
# 确认弹窗
# ---------------------------------------------------------------------------


class ConfirmDialog(QDialog):
    """程序风格确认弹窗（无边框圆角卡片 + Fluent 主/次按钮）。

    替代原生 QMessageBox：原生部分（链接样式按钮、渐变问号图标、系统标题栏）
    与程序 Fluent/M3 视觉不一致，此组件按程序设计令牌自绘——
    - 卡片：白底 + 1px 边框 + 8px 圆角 + 投影（同 Card 令牌）；
    - 图标盒：primary_fixed 圆角方块 + 主色线性图标（同仪表盘卡头）；
    - 按钮：复用全局 QSS 的 StandardButton / PrimaryButton 实体按钮；
    - 防误触：焦点与回车默认「取消」，Escape 同样走取消。

    用法：`if ConfirmDialog(...).exec(): ...`（exec 返回 True = 确认）。
    """

    def __init__(
        self,
        title: str,
        message: str,
        confirm_text: str = "确认",
        cancel_text: str = "取消",
        icon_name: str = "info",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        # 无边框但保留语义标题（无障碍 / Alt+Tab / 任务管理器可见）
        self.setWindowTitle(title)
        self.setWindowFlags(
            Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint
        )
        # 透明窗口底：外层留白绘投影，卡片圆角外完全透明
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 10, 18, 18)  # 预留投影空间
        card = Styled()
        card.setObjectName("Card")  # 复用全局 #Card：白底 + 1px 边框 + 8px 圆角
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(16)
        shadow.setOffset(0, 2)
        shadow.setColor(QColor(0, 0, 0, 38))
        card.setGraphicsEffect(shadow)
        root.addWidget(card)

        body = QVBoxLayout(card)
        body.setContentsMargins(20, 20, 20, 18)
        body.setSpacing(14)

        # 标题行：primary_fixed 图标盒 + 标题（同仪表盘卡头视觉）
        head = QHBoxLayout()
        head.setSpacing(12)
        icon_box = QLabel(card)
        icon_box.setPixmap(icons.icon(icon_name, T["primary"], 20).pixmap(20, 20))
        icon_box.setFixedSize(QSize(36, 36))
        icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_box.setStyleSheet(
            f"background:{T['primary_fixed']}; border-radius:8px;"
        )
        title_label = QLabel(title, card)
        title_label.setStyleSheet(
            f"font-size:15px; font-weight:600; color:{T['on_surface']};"
            "background:transparent;"
        )
        head.addWidget(icon_box, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(title_label, 1, Qt.AlignmentFlag.AlignVCenter)
        body.addLayout(head)

        message_label = QLabel(message, card)
        message_label.setWordWrap(True)
        message_label.setStyleSheet(
            f"font-size:13px; color:{T['on_surface_variant']};"
            "background:transparent;"
        )
        body.addWidget(message_label)

        # 按钮行：右下角，次按钮在前、主按钮在后（Windows 惯例）
        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        button_row.addStretch(1)
        self.cancel_button = QPushButton(cancel_text, card)
        self.cancel_button.setObjectName("StandardButton")
        self.cancel_button.setMinimumWidth(96)
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.clicked.connect(self.reject)
        self.confirm_button = QPushButton(confirm_text, card)
        self.confirm_button.setObjectName("PrimaryButton")
        self.confirm_button.setIcon(icons.icon(icon_name, "#ffffff", 16))
        self.confirm_button.setMinimumWidth(96)
        self.confirm_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.confirm_button.clicked.connect(self.accept)
        button_row.addWidget(self.cancel_button)
        button_row.addWidget(self.confirm_button)
        body.addLayout(button_row)

        # 防误触：回车 / 焦点默认「取消」；Escape 由 QDialog 默认走 reject
        self.cancel_button.setDefault(True)
        self.cancel_button.setFocus()

        self.setFixedWidth(460)  # 正文两行换行的稳定宽度，避免单行过扁
        self.adjustSize()
