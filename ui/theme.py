"""UI 主题：把 docs/prototype/fluent_desktop_control_system/DESIGN.md 的设计令牌
映射为 QSS（令牌色值与原型 HTML 内嵌 Tailwind 配置完全一致）。

主题体系（PRD 3.5.2）：浅色 / 深色 / 跟随系统。
- TOKENS_LIGHT：原型令牌原值；TOKENS_DARK：Fluent 深色（Win11 暗色表面层级
  + 品牌蓝按钮 + 提亮强调色），键集合与浅色完全一致；
- T 是可原位替换的令牌字典：所有 `from ui.theme import T` 的既有引用在
  主题切换时自动读取新色值（无需重新 import）；
- ThemeController：解析偏好（light/dark/auto）为实际配色，auto 时监听
  Qt 的 colorSchemeChanged 实时跟随系统（Qt 6.8+ API，缺失时回退读取
  Windows 注册表 AppsUseLightTheme）；
- 切换配色时同步调用 QStyleHints.setColorScheme 联动标题栏/QMessageBox 等
  原生部分。关键约束：setColorScheme(light/dark) 是应用级覆盖，会让
  colorScheme() 与 colorSchemeChanged 都“冻”在该值上不再反映系统——因此
  auto 模式必须保持 Unknown（解除覆盖、交还系统），仅显式 light/dark 设置覆盖。

字体策略（按平台自动选择，见下方 FONT_STACK / MONO_STACK / APP_FONT_FAMILIES）：
- Windows：正文英文 Tahoma，中文 Microsoft YaHei（微软雅黑）；
- macOS：正文英文 Times New Roman，中文 STXihei（华文细黑）；
- 等宽（IP/端口/延迟/日志）：Cascadia Mono → JetBrains Mono → Consolas，
  末尾追加平台中文字体作为中文回退；
- emoji（国旗等）：Windows 系统字体无国旗字形（区域指示符对只渲染为
  字母对），启动时注册内嵌 Noto Color Emoji（ui/fonts.py）并在各栈末尾
  追加该族名，Qt 逐字形回退后国旗/新 emoji 由 Noto 彩色渲染；
  macOS 原生支持（Apple Color Emoji），栈不追加；
圆角（原型 Tailwind 覆盖值）：卡片 8px、按钮/输入 4px。胶囊徽章取
"固定高 20px + 半径 10px（半高）"——Qt QSS 的 border-radius 超过
控件高度一半时会整体失效退化为直角（不像 CSS 自动钳制为半高），
因此胶囊必须成对约束高度与半径。
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication

# ---------------------------------------------------------------------------
# 设计令牌（docs/prototype/fluent_desktop_control_system/DESIGN.md）
# ---------------------------------------------------------------------------
# 平台字体栈：英文族在前（优先命中），中文族在后（承接中文回退）。
# Qt 按列表顺序逐族匹配：英文字形由首族提供，中文字形由后面的中文字族提供。
if sys.platform == "darwin":
    # macOS：英文 Times New Roman；中文 STXihei（华文细黑，两种族名写法都列出）
    FONT_STACK = '"Times New Roman","STXihei","华文细黑",serif'
    MONO_STACK = (
        '"Cascadia Mono","JetBrains Mono","Consolas",'
        '"STXihei","华文细黑",monospace'
    )
    APP_FONT_FAMILIES = ("Times New Roman", "STXihei", "华文细黑")
else:
    # Windows（及其他平台默认策略）：英文 Tahoma；中文 Microsoft YaHei（微软雅黑）。
    # 末尾追加内嵌 Noto Color Emoji（见 ui/fonts.py）：Windows 系统字体缺国旗
    # 字形，栈尾 emoji 族承接逐字形回退；文件缺失时 Qt 跳过未注册族名，无副作用
    FONT_STACK = '"Tahoma","Microsoft YaHei","Noto Color Emoji",sans-serif'
    MONO_STACK = (
        '"Cascadia Mono","JetBrains Mono","Consolas",'
        '"Microsoft YaHei","Noto Color Emoji",monospace'
    )
    APP_FONT_FAMILIES = ("Tahoma", "Microsoft YaHei", "Noto Color Emoji")

TOKENS_LIGHT = {
    # 表面层级
    "surface": "#f9f9f9",                  # 窗口底色 / 页面背景
    "surface_container_lowest": "#ffffff",  # 卡片 / 浮层
    "surface_container_low": "#f3f3f3",     # 导航底、输入框底、卡片头
    "surface_container": "#eeeeee",         # 标准按钮、次要徽章
    "surface_container_high": "#e8e8e8",    # 悬停
    "surface_container_highest": "#e2e2e2",
    "surface_variant": "#e2e2e2",
    # 文本
    "on_surface": "#1a1c1c",
    "on_surface_variant": "#414752",
    "outline": "#717783",
    "outline_variant": "#c1c6d4",
    "text_disabled": "#a0a0a0",
    # 主色（蓝）
    "primary": "#004f96",
    "primary_container": "#0067c0",         # 主按钮 / 选中态
    "primary_hover": "#0078d4",
    "primary_pressed": "#005a9e",
    "on_primary": "#ffffff",
    "primary_fixed": "#d5e3ff",             # 浅蓝徽章底
    "primary_fixed_dim": "#a6c8ff",
    "on_primary_fixed_variant": "#004787",
    # 成功（绿）
    "secondary": "#006e05",
    "secondary_fixed": "#94fa81",
    "on_secondary_fixed_variant": "#005303",
    "success_deep": "#0f7b0f",
    "success_bg": "#e7f4e9",
    # 警示（琥珀）
    "warning_deep": "#ca5010",
    "warning_bg": "#fff4ce",
    # 危险（红）
    "tertiary_container": "#c42b1c",
    "error_container": "#ffdad6",
    "on_error_container": "#93000a",
    "danger_deep": "#c42b1c",
    "danger_bg": "#fde7e9",
    # 卡片边框（DESIGN.md Layer 1）
    "card_border": "#e5e5e5",
    "flyout_border": "#dcdcdc",
    # 交互表面
    "row_hover": "#f7f8fa",
    "row_current": "rgba(213, 227, 255, 0.38)",
    "row_current_hover": "rgba(213, 227, 255, 0.58)",
    "nav_hover": "rgba(255, 255, 255, 0.55)",
    # 控件细节（原为 QSS/绘图内硬编码，深色需要各自变体，统一提升为令牌）
    "scrollbar": "#d8d8d8",
    "primary_disabled_bg": "rgba(0, 103, 192, 0.55)",   # 主按钮禁用底
    "button_disabled_bg": "rgba(238, 238, 238, 0.6)",   # 标准/紧凑按钮禁用底
    "track_border": "#717783",             # 拨动开关关闭态描边（QSS/画笔派生）
    # 字体族（按平台，见上方平台字体栈）
    "font_stack": FONT_STACK,
    "mono_stack": MONO_STACK,
}

# 深色令牌：Win11 暗色表面层级 + 品牌蓝按钮保留 + 强调色提亮（Fluent 风格）
TOKENS_DARK = {
    # 表面层级（Win11 暗色：窗口底最深，卡片略抬升）
    "surface": "#1f1f1f",
    "surface_container_lowest": "#2b2b2b",
    "surface_container_low": "#272727",
    "surface_container": "#333333",
    "surface_container_high": "#3a3a3a",
    "surface_container_highest": "#404040",
    "surface_variant": "#3d3d3d",
    # 文本
    "on_surface": "#e8e8e8",
    "on_surface_variant": "#c2c6cd",
    "outline": "#8a90a0",
    "outline_variant": "#666c76",
    "text_disabled": "#707070",
    # 主色（蓝）：按钮保留品牌蓝（白字对比仍达标）；文字/图标强调提亮为 Fluent 亮蓝
    "primary": "#4cc2ff",
    "primary_container": "#0067c0",
    "primary_hover": "#0078d4",
    "primary_pressed": "#005a9e",
    "on_primary": "#ffffff",
    "primary_fixed": "#1e4670",
    "primary_fixed_dim": "#2a5480",
    "on_primary_fixed_variant": "#a3c9f1",
    # 成功（绿）
    "secondary": "#6ccb5f",
    "secondary_fixed": "#103c14",
    "on_secondary_fixed_variant": "#7ada7a",
    "success_deep": "#6ccb5f",
    "success_bg": "#12351b",
    # 警示（琥珀）
    "warning_deep": "#ffc66d",
    "warning_bg": "#402e0a",
    # 危险（红）
    "tertiary_container": "#ff8f94",
    "error_container": "#5c1b1e",
    "on_error_container": "#ffb3ae",
    "danger_deep": "#ff99a4",
    "danger_bg": "#55201f",
    # 卡片边框
    "card_border": "#3a3a3a",
    "flyout_border": "#484848",
    # 交互表面
    "row_hover": "#2f2f2f",
    "row_current": "rgba(70, 130, 215, 0.35)",
    "row_current_hover": "rgba(70, 130, 215, 0.50)",
    "nav_hover": "rgba(255, 255, 255, 0.08)",
    # 控件细节
    "scrollbar": "#4a4a4a",
    "primary_disabled_bg": "#1a4f80",
    "button_disabled_bg": "#383838",
    "track_border": "#c8c8c8",
    # 字体族（与浅色一致）
    "font_stack": TOKENS_LIGHT["font_stack"],
    "mono_stack": TOKENS_LIGHT["mono_stack"],
}

assert set(TOKENS_LIGHT) == set(TOKENS_DARK), "明暗令牌键集合必须一致"

VALID_PREFERENCES = ("light", "dark", "auto")


class _Tokens(dict):
    """可原位替换内容的令牌字典。

    各模块通过 `from ui.theme import T` 拿到本对象引用；主题切换时
    swap() 原地清空重填，所有既有引用立即读取到新主题色值。
    """

    def swap(self, other: dict[str, str]) -> None:
        self.clear()
        self.update(other)


T: dict[str, str] = _Tokens(TOKENS_LIGHT)

# 兼容旧引用（与 T 同一对象）
TOKENS = T

# 圆角（px）：原型 Tailwind borderRadius 覆盖值；胶囊徽章统一高度 20px，
# 半径取半高 10px（Qt QSS 半径超半高会退化直角，见模块 docstring）
R_CARD = 8
R_CONTROL = 4
R_PILL = 10
PILL_HEIGHT = 20

# 间距（px）：space-xs/sm/md/lg/xl
SP = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24}

FONT_SIZES = {
    "display": 28,
    "title-lg": 20,
    "title-md": 16,
    "body": 14,
    "caption": 12,
    "mono-body": 13,
    "mono-sm": 11,
}


def build_qss() -> str:
    """生成全局 QSS（按当前令牌；深浅两套主题复用同一模板）。"""
    return f"""
