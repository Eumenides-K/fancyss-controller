"""设置页（原型：docs/prototype/settings_fancyss_controller）。

Phase 1 功能：
- 凭证配置：路由器 IP / 端口 / 用户名编辑，实时保存写回 config.yaml
  （防抖后落盘；「保存」按钮额外执行一次 SSH 测试连接，结果回显在凭证配置卡左下）；
- 测试 SSH 连接：后台执行探测 + FancySS 环境检测并回显结果；
- 通用：界面主题（浅色 / 深色 / 跟随系统，即选即生效并持久化）、
  开机自启（保存时写入/删除当前用户注册表 Run 启动项，utils/autostart.py）；
- 认证方式（PRD 2.3.1/AC014 修订版）：密钥 = Windows OpenSSH 免密（不保存凭据）；
  密码 = paramiko 通道，可选「记住密码」经 Windows DPAPI 加密保存（仅当前
  Windows 账户可解密），未开启时密码仅会话内存。
"""

from __future__ import annotations

import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.config import AppConfig, RouterConfig, ApplicationConfig, LoggingConfig, SshConfig
from ui import icons
from ui.components.widgets import Card, Pill, SegmentedBar, SelectBox, StatusPill, ToggleSwitch
from ui.theme import T
from utils.paths import config_path

_IP_OR_HOST = re.compile(
    r"^(\d{1,3}(\.\d{1,3}){3}|[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9-]+)*)$"
)


