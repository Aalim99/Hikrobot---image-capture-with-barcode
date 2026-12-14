"""The exe's name lives in version.py (APP_NAME, EXE_NAME) and is repeated in
the PyInstaller spec, build_exe.bat and the CI workflow. They must agree, or
the build self-tests an exe that is not there."""
from pathlib import Path
from types import SimpleNamespace

import version

ROOT = Path(__file__).resolve().parent.parent


def test_the_app_is_called_project_sandwich():
    assert version.APP_NAME == "Project Sandwich"
    assert version.EXE_NAME == "ProjectSandwich"          # no space: easy to type in a command window


def test_the_spec_names_the_exe_and_its_folder_from_version_py():
    made = {}

    def recorder(kind):
        def make(*args, **kwargs):
            made.setdefault(kind, []).append(kwargs)
            return SimpleNamespace(pure=[], scripts=[], binaries=[], datas=[])
        return make

    namespace = {"SPECPATH": str(ROOT), **{kind: recorder(kind) for kind in ("Analysis", "PYZ", "EXE", "COLLECT")}}
    spec = ROOT / "project_sandwich.spec"
    exec(compile(spec.read_text(encoding="utf-8"), str(spec), "exec"), namespace)
    assert made["EXE"][0]["name"] == made["COLLECT"][0]["name"] == version.EXE_NAME
    assert made["EXE"][0]["console"] is False


def test_the_build_script_and_ci_build_and_self_test_that_exe():
    exe = f"dist\\{version.EXE_NAME}\\{version.EXE_NAME}.exe"
    for path in ("build_exe.bat", ".github/workflows/build-exe.yml"):
        text = (ROOT / path).read_text(encoding="utf-8")
        assert "project_sandwich.spec" in text and exe in text, path
        assert "BarcodeCapture" not in text and "barcode_capture" not in text, path
    workflow = (ROOT / ".github/workflows/build-exe.yml").read_text(encoding="utf-8")
    assert f"name: {version.EXE_NAME}-${{{{ env.VERSION }}}}-windows" in workflow
    assert f"path: dist/{version.EXE_NAME}\n" in workflow
