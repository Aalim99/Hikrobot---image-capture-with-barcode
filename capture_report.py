"""A day-by-day capture report for Excel, and search over it by SN.

Every saved capture adds one row per board to

    {output_dir}/_reports/captures_YYYY-MM-DD.csv

UTF-8 with a BOM, so Excel opens it directly with the right characters.
Image paths are relative to the output folder, so the folder can be moved or
shared and the report still points at the right files.

Excel locks a CSV it has open. Rows that cannot be written then wait in
memory (CaptureReport.waiting) and go in with the next save, or when the
window retries; nothing is lost while the app keeps running, and each
capture's own _boards.txt has the same information.
"""
import csv
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import app_log

REPORT_FOLDER = "_reports"
FILE_PREFIX = "captures_"
SEARCH_LIMIT = 500

COLUMNS = ("Date", "Time", "Product", "Capture", "Panel", "Board No", "SN", "SN source", "In SN list",
           "Sharpness", "Brightness", "Quality", "Trigger", "Attempt", "Crop image", "Full image", "Problems")

SOURCE_TEXT = {"read": "read", "manual": "typed", "none": "not read", "conflict": "conflict"}

# a cell starting with one of these is run as a formula by Excel; a barcode
# must never be able to do that
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")

LOG = app_log.get("report")


def report_folder(output_dir) -> Path:
    return Path(output_dir) / REPORT_FOLDER


def report_path(output_dir, when: datetime) -> Path:
    return report_folder(output_dir) / f"{FILE_PREFIX}{when:%Y-%m-%d}.csv"


def _cell(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_START) else text


def _uncell(text: str) -> str:
    return text[1:] if text.startswith("'") and text[1:].startswith(_FORMULA_START) else text


def _relative(path, output_dir) -> str:
    if path is None:
        return ""
    try:
        return Path(path).relative_to(Path(output_dir)).as_posix()
    except ValueError:   # not under the output folder (should not happen): keep it whole
        return str(path)


def board_problems(problems, number) -> list:
    """The scene problems that concern board `number`, plus the ones about the
    whole picture (panel code, board count...)."""
    own = f"Board {number}:"
    return [p for p in problems if p.startswith(own) or not p.startswith("Board ")]


def rows_for(saved, scene, output_dir, product, trigger, when: datetime) -> list:
    """One report row (a list in COLUMNS order) per board of a saved capture."""
    full = _relative(getattr(saved, "full_image", None), output_dir)
    boards = {b.number: b for b in scene.boards}
    rows = []
    for number, sn, path in saved.boards:
        board = boards.get(number)
        source = SOURCE_TEXT.get(board.source, board.source) if board is not None else ""
        quality = getattr(board, "quality", None)
        rows.append([
            when.strftime("%Y-%m-%d"), when.strftime("%H:%M:%S"), product, saved.title, scene.panel or "",
            number, sn or "", source, _in_list_text(board.in_list if board is not None else None),
            _number(quality, "sharpness"), _number(quality, "brightness"),
            _quality_text(board, quality),
            trigger, saved.attempt, _relative(path, output_dir), full,
            " | ".join(board_problems(scene.problems, number)),
        ])
    return rows


def _quality_text(board, quality) -> str:
    """The board's image-quality issues, "ok" once it was measured without any."""
    if board is None:
        return ""
    image_issues = [i for i in board.issues if i != "not_in_list"]
    return ", ".join(image_issues) or ("ok" if quality is not None else "")


def _in_list_text(value) -> str:
    return "" if value is None else ("yes" if value else "no")


def _number(quality, name) -> str:
    value = getattr(quality, name, None) if quality is not None else None
    return "" if value is None else f"{value:.1f}"


