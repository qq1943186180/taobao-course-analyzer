# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：单文件桌面应用。

构建：  pyinstaller build.spec --noconfirm
产物：  dist/课程分析器.exe
分发：  把 dist/课程分析器.exe 和 bin/（ffmpeg/ffprobe/yt-dlp）一起放进同一文件夹打包成 zip。
"""

from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = [
    ("index.html", "."),
    ("dashboard.html", "."),
    ("settings.html", "."),
]
binaries = []
hiddenimports = [
    # 项目内通过 import app 间接拉起、或函数内延迟导入的模块
    "app", "settings", "task_queue", "progress",
    "downloader", "transcriber", "summarizer",
    "auto_learner", "auto_discover",
    "flask_cors",
]

# pywebview + pythonnet（Windows EdgeChromium 后端）依赖较隐蔽，整体收集
for pkg in ("webview", "pythonnet", "clr_loader"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass
hiddenimports += collect_submodules("webview")
hiddenimports += ["clr"]


a = Analysis(
    ["desktop.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "torch", "transformers", "numpy.testing"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="课程分析器",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,         # 正式发布：不弹控制台窗口
    disable_windowed_traceback=False,
    icon=None,
)
