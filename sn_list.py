"""The list of SNs a product run is allowed to contain, imported from Excel.

The operator imports an .xlsx (or .csv / .txt) with the SNs in one column.
The column is found automatically: the one where the most cells match the
product's SN rule, on whichever sheet has it. Header rows and other columns
are ignored.

Excel quirks handled on import:
  * a number cell 12349524 (or 12349524.0) becomes the text "12349524"
  * SNs that Excel turned into numbers lose their leading zeros
    (01234567 -> 1234567); when padding the number back with zeros makes it
    match the SN rule, it is padded back, and the import summary says so
  * ="01234567" (the CSV trick to keep zeros) is unwrapped
  * spaces round the value are dropped; repeated SNs are counted once

One active list per product profile, stored in sn_lists/<profile>.json next
to the app (per machine, not tracked by git). The list also remembers which
of its SNs were captured, for the "120 / 500 captured" progress and the
missing list.
"""
import csv
import io
import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import app_log
from app_paths import app_dir
from capture_session import sanitize_sn

SN_LISTS_DIR = app_dir() / "sn_lists"
FILE_TYPES = (".xlsx", ".xlsm", ".csv", ".txt")
MAX_ROWS = 500_000
MAX_PAD = 2          # zeros that may have been lost in front of a number (more would match row numbers)

LOG = app_log.get("snlist")


class SnListError(Exception):
    """The file could not be used as an SN list; the message says why."""


def list_path(profile_name: str) -> Path:
    return SN_LISTS_DIR / f"{sanitize_sn(profile_name)}.json"


def key(sn: str) -> str:
    """SNs are compared without surrounding spaces and ignoring case."""
    return sn.strip().upper()


# ---------- reading a file ----------

@dataclass
class ImportResult:
    sns: list
    where: str = ""                                   # "sheet 'Lot', column B"
    duplicates: int = 0
    padded: list = field(default_factory=list)        # (as in the file, padded)
    not_matching: list = field(default_factory=list)  # cells in the SN column left out
    header_rows: int = 0

    def summary(self) -> str:
        lines = [f"{len(self.sns)} SNs found in {self.where}."]
        if self.header_rows:
            lines.append(f"{self.header_rows} heading row{'s' if self.header_rows != 1 else ''} above them skipped.")
        if self.duplicates:
            lines.append(f"{self.duplicates} repeated SN{'s' if self.duplicates != 1 else ''} counted once.")
        if self.padded:
            was, now = self.padded[0]
            lines.append(f"{len(self.padded)} number{'s' if len(self.padded) != 1 else ''} had lost leading zeros "
                         f"in Excel and {'were' if len(self.padded) != 1 else 'was'} padded back "
                         f"(e.g. {was} -> {now}). Format the SN column as Text in Excel to avoid this.")
        if self.not_matching:
            examples = ", ".join(repr(t) for t in self.not_matching[:3])
            lines.append(f"{len(self.not_matching)} cell{'s' if len(self.not_matching) != 1 else ''} in that column "
                         f"{'do' if len(self.not_matching) != 1 else 'does'} not match the SN rule and "
                         f"{'were' if len(self.not_matching) != 1 else 'was'} left out: {examples}"
                         + (" ..." if len(self.not_matching) > 3 else ""))
        return "\n".join(lines)


