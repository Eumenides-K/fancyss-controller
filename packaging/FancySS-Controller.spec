# -*- mode: python ; coding: utf-8 -*-
"""FancySS Controller — PyInstaller 打包 spec（PRD 4.1 Phase 3 任务 5 / 4.4 发布计划）。

用法（从项目根目录）：
    pyinstaller packaging/FancySS-Controller.spec

行为开关（环境变量）：
    FANCYSS_VERSION   版本号，写入 Windows 资源（默认 0.0.0）；
                      CI 从 git tag 提取，本地默认 0.0.0-dev
    FANCYSS_MODE      onefile（默认）| onedir
                      onefile 对齐 PRD 4.4 平铺交付结构（单 exe +
                      config.yaml + logs/，覆盖更新天然保留用户配置）；
                      onedir 启动更快（无自解压），供需要时切换

产物：
    onefile → dist/FancySS-Controller.exe
    onedir  → dist/FancySS-Controller/FancySS-Controller.exe

运行形态约定（与 utils/paths.py 一致）：
    打包后以可执行文件所在目录为应用根，config.yaml / credentials.dat /
    logs/ 与程序分离；config.yaml 缺失时首启自动生成默认配置。

随包数据（datas）：
    ui/assets/fonts/NotoColorEmoji.ttf + OFL 许可证。Windows 系统字体
    无国旗字形，节点名中的国旗 emoji 需内嵌彩色字体逐字形回退
    （见 ui/fonts.py）。目标目录固定 ui/assets/fonts，与 ui/fonts.py
    的 __file__ 相对解析一致（onefile 解压到 _MEIPASS，onedir 落 _internal）。
    另有 ui/assets/logo.ico（应用 logo）：供 ui/icons.app_icon()
    运行时加载窗口/任务栏图标，目标目录 ui/assets 与 icons.py 的
    __file__ 相对解析一致。
其余资源（QSS/线条图标）均内嵌代码；全部 Qt/paramiko/
cryptography 依赖由 PyInstaller 内置 hooks 收集。
"""

import os
import sys

# SPECPATH：PyInstaller 执行 spec 时注入的「spec 文件所在目录」；所有相对
# 路径以它为锚，保证从任意工作目录调用（pyinstaller packaging/xxx.spec）结果一致。
ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # 项目根

APP_NAME = "FancySS-Controller"
IS_WINDOWS = sys.platform == "win32"

MODE = os.environ.get("FANCYSS_MODE", "onefile").strip().lower()
assert MODE in ("onefile", "onedir"), f"FANCYSS_MODE 必须是 onefile/onedir，当前：{MODE}"

VERSION = os.environ.get("FANCYSS_VERSION", "0.0.0").strip() or "0.0.0"


def _version_tuple(version: str) -> tuple:
    """'1.2.3' / '0.0.0-dev+abc' → (1, 2, 3, 0) 数字四元组（Windows 资源要求）。"""
    core = version.split("+")[0].split("-")[0]  # 去掉 -dev / +sha 后缀
    nums = []
    for part in (core.split(".") + ["0", "0", "0", "0"])[:4]:
        digits = "".join(ch for ch in part if ch.isdigit())
        nums.append(min(int(digits or 0), 65535))  # VS_FIXEDFILEINFO 字段上限
    return tuple(nums)


def _win_version_resource(version: str):
    """构建 Windows VERSIONINFO（filevers/productvers 同步注入）。"""
    from PyInstaller.utils.win32 import versioninfo as vi

    vt = _version_tuple(version)
    common = [
        vi.StringStruct("ProductName", "FancySS Controller"),
        vi.StringStruct("ProductVersion", version),
        vi.StringStruct("FileVersion", ".".join(str(n) for n in vt)),
        vi.StringStruct("FileDescription", "FancySS Controller — FancySS 桌面管理客户端"),
        vi.StringStruct(
            "Comments",
            "ASUS Merlin / FancySS 3.x Windows 管理客户端（PRD 4.1 Phase 3 打包产物）",
        ),
    ]
    return vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(
            filevers=vt,
            prodvers=vt,
            mask=0x3F,
            flags=0x0,
            OS=0x40004,        # VOS_NT_WINDOWS32
            fileType=0x1,      # VFT_APP
            subtype=0x0,
            date=(0, 0),
        ),
        kids=[
            vi.StringFileInfo([vi.StringTable("080404b0", common)]),  # 简体中文·Unicode
            vi.VarFileInfo([vi.VarStruct("Translation", [2052, 1200])]),
        ],
    )


# Windows 专属 EXE 资源（icon/version）
# exe 资源图标用 packaging/app.ico；它与 ui/assets/logo.ico、
# docs/logo/logo.{png,ico} 同源（docs 被 .gitignore 忽略，CI 取不到，
# 故以 packaging/ 与 ui/assets/ 两份入库副本为准）。
exe_extras = {}
if IS_WINDOWS:
    exe_extras["icon"] = os.path.join(SPECPATH, "app.ico")
    exe_extras["version"] = _win_version_resource(VERSION)

# 随包数据：内嵌 emoji 字体（Windows 国旗 emoji 彩色渲染）+ OFL 许可证
_FONTS_DIR = os.path.join("ui", "assets", "fonts")
datas = [
    (os.path.join(ROOT, _FONTS_DIR, "NotoColorEmoji.ttf"), _FONTS_DIR),
    (
        os.path.join(ROOT, _FONTS_DIR, "LICENSE-NotoColorEmoji.txt"),
        _FONTS_DIR,
    ),
]

# 应用 logo：ui/icons.app_icon() 运行时从 ui/assets/logo.ico
# 加载窗口/任务栏图标；文件缺失时回退代码绘制（见 icons.py）。
_ASSETS_DIR = os.path.join("ui", "assets")
datas.append((os.path.join(ROOT, _ASSETS_DIR, "logo.ico"), _ASSETS_DIR))


a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

if MODE == "onefile":
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=APP_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,  # 不用 UPX：降低杀软误报率（PySide6 体积换稳定）
        console=False,  # GUI 应用（PRD 3.1；文件日志继续工作）
        disable_windowed_traceback=False,
        **exe_extras,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=APP_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        **exe_extras,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name=APP_NAME,
    )