* {{ outline: none; }}

QWidget {{
    color: {T['on_surface']};
    font-family: {T['font_stack']};
    font-size: 14px;
}}

QMainWindow, #ContentRoot {{
    background: {T['surface']};
}}

QWidget#PageScroll {{ background: transparent; border: none; }}
QScrollArea {{ background: transparent; border: none; }}

/* ------------------------------------------------ 卡片（Layer 1） */
QWidget#Card {{
    background: {T['surface_container_lowest']};
    border: 1px solid {T['card_border']};
    border-radius: {R_CARD}px;
}}
QWidget#CardHeader {{
    background: {T['surface_container_low']};
    border-top-left-radius: {R_CARD - 1}px;
    border-top-right-radius: {R_CARD - 1}px;
}}

/* ------------------------------------------------ 按钮 */
QPushButton {{
    border: none;
    border-radius: {R_CONTROL}px;
}}
QPushButton#PrimaryButton {{
    background: {T['primary_container']};
    color: {T['on_primary']};
    font-weight: 600;
    padding: 0 12px;
    min-height: 32px;
}}
QPushButton#PrimaryButton:hover {{ background: {T['primary_hover']}; }}
QPushButton#PrimaryButton:pressed {{ background: {T['primary_pressed']}; }}
QPushButton#PrimaryButton:disabled {{ background: {T['primary_disabled_bg']}; color: {T['on_primary']}; }}

