# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for ProjectSandwich.exe: one folder, no console window.

Build:   build_exe.bat   (or: pyinstaller --noconfirm --clean project_sandwich.spec)
Output:  dist/ProjectSandwich/ProjectSandwich.exe and its _internal folder.
         Copy the whole ProjectSandwich folder to the production PC.
         The name comes from version.EXE_NAME.

The Hikrobot MVS SDK is NOT bundled: it is proprietary and has to match the
camera driver installed on that PC. The app loads MvImport and the DLL at
runtime from the MVS install (or an MvImport folder next to the .exe),
exactly as when it runs from source.
"""
import sys
from pathlib import Path

ROOT = Path(SPECPATH)
sys.path.insert(0, str(ROOT))
from version import EXE_NAME  # noqa: E402

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "assets"), "assets")],
    # imported inside functions or by name at runtime
    hiddenimports=["zxingcpp", "openpyxl", "selftest", "ctypes.wintypes"],
    excludes=[
        "tkinter", "matplotlib", "IPython", "pytest", "PyQt5", "PyQt6",
        "qrcode", "barcode",                         # test-only barcode writers
        "PIL",                                       # openpyxl only needs it for pictures in sheets
        "MvImport", "MvCameraControl_class",          # Hikrobot SDK: never bundled
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=EXE_NAME,
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name=EXE_NAME, upx=False)
