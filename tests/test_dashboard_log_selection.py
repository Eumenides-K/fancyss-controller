"""仪表盘日志视图选中复制测试（离屏 Qt，不触路由器）。

覆盖：
- 日志区为 QTextBrowser，文本可鼠标拖选（TextSelectableByMouse）；
- 渲染结构：时间 / 级别徽章 / 正文；徽章仅含级别字样，外接一个空格再接正文。
- 选中部分文本后 copy()（Ctrl+C 路径）剪贴板内容与选区一致；
- 过滤切换（仅 ERROR）、空日志占位、清空视图、60 行上限、复制按钮。
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="目标平台 Windows 11 x64"
)

SAMPLE = (
    "【20261201 10:58:41】: 错误！当前hysteria2节点上行速度设置不正确\n"
    "【20261201 10:58:43】: 你已经成功开启科学上网服务~\n"
    "【20261201 10:58:44】: 【科学上网】 启动完毕\n"
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def page(qapp):
    from ui.pages.dashboard_page import DashboardPage

    widget = DashboardPage()
    yield widget
    widget.deleteLater()


def test_log_view_is_selectable(page):
    """QTextBrowser 原生支持鼠标拖选（Ctrl+C 选中复制的前提）。"""
    flags = page.log_view.textInteractionFlags()
    assert bool(flags & Qt.TextInteractionFlag.TextSelectableByMouse)
    assert page.log_view.isReadOnly()


def test_render_rows_and_column_alignment(page):
    page._log_text = SAMPLE
    page._render_log()
    lines = page.log_view.toPlainText().splitlines()
    assert len(lines) == 3
    assert lines[0].startswith("[10:58:41] [ERROR] ")
    assert lines[1].startswith("[10:58:43] [INFO] ")
    # 徽章外接一个空格再接正文：[ERROR] 行正文起于第 19 列，[INFO] 起于第 18 列
    assert lines[0][19] == "错"
    assert lines[1][18] == "你"
    assert lines[2] == "[10:58:44] [INFO] 【科学上网】 启动完毕"


def test_copy_selected_text_via_ctrl_c_path(page, qapp):
    """模拟选中第 2 行整行后复制：剪贴板得到该行纯文本。"""
    page._log_text = SAMPLE
    page._render_log()
    cursor = QTextCursor(page.log_view.document())
    cursor.movePosition(QTextCursor.MoveOperation.Start)
    cursor.movePosition(QTextCursor.MoveOperation.NextBlock)
    cursor.movePosition(
        QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
    )
    page.log_view.setTextCursor(cursor)
    assert page.log_view.textCursor().hasSelection()
    page.log_view.copy()  # QTextEdit Ctrl+C 的同一实现
    assert (
        qapp.clipboard().text() == "[10:58:43] [INFO] 你已经成功开启科学上网服务~"
    )


def test_copy_selected_multi_lines(page, qapp):
    """跨行选择（第 1 行中段到第 3 行）复制，保留换行。"""
    page._log_text = SAMPLE
    page._render_log()
    cursor = QTextCursor(page.log_view.document())
    cursor.setPosition(19)  # 第 1 行正文起点
    cursor.movePosition(
        QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor
    )
    page.log_view.setTextCursor(cursor)
    page.log_view.copy()
    copied = qapp.clipboard().text()
    assert copied.startswith("错误！当前hysteria2")
    assert copied.endswith("【科学上网】 启动完毕")
    assert copied.count("\n") == 2


def test_filter_error_only(page):
    page.log_filter.set_items([("全部", "all"), ("仅 ERROR", "error")], current="all")
    page._log_text = SAMPLE
    page._render_log()
    assert page.log_view.toPlainText().count("\n") == 2  # 3 行
    page.log_filter.set_items([("全部", "all"), ("仅 ERROR", "error")], current="error")
    page._render_log()
    text = page.log_view.toPlainText()
    assert "[ERROR]" in text
    assert "[INFO]" not in text


def test_placeholder_when_empty(page):
    page._log_text = ""
    page._render_log()
    assert "暂无日志" in page.log_view.toPlainText()


def test_clear_view(page):
    page._log_text = SAMPLE
    page._render_log()
    page._clear_log_view()
    assert page._log_text == ""
    assert "暂无日志" in page.log_view.toPlainText()
    assert page.log_live_pill.text() == "已清空显示"


def test_shows_last_60_lines(page):
    lines = [f"【20261201 10:{i:02d}:00】: line {i}" for i in range(80)]
    page._log_text = "\n".join(lines)
    page._render_log()
    text = page.log_view.toPlainText()
    assert len(text.splitlines()) == 60
    assert "line 20" in text  # 第 20 行起进入窗口
    assert "line 19" not in text
    assert "line 79" in text


def test_copy_button_copies_full_raw_log(page, qapp):
    """「复制输出」按钮：复制完整原始日志（含时间戳原文）。"""
    page._log_text = SAMPLE
    page._copy_log()
    assert qapp.clipboard().text() == SAMPLE
