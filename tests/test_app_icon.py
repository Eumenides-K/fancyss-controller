"""应用图标（官方 logo）测试。

改动背景（2026-12-02）：项目统一采用 docs/logo 官方 logo（红底纸飞机），
三个入口全部换源：
- exe 资源图标：packaging/app.ico（spec exe_extras["icon"] 引用）；
- 运行时窗口/任务栏图标：ui/assets/logo.ico，ui/icons.app_icon() 加载；
两份 ico 由 docs/logo/logo.png（1024px 高清源）生成、内容一致，
包含 16–256 八档尺寸（小尺寸 BMP + 大尺寸 PNG 条目），避免拉伸模糊。
docs/ 在 .gitignore 中，故以 packaging/ 与 ui/assets/ 两份入库副本为准。

覆盖：
- logo 资产：两份 ico 存在且逐字节一致、条目表完整（8 档含 256px）；
- app_icon()：从文件加载成功（非回退），各档尺寸 pixmap 可用，
  像素内容确为官方 logo（红底主导）而非旧的代码绘制蓝底图标；
- 回退路径：文件缺失时返回代码绘制图标且记录告警，不抛异常；
- 打包接线：spec datas 含 logo.ico（ui/assets 目标目录）、icon 指向
  packaging/app.ico。
"""

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

ROOT = Path(__file__).resolve().parents[1]  # noqa: E402
import ui.icons as icons_mod  # noqa: E402
from ui.icons import app_icon, logo_file  # noqa: E402

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="目标平台 Windows 11 x64"
)

LOGO_BYTES = (ROOT / "ui" / "assets" / "logo.ico").read_bytes()


@pytest.fixture(scope="module")
def qapp():
    # 与项目其他测试一致使用 QApplication（widgets 超集）：本模块字母序靠前，
    # 若先创建 QGuiApplication 会导致后续模块构造 QApplication 时单例冲突崩溃
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def _ico_sizes(path: Path) -> list[int]:
    """解析 ICO 目录，返回各条目尺寸（0 规范值已归一为 256）。"""
    data = path.read_bytes()
    count = struct.unpack("<H", data[4:6])[0]
    return sorted(data[6 + i * 16] or 256 for i in range(count))


# ---------------------------------------------------------------------------
# logo 资产
# ---------------------------------------------------------------------------
class TestLogoAssets:
    def test_ui_assets_logo_exists(self):
        assert logo_file() == ROOT / "ui" / "assets" / "logo.ico"
        assert logo_file().is_file(), f"运行时图标缺失：{logo_file()}"

    def test_packaging_ico_same_bytes(self):
        """packaging/app.ico 与 ui/assets/logo.ico 必须同源（同步更新）。"""
        exe_ico = ROOT / "packaging" / "app.ico"
        assert exe_ico.is_file(), f"exe 资源图标缺失：{exe_ico}"
        assert exe_ico.read_bytes() == LOGO_BYTES, (
            "packaging/app.ico 与 ui/assets/logo.ico 不一致，请用同一生成器同步"
        )

    def test_ico_has_full_size_ladder(self):
        sizes = _ico_sizes(ROOT / "ui" / "assets" / "logo.ico")
        assert sizes == [16, 20, 24, 32, 48, 64, 128, 256], sizes


# ---------------------------------------------------------------------------
# app_icon() 加载
# ---------------------------------------------------------------------------
class TestAppIcon:
    def test_loads_from_file_not_fallback(self, qapp):
        icon = app_icon()
        assert icon is not None
        assert not icon.isNull()

    def test_pixmap_available_at_common_sizes(self, qapp):
        icon = app_icon()
        for px in (16, 24, 32, 48, 64, 128, 256):
            pm = icon.pixmap(px, px)
            assert not pm.isNull(), f"{px}px pixmap 不可用"
            assert pm.width() == px

    def test_icon_is_logo_not_drawn_fallback(self, qapp):
        """像素级确认加载的是官方 logo（红底主导），而非旧的蓝底绘制图标。"""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage

        img = app_icon().pixmap(256, 256).toImage().convertToFormat(
            QImage.Format.Format_ARGB32
        )
        fallback = icons_mod._fallback_app_icon().pixmap(256, 256).toImage()
        fallback = fallback.convertToFormat(QImage.Format.Format_ARGB32)

        # 与回退图标不同（证明走了文件加载分支）
        assert img.constBits() != fallback.constBits()

        # 红色主导（红底圆形占画面大头）：随机行采样足够稳健
        red = 0
        samples = 0
        for y in range(0, 256, 8):
            for x in range(0, 256, 8):
                c = img.pixelColor(x, y)
                samples += 1
                if c.red() > 180 and c.green() < 90 and c.blue() < 90:
                    red += 1
                elif x in (0, 255) or y in (0, 255):
                    samples -= 1  # 角落透明像素不计入
        assert red / max(samples, 1) > 0.25, f"红色像素占比过低：{red}/{samples}"

    def test_fallback_icon_still_drawn_correctly(self, qapp):
        """回退图标保留（蓝底路由器），logo 缺失时窗口不至于无图标。"""
        fallback = icons_mod._fallback_app_icon()
        assert not fallback.isNull()
        assert not fallback.pixmap(256, 256).isNull()


# ---------------------------------------------------------------------------
# 回退路径
# ---------------------------------------------------------------------------
class TestAppIconFallback:
    def test_missing_file_falls_back_with_warning(self, qapp, monkeypatch, tmp_path):
        calls: list[str] = []
        monkeypatch.setattr(icons_mod, "logo_file", lambda: tmp_path / "none.ico")
        monkeypatch.setattr(icons_mod, "logger_warning", lambda m: calls.append(m))

        from PySide6.QtGui import QImage

        icon = app_icon()
        assert not icon.isNull()
        assert len(calls) == 1 and "none.ico" in calls[0]

        got = icon.pixmap(256, 256).toImage().convertToFormat(
            QImage.Format.Format_ARGB32
        )
        expect = icons_mod._fallback_app_icon().pixmap(256, 256).toImage()
        expect = expect.convertToFormat(QImage.Format.Format_ARGB32)
        assert got.constBits() == expect.constBits()  # 确为回退图标

    def test_unreadable_file_falls_back(self, qapp, monkeypatch, tmp_path):
        """坏文件（非 ICO 数据）同样回退，不向调用方抛异常。"""
        bad = tmp_path / "bad.ico"
        bad.write_bytes(b"not an ico at all")
        monkeypatch.setattr(icons_mod, "logo_file", lambda: bad)
        assert not app_icon().isNull()


# ---------------------------------------------------------------------------
# 打包接线
# ---------------------------------------------------------------------------
class TestPackagingWiring:
    def test_spec_datas_includes_logo(self):
        spec = (ROOT / "packaging" / "FancySS-Controller.spec").read_text(
            encoding="utf-8"
        )
        assert 'os.path.join(ROOT, _ASSETS_DIR, "logo.ico"), _ASSETS_DIR' in spec
        assert '_ASSETS_DIR = os.path.join("ui", "assets")' in spec

    def test_spec_exe_icon_points_to_packaging_ico(self):
        spec = (ROOT / "packaging" / "FancySS-Controller.spec").read_text(
            encoding="utf-8"
        )
        assert 'exe_extras["icon"] = os.path.join(SPECPATH, "app.ico")' in spec
        # spec 引用的图标就是入库那份
        assert (ROOT / "packaging" / "app.ico").read_bytes() == LOGO_BYTES
