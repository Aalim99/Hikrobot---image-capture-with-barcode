# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for BarcodeCapture.exe: one folder, no console window.

Build:   build_exe.bat   (or: pyinstaller --noconfirm --clean barcode_capture.spec)
Output:  dist/BarcodeCapture/BarcodeCapture.exe and its _internal folder.
         Copy the whole BarcodeCapture folder to the production PC.

The Hikrobot MVS SDK is NOT bundled: it is proprietary and has to match the
camera driver installed on that PC. The app loads MvImport and the DLL at
runtime from the MVS install (or an MvImport folder next to the .exe),
exactly as when it runs from source.
"""
from pathlib import Path

ROOT = Path(SPECPATH)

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
    name="BarcodeCapture",
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="BarcodeCapture", upx=False)
