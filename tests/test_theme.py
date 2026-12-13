"""主题系统测试（PRD 3.5.2：浅色 / 深色 / 跟随系统）。

覆盖：
- 令牌完整性：明暗两套令牌键集合一致；
- T 原位替换：既有 `from ui.theme import T` 引用在切换后立即可见新色值；
- resolve_scheme 偏好解析（light / dark / auto × 系统明暗）；
- ThemeController：切换生效、QSS 重建、信号发射、幂等、非法值兜底、
  auto 模式跟随系统、显式模式忽略系统变化；
- 页面 retheme 冒烟：三页 + 导航栏在运行期切深色不抛异常且样式更新；
- MainWindow 主题接线：分段控件信号 → 控制器切换 + theme 字段持久化。
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

import ui.theme as theme_mod  # noqa: E402
from ui.theme import (  # noqa: E402
    TOKENS_DARK,
    TOKENS_LIGHT,
    ThemeController,
    T,
    build_qss,
    current_scheme,
    resolve_scheme,
)

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="目标平台 Windows 11 x64"
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def restore_light_theme(qapp):
    """每个用例结束后恢复浅色并复位控制器单例，避免污染其他测试。"""
    yield
    T.swap(TOKENS_LIGHT)  # 无论本用例用哪个控制器实例，全局令牌一律复位
    if theme_mod._THEME_CONTROLLER is not None:
        theme_mod._THEME_CONTROLLER.set_preference("light")


# ---------------------------------------------------------------------------
# 令牌与 QSS
# ---------------------------------------------------------------------------
class TestTokens:
    def test_dark_and_light_have_same_keys(self):
        assert set(TOKENS_LIGHT) == set(TOKENS_DARK)
        assert len(TOKENS_LIGHT) >= 40  # 令牌数量防意外删除

    def test_t_is_in_place_replaceable(self):
        """T 保持同一对象：切换后既有引用（from-import）读取新值。"""
        from ui.theme import T as imported_t

        assert imported_t is T
        T.swap(TOKENS_DARK)
        assert imported_t["surface"] == TOKENS_DARK["surface"]
        T.swap(TOKENS_LIGHT)
        assert imported_t["surface"] == TOKENS_LIGHT["surface"]

    def test_build_qss_uses_current_tokens(self):
        T.swap(TOKENS_DARK)
        qss_dark = build_qss()
        assert TOKENS_DARK["surface"].lower() in qss_dark.lower()
        T.swap(TOKENS_LIGHT)
        qss_light = build_qss()
        assert TOKENS_LIGHT["surface"].lower() in qss_light.lower()
        assert TOKENS_DARK["surface"].lower() not in qss_light.lower()


# ---------------------------------------------------------------------------
# 偏好解析
# ---------------------------------------------------------------------------
class TestResolveScheme:
    @pytest.mark.parametrize(
        ("preference", "system", "expected"),
        [
            ("light", "light", "light"),
            ("light", "dark", "light"),    # 显式浅色不跟系统
            ("dark", "light", "dark"),
            ("dark", "dark", "dark"),
            ("auto", "light", "light"),
            ("auto", "dark", "dark"),      # auto 跟随系统
        ],
    )
    def test_resolve(self, preference, system, expected):
        assert resolve_scheme(preference, system) == expected


# ---------------------------------------------------------------------------
# 主题控制器
# ---------------------------------------------------------------------------
class TestThemeController:
    def _controller(self, qapp) -> ThemeController:
        controller = ThemeController(qapp)
        return controller

    def test_explicit_dark_switch_updates_tokens_qss_and_signal(self, qapp):
        controller = theme_mod.get_theme_controller(qapp)
        emitted: list[str] = []
        controller.theme_changed.connect(lambda scheme: emitted.append(scheme))
        controller.set_preference("dark")
        assert controller.scheme() == "dark"
        assert current_scheme() == "dark"
        assert T["surface"] == TOKENS_DARK["surface"]
        assert TOKENS_DARK["surface"].lower() in build_qss().lower()
        assert emitted == ["dark"]
        controller.set_preference("light")
        assert T["surface"] == TOKENS_LIGHT["surface"]
        assert emitted == ["dark", "light"]

    def test_idempotent_reapply_emits_no_signal(self, qapp):
        controller = self._controller(qapp)
        controller.set_preference("dark")
        emitted: list[str] = []
        controller.theme_changed.connect(lambda scheme: emitted.append(scheme))
        controller.apply()  # 同一配色重复应用：幂等不重发
        assert emitted == []

    def test_invalid_preference_falls_back_to_auto(self, qapp):
        controller = self._controller(qapp)
        controller.set_preference("not-a-theme")
        assert controller.preference == "auto"

    def test_auto_follows_system_scheme(self, qapp, monkeypatch):
        controller = self._controller(qapp)
        monkeypatch.setattr(theme_mod, "system_color_scheme", lambda app: "dark")
        controller.set_preference("auto")
        assert controller.scheme() == "dark"
        assert T["surface"] == TOKENS_DARK["surface"]
        # 系统切回浅色（模拟 colorSchemeChanged 信号回调）
        monkeypatch.setattr(theme_mod, "system_color_scheme", lambda app: "light")
        controller._on_system_scheme_changed()
        assert controller.scheme() == "light"
        assert T["surface"] == TOKENS_LIGHT["surface"]

    def test_auto_after_explicit_releases_override_before_system_read(
        self, qapp, monkeypatch
    ):
        """回归（实机 bug）：切“跟随系统”必须先解除 setColorScheme 的
        应用级覆盖再读系统配色——覆盖存在时 styleHints().colorScheme()
        被冻在上次显式值上，表现为 auto 保留旧设置而非跟随系统。
        offscreen 平台不实现 setColorScheme，故以内部覆盖状态断言时序。
        """
        from PySide6.QtCore import Qt

        controller = self._controller(qapp)
        controller.set_preference("dark")  # 触发 setColorScheme(Dark) 覆盖
        assert controller._app_scheme == Qt.ColorScheme.Dark

        read_states: list[object] = []
        real = theme_mod.system_color_scheme

        def spy_system_color_scheme(app):
            read_states.append(controller._app_scheme)
            return real(app)

        monkeypatch.setattr(theme_mod, "system_color_scheme", spy_system_color_scheme)
        controller.set_preference("auto")
        assert read_states, "auto 解析必须读取系统配色"
        assert all(s == Qt.ColorScheme.Unknown for s in read_states), read_states
        assert controller._app_scheme == Qt.ColorScheme.Unknown

    def test_auto_never_holds_explicit_color_scheme_override(self, qapp):
        """auto 模式不得持有 light/dark 具体覆盖：覆盖会挡住系统明暗变化的
        colorSchemeChanged 回调，实时跟随失效。显式模式才设置对应覆盖。"""
        from PySide6.QtCore import Qt

        controller = self._controller(qapp)
        controller.set_preference("dark")
        assert controller._app_scheme == Qt.ColorScheme.Dark
        controller.set_preference("auto")
        assert controller._app_scheme == Qt.ColorScheme.Unknown
        controller.set_preference("light")
        assert controller._app_scheme == Qt.ColorScheme.Light

    def test_explicit_mode_ignores_system_change(self, qapp, monkeypatch):
        controller = self._controller(qapp)
        controller.set_preference("dark")
        monkeypatch.setattr(theme_mod, "system_color_scheme", lambda app: "light")
        controller._on_system_scheme_changed()
        assert controller.scheme() == "dark"


# ---------------------------------------------------------------------------
# 页面 retheme
# ---------------------------------------------------------------------------
class TestPageRetheme:
    def test_pages_retheme_switch_dark_without_error(self, qapp):
        from ui.components.nav_sidebar import NavSidebar
        from ui.pages.dashboard_page import DashboardPage
        from ui.pages.nodes_page import NodesPage
        from ui.pages.settings_page import SettingsPage

        pages = {
            "dashboard": DashboardPage(),
            "nodes": NodesPage(),
            "settings": SettingsPage(),
            "sidebar": NavSidebar(),
        }
        try:
            ThemeController(qapp).set_preference("dark")
            for widget in pages.values():
                widget.retheme()
            # 实际校验：内联样式随深色令牌更新
            dash = pages["dashboard"]
            assert TOKENS_DARK["on_surface"].lower() in dash.node_name.styleSheet().lower()
            # row_china 是插件运行状态行（未知态 on_surface_variant 文本色）
            assert (
                TOKENS_DARK["on_surface_variant"].lower()
                in pages["sidebar"].row_china.value.styleSheet().lower()
            )
        finally:
            for widget in pages.values():
                widget.deleteLater()


# ---------------------------------------------------------------------------
# MainWindow 主题接线（设置页分段控件 → 即时切换 + 持久化）
# ---------------------------------------------------------------------------
class TestMainWindowThemeSwitch:
    def test_theme_changed_signal_switches_and_persists(self, qapp, monkeypatch, tmp_path):
        from app.config import AppConfig, load_config
        from app.state import AppState
        from services.connection_service import ConnectionService
        from ui.main_window import MainWindow
        import ui.main_window as main_window_mod

        temp_config = tmp_path / "config.yaml"
        monkeypatch.setattr(main_window_mod, "config_path", lambda: temp_config)

        config = AppConfig()
        config.application.theme = "light"
        state = AppState(config)
        win = MainWindow(state, ConnectionService(config))
        try:
            win.settings_page.theme_segment.select("dark", emit=True)
            # 即时生效
            assert theme_mod.current_scheme() == "dark"
            assert win.state.config.application.theme == "dark"
            # 持久化：仅 theme 字段变化，其余字段原样
            restored = load_config(temp_config)
            assert restored.application.theme == "dark"
            assert restored.router.host == config.router.host
        finally:
            win.close()

    def test_invalid_theme_value_ignored(self, qapp):
        from app.config import AppConfig
        from app.state import AppState
        from services.connection_service import ConnectionService
        from ui.main_window import MainWindow

        win = MainWindow(AppState(AppConfig()), ConnectionService(AppConfig()))
        try:
            scheme_before = theme_mod.current_scheme()
            win._on_theme_changed("purple")  # 非法值：静默忽略
            assert theme_mod.current_scheme() == scheme_before
        finally:
            win.close()
