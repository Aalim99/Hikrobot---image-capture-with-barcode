"""Entry point for Project Sandwich, the barcode image capture app.

Starts the window even when no camera is attached, so the app can be set up
before the hardware is connected. Run with --demo to drive the whole workflow
with a synthetic camera, or with --self-test to check the installation
without a camera or a window (see selftest.py).
"""
import argparse
import sys

INSTALL_HINT = (
    "Install the dependencies first, from this folder:\n\n"
    "    pip install -r requirements.txt"
)


def _fatal(title, message):
    print(f"\n{title}\n{'-' * len(title)}\n{message}\n", file=sys.stderr)
    sys.exit(1)


def _check_dependencies():
    for module, name in (("PySide6", "PySide6 (Qt)"), ("cv2", "OpenCV"), ("numpy", "NumPy")):
        try:
            __import__(module)
        except ImportError as exc:
            _fatal(f"{name} is not installed", f"Could not import {module}: {exc}\n\n{INSTALL_HINT}")


def main():
    parser = argparse.ArgumentParser(description="Project Sandwich: Hikrobot barcode image capture")
    parser.add_argument("--demo", nargs="?", const="panel", choices=("panel", "cut", "single"),
                        help="run with a synthetic camera, no hardware needed: 'panel' (default) = boards "
                             "joined in a panel with a panel code, 'cut' = boards cut and scattered, "
                             "'single' = one item at a time")
    parser.add_argument("--self-test", action="store_true",
                        help="check this installation without a camera or a window; exit code 0 = OK")
    parser.add_argument("--report", metavar="FILE", help="with --self-test: also write the result to FILE")
    args = parser.parse_args()

    import platform

    import app_log
    from app_paths import app_dir, frozen
    from version import APP_NAME, __version__

    log_path = app_log.setup(app_dir() / "logs")
    app_log.install_hooks()
    log = app_log.get("app")
    log.info("%s %s starting (%s, Python %s, %s) in %s; log: %s", APP_NAME, __version__,
             "exe" if frozen() else "source", platform.python_version(), platform.platform(), app_dir(), log_path)

    if args.self_test:
        import selftest

        code = selftest.run(args.report)
        app_log.close()
        sys.exit(code)

    _check_dependencies()

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    import barcode_scanner
    import config as config_module
    from ui.main_window import MainWindow
    from ui.theme import STYLESHEET, sans

    settings = config_module.load_settings()
    log.info("Barcode decoder: %s", barcode_scanner.backend_description())

    profiles = None
    bottom_camera = None      # the window makes the real one (opened only for products that capture the bottom)
    if args.demo:
        from demo_source import DemoBottomCamera, DemoCamera
        from profiles import Profile, ProfileStore

        camera = DemoCamera(scene=args.demo)
        bottom_camera = DemoBottomCamera(camera)
        # demo profiles live in their own file, so they never mix with real products
        profiles = ProfileStore.load(config_module.SETTINGS_PATH.with_name("profiles_demo.json"))
        demo_profile = {
            "panel": Profile(name="Demo: panel", sn_pattern=r"^\d{8}$", panel_enabled=True),
            "cut": Profile(name="Demo: cut boards", sn_pattern=r"^\d{8}$", panel_enabled=False,
                           capture_bottom=True),
            "single": Profile(name="Demo: single items", board_code="2d", sn_pattern=r"^SN-DEMO-\d{4}$",
                              panel_enabled=False),
        }[args.demo]
        if demo_profile.name not in profiles.names:
            profiles.put(demo_profile)
        profiles.set_active(demo_profile.name)
        profiles.save()
        log.info("Demo mode (%s): synthetic camera, no hardware used.", args.demo)
    else:
        from hik_camera import CameraSettings, HikCamera

        camera = HikCamera(CameraSettings.from_dict(settings))
        camera.error = "Connecting to the camera…"

    app = QApplication(sys.argv)
    app_log.install_qt_handler()
    app.setStyle("Fusion")
    app.setFont(sans(10))
    app.setStyleSheet(STYLESHEET)

    window = MainWindow(camera, settings, demo=bool(args.demo), profiles=profiles, bottom_camera=bottom_camera)
    window.show()

    if not args.demo:
        def connect():
            if camera.open():
                log.info("Camera: %s", camera.describe())
                for warning in camera.warnings:
                    log.warning("Camera setting not applied: %s", warning)
                return
            log.error("Camera: %s", camera.error)
            log.info("The app stays open. To fix this: run 'python list_cameras.py --grab' to see which "
                     "step fails; press F5 in the app to reconnect once it is fixed; or run with --demo "
                     "to try the app without the camera.")

        # after the window is on screen, so a slow USB enumeration doesn't look like a hang
        QTimer.singleShot(100, connect)

    code = app.exec()
    log.info("Closed (exit code %s)", code)
    sys.exit(code)


if __name__ == "__main__":
    main()
