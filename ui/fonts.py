"""内嵌彩色 emoji 字体注册（解决 Windows 国旗 emoji 缺字形问题）。

背景（2026-12 实机验证，Qt 6.12 / DirectWrite）：
- Windows 系统的 Segoe UI Emoji 不含国旗字形：区域指示符对只渲染成
  字母对（🇺🇸 → “US”），节点名里的国旗 emoji 长期显示为黑字母/空白；
- 本模块把随包分发的 Noto Color Emoji（CBDT 彩色位图字体，v2.051 /
  Unicode 16）注册进 Qt 字体库；配合 ui.theme 在字体栈末尾追加该族名，
  Qt 按 families 顺序逐字形回退：国旗（及系统字体缺失的新版 emoji）
  由 Noto 提供彩色字形，中英文仍由 Tahoma/微软雅黑提供；
- macOS 跳过注册：Apple Color Emoji 原生支持国旗，无需替换。

分发合规（SIL Open Font License 1.1，全文见 LICENSE-NotoColorEmoji.txt）：
- 本项目原样分发未修改的 NotoColorEmoji.ttf，族名保持 “Noto Color Emoji”
  （OFL 保留字体名条款仅约束修改版重命名；原样分发无此义务）；
- 随包分发时须同目录携带 LICENSE-NotoColorEmoji.txt（打包 spec 已处理）。
"""

from __future__ import annotations

import sys
from pathlib import Path

EMOJI_FONT_FAMILY = "Noto Color Emoji"

# ui/fonts.py 同级的 assets/fonts/（开发形态 ui/assets/fonts/；
# PyInstaller 形态 module __file__ 位于 _MEIPASS（onefile）/ _internal（onedir），
# datas 以 ui/assets/fonts 为目标目录时与该解析天然一致）
_FONT_FILE = Path("assets") / "fonts" / "NotoColorEmoji.ttf"

# 进程级注册结果缓存（None = 未注册）
_result: bool | None = None


def emoji_font_file() -> Path:
    """内嵌字体文件绝对路径（供测试注入替换）。"""
    return Path(__file__).resolve().parent / _FONT_FILE


def reset_cache() -> None:
    """清空注册结果缓存（仅测试用：monkeypatch 后强制重新注册）。"""
    global _result
    _result = None


def _logger():
    from utils.logger import get_logger

    return get_logger(__name__)


def register_emoji_font() -> bool:
    """注册内嵌 Noto Color Emoji 字体（幂等，进程内只注册一次）。

    返回 True 表示 “Noto Color Emoji” 族已可用；文件缺失/注册失败/
    macOS 平台返回 False（调用方字体栈中残留的族名会被 Qt 跳过，
    自动回退系统行为——国旗显示为字母对，与未接入本模块时一致，
    绝不影响其他文字渲染）。
    """
    global _result
    if _result is not None:
        return _result
    if sys.platform == "darwin":  # macOS：系统 emoji 字体原生含国旗
        _result = False
        return _result

    path = emoji_font_file()
    if not path.is_file():
        _result = False
        _logger().warning(
            "内嵌 emoji 字体缺失，国旗 emoji 回退系统渲染（显示为字母对）：%s", path
        )
        return _result
    try:
        from PySide6.QtGui import QFontDatabase

        font_id = QFontDatabase.addApplicationFont(str(path))
        families = (
            QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
        )
        _result = EMOJI_FONT_FAMILY in families
        if not _result:
            _logger().warning(
                "内嵌 emoji 字体注册未产生 %s 族（返回族：%s），国旗 emoji 回退系统渲染",
                EMOJI_FONT_FAMILY,
                families,
            )
    except Exception as exc:  # noqa: BLE001 —— 字体失败不允许阻断启动
        _result = False
        _logger().warning("内嵌 emoji 字体注册异常：%s", exc)
    return _result
