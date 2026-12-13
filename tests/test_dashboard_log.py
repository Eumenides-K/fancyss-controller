"""仪表盘日志解析测试（parse_log_entries，纯函数，不依赖 Qt）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# parse_log_entries 位于 dashboard_page（PySide6 模块），仅导入该纯函数
# 无需 QApplication（模块级函数不触控件）。
# 注意：导入 ui.pages.dashboard_page 需要 PySide6 已安装（CI/本地 venv 均满足）。
from ui.pages.dashboard_page import parse_log_entries  # noqa: E402


def test_fancyss_timestamp_with_date_prefix():
    """fancyss ss_log 实际格式：【YYYYMMDD HH:MM:SS】: 内容。"""
    text = "【20261201 10:58:43】: 你已经成功关闭科学上网服务~"
    entries = parse_log_entries(text)
    assert entries == [("10:58:43", False, "你已经成功关闭科学上网服务~")]


def test_fancyss_time_only_prefix():
    entries = parse_log_entries("【11:00:05】: 【科学上网】 启动完毕")
    assert entries == [("11:00:05", False, "【科学上网】 启动完毕")]


def test_error_marker_detection():
    text = (
        "【20261201 10:58:41】: 错误！当前hysteria2节点上行速度设置不正确\n"
        "【20261201 10:58:43】: 正常信息\n"
        "【20261201 10:58:44】:\n"
    )
    entries = parse_log_entries(text)
    assert entries[0][1] is True          # 含"错误"标记
    assert entries[1][1] is False
    assert entries[2][1] is False
    assert entries[0][0] == "10:58:41"


def test_line_without_timestamp():
    entries = parse_log_entries("XU6J03M6")
    assert entries == [("", False, "XU6J03M6")]


def test_empty_and_blank_lines_skipped():
    assert parse_log_entries("") == []
    assert parse_log_entries("\n   \n") == []