def _text(value) -> str:
    """A cell as text: Excel numbers without the '.0', the ="..." CSV wrapper removed."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    text = str(value).strip()
    if text.startswith('="') and text.endswith('"') and len(text) >= 3:
        text = text[2:-1].strip()
    return text


def _match(text, pattern):
    """The SN this cell holds, or None. Numbers that lost leading zeros are padded back."""
    if not text:
        return None, False
    if pattern is None or pattern.search(text):
        return text, False
    if text.isdigit():    # a number (or a CSV Excel saved) that lost its leading zeros
        for extra in range(1, MAX_PAD + 1):
            padded = text.zfill(len(text) + extra)
            if pattern.search(padded):
                return padded, True
    return None, False


def _column_name(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def _xlsx_sheets(path: Path):
    try:
        import openpyxl
    except ImportError as exc:   # pragma: no cover - it is in requirements.txt
        raise SnListError("Reading Excel files needs the 'openpyxl' package (pip install openpyxl).") from exc
    try:
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise SnListError(f"Could not open {path.name} as an Excel file: {exc}") from exc
    try:
        for sheet in book.worksheets:
            rows = []
            for row in sheet.iter_rows(values_only=True):
                rows.append(row)
                if len(rows) >= MAX_ROWS:
                    break
            yield f"sheet '{sheet.title}'", rows
    finally:
        book.close()


def _text_rows(path: Path):
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            content = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    sample = content[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        reader = csv.reader(io.StringIO(content), dialect)
    except csv.Error:      # one value per line
        reader = ([line] for line in content.splitlines())
    rows = []
    for row in reader:
        rows.append(row)
        if len(rows) >= MAX_ROWS:
            break
    return [("", rows)]


def read_sn_file(path, pattern) -> ImportResult:
    """Read the SNs from an Excel / CSV / text file; see the module docstring.

    `pattern` is the product's compiled SN rule (None = take every non-empty
    cell of the fullest column)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".xls":
        raise SnListError("Old .xls files cannot be read. In Excel use File > Save As > Excel Workbook (.xlsx).")
    if suffix not in FILE_TYPES:
        raise SnListError(f"{path.name}: use an Excel (.xlsx), .csv or .txt file.")
    if not path.is_file():
        raise SnListError(f"{path} does not exist.")
    try:
        sheets = list(_xlsx_sheets(path)) if suffix in (".xlsx", ".xlsm") else _text_rows(path)
    except OSError as exc:
        raise SnListError(f"Could not read {path.name}: {exc} (is it open and locked?)") from exc

    best = None     # ((exact, padded), sheet, column, cells)
    for sheet_name, rows in sheets:
        width = max((len(r) for r in rows), default=0)
        for column in range(width):
            cells = [_text(r[column] if column < len(r) else None) for r in rows]
            found = [_match(text, pattern) for text in cells]
            # SNs as written beat numbers that only match once zeros are put back
            score = (sum(1 for sn, padded in found if sn and not padded), sum(1 for sn, padded in found if padded))
            if any(score) and (best is None or score > best[0]):
                best = (score, sheet_name, column, cells)
    if best is None:
        rule = f" ({pattern.pattern})" if pattern is not None else ""
        raise SnListError(f"No column in {path.name} holds SNs that match this product's SN rule{rule}.\n"
                          "Check that the right product is selected and that the file has the SNs.")

    _, sheet_name, column, cells = best
    result = ImportResult([], (f"{sheet_name}, " if sheet_name else "") + f"column {_column_name(column)}")
    seen = set()
    started = False
    for text in cells:
        sn, was_padded = _match(text, pattern)
        if sn is None:
            if text:
                if started:
                    result.not_matching.append(text)
                else:
                    result.header_rows += 1
            continue
        started = True
        if was_padded:
            result.padded.append((text, sn))
        if key(sn) in seen:
            result.duplicates += 1
            continue
        seen.add(key(sn))
        result.sns.append(sn)
    return result


# ---------- the stored list ----------

@dataclass
class SnList:
    name: str                                   # what the operator imported, e.g. lot_7.xlsx
    sns: list
    source: str = ""                            # full path it was imported from
    imported_at: str = ""
    captured: dict = field(default_factory=dict)   # SN key -> first capture time

    def __post_init__(self):
        self._keys = {key(sn) for sn in self.sns}

    @classmethod
    def from_import(cls, path, result: ImportResult, when: datetime | None = None):
        when = when or datetime.now()
        return cls(Path(path).name, list(result.sns), str(path), when.strftime("%Y-%m-%d %H:%M:%S"))

    def contains(self, sn) -> bool:
        return bool(sn) and key(sn) in self._keys

    @property
    def total(self) -> int:
        return len(self.sns)

    @property
    def done(self) -> int:
        return len(self.captured)

    def missing(self) -> list:
        return [sn for sn in self.sns if key(sn) not in self.captured]

    def mark_captured(self, sns, when: datetime | None = None) -> list:
        """Record SNs of the list that were just saved; returns the ones new to the list's progress."""
        stamp = (when or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
        new = []
        for sn in sns:
            if self.contains(sn) and key(sn) not in self.captured:
                self.captured[key(sn)] = stamp
                new.append(sn)
        return new

    # ---- storage ----

    def to_dict(self) -> dict:
        return {"name": self.name, "source": self.source, "imported_at": self.imported_at,
                "sns": self.sns, "captured": self.captured}

    def save(self, path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_text(json.dumps(self.to_dict(), indent=1), encoding="utf-8")
        os.replace(tmp, path)

    @classmethod
    def load(cls, path):
        """The list stored at `path`, or None when there is none. A broken
        file is kept as .bak (and logged) rather than silently lost."""
        path = Path(path)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            sns = [str(s) for s in data["sns"]]
            captured = {str(k): str(v) for k, v in dict(data.get("captured") or {}).items()}
            return cls(str(data.get("name") or path.stem), sns, str(data.get("source") or ""),
                       str(data.get("imported_at") or ""), captured)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            backup = path.with_name(path.name + ".bak")
            try:
                os.replace(path, backup)
            except OSError:
                pass
            LOG.error("SN list %s is broken (%s); kept as %s", path, exc, backup.name)
            return None


def clear(profile_name: str) -> None:
    try:
        list_path(profile_name).unlink()
    except FileNotFoundError:
        pass