QPushButton#StandardButton {{
    background: {T['surface_container']};
    color: {T['on_surface']};
    font-weight: 600;
    padding: 0 12px;
    min-height: 32px;
}}
QPushButton#StandardButton:hover {{ background: {T['surface_container_high']}; }}
QPushButton#StandardButton:pressed {{ background: {T['surface_container_highest']}; }}
QPushButton#StandardButton:disabled {{ background: {T['button_disabled_bg']}; color: {T['text_disabled']}; }}

QPushButton#SubtleButton {{
    background: transparent;
    color: {T['on_surface_variant']};
    border-radius: {R_CONTROL}px;
}}
QPushButton#SubtleButton:hover {{ background: {T['surface_container_high']}; color: {T['on_surface']}; }}
QPushButton#SubtleButton:disabled {{ color: {T['text_disabled']}; }}

/* 小尺寸按钮（表格行 / 页脚 / 日志工具条） */
QPushButton#CompactButton {{
    background: {T['surface_container']};
    color: {T['on_surface']};
    font-size: 11px;
    font-weight: 600;
    border-radius: {R_CONTROL}px;
    padding: 0 10px;
    min-height: 26px;
}}
QPushButton#CompactButton:hover {{ background: {T['surface_container_high']}; }}
QPushButton#CompactButton:pressed {{ background: {T['surface_container_highest']}; }}
QPushButton#CompactButton:disabled {{ color: {T['text_disabled']}; background: {T['button_disabled_bg']}; }}

