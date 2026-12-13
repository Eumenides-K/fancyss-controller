"""设置页「凭证配置」布局与保存后自动测试连接的回归（2026-12-05 需求）。

需求（原型 docs/prototype/settings_fancyss_controller）：
1. 「端口」标签位于端口输入框左上（与 IP 标签同构，不再右对齐）；
2. 路由器网关 IP 右侧不再显示「已验证」徽标；
3. 凭证配置卡左下回显「已连接 (握手 x毫秒)」，不携带 FancySS 版本；
4. 点击「保存」自动执行一次 SSH 测试连接（连接配置变更触发重连序列时
   先挂起，待序列结束后补测，结果同样回显左下）。

全程离屏渲染；保存用例隔离 config.yaml / credentials.dat / 注册表 /
日志句柄，不产生任何真实副作用，无 SSH/网络操作。
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

import yaml  # noqa: E402

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from app.config import AppConfig  # noqa: E402
from app.state import AppState  # noqa: E402
from core.fancyss_adapter import FancyssEnv  # noqa: E402
from services.connection_service import ConnectionProbe, ConnectionService  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.pages.settings_page import SettingsPage  # noqa: E402

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="目标平台 Windows 11 x64"
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def isolated_save_env(monkeypatch, tmp_path):
    """隔离保存副作用：真实 config.yaml / credentials.dat / 注册表 / 日志。"""
    import ui.main_window as main_window_mod
    import utils.logger as logger_mod

    monkeypatch.setattr(main_window_mod, "config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setattr(
        main_window_mod, "credentials_path", lambda: tmp_path / "credentials.dat"
    )
    monkeypatch.setattr(main_window_mod, "enable_autostart", lambda: None)
    monkeypatch.setattr(main_window_mod, "disable_autostart", lambda: None)
    monkeypatch.setattr(logger_mod, "setup_logging", lambda **_kw: None)


def _make_settings_page(qapp) -> SettingsPage:
    page = SettingsPage()
    page.resize(960, 680)
    page.load_from_config(AppConfig())
    page.show()
    QApplication.processEvents()
    return page


def _make_window(qapp, auth_method: str = "key") -> MainWindow:
    config = AppConfig()  # 默认不触网
    config.ssh.auth_method = auth_method
    state = AppState(config)
    service = ConnectionService(config)
    return MainWindow(state, service)


def _capture_tasks(win: MainWindow, monkeypatch) -> list:
    """拦截后台任务启动，记录任务名（不发线程、不触网）。"""
    started: list = []
    monkeypatch.setattr(
        win, "_run_task", lambda name, fn, on_success=None, on_error=None: started.append(name)
    )
    return started


# ---------------------------------------------------------------------------
# 凭证配置卡布局
# ---------------------------------------------------------------------------
class TestCredentialCardLayout:
    def test_port_label_at_top_left_of_port_input(self, qapp):
        """「端口」标签须左对齐于端口输入框正上方（原型：左上，不再右对齐）。"""
        page = _make_settings_page(qapp)
        try:
            labels = [l for l in page.findChildren(QLabel) if l.text() == "端口"]
            assert len(labels) == 1, "页面应恰有一个「端口」标签"
            label = labels[0]
            port_input = page.port_input
            assert label.parent() is port_input.parent(), "端口标签与输入框须同容器"
            assert label.x() == port_input.x(), "端口标签须与输入框左缘对齐"
            assert label.y() < port_input.y(), "端口标签须在输入框上方"
            assert label.y() + label.height() <= port_input.y() + 2, "标签不得与输入框重叠"
        finally:
            page.hide()
            page.deleteLater()
            QApplication.processEvents()

    def test_host_label_left_aligned_above_host_input(self, qapp):
        """IP 标签保持左对齐于 IP 输入框正上方（回归保护）。"""
        page = _make_settings_page(qapp)
        try:
            labels = [l for l in page.findChildren(QLabel) if l.text() == "路由器网关 IP"]
            assert len(labels) == 1
            label = labels[0]
            assert label.parent() is page.host_input.parent()
            assert label.x() == page.host_input.x()
            assert label.y() < page.host_input.y()
        finally:
            page.hide()
            page.deleteLater()
            QApplication.processEvents()

    def test_verified_badge_removed(self, qapp):
        """网关 IP 右侧不得再出现「已验证」徽标（含图标与标签控件）。"""
        page = _make_settings_page(qapp)
        try:
            texts = {label.text() for label in page.findChildren(QLabel)}
            assert "已验证" not in texts
            assert not hasattr(page, "ip_valid_label")
        finally:
            page.hide()
            page.deleteLater()
            QApplication.processEvents()


# ---------------------------------------------------------------------------
# 左下连接状态文案
# ---------------------------------------------------------------------------
class TestConnectionStatusText:
    def test_ok_message_is_handshake_only(self, qapp):
        """成功文案只含握手耗时，不带 FancySS 版本 / 环境兼容信息。"""
        win = _make_window(qapp)
        try:
            probe = ConnectionProbe(handshake_ms=12, ssh_executable="ssh")
            env = FancyssEnv(version="3.5.30", supported=True, version_verified=True)
            win._on_test_ok((probe, env), quiet=True)
            text = win.settings_page.connection_status.text()
            assert text == "已连接 (握手 12毫秒)"
            assert "FancySS" not in text
            assert win.settings_page.test_button.isEnabled(), "测试结束后按钮须恢复可用"
        finally:
            win.close()

    def test_error_message_shown_in_status(self, qapp):
        win = _make_window(qapp)
        try:
            win._on_test_error("测试连接", "连接被拒绝", quiet=True)
            assert win.settings_page.connection_status.text() == "连接被拒绝"
        finally:
            win.close()


# ---------------------------------------------------------------------------
# 保存 → 自动测试连接
# ---------------------------------------------------------------------------
class TestSaveTriggersConnectionTest:
    def test_save_without_changes_starts_test_immediately(self, qapp, monkeypatch, isolated_save_env):
        """连接配置未变：保存后立即发起一次后台测试连接（静默回显左下）。"""
        win = _make_window(qapp)
        try:
            started = _capture_tasks(win, monkeypatch)
            win._on_save_settings()
            assert "测试连接" in started, "保存后须自动执行一次 SSH 测试连接"
            assert win.settings_page.connection_status.text() == "正在测试连接…"
            assert not win.settings_page.test_button.isEnabled(), "测试期间按钮须禁用"
        finally:
            win.close()

    def test_save_with_router_change_defers_test_until_reconnect_done(
        self, qapp, monkeypatch, isolated_save_env
    ):
        """连接配置变更：保存触发重连序列，测试挂起至序列结束后补测。"""
        win = _make_window(qapp)
        try:
            started = _capture_tasks(win, monkeypatch)
            win.settings_page.host_input.setText("192.168.9.9")  # 变更网关 → 触发重连
            win._on_save_settings()
            assert started == ["启动序列"], "变更后先跑重连序列，不并发测试"
            assert win._test_after_startup is True
            # 模拟重连序列成功结束 → singleShot 补测
            probe = ConnectionProbe(handshake_ms=8, ssh_executable="ssh")
            env = FancyssEnv(version="3.5.30", supported=True, version_verified=True)
            win._on_startup_ok((probe, env, None))
            QApplication.processEvents()
            assert "测试连接" in started, "重连结束后须补一次测试连接"
            assert win._test_after_startup is False
        finally:
            win.close()

    def test_save_with_router_change_startup_error_still_tests(
        self, qapp, monkeypatch, isolated_save_env
    ):
        """重连失败也要补测：失败原因回显左下，不静默吞掉。"""
        win = _make_window(qapp)
        try:
            started = _capture_tasks(win, monkeypatch)
            win.settings_page.host_input.setText("192.168.9.9")
            win._on_save_settings()
            win._on_startup_error("启动序列", "连接超时")
            QApplication.processEvents()
            assert "测试连接" in started
            assert win._test_after_startup is False
        finally:
            win.close()

    def test_save_with_missing_password_skips_test_silently(
        self, qapp, monkeypatch, isolated_save_env
    ):
        """密码认证未输密码：保存成功但测试被校验静默拦截（保存提示已含引导）。"""
        # 预置 password 认证：保存时 auth 未变 → 不触发重连，直走自动测试路径
        win = _make_window(qapp, auth_method="password")
        try:
            started = _capture_tasks(win, monkeypatch)
            win._session_password = ""
            win._on_save_settings()
            assert started == [], "无可用密码时不得发起测试任务"
        finally:
            win.close()

    def test_save_with_first_password_triggers_reconnect(
        self, qapp, monkeypatch, isolated_save_env
    ):
        """首次登录场景：路由器与认证方式都未变，但密码首次填入 → 须触发重连。

        否则全局连接状态停留在启动失败态（仪表盘/节点页显示未连接、状态栏
        「连接失败」），直到重启才恢复。
        """
        win = _make_window(qapp, auth_method="password")
        try:
            started = _capture_tasks(win, monkeypatch)
            win.settings_page.password_input.setText("new-router-pw")
            win._on_save_settings()
            assert started == ["启动序列"], "首次填入密码保存后须触发重连序列"
            assert win._test_after_startup is True
            probe = ConnectionProbe(handshake_ms=8, ssh_executable="ssh")
            env = FancyssEnv(version="3.5.30", supported=True, version_verified=True)
            win._on_startup_ok((probe, env, None))
            QApplication.processEvents()
            assert "测试连接" in started
            assert win._test_after_startup is False
        finally:
            win.close()

    def test_apply_settings_does_not_auto_test(self, qapp, monkeypatch, isolated_save_env):
        """底部「应用更改」按钮已删除（实时保存需求）：不得残留该按钮。"""
        win = _make_window(qapp)
        try:
            from PySide6.QtWidgets import QPushButton

            texts = {btn.text() for btn in win.settings_page.findChildren(QPushButton)}
            assert " 应用更改" not in texts and "应用更改" not in texts
            assert not hasattr(win.settings_page, "apply_button")
        finally:
            win.close()

    def test_manual_test_button_still_runs_test(self, qapp, monkeypatch, isolated_save_env):
        """「测试 SSH 连接」按钮路径回归保护（quiet 默认 False）。"""
        win = _make_window(qapp)
        try:
            started = _capture_tasks(win, monkeypatch)
            win._on_test_connection()
            assert "测试连接" in started
        finally:
            win.close()


# ---------------------------------------------------------------------------
# 实时自动保存（2026-12-12 需求：删除「应用更改」按钮，所有选项即时落盘）
# ---------------------------------------------------------------------------
class TestRealtimeAutosave:
    def _flush(self, win: MainWindow) -> None:
        """模拟防抖定时器到期（避免依赖真实事件循环等待）。"""
        win._autosave_timer.stop()
        win._flush_pending_autosave()

    def _saved_yaml(self, monkeypatch) -> dict:
        """读取隔离出的 config.yaml（fixture 将 ui.main_window.config_path 重定向）。"""
        import ui.main_window as main_window_mod

        return yaml.safe_load(main_window_mod.config_path().read_text(encoding="utf-8"))

    def test_text_edit_persists_after_debounce(self, qapp, monkeypatch, isolated_save_env):
        """修改 IP：防抖到期后 config.yaml 与内存配置同步更新。"""
        win = _make_window(qapp)
        try:
            started = _capture_tasks(win, monkeypatch)
            win.settings_page.host_input.setText("192.168.9.9")
            assert win._autosave_timer.isActive(), "编辑文本须重启防抖定时器"
            self._flush(win)
            assert win.state.config.router.host == "192.168.9.9"
            assert self._saved_yaml(monkeypatch)["router"]["host"] == "192.168.9.9"
            # router 变更：实时保存路径同样触发重连（配置即生效）
            assert "启动序列" in started, "实时保存：网关变更须触发重连序列"
        finally:
            win.close()

    def test_invalid_ip_skips_persist(self, qapp, monkeypatch, isolated_save_env):
        """编辑中间态（非法 IP，如 "192.168.1."）不落盘，config.yaml 保持原值。"""
        import ui.main_window as main_window_mod

        win = _make_window(qapp)
        try:
            win.settings_page.host_input.setText("192.168.1.")
            self._flush(win)
            assert win.state.config.router.host == "192.168.50.1"
            assert not main_window_mod.config_path().exists(), "非法值不得写盘"
        finally:
            win.close()

    def test_auth_method_change_persists_immediately(self, qapp, monkeypatch, isolated_save_env):
        """切换认证方式为密钥：立即写回 ssh.auth_method=key。"""
        win = _make_window(qapp)
        try:
            win.settings_page.auth_key_row.selected.emit("key")
            assert win.state.config.ssh.auth_method == "key"
            assert self._saved_yaml(monkeypatch)["ssh"]["auth_method"] == "key"
        finally:
            win.close()

    def test_remember_toggle_writes_then_clears_credentials(
        self, qapp, monkeypatch, isolated_save_env
    ):
        """记住密码开关：开启写入 DPAPI 凭据，关闭清除。"""
        import ui.main_window as main_window_mod
        from utils.credentials import stored_password_exists

        cred_path = main_window_mod.credentials_path()

        win = _make_window(qapp, auth_method="password")
        try:
            # 预置会话密码，避免 remember 开关首次落盘触发真实重连序列
            win._session_password = "existing-pw"
            win.settings_page.set_auth_method("password", notify=False)
            # 记住密码默认已开启，先显式关闭再开启，确保 set_checked 真正触发 toggled
            win.settings_page.remember_toggle.set_checked(False)
            win.settings_page.password_input.setText("new-router-pw")
            win.settings_page.remember_toggle.set_checked(True)
            assert stored_password_exists(cred_path), "开启记住密码须立即写入凭据文件"
            assert (
                win.state.config.ssh.remember_password is True
            ), "开关状态须同步进内存配置"

            win.settings_page.remember_toggle.set_checked(False)
            assert not stored_password_exists(cred_path), "关闭记住密码须立即清除凭据"
            assert win.state.config.ssh.remember_password is False
        finally:
            win.close()

    def test_autostart_toggle_persists_and_syncs_registry(
        self, qapp, monkeypatch, isolated_save_env
    ):
        """开机自启开关：立即写注册表并落盘配置。"""
        calls: list[str] = []
        monkeypatch.setattr(
            "ui.main_window.enable_autostart", lambda: calls.append("enable")
        )
        monkeypatch.setattr(
            "ui.main_window.disable_autostart", lambda: calls.append("disable")
        )
        win = _make_window(qapp)
        try:
            win.settings_page.autostart_toggle.set_checked(True)
            assert calls == ["enable"], "开关切换须立即维护注册表 Run 项"
            assert win.state.config.application.autostart is True
            assert self._saved_yaml(monkeypatch)["application"]["autostart"] is True

            win.settings_page.autostart_toggle.set_checked(False)
            assert calls == ["enable", "disable"]
            assert self._saved_yaml(monkeypatch)["application"]["autostart"] is False
        finally:
            win.close()

    def test_refresh_interval_persists_and_applies_timer(
        self, qapp, monkeypatch, isolated_save_env
    ):
        """刷新间隔改 60 秒：立即落盘并生效到定时器。"""
        win = _make_window(qapp)
        try:
            select = win.settings_page.refresh_interval_select
            select._value = "60"  # noqa: SLF001 —— 模拟选中项的保存值（_popup 内部同序赋值）
            select.setText("60 秒")
            select.currentTextChanged.emit("60")
            assert win.state.config.application.refresh_interval == 60
            assert self._saved_yaml(monkeypatch)["application"]["refresh_interval"] == 60
            assert win._refresh_timer.interval() == 60_000, "刷新定时器须即时采用新间隔"
        finally:
            win.close()

    def test_busy_remote_defers_then_writes_config(self, qapp, monkeypatch, isolated_save_env):
        """远程操作进行中：实时保存先重试；重试耗尽后仅写配置、不重连。"""
        win = _make_window(qapp)
        try:
            started = _capture_tasks(win, monkeypatch)
            win._remote_busy = True
            win.settings_page.host_input.setText("192.168.9.9")
            self._flush(win)
            assert started == [], "忙碌期间不得触发重连序列"
            assert win._autosave_retries == 1, "首次拦截须记为一次重试"

            # 模拟持续忙碌直至重试耗尽：降级写盘（配置不丢）
            win._autosave_retries = MainWindow._AUTOSAVE_MAX_RETRIES
            self._flush(win)
            assert win.state.config.router.host == "192.168.9.9", "重试耗尽须降级写盘"
            assert started == [], "降级写盘路径不触发重连"
        finally:
            win.close()
