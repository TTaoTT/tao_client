# PyInstaller 打包配置：pyinstaller build/epf_client.spec
# 产物：dist/EPFClient/ （单文件夹，即“客户端安装文件夹”）
import os

def _find_root(spec_path):
    cur = os.path.dirname(os.path.abspath(spec_path))
    for _ in range(6):
        if os.path.isdir(os.path.join(cur, "src")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return os.path.dirname(os.path.dirname(os.path.abspath(spec_path)))


ROOT = _find_root(SPECPATH)
SRC = os.path.join(ROOT, "src")
CFG_EXAMPLE = os.path.join(ROOT, "config", "client.json.example")
ICON_FILE = os.path.join(ROOT, "build", "icon.ico")

a = Analysis(
    [os.path.join(SRC, "main.py")],
    pathex=[SRC],
    binaries=[],
    datas=[
        (CFG_EXAMPLE, "config"),
        (ICON_FILE, "assets"),
    ],
    hiddenimports=["customtkinter"],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="EPFClient",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON_FILE if os.path.exists(ICON_FILE) else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    name="EPFClient",
)
