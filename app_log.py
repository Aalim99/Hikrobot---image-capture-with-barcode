"""Error and event log: logs/app.log next to the app.

One file per day (app.log is today; older days get the date appended), the
last 30 days kept. Errors nobody caught - in the window, in a background
thread, or reported by Qt itself - end up here too, so a problem on the line
can be traced afterwards instead of vanishing with a closed console window.

Use it with:  log = app_log.get("camera");  log.info("...")
"""
import logging
import logging.handlers
import sys
import threading
from pathlib import Path

NAME = "barcode"
FILE_FORMAT = "%(asctime)s  %(levelname)-7s  %(name)-18s  %(message)s"
CONSOLE_FORMAT = "%(levelname)-7s %(message)s"
KEEP_DAYS = 30


def get(name: str | None = None) -> logging.Logger:
    return logging.getLogger(f"{NAME}.{name}" if name else NAME)


def _drop_our_handlers(logger):
    for handler in list(logger.handlers):
        if getattr(handler, "_barcode_app", False):
            logger.removeHandler(handler)
            handler.close()


def setup(log_dir, keep_days: int = KEEP_DAYS, console: bool = True) -> Path:
    """Send the app's log to `log_dir`/app.log (and the console, if there is
    one). Safe to call again, e.g. from tests: it replaces its own handlers."""
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / "app.log"

    root = logging.getLogger()          # everything, warnings and libraries included
    _drop_our_handlers(root)
    root.setLevel(logging.INFO)

    file_handler = logging.handlers.TimedRotatingFileHandler(
        path, when="midnight", backupCount=keep_days, encoding="utf-8")
    file_handler.setFormatter(logging.Formatter(FILE_FORMAT))
    file_handler._barcode_app = True
    root.addHandler(file_handler)

    # a windowed .exe has no console: sys.stderr is None there
    if console and sys.stderr is not None:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(logging.Formatter(CONSOLE_FORMAT))
        stream._barcode_app = True
        root.addHandler(stream)

    logging.captureWarnings(True)
    return path


def close():
    """Detach the file (tests use this to delete their temp folder)."""
    _drop_our_handlers(logging.getLogger())


def install_hooks():
    """Log exceptions that nothing else caught, then carry on: PySide6 keeps the
    window running after an error in a button handler, so it must be recorded."""
    log = get("crash")

    def excepthook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        log.critical("Unhandled error: %s: %s", exc_type.__name__, exc, exc_info=(exc_type, exc, tb))

    def thread_hook(args):
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread is not None else "?"
        log.critical("Unhandled error in thread %s: %s: %s", name, args.exc_type.__name__, args.exc_value,
                     exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = excepthook
    threading.excepthook = thread_hook


def install_qt_handler():
    """Qt's own warnings (bad stylesheet, missing plugin...) into the log."""
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler

    log = get("qt")
    levels = {
        QtMsgType.QtDebugMsg: logging.DEBUG,
        QtMsgType.QtInfoMsg: logging.INFO,
        QtMsgType.QtWarningMsg: logging.WARNING,
        QtMsgType.QtCriticalMsg: logging.ERROR,
        QtMsgType.QtFatalMsg: logging.CRITICAL,
    }

    def handler(kind, _context, message):
        log.log(levels.get(kind, logging.WARNING), "%s", message)

    qInstallMessageHandler(handler)


class Throttle:
    """Log a repeating message once, then at most once a minute with a count,
    so something that recurs on every frame cannot flood the disk."""

    def __init__(self, logger, every: float = 60.0):
        self._log = logger
        self._every = every
        self._last = {}        # key -> (time logged, repeats since)

    def _due(self, key, now):
        """The suffix to log with, or None while `key` was logged too recently."""
        logged, repeats = self._last.get(key, (None, 0))
        if logged is not None and now - logged < self._every:
            self._last[key] = (logged, repeats + 1)
            return None
        self._last[key] = (now, 0)
        return f" (repeated {repeats} more times)" if repeats else ""

    def exception(self, key, message, now):
        suffix = self._due(key, now)
        if suffix is None:
            return False
        self._log.exception("%s%s", message, suffix)
        return True

    def info(self, key, message, now):
        suffix = self._due(key, now)
        if suffix is None:
            return False
        self._log.info("%s%s", message, suffix)
        return True