def _append(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    # utf-8-sig writes the BOM only at the very start of the file, not on appends
    with open(path, "a", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        if new:
            writer.writerow(COLUMNS)
        writer.writerows([[_cell(v) for v in row] for row in rows])


class CaptureReport:
    """Appends rows to the report files; keeps the ones that could not be
    written and tries them again first on every later add() or flush().
    Thread-safe: saves run on a worker thread, retries on the GUI thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self._waiting = {}          # path -> rows not written yet, in order
        self.last_error = ""

    @property
    def waiting(self) -> int:
        with self._lock:
            return sum(len(rows) for rows in self._waiting.values())

    def add(self, path, rows) -> int:
        """Queue `rows` for `path` and write everything that can be written.
        Returns how many rows are still waiting."""
        with self._lock:
            self._waiting.setdefault(Path(path), []).extend(rows)
            return self._flush()

    def flush(self) -> int:
        with self._lock:
            return self._flush()

    def _flush(self) -> int:
        for path in list(self._waiting):
            rows = self._waiting[path]
            try:
                _append(path, rows)
            except OSError as exc:   # PermissionError while Excel has it open, a full disk...
                if not self.last_error:
                    LOG.warning("Report %s could not be written (%s: %s); %d rows wait and are added "
                                "once it can be written - is it open in Excel?",
                                path, type(exc).__name__, exc, len(rows))
                self.last_error = f"{path.name}: {type(exc).__name__}"
                continue
            if self.last_error:
                LOG.info("Report %s written; the %d rows that were waiting are in", path, len(rows))
            del self._waiting[path]
        waiting = sum(len(rows) for rows in self._waiting.values())
        if not waiting:
            self.last_error = ""
        return waiting

    def dump_waiting(self) -> None:
        """Put rows that never reached their file into the app log (on exit)."""
        with self._lock:
            for path, rows in self._waiting.items():
                LOG.error("Report %s was never writable; its %d missing rows follow", path, len(rows))
                for row in rows:
                    LOG.error("  report row: %s", ",".join(str(v) for v in row))


# ---------- search ----------

@dataclass
class ReportHit:
    row: dict
    base: Path                       # the output folder the paths are relative to
    report: Path = field(default=None)

    def value(self, column) -> str:
        return self.row.get(column, "") or ""

    def path(self, column):
        text = self.value(column)
        return self.base / text if text else None

    @property
    def image(self):
        return self.path("Crop image")

    @property
    def full_image(self):
        return self.path("Full image")

    @property
    def folder(self):
        target = self.image or self.full_image
        return target.parent if target is not None else None


@dataclass
class SearchResult:
    hits: list
    truncated: bool = False
    unreadable: list = field(default_factory=list)   # report files that could not be read


def report_files(output_dir) -> list:
    folder = report_folder(output_dir)
    if not folder.is_dir():
        return []
    return sorted(folder.glob(f"{FILE_PREFIX}*.csv"), key=lambda p: p.name, reverse=True)


def search(output_dir, text: str, limit: int = SEARCH_LIMIT) -> SearchResult:
    """Rows whose SN, panel code or capture name contains `text` (any case),
    newest first. An empty `text` lists the newest rows."""
    needle = text.strip().casefold()
    base = Path(output_dir)
    result = SearchResult([])
    for path in report_files(output_dir):
        try:
            with open(path, encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
        except (OSError, csv.Error, UnicodeDecodeError) as exc:
            LOG.warning("Report %s could not be read: %s", path, exc)
            result.unreadable.append(path)
            continue
        for row in _newest_capture_first(rows):
            row = {key: _uncell(value or "") for key, value in row.items() if key is not None}
            haystack = " ".join((row.get("SN", ""), row.get("Panel", ""), row.get("Capture", ""))).casefold()
            if needle and needle not in haystack:
                continue
            if len(result.hits) >= limit:
                result.truncated = True
                return result
            result.hits.append(ReportHit(row, base, path))
    return result


def _newest_capture_first(rows):
    """The newest capture first, but each capture's boards still 1, 2, 3..."""
    blocks = []
    for row in rows:
        key = (row.get("Date"), row.get("Time"), row.get("Capture"), row.get("Attempt"))
        if blocks and blocks[-1][0] == key:
            blocks[-1][1].append(row)
        else:
            blocks.append((key, [row]))
    return [row for _, block in reversed(blocks) for row in block]