/* 表格行内切换按钮 */
QPushButton#RowSwitchButton {{
    background: {T['surface_container']};
    color: {T['on_surface']};
    font-size: 11px;
    font-weight: 600;
    border-radius: {R_CONTROL}px;
    padding: 0 10px;
    min-height: 26px;
    min-width: 52px;
}}
QPushButton#RowSwitchButton:hover {{ background: {T['primary_container']}; color: {T['on_primary']}; }}
QPushButton#RowSwitchButton:pressed {{ background: {T['primary_pressed']}; color: {T['on_primary']}; }}
QPushButton#RowSwitchButton:disabled {{ background: {T['surface_container_low']}; color: {T['text_disabled']}; }}

QPushButton#RowMoreButton {{
    background: transparent;
    border-radius: {R_CONTROL}px;
    min-width: 28px;
    max-width: 28px;
    min-height: 28px;
    max-height: 28px;
}}
QPushButton#RowMoreButton:hover {{ background: {T['surface_container']}; }}
QPushButton#RowMoreButton:disabled {{ background: transparent; }}

/* 表格外壳 */
QWidget#TableHeaderRow {{
    background: {T['surface_container_low']};
    border-bottom: 1px solid {T['card_border']};
}}
QWidget#TableFooter {{
    background: {T['surface_container_low']};
    border-top: 1px solid {T['card_border']};
}}
QWidget#NodeRow {{ background: transparent; }}
QWidget#NodeRow:hover {{ background: {T['row_hover']}; }}
QWidget#NodeRowCurrent {{ background: {T['row_current']}; }}
QWidget#NodeRowCurrent:hover {{ background: {T['row_current_hover']}; }}
QWidget#NodeTableBody {{ background: {T['surface_container_lowest']}; }}
QLabel#NodeName {{ color: {T['on_surface']}; font-size: 13px; font-weight: 600; }}
QLabel#NodeServer {{
    color: {T['on_surface_variant']};
    font-family: {T['mono_stack']};
    font-size: 11px;
    font-weight: 400;
}}
QLabel#NodeEmoji {{ font-size: 16px; }}

QPushButton#PageButton {{
    background: transparent;
    color: {T['on_surface_variant']};
    font-family: {T['mono_stack']};
    font-size: 11px;
    font-weight: 500;
    border-radius: {R_CONTROL}px;
    min-width: 28px;
    max-width: 28px;
    min-height: 26px;
    max-height: 26px;
}}
QPushButton#PageButton:hover {{ background: {T['surface_container']}; color: {T['on_surface']}; }}
QPushButton#PageButton:checked {{
    background: {T['primary_container']};
    color: {T['on_primary']};
    font-weight: 700;
}}
QPushButton#PageButton:disabled {{ color: {T['text_disabled']}; }}
QPushButton#PageArrow {{
    background: {T['surface_container_lowest']};
    border-radius: {R_CONTROL}px;
    min-width: 28px;
    max-width: 28px;
    min-height: 26px;
    max-height: 26px;
}}
QPushButton#PageArrow:hover {{ background: {T['surface_container']}; }}

/* 搜索框 */
QLineEdit#SearchInput {{
    background: {T['surface_container']};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 0 8px;
    min-height: 32px;
    color: {T['on_surface']};
}}
QLineEdit#SearchInput:hover {{ background: {T['surface_container_high']}; }}
QLineEdit#SearchInput:focus {{
    background: {T['surface_container_lowest']};
    border: 1px solid {T['outline_variant']};
    border-bottom: 2px solid {T['primary_container']};
}}

