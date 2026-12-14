"""Where the app keeps its files, the same whether run from source or as the
Windows .exe built by PyInstaller.

app_dir()       settings.json, profiles.json, sn_lists/, logs/ and an
                optional MvImport/ folder live here: the project folder when
                run from source, the folder holding ProjectSandwich.exe when
                frozen (so unzip the exe somewhere writable, e.g.
                C:\\ProjectSandwich, not Program Files).
resource_dir()  files shipped inside the app (assets/): the project folder,
                or PyInstaller's unpack folder when frozen.
"""
import sys
from pathlib import Path

_SOURCE_DIR = Path(__file__).resolve().parent


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    if frozen():
        return Path(sys.executable).resolve().parent
    return _SOURCE_DIR


def resource_dir() -> Path:
    if frozen():
        return Path(getattr(sys, "_MEIPASS", app_dir()))
    return _SOURCE_DIR
