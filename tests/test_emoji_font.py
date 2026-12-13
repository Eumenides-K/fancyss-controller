"""内嵌 emoji 字体（国旗 emoji 支持）测试。

背景：Windows Segoe UI Emoji 无国旗字形（区域指示符对渲染为字母对），
应用内嵌 Noto Color Emoji（ui/fonts.py）+ 字体栈末尾追加族名，Qt 逐字形
回退后国旗由 Noto 彩色渲染（DirectWrite 彩色位图，Qt 6.12 实机验证）。

覆盖：
- 字体栈接线：FONT_STACK / MONO_STACK / APP_FONT_FAMILIES / build_qss()
  在 Windows 分支均含 “Noto Color Emoji”；
- 注册模块：真实字体注册成功且幂等、文件缺失回退 False 不抛异常、
  macOS 平台跳过、缓存语义（reset_cache 后重新注册）；
- 节点行 emoji_label：专用字体（Noto 优先 + 应用栈回退 + 16px 像素尺寸
  对齐 CBDT strike），几何（20px 固定宽）不回归。
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

import ui.fonts as fonts_mod  # noqa: E402
from ui.fonts import EMOJI_FONT_FAMILY, emoji_font_file, register_emoji_font  # noqa: E402
from ui.theme import (  # noqa: E402
    APP_FONT_FAMILIES,
    FONT_STACK,
    MONO_STACK,
    build_qss,
)

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="目标平台 Windows 11 x64"
)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _reset_register_cache():
    """每用例前后清注册缓存，避免跨用例污染（也保护后续其他测试模块）。"""
    fonts_mod.reset_cache()
    yield
    fonts_mod.reset_cache()


# ---------------------------------------------------------------------------
# 字体栈接线
# ---------------------------------------------------------------------------
class TestFontStacks:
    def test_windows_stacks_contain_emoji_family(self):
        assert EMOJI_FONT_FAMILY in FONT_STACK
        assert EMOJI_FONT_FAMILY in MONO_STACK
        assert EMOJI_FONT_FAMILY in APP_FONT_FAMILIES

    def test_emoji_family_is_fallback_not_primary(self):
        """emoji 族必须在栈末（回退用）：不得抢占正文字体族。"""
        assert APP_FONT_FAMILIES[-1] == EMOJI_FONT_FAMILY
        assert FONT_STACK.index(EMOJI_FONT_FAMILY) > FONT_STACK.index("Microsoft YaHei")
        assert MONO_STACK.index(EMOJI_FONT_FAMILY) > MONO_STACK.index("Microsoft YaHei")

    def test_build_qss_carries_emoji_family(self):
        qss = build_qss()
        assert EMOJI_FONT_FAMILY in qss
        # 全局 QWidget 规则与等宽标签规则都应携带（font-family 值来自栈字符串）
        assert qss.count(EMOJI_FONT_FAMILY) >= 3


# ---------------------------------------------------------------------------
# 注册模块
# ---------------------------------------------------------------------------
class TestRegisterEmojiFont:
    def test_register_real_font_and_idempotent(self, qapp):
        assert register_emoji_font() is True
        assert register_emoji_font() is True  # 幂等：缓存命中不重复注册

    def test_font_file_exists_in_repo(self):
        path = emoji_font_file()
        assert path.is_file(), f"内嵌字体缺失：{path}"
        assert path.name == "NotoColorEmoji.ttf"

    def test_missing_file_returns_false_without_raise(self, qapp, monkeypatch, tmp_path):
        monkeypatch.setattr(fonts_mod, "emoji_font_file", lambda: tmp_path / "none.ttf")
        assert register_emoji_font() is False

    def test_darwin_skips_registration(self, qapp, monkeypatch):
        monkeypatch.setattr(sys, "platform", "darwin")
        assert register_emoji_font() is False

    def test_register_failure_returns_false_not_raise(self, qapp, monkeypatch):
        """注册底层抛异常时兜底为 False（字体问题不得阻断应用启动）。"""

        def _boom(_path):
            raise RuntimeError("font backend broken")

        from PySide6.QtGui import QFontDatabase

        monkeypatch.setattr(QFontDatabase, "addApplicationFont", staticmethod(_boom))
        assert register_emoji_font() is False


# ---------------------------------------------------------------------------
# 节点行 emoji_label（表格国旗展示位）
# ---------------------------------------------------------------------------
class TestNodeRowEmojiLabel:
    def _make_row(self):
        from models.node import Node, TestStatus
        from ui.components.node_table import _NodeRow

        node = Node(
            node_id="41",
            identity="a_b",
            name="🇺🇸美国凤凰城2号",
            protocol="vless",
            protocol_label="VLESS",
            server="1.2.3.4",
            port="443",
            is_current=False,
            test_status=TestStatus.NOT_TESTED,
            latency_ms=None,
        )
        return _NodeRow(node), node

    def test_emoji_label_font_prefers_embedded_family(self, qapp):
        row, _ = self._make_row()
        try:
            font = row.emoji_label.font()
            families = font.families()
            assert families[0] == EMOJI_FONT_FAMILY
            # 字体未注册时按列表逐族回退到应用字体栈（不悬空）
            assert families[1:] == list(APP_FONT_FAMILIES)
            assert font.pixelSize() == 16  # 对齐 Noto CBDT 16px 位图 strike
        finally:
            row.deleteLater()

    def test_emoji_label_geometry_unchanged(self, qapp):
        row, node = self._make_row()
        try:
            assert row.emoji_label.width() == 20
            assert row.emoji_label.text() == "🇺🇸"
            assert row.name_label.text() == "美国凤凰城2号"
        finally:
            row.deleteLater()