/* 分段选择（主题切换） */
QWidget#SegmentedBar {{ background: {T['surface_container_low']}; border-radius: {R_CONTROL}px; }}
QPushButton#SegmentButton {{
    background: transparent;
    color: {T['on_surface_variant']};
    padding: 0 12px;
    min-height: 26px;
    font-size: 12px;
    border-radius: {R_CONTROL - 1}px;
    font-weight: 400;
}}
QPushButton#SegmentButton:hover {{ color: {T['on_surface']}; }}
QPushButton#SegmentButton:checked {{
    background: {T['surface_container_lowest']};
    color: {T['primary']};
    font-weight: 600;
}}

/* 左侧导航 */
QWidget#NavSidebar {{ background: {T['surface_container_low']}; }}
QPushButton#NavItem {{
    background: transparent;
    color: {T['on_surface_variant']};
    text-align: left;
    padding: 0 16px;
    min-height: 44px;
    font-size: 14px;
    font-weight: 600;
    border-radius: {R_CARD}px;
}}
QPushButton#NavItem:hover {{ background: {T['nav_hover']}; }}
QPushButton#NavItem:checked {{ background: {T['surface_container_lowest']}; color: {T['primary']}; }}

/* ------------------------------------------------ 输入 */
QLineEdit {{
    background: {T['surface_container_low']};
    border: 1px solid transparent;
    border-radius: {R_CONTROL}px;
    padding: 0 12px;
    min-height: 30px;
    color: {T['on_surface']};
    selection-background-color: {T['primary_container']};
    selection-color: {T['on_primary']};
}}
QLineEdit:hover {{ background: {T['surface_container_high']}; }}
QLineEdit:focus {{
    background: {T['surface_container_lowest']};
    border: 1px solid {T['card_border']};
    border-bottom: 2px solid {T['primary_container']};
}}
QLineEdit:disabled {{ color: {T['text_disabled']}; background: {T['surface_container']}; }}
QLineEdit[mono="true"] {{ font-family: {T['mono_stack']}; font-size: 13px; }}

/* 下拉弹出（SelectBox / 菜单） */
QMenu {{
    background: {T['surface_container_lowest']};
    border: 1px solid {T['flyout_border']};
    border-radius: 6px;
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 26px 6px 12px;
    border-radius: {R_CONTROL}px;
    font-size: 13px;
    color: {T['on_surface']};
}}
QMenu::item:selected {{ background: {T['primary_fixed']}; color: {T['on_primary_fixed_variant']}; }}
QMenu::separator {{ height: 1px; background: {T['card_border']}; margin: 4px 8px; }}

