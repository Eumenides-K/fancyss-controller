"""内嵌 SVG 图标库（24×24 线性风格，与原型 Material Symbols 视觉等效）。

不依赖任何外部资源文件 / 网络字体：原型使用 Google Material Symbols，
Windows 环境无法保证可用，此处内嵌等价的 stroke 图标并通过 QSvgRenderer
按需渲染着色。所有图标 24×24 viewBox、stroke-width=2、圆角端点。

唯一例外是应用图标（app_icon）：加载 ui/assets/logo.ico（项目官方
logo，多尺寸 16–256，由 docs/logo/logo.png 高清源生成；打包时随包分发，
见 packaging/FancySS-Controller.spec）。文件缺失时回退到代码绘制的
几何图标，保证窗口始终有图标。UI 内的线条图标仍是内嵌 SVG。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_SVG_BODIES: dict[str, str] = {
    "grid": (
        '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/>'
        '<rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>'
    ),
    "server": (
        '<rect x="2" y="3" width="20" height="7" rx="2"/><rect x="2" y="14" width="20" height="7" rx="2"/>'
        '<path d="M6 6.5h.01"/><path d="M6 17.5h.01"/><path d="M10 6.5h6"/><path d="M10 17.5h6"/>'
    ),
    "dns": (
        '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/>'
        '<path d="M12 3a14 14 0 0 1 0 18a14 14 0 0 1 0-18"/>'
    ),
    "verified": (
        '<path d="M12 2 4 6v6c0 5 3.5 8 8 10 4.5-2 8-5 8-10V6z"/>'
        '<path d="m9 12 2 2 4-4"/>'
    ),
    "key": (
        '<circle cx="7.5" cy="15.5" r="4.5"/><path d="m10.5 12.5 8-8"/>'
        '<path d="m15 8 3 3"/><path d="m18 5 3 3"/>'
    ),
    "bolt": '<path d="M13 2 3 14h7l-1 8 10-12h-7z"/>',
    "timer": (
        '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5"/>'
        '<path d="M9 2h6"/>'
    ),
    "play": '<path d="m7 4 12 8-12 8z"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    "filter": '<path d="M3 5h18"/><path d="M7 12h10"/><path d="M10 19h4"/>',
    "arrow-down": '<path d="M12 5v14"/><path d="m6 13 6 6 6-6"/>',
    "arrow-up": '<path d="M12 19V5"/><path d="m6 11 6-6 6 6"/>',
    "chevron-up": '<path d="m18 15-6-6-6 6"/>',
    "check": '<path d="m4 12 5 5L20 6"/>',
    "activity": '<path d="M3 12h4l3-9 4 18 3-9h4"/>',
    "wifi": '<path d="M5 12.5a10 10 0 0 1 14 0"/><path d="M8.5 16a5 5 0 0 1 7 0"/><path d="M12 19h.01"/>',
    "swap-vert": '<path d="m7 20-4-4 4-4"/><path d="M3 16h13"/><path d="m17 4 4 4-4 4"/><path d="M21 8H8"/>',
    "list": (
        '<path d="M8 6h13"/><path d="M8 12h13"/><path d="M8 18h13"/>'
        '<path d="M3 6h.01"/><path d="M3 12h.01"/><path d="M3 18h.01"/>'
    ),
    "settings": (
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 '
        'a2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 '
        'a2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 '
        'a2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 '
        'a2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 '
        'a2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 '
        'a2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 '
        'a2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 '
        'a2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/>'
    ),
    "speed": (
        '<path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/>'
    ),
    "refresh": (
        '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/>'
        '<path d="M21 3v5h-5"/>'
        '<path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/>'
        '<path d="M8 16H3v5"/>'
    ),
    "search": (
        '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>'
    ),
    "cancel": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    "chevron-down": '<path d="m6 9 6 6 6-6"/>',
    "chevron-left": '<path d="m15 18-6-6 6-6"/>',
    "chevron-right": '<path d="m9 18 6-6-6-6"/>',
    "more-vert": (
        '<circle cx="12" cy="5" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="12" cy="19" r="1"/>'
    ),
    "router": (
        '<rect width="20" height="8" x="2" y="14" rx="2"/>'
        '<path d="M6 11V4"/><path d="M10 11V4"/><path d="M14 11V4"/><path d="M18 11V4"/>'
        '<path d="M6 18h.01"/><path d="M10 18h.01"/>'
    ),
    "shield-check": (
        '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6'
        'a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1 1 0 0 1 1.52 0C14.51 3.81 17 5 19 5'
        'a1 1 0 0 1 1 1z"/>'
        '<path d="m9 12 2 2 4-4"/>'
    ),
    "lan": (
        '<rect x="9" y="2" width="6" height="6" rx="1"/>'
        '<rect x="2" y="16" width="6" height="6" rx="1"/>'
        '<rect x="16" y="16" width="6" height="6" rx="1"/>'
        '<path d="M12 8v4"/><path d="M5 16v-4"/><path d="M19 16v-4"/><path d="M5 12h14"/>'
    ),
    "user": (
        '<circle cx="12" cy="8" r="4"/><path d="M5 21c0-3.9 3.1-7 7-7s7 3.1 7 7"/>'
    ),
    "lock": (
        '<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>'
    ),
    "eye": (
        '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/>'
        '<circle cx="12" cy="12" r="3"/>'
    ),
    "eye-slash": (
        '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/>'
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="m3 3 18 18"/>'
    ),
    "check-circle": (
        '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>'
    ),
    "error-circle": (
        '<circle cx="12" cy="12" r="10"/><path d="M12 8v4"/><path d="M12 16h.01"/>'
    ),
    "alert": (
        '<path d="m21.73 18-8-14a2 2 0 0 0-3.46 0l-8 14A2 2 0 0 0 4 20h16a2 2 0 0 0 1.73-2Z"/>'
        '<path d="M12 9v4"/><path d="M12 17h.01"/>'
    ),
    "info": (
        '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>'
    ),
    "plug": (
        '<path d="M9 2v5"/><path d="M15 2v5"/>'
        '<path d="M7 7h10v4a5 5 0 0 1-10 0z"/><path d="M12 16v6"/>'
    ),
    "save": (
        '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>'
        '<path d="M17 21v-8H7v8"/><path d="M7 3v5h8"/>'
    ),
    "tune": (
        '<path d="M4 21v-7"/><path d="M4 10V3"/><path d="M12 21v-9"/><path d="M12 8V3"/>'
        '<path d="M20 21v-5"/><path d="M20 12V3"/>'
        '<path d="M2 14h4"/><path d="M10 8h4"/><path d="M18 16h4"/>'
    ),
    "monitor": (
        '<rect width="20" height="14" x="2" y="3" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/>'
    ),
    "cloud-check": (
        '<path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/>'
        '<path d="m9.8 15.2 1.7 1.7 3.2-3.4"/>'
    ),
    "done-all": (
        '<path d="m18 6-11 11-5-5"/><path d="m22 10-7.5 7.5L13 16"/>'
    ),
    "database": (
        '<ellipse cx="12" cy="5" rx="9" ry="3"/>'
        '<path d="M3 5v14a9 3 0 0 0 18 0V5"/><path d="M3 12a9 3 0 0 0 18 0"/>'
    ),
    "sort": (
        '<path d="m21 16-4 4-4-4"/><path d="M17 20V4"/>'
        '<path d="m3 8 4-4 4 4"/><path d="M7 4v16"/>'
    ),
    "layers": (
        '<path d="m12 2 9 4.9-9 4.9L3 6.9z"/><path d="m3 12 9 4.9 9-4.9"/><path d="m3 17 9 4.9 9-4.9"/>'
    ),
    "inbox": (
        '<path d="M22 12h-6l-2 3h-4l-2-3H2"/>'
        '<path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89'
        'A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>'
    ),
    "gauge": (
        '<path d="M4.5 18.5a9 9 0 1 1 15 0"/>'
        '<path d="m12 13 3.5-3.5"/>'
        '<circle cx="12" cy="13" r="1.2"/>'
    ),
    "terminal": (
        '<rect width="20" height="16" x="2" y="4" rx="2"/>'
        '<path d="m7 9 3 3-3 3"/><path d="M13 15h4"/>'
    ),
    "copy": (
        '<rect x="9" y="9" width="12" height="12" rx="2"/>'
        '<path d="M5 15V5a2 2 0 0 1 2-2h10"/>'
    ),
    "clear-all": (
        '<path d="M4 6h16"/><path d="M4 12h10"/><path d="M4 18h7"/>'
    ),
    "restart": (
        '<path d="M3 12a9 9 0 1 0 2.6-6.3L3 8"/>'
        '<path d="M3 3v5h5"/>'
    ),
    "shield": (
        '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6'
        'a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1 1 0 0 1 1.52 0C14.51 3.81 17 5 19 5'
        'a1 1 0 0 1 1 1z"/>'
    ),
    "arrow-forward": (
        '<path d="M5 12h14"/><path d="m13 6 6 6-6 6"/>'
    ),
    "memory": (
        '<rect x="3" y="7" width="18" height="10" rx="2"/>'
        '<path d="M7 7v4"/><path d="M12 7v4"/><path d="M17 7v4"/>'
        '<path d="M7 17v2"/><path d="M12 17v2"/><path d="M17 17v2"/>'
    ),
    "cpu": (
        '<rect x="6" y="6" width="12" height="12" rx="2"/>'
        '<rect x="10" y="10" width="4" height="4"/>'
        '<path d="M12 2v4"/><path d="M12 18v4"/><path d="M2 12h4"/><path d="M18 12h4"/>'
    ),
    "globe": (
        '<circle cx="12" cy="12" r="10"/>'
        '<path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/>'
        '<path d="M2 12h20"/>'
    ),
}

_cache: dict[tuple[str, str, int, float], QIcon] = {}


def _dpr() -> float:
    try:
        from PySide6.QtGui import QGuiApplication

        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            return max(1.0, screen.devicePixelRatio())
    except Exception:  # noqa: BLE001 —— 无屏环境（离屏测试）时降级
        pass
    return 2.0  # 默认按 2x 超采样，保证 HiDPI 清晰


def icon(name: str, color: str = "#1a1c1c", size: int = 20, stroke_width: float = 2) -> QIcon:
    """获取着色后的图标（按 (name,color,size,stroke_width) 缓存）。"""
    key = (name, color.lower(), size, float(stroke_width))
    cached = _cache.get(key)
    if cached is not None:
        return cached

    body = _SVG_BODIES.get(name)
    if body is None:
        logger_warning(f"未知图标：{name}")
        body = '<circle cx="12" cy="12" r="10"/>'

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="{stroke_width}" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    if not renderer.isValid():
        renderer = QSvgRenderer(
            QByteArray(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
                f'fill="none" stroke="{color}" stroke-width="2">'
                '<circle cx="12" cy="12" r="10"/></svg>'.encode("utf-8")
            )
        )

    scale = _dpr()
    pixel_size = int(size * scale)
    pixmap = QPixmap(pixel_size, pixel_size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, pixel_size, pixel_size))
    painter.end()
    pixmap.setDevicePixelRatio(scale)

    result = QIcon(pixmap)
    _cache[key] = result
    return result


def pixmap_icon(name: str, color: str = "#1a1c1c", size: int = 20, stroke_width: float = 2) -> QPixmap:
    """获取图标的 QPixmap（用于需要直接绘制/合并的场景）。"""
    target = icon(name, color, size, stroke_width)
    return target.pixmap(size, size)


def logger_warning(message: str) -> None:
    from utils.logger import get_logger

    get_logger(__name__).warning(message)


_ASSETS_DIR = Path(__file__).resolve().parent / "assets"


def logo_file() -> Path:
    """应用 logo 图标文件（开发形态 ui/assets/logo.ico；PyInstaller 形态
    module __file__ 位于 _MEIPASS（onefile）/ _internal（onedir），datas 以
    ui/assets 为目标目录时与该解析一致，机制同 ui/fonts.py）。"""
    return _ASSETS_DIR / "logo.ico"


def app_icon() -> QIcon:
    """程序图标：官方 logo（ui/assets/logo.ico，多尺寸 16–256）。

    文件缺失/不可解码时回退到代码绘制的圆角蓝底路由器图标
    （仅开发树被破坏或打包 datas 缺失时触发，此时记录告警日志）。
    """
    icon = QIcon(str(logo_file()))
    if not icon.isNull():
        return icon
    logger_warning(f"应用图标文件不可用，回退代码绘制：{logo_file()}")
    return _fallback_app_icon()


def _fallback_app_icon() -> QIcon:
    """回退图标：圆角主蓝底 + 白色路由器图形（logo 缺失时的保底）。"""
    from PySide6.QtCore import QRectF as _QRectF

    size = 256
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#0067c0"))
    painter.drawRoundedRect(_QRectF(8, 8, size - 16, size - 16), 56, 56)
    body = _SVG_BODIES["router"]
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="#ffffff" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    margin = 64
    renderer.render(painter, _QRectF(margin, margin, size - 2 * margin, size - 2 * margin))
    painter.end()
    return QIcon(pixmap)