class IconLineEdit(QLineEdit):
    """带右侧装饰图标的输入框（原型：lan / badge 图标）。"""

    def __init__(self, icon_name: str, mono: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        if mono:
            self.setProperty("mono", True)
        self._deco = QLabel(self)
        self._deco.setPixmap(icons.icon(icon_name, T["on_surface_variant"], 16).pixmap(16, 16))
        self._deco.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def retheme(self) -> None:
        """主题切换：重画装饰图标。"""
        self._deco.setPixmap(
            icons.icon(self._icon_name, T["on_surface_variant"], 16).pixmap(16, 16)
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._deco.move(self.width() - 26, (self.height() - 16) // 2)
        self.setTextMargins(12, 0, 30, 0)


class _RadioOptionRow(QWidget):
    """认证方式选项行（原型：圆点 + 标题），可点击选中。

    caption / badge 为空时不渲染对应元素，仅显示标题。
    """

    selected = Signal(str)  # 携带选项值（key / password）

    def __init__(
        self,
        value: str,
        title: str,
        caption: str = "",
        badge: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._value = value
        self._checked = False
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(12)
        layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self._dot = QLabel()
        self._dot.setFixedSize(16, 16)
        # 勾必须严格居中：QLabel 默认左对齐，会让 10px 图标偏到左侧
        self._dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._dot)

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        self._title_label = QLabel(title)
        text_col.addWidget(self._title_label)
        self._caption_label: QLabel | None = None
        if caption:
            self._caption_label = QLabel(caption)
            text_col.addWidget(self._caption_label)
        layout.addLayout(text_col)
        layout.addStretch(1)

        self._badge_label: QLabel | None = None
        self._badge_text = badge
        if badge:
            self._badge_label = QLabel()
            layout.addWidget(self._badge_label)
        self._apply_visual()

    def value(self) -> str:
        return self._value

    def is_selected(self) -> bool:
        return self._checked

    def set_selected(self, checked: bool) -> None:
        if checked != self._checked:
            self._checked = checked
            self._apply_visual()

    def retheme(self) -> None:
        """主题切换：重放选中态视觉。"""
        self._apply_visual()

    def _apply_visual(self) -> None:
        if self._caption_label is not None:
            self._caption_label.setStyleSheet(
                f"color:{T['on_surface_variant']}; font-size:12px; background:transparent;"
            )
        if self._checked:
            self._dot.setStyleSheet(
                f"background:{T['primary_container']}; border-radius:8px;"
                f"min-width:16px; min-height:16px; max-width:16px; max-height:16px;"
            )
            # 只画对勾主体：蓝底圆点已是圆形，再叠 check-circle 会出现内外双圈
            self._dot.setPixmap(
                icons.pixmap_icon("check", "#ffffff", 12, stroke_width=3)
            )
            self._title_label.setStyleSheet(
                f"color:{T['on_surface']}; font-size:14px; font-weight:600; background:transparent;"
            )
            badge_bg, badge_fg = T["primary_fixed"], T["primary"]
            badge_font = "600"
        else:
            self._dot.setStyleSheet(
                f"background:{T['surface_container_highest']}; border-radius:8px;"
                f"min-width:16px; min-height:16px; max-width:16px; max-height:16px;"
            )
            self._dot.setPixmap(QPixmap())
            self._title_label.setStyleSheet(
                f"color:{T['on_surface']}; font-size:14px; background:transparent;"
            )
            badge_bg, badge_fg = "transparent", T["on_surface_variant"]
            badge_font = "400"
        self.setStyleSheet(
            f"background:{T['surface_container_low'] if self._checked else 'transparent'};"
            f"border-radius:8px;"
        )
        if self._badge_label is not None:
            # 固定高 20px + 半径 10px 胶囊（Qt QSS 半径超半高会退化直角）
            self._badge_label.setText(self._badge_text)
            self._badge_label.setFixedHeight(20)
            self._badge_label.setStyleSheet(
                f"background:{badge_bg}; color:{badge_fg}; border-radius:10px;"
                f"padding:2px 10px; font-size:12px; font-weight:{badge_font};"
            )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and not self._checked:
            self.set_selected(True)
            self.selected.emit(self._value)
        super().mousePressEvent(event)


class SettingsPage(QWidget):
    """设置页。"""

    testRequested = Signal()
    saveRequested = Signal()
    themeChanged = Signal(str)
    authMethodChanged = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsPage")

        scroll = QScrollArea(self)
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("ContentRoot")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)
        scroll.setWidget(content)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)

        layout.addWidget(self._build_header())
        columns = QHBoxLayout()
        columns.setSpacing(16)
        self._credential_card = self._build_credential_card()
        self._general_card = self._build_general_card()
        columns.addWidget(self._credential_card, 1, Qt.AlignmentFlag.AlignTop)
        columns.addWidget(self._general_card, 1, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(columns, 1)
        self._footer_card = self._build_footer_card()
        layout.addWidget(self._footer_card)
        # 主题状态登记（retheme 重放用）
        self._test_last: tuple[bool, str] | None = None

    # ---------------------------------------------------------------- 主题
    def retheme(self) -> None:
        """主题切换：重放本页全部内联样式与图标（表单内容不受影响）。"""
        # 输入框装饰图标 / 下拉箭头 / 开关轨道
        self.host_input.retheme()
        self.username_input.retheme()
        self.refresh_interval_select.retheme()
        self.remember_toggle.retheme()
        self.autostart_toggle.retheme()
        # 认证选项行
        self.auth_key_row.retheme()
        self.auth_password_row.retheme()
        # 静态标签样式
        for separator in getattr(self, "_separators", ()):
            separator.setStyleSheet(f"background:{T['card_border']};")
        # 按钮图标（主按钮白图标不随主题变化）
        self.test_button.setIcon(icons.icon("plug", T["on_surface_variant"], 16))
        self.toggle_password_visibility_btn.setIcon(
            icons.icon(
                "eye-slash" if self._password_visible else "eye",
                T["on_surface_variant"], 18,
            )
        )
        # 连接结果 / 状态胶囊（重放最近一次状态）
        if self._test_last is not None:
            self.set_test_result(*self._test_last)
        else:
            self.connection_status.setStyleSheet(
                f"color:{T['secondary']}; font-size:11px; font-family:{T['mono_stack']}; background:transparent;"
            )
        self.service_pill.retheme()
        # 底部保存路径图标
        if getattr(self, "_footer_icon", None) is not None:
            self._footer_icon.setPixmap(
                icons.icon("cloud-check", T["secondary"], 18).pixmap(18, 18)
            )
        # 卡片头图标（Card.retheme）
        for card in (self._credential_card, self._general_card, self._footer_card):
            card.retheme()

    # ---------------------------------------------------------------- 页头
    def _build_header(self) -> QWidget:
        header = QWidget()
        layout = QHBoxLayout(header)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title = QLabel("设置")
        title.setObjectName("DisplayTitle")
        subtitle = QLabel("系统设置与运行参数")
        subtitle.setObjectName("CaptionStrong")
        title_row.addWidget(title)
        title_row.addWidget(subtitle)
        layout.addLayout(title_row)
        layout.addStretch(1)
        self.service_pill = StatusPill("状态未知", T["outline_variant"])
        layout.addWidget(self.service_pill)
        return header

    # ---------------------------------------------------------------- 凭证配置卡
    def _build_credential_card(self) -> QWidget:
        card = Card()
        card.add_header("router", "凭证配置")
        body = card.add_body(margins=(16, 16, 16, 16), spacing=14)

        # --- 网关 IP + 端口（两个标签均位于各自输入框左上，原型布局）
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        ip_label = QLabel("路由器网关 IP")
        ip_label.setObjectName("CaptionStrong")
        port_label = QLabel("端口")
        port_label.setObjectName("CaptionStrong")
        grid.addWidget(ip_label, 0, 0)
        grid.addWidget(port_label, 0, 1)

        self.host_input = IconLineEdit("lan")
        self.host_input.setMinimumHeight(32)
        self.port_input = QLineEdit()
        self.port_input.setProperty("mono", True)
        self.port_input.setMinimumHeight(32)
        grid.addWidget(self.host_input, 1, 0)
        grid.addWidget(self.port_input, 1, 1)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 1)
        body.addLayout(grid)

        # --- 用户名
        user_col = QVBoxLayout()
        user_col.setSpacing(6)
        user_label = QLabel("SSH 登录用户名")
        user_label.setObjectName("CaptionStrong")
        self.username_input = IconLineEdit("user")
        self.username_input.setMinimumHeight(32)
        user_col.addWidget(user_label)
        user_col.addWidget(self.username_input)
        body.addLayout(user_col)

        # --- 认证方式
        auth_col = QVBoxLayout()
        auth_col.setSpacing(8)
        auth_label = QLabel("认证方式")
        auth_label.setObjectName("CaptionStrong")
        auth_col.addWidget(auth_label)
        self.auth_password_row = _RadioOptionRow(
            "password",
            "密码认证",
        )
        self.auth_key_row = _RadioOptionRow(
            "key",
            "密钥认证",
        )
        self.auth_password_row.selected.connect(self._on_auth_selected)
        self.auth_key_row.selected.connect(self._on_auth_selected)
        auth_col.addWidget(self.auth_password_row)
        auth_col.addWidget(self.auth_key_row)

        # 密码输入区（仅密码认证时显示；可选「记住密码」经 DPAPI 加密落盘）
        self.password_block = QWidget()
        password_layout = QVBoxLayout(self.password_block)
        password_layout.setContentsMargins(0, 0, 0, 0)
        password_layout.setSpacing(6)
        password_label = QLabel("SSH 密码")
        password_label.setObjectName("CaptionStrong")
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setMinimumHeight(32)

        # 明文显示切换按钮
        self._password_visible = False
        self.toggle_password_visibility_btn = QPushButton()
        self.toggle_password_visibility_btn.setObjectName("StandardButton")
        self.toggle_password_visibility_btn.setFixedSize(32, 32)
        self.toggle_password_visibility_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_password_visibility_btn.setIcon(icons.icon("eye", T["on_surface_variant"], 18))
        self.toggle_password_visibility_btn.clicked.connect(self._toggle_password_visibility)

        password_input_row = QHBoxLayout()
        password_input_row.setSpacing(0)
        password_input_row.addWidget(self.password_input, 1)
        password_input_row.addWidget(self.toggle_password_visibility_btn)
        password_layout.addLayout(password_input_row)
        self._password_placeholder_default = "输入路由器 SSH 密码…"
        self._password_placeholder_saved = "已记住密码，输入可覆盖…"
        self.password_input.setPlaceholderText(self._password_placeholder_default)

        # 记住密码开关（PRD AC014 修订版：Windows DPAPI 加密保存）
        remember_row = QHBoxLayout()
        remember_row.setSpacing(12)
        remember_title = QLabel("记住密码")
        remember_title.setObjectName("BodyStrong")
        remember_row.addWidget(remember_title)
        remember_row.addStretch(1)
        self.remember_toggle = ToggleSwitch()
        remember_row.addWidget(self.remember_toggle)

        password_layout.addWidget(password_label)
        password_layout.addLayout(remember_row)
        auth_col.addWidget(self.password_block)
        body.addLayout(auth_col)

        # --- 底部：连接状态 + 操作
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.connection_status = QLabel("")
        self.connection_status.setStyleSheet(
            f"color:{T['secondary']}; font-size:11px; font-family:{T['mono_stack']}; background:transparent;"
        )
        actions.addWidget(self.connection_status)
        actions.addStretch(1)
        self.test_button = QPushButton(" 测试 SSH 连接")
        self.test_button.setObjectName("StandardButton")
        self.test_button.setIcon(icons.icon("plug", T["on_surface_variant"], 16))
        self.test_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_button.clicked.connect(self.testRequested.emit)
        self.save_button = QPushButton(" 保存")
        self.save_button.setObjectName("PrimaryButton")
        self.save_button.setIcon(icons.icon("save", "#ffffff", 16))
        self.save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_button.clicked.connect(self.saveRequested.emit)
        actions.addWidget(self.test_button)
        actions.addWidget(self.save_button)
        body.addLayout(actions)
        return card

    # ---------------------------------------------------------------- 通用卡
    def _build_general_card(self) -> QWidget:
        card = Card()
        card.add_header("tune", "通用")
        body = card.add_body(margins=(16, 16, 16, 16), spacing=16)

        # 界面主题
        theme_row = QHBoxLayout()
        theme_row.setSpacing(12)
        theme_col = QVBoxLayout()
        theme_col.setSpacing(1)
        theme_title = QLabel("界面主题")
        theme_title.setObjectName("BodyStrong")
        theme_caption = QLabel("视觉界面外观样式")
        theme_caption.setObjectName("Caption")
        theme_col.addWidget(theme_title)
        theme_col.addWidget(theme_caption)
        theme_row.addLayout(theme_col)
        theme_row.addStretch(1)
        self.theme_segment = SegmentedBar(
            [("浅色", "light"), ("深色", "dark"), ("跟随系统", "auto")]
        )
        self.theme_segment.currentChanged.connect(self._on_theme_changed)
        theme_row.addWidget(self.theme_segment)
        body.addLayout(theme_row)

        separator = QWidget()
        separator.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        separator.setFixedHeight(1)
        separator.setStyleSheet(f"background:{T['card_border']};")
        body.addWidget(separator)
        self._separators: list[QWidget] = [separator]

        # 状态刷新间隔（仪表盘自动刷新周期；0 表示关闭自动刷新）
        interval_row = QHBoxLayout()
        interval_row.setSpacing(12)
        interval_col = QVBoxLayout()
        interval_col.setSpacing(1)
        interval_title = QLabel("状态刷新间隔")
        interval_title.setObjectName("BodyStrong")
        interval_caption = QLabel("仪表盘与连接状态的自动刷新周期")
        interval_caption.setObjectName("Caption")
        interval_col.addWidget(interval_title)
        interval_col.addWidget(interval_caption)
        interval_row.addLayout(interval_col)
        interval_row.addStretch(1)
        self.refresh_interval_select = SelectBox()
        self.refresh_interval_select.setFixedWidth(118)
        self.refresh_interval_select.set_items(
            [
                ("15 秒", "15"),
                ("30 秒", "30"),
                ("60 秒", "60"),
                ("关闭", "0"),
            ],
            current="30",
        )
        interval_row.addWidget(self.refresh_interval_select)
        body.addLayout(interval_row)

        separator2 = QWidget()
        separator2.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        separator2.setFixedHeight(1)
        separator2.setStyleSheet(f"background:{T['card_border']};")
        body.addWidget(separator2)
        self._separators.append(separator2)

        # 开机自启
        autostart_row = QHBoxLayout()
        autostart_row.setSpacing(12)
        autostart_col = QVBoxLayout()
        autostart_col.setSpacing(1)
        autostart_title = QLabel("开机自启")
        autostart_title.setObjectName("BodyStrong")
        autostart_caption = QLabel("随系统启动")
        autostart_caption.setObjectName("Caption")
        autostart_col.addWidget(autostart_title)
        autostart_col.addWidget(autostart_caption)
        autostart_row.addLayout(autostart_col)
        autostart_row.addStretch(1)
        self.autostart_toggle = ToggleSwitch()
        autostart_row.addWidget(self.autostart_toggle)
        body.addLayout(autostart_row)
        return card

    # ---------------------------------------------------------------- 底部应用卡
    def _build_footer_card(self) -> QWidget:
        card = Card()
        body = card.add_body(margins=(16, 10, 16, 10), spacing=0)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)

        self.reset_button = QPushButton("恢复默认")
        self.reset_button.setObjectName("StandardButton")
        self.reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_button.clicked.connect(self._reset_defaults)
        row.addWidget(self.reset_button)
        body.addLayout(row)
        return card

    # ---------------------------------------------------------------- 数据绑定
    def load_from_config(self, config: AppConfig) -> None:
        self.host_input.setText(config.router.host)
        self.port_input.setText(str(config.router.port))
        self.username_input.setText(config.router.username)
        self.theme_segment.select(config.application.theme)
        interval_value = str(config.application.refresh_interval)
        interval_items = [
            ("15 秒", "15"),
            ("30 秒", "30"),
            ("60 秒", "60"),
            ("关闭", "0"),
        ]
        if interval_value not in {value for _text, value in interval_items}:
            interval_items.insert(3, (f"{interval_value} 秒", interval_value))
        self.refresh_interval_select.set_items(interval_items, current=interval_value)
        self.autostart_toggle.set_checked(config.application.autostart, emit=False)
        self.set_auth_method(config.ssh.auth_method, notify=False)
        self.remember_toggle.set_checked(config.ssh.remember_password, emit=False)

    def set_auth_method(self, method: str, notify: bool = True) -> None:
        """切换认证方式展示（key / password）。"""
        method = method if method in ("key", "password") else "password"
        self.auth_key_row.set_selected(method == "key")
        self.auth_password_row.set_selected(method == "password")
        self.password_block.setVisible(method == "password")
        if notify:
            self.authMethodChanged.emit(method)

    def _on_auth_selected(self, value: str) -> None:
        self.set_auth_method(value, notify=False)
        self.authMethodChanged.emit(value)

    @property
    def auth_method(self) -> str:
        return "password" if self.auth_password_row.is_selected() else "key"

    def password(self) -> str:
        """当前输入的密码（会话内存使用；仅保存设置时按需经 DPAPI 加密落盘）。"""
        return self.password_input.text() or ""

    def remember_password(self) -> bool:
        """「记住密码」开关状态（保存后写入 config.yaml 的 ssh.remember_password）。"""
        return self.remember_toggle.is_checked()

    def set_remembered_password(self, remembered: bool) -> None:
        """标记本机已保存密码（启动时由主窗口注入；仅影响占位文案，不回显明文）。"""
        self.password_input.setPlaceholderText(
            self._password_placeholder_saved if remembered else self._password_placeholder_default
        )

    def _toggle_password_visibility(self) -> None:
        """切换密码明文/密文显示。"""
        self._password_visible = not self._password_visible
        self.password_input.setEchoMode(
            QLineEdit.EchoMode.Normal if self._password_visible else QLineEdit.EchoMode.Password
        )
        self.toggle_password_visibility_btn.setIcon(
            icons.icon("eye-slash" if self._password_visible else "eye", T["on_surface_variant"], 18)
        )

    def collect(self, base: AppConfig) -> AppConfig:
        """从表单收集配置（在 base 基础上覆盖表单字段；不含密码）。"""
        return AppConfig(
            router=RouterConfig(
                host=self.host_input.text().strip(),
                port=int(self.port_input.text().strip() or 22),
                username=self.username_input.text().strip(),
            ),
            ssh=SshConfig(
                executable=base.ssh.executable,
                auth_method=self.auth_method,
                remember_password=self.remember_password(),
                connect_timeout=base.ssh.connect_timeout,
                command_timeout=base.ssh.command_timeout,
            ),
            application=ApplicationConfig(
                refresh_interval=self.refresh_interval(),
                theme=self._theme_value,
                autostart=self.autostart_toggle.is_checked(),
            ),
            logging=LoggingConfig(
                level=base.logging.level,
                max_size_mb=base.logging.max_size_mb,
                backup_count=base.logging.backup_count,
            ),
        )

    def refresh_interval(self) -> int:
        value = self.refresh_interval_select.current_value() or "30"
        try:
            return max(0, int(value))
        except ValueError:
            return 30

    @property
    def _theme_value(self) -> str:
        # SegmentedBar.select 会在未匹配时保持原样；这里从按钮反查
        for value, button in self.theme_segment._buttons.items():  # noqa: SLF001
            if button.isChecked():
                return value
        return "auto"

    def _on_theme_changed(self, value: str) -> None:
        self.themeChanged.emit(value)

    def validate_form(self, require_password: bool = False) -> str:
        """返回空串表示校验通过，否则为错误提示。

        require_password=True：用于"测试连接"，密码认证时必须已输入密码。
        """
        host = self.host_input.text().strip()
        if not host:
            return "路由器网关 IP 不能为空"
        if not _IP_OR_HOST.match(host):
            return f"路由器网关 IP 格式不正确：{host}"
        port_text = self.port_input.text().strip()
        if not port_text.isdigit() or not (1 <= int(port_text) <= 65535):
            return f"SSH 端口需为 1~65535 的数字，当前值：{port_text!r}"
        if not self.username_input.text().strip():
            return "SSH 登录用户名不能为空"
        if require_password and self.auth_method == "password" and not self.password():
            return "已选择密码认证，请先输入 SSH 密码"
        return ""

    # ---------------------------------------------------------------- 状态回显
    def set_test_result(self, ok: bool, message: str) -> None:
        self._test_last = (ok, message)
        if ok:
            self.connection_status.setText(message)
            color = T["secondary"]
        else:
            text = message if len(message) <= 120 else message[:119] + "…"
            self.connection_status.setText(text)
            color = T["tertiary_container"]
        self.connection_status.setStyleSheet(
            f"color:{color}; font-size:11px; font-family:{T['mono_stack']}; background:transparent;"
        )

    def set_service_pill(self, text: str, color: str) -> None:
        self.service_pill.set_state(text, color)

    def set_busy(self, busy: bool, busy_text: str = "正在测试连接…") -> None:
        self.test_button.setEnabled(not busy)
        self.save_button.setEnabled(not busy)
        if busy:
            self.connection_status.setText(busy_text)
            self.connection_status.setStyleSheet(
                f"color:{T['primary']}; font-size:11px; font-family:{T['mono_stack']}; background:transparent;"
            )

    def _reset_defaults(self) -> None:
        """恢复默认（重置表单即触发实时保存，默认值按实时保存机制落盘）。"""
        self.host_input.setText(RouterConfig().host)
        self.port_input.setText(str(RouterConfig().port))
        self.username_input.setText(RouterConfig().username)
        self.theme_segment.select(ApplicationConfig().theme)
        self.refresh_interval_select.set_items(
            [
                ("15 秒", "15"),
                ("30 秒", "30"),
                ("60 秒", "60"),
                ("关闭", "0"),
            ],
            current="30",
        )
        self.autostart_toggle.set_checked(ApplicationConfig().autostart, emit=False)
        self.password_input.clear()
        self.set_auth_method("key", notify=True)