/* ------------------------------------------------ 滚动条 */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{
    background: {T['scrollbar']}; border-radius: 5px; min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{ background: {T['outline_variant']}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {T['scrollbar']}; border-radius: 5px; min-width: 28px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* ------------------------------------------------ 其它 */
QToolTip {{
    background: {T['surface_container_lowest']};
    color: {T['on_surface']};
    border: 1px solid {T['flyout_border']};
    border-radius: {R_CONTROL}px;
    padding: 6px 10px;
    font-size: 12px;
}}

QLabel#DisplayTitle {{ font-size: {FONT_SIZES['display']}px; font-weight: 600; letter-spacing: -0.4px; }}
QLabel#Caption {{ color: {T['on_surface_variant']}; font-size: 12px; }}
QLabel#CaptionStrong {{ color: {T['on_surface_variant']}; font-size: 12px; font-weight: 600; }}
QLabel#Body {{ color: {T['on_surface']}; font-size: 14px; }}
QLabel#BodyStrong {{ color: {T['on_surface']}; font-size: 14px; font-weight: 600; }}
QLabel#Mono {{ font-family: {T['mono_stack']}; font-size: 13px; color: {T['on_surface']}; }}
QLabel#MonoSm {{ font-family: {T['mono_stack']}; font-size: 11px; font-weight: 500; }}
QLabel#CardTitle {{ font-size: 14px; font-weight: 600; color: {T['on_surface']}; }}
QLabel#TableHeader {{ color: {T['on_surface_variant']}; font-size: 12px; font-weight: 600; }}
QLabel[heading="section"] {{ font-size: 14px; font-weight: 600; color: {T['on_surface']}; }}

QFrame#HSeparator {{ background: {T['card_border']}; max-height: 1px; border: none; }}
"""


# ---------------------------------------------------------------------------
# 系统配色检测
# ---------------------------------------------------------------------------
def system_color_scheme(app: QApplication) -> str:
    """读取当前系统的明暗偏好：'dark' / 'light'（失败时默认浅色）。

    优先 Qt 官方 API（Qt 6.5+ colorScheme，Qt 6.8+ 精确可靠），
    缺失时回退读取 Windows 注册表 AppsUseLightTheme。
    """
    hints = app.styleHints()
    color_scheme = getattr(hints, "colorScheme", None)
    if callable(color_scheme):
        try:
            scheme = color_scheme()
        except RuntimeError:  # 无屏/平台不支持时 styleHints 可能抛异常
            scheme = None
        if scheme == Qt.ColorScheme.Dark:
            return "dark"
        if scheme == Qt.ColorScheme.Light:
            return "light"
    try:
        import winreg  # 仅 Windows 存在

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return "light" if int(value) else "dark"
    except (OSError, ImportError, ValueError):
        return "light"


def resolve_scheme(preference: str, system: str) -> str:
    """把用户偏好解析为实际配色：light/dark 直接生效，auto 跟随系统。"""
    if preference == "dark":
        return "dark"
    if preference == "light":
        return "light"
    return "dark" if system == "dark" else "light"


class ThemeController(QObject):
    """主题控制器：持有用户偏好，解析实际配色并应用到 QApplication。

    - set_preference()：设置偏好（light/dark/auto）并立即应用（幂等）；
    - auto 模式下监听系统配色变化，实时切换；
    - 应用时：原位替换全局令牌 T → 重设 QSS → 同步 Qt 调色板
      （QStyleHints.setColorScheme，使标题栏/QMessageBox 等原生部分联动）
      → 发出 theme_changed(scheme)，由主窗口重放各页面的内联样式。

    setColorScheme(light/dark) 是应用级覆盖：设置后 styleHints().colorScheme()
    不再返回系统真值（auto 解析会被“冻”在上次显式值上，表现为跟随系统
    失效、保留旧设置），系统明暗变化也不再触发 colorSchemeChanged。故：

    - auto 模式：读取系统配色前先解除覆盖（设为 Unknown，交还系统），
      并在本次会话内不再设置具体值；
    - 显式 light/dark：设置对应覆盖，原生部分联动且忽略系统变化。
    """  # noqa: RUF002

    theme_changed = Signal(str)  # 实际配色（'light' / 'dark'）

    def __init__(self, app: QApplication, preference: str = "auto") -> None:
        super().__init__(app)
        self._app = app
        self._preference = preference if preference in VALID_PREFERENCES else "auto"
        self._applied_scheme = ""
        self._reentrancy_guard = False
        # 最近一次 setColorScheme 值；None = 本控制器尚未设置过（进程
        # 可能残留其他实例的覆盖，首次调用必须真正执行以解除）
        self._app_scheme: Qt.ColorScheme | None = None
        hints = app.styleHints()
        if hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(self._on_system_scheme_changed)

    # ---------------------------------------------------------------- 查询
    @property
    def preference(self) -> str:
        return self._preference

    def scheme(self) -> str:
        """当前生效配色（应用后；未应用时按偏好+系统即时解析）。"""
        if self._applied_scheme:
            return self._applied_scheme
        return resolve_scheme(self._preference, system_color_scheme(self._app))

    # ---------------------------------------------------------------- 设置
    def set_preference(self, preference: str) -> None:
        """设置主题偏好并应用；非法值回退为 auto。幂等（重复设置无副作用）。"""
        if preference not in VALID_PREFERENCES:
            preference = "auto"
        self._preference = preference
        self.apply()

    def apply(self) -> None:
        """按当前偏好（auto 时参考系统）应用配色；配色未变化时仅跳过视觉重放。"""
        if self._preference == "auto":
            # auto：先解除应用级覆盖再读系统。覆盖存在时 colorScheme()
            # 被冻在上次显式值上，跟随系统会误用旧设置（实机 bug 回归点）
            self._set_app_color_scheme(Qt.ColorScheme.Unknown)
        scheme = resolve_scheme(self._preference, system_color_scheme(self._app))
        self._sync_qt_palette(scheme)
        if scheme == self._applied_scheme:
            return
        self._applied_scheme = scheme
        T.swap(TOKENS_DARK if scheme == "dark" else TOKENS_LIGHT)
        self._app.setStyleSheet(build_qss())
        self.theme_changed.emit(scheme)

    # ---------------------------------------------------------------- 内部
    def _on_system_scheme_changed(self, *_args) -> None:
        # 显式 light/dark 时忽略系统变化；auto 时重新解析
        if self._preference != "auto" or self._reentrancy_guard:
            return
        self.apply()

    def _sync_qt_palette(self, scheme: str) -> None:
        """同步 Qt 调色板（Qt 6.8+）：标题栏 / 未被 QSS 覆盖的原生控件联动。

        auto：保持 Unknown（交还系统）——设置具体值会冻结 colorScheme()
        读值并挡住 colorSchemeChanged，跟随系统随之失效；原生标题栏在
        Unknown 下本就跟随系统，与 auto 解析结果一致。
        显式 light/dark：设置对应应用级覆盖，原生部分与主题一致且忽略系统。
        """
        if self._preference == "auto":
            self._set_app_color_scheme(Qt.ColorScheme.Unknown)
            return
        self._set_app_color_scheme(
            Qt.ColorScheme.Dark if scheme == "dark" else Qt.ColorScheme.Light
        )

    def _set_app_color_scheme(self, target: Qt.ColorScheme) -> None:
        """幂等设置应用级配色（平台不支持时静默跳过）。

        setColorScheme 会同步触发 colorSchemeChanged，重入保护避免与
        auto 监听（_on_system_scheme_changed → apply）形成回环。
        _app_scheme 为 None 时总是执行：进程 styleHints 可能残留其他
        控制器实例设置的覆盖，首次调用需真正落到目标值。
        """
        hints = self._app.styleHints()
        setter = getattr(hints, "setColorScheme", None)
        if not callable(setter):
            return
        if self._app_scheme is not None and self._app_scheme == target:
            return
        self._reentrancy_guard = True
        try:
            setter(target)
            self._app_scheme = target
        except (RuntimeError, TypeError):
            pass
        finally:
            self._reentrancy_guard = False


_THEME_CONTROLLER: ThemeController | None = None


def get_theme_controller(app: QApplication) -> ThemeController:
    """获取（必要时创建）进程级主题控制器单例。"""
    global _THEME_CONTROLLER
    if _THEME_CONTROLLER is None:
        _THEME_CONTROLLER = ThemeController(app)
    return _THEME_CONTROLLER


def current_scheme() -> str:
    """当前生效配色（控制器未创建时按浅色）。"""
    if _THEME_CONTROLLER is None:
        return "light"
    return _THEME_CONTROLLER.scheme()


def current_preference() -> str:
    """当前主题偏好（控制器未创建时默认 auto）。"""
    if _THEME_CONTROLLER is None:
        return "auto"
    return _THEME_CONTROLLER.preference


# ---------------------------------------------------------------------------
# 兼容入口：应用全局样式与基础字体（Fusion 底座 + 完整 QSS 覆盖）
# ---------------------------------------------------------------------------
def apply_theme(app: QApplication, preference: str = "auto") -> ThemeController:
    """应用全局样式与基础字体，并初始化主题控制器。

    preference：'light' / 'dark' / 'auto'（跟随系统，默认）。
    """
    app.setStyle("Fusion")
    from ui.fonts import register_emoji_font

    # 先注册内嵌 emoji 字体（macOS 跳过）：字体栈已含 “Noto Color Emoji”，
    # 注册后国旗 emoji 才具备逐字形回退目标；失败时栈中族名被跳过，无副作用
    register_emoji_font()
    from PySide6.QtGui import QFont

    # 英文/中文字体族按平台解析（Windows: Tahoma + Microsoft YaHei；
    # macOS: Times New Roman + STXihei），QFont 依列表顺序逐族回退
    font = QFont()
    font.setFamilies(list(APP_FONT_FAMILIES))
    font.setPointSizeF(10.5)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(font)
    controller = get_theme_controller(app)
    controller.set_preference(preference)
    return controller
