"""Which SNs were captured before, for the "SN already captured before" alert.

Read once from every capture report in the output folder
({output_dir}/_reports/captures_*.csv), on a thread of its own because there may
be months of them, possibly on a network drive; after that each saved capture is
added as it is made. The reports are the record: deleting a board's pictures does
not make its SN new again.
"""
import csv
import threading
import time

import app_log
import capture_report

RETRY_SECONDS = 20.0        # a report that cannot be read (locked by another program) is tried again
WAIT_SECONDS = 15.0         # captures wait this long at most for the reports to be read

LOG = app_log.get("sn-history")


class SnHistory:
    def __init__(self, output_dir):
        self.output_dir = output_dir
        self._lock = threading.Lock()
        self._seen = {}                 # SN -> ("2026-12-24 15:12:03", capture name)
        self._closed = threading.Event()
        self._loaded = threading.Event()
        self._started = time.monotonic()
        threading.Thread(target=self._load, name="sn-history", daemon=True).start()

    @property
    def ready(self) -> bool:
        """The reports were read (or take too long to wait for)."""
        return self._loaded.is_set() or time.monotonic() - self._started > WAIT_SECONDS

    def _load(self):
        try:
            files = capture_report.report_files(self.output_dir)
        except OSError as exc:
            LOG.warning("The capture reports could not be listed, no SN captured before is known: %s", exc)
            files = []
        waiting = self._read(files)
        LOG.info("%d SNs captured before, from %d reports in %s", len(self._seen), len(files) - len(waiting),
                 self.output_dir)
        self._loaded.set()
        if waiting:
            LOG.warning("Reports not read yet for the duplicate check, trying again: %s",
                        ", ".join(p.name for p in waiting))
        while waiting and not self._closed.wait(RETRY_SECONDS):
            waiting = self._read(waiting)

    def _read(self, files) -> list:
        """Take in the SNs of `files`; returns the ones that could not be read."""
        failed = []
        for path in files:
            if self._closed.is_set():
                break
            try:
                rows = capture_report.read_rows(path)
            except (OSError, csv.Error, UnicodeDecodeError):
                failed.append(path)
                continue
            for row in rows:
                if row.get("SN"):
                    self._note(row["SN"], f"{row.get('Date', '')} {row.get('Time', '')}".strip(),
                               row.get("Capture", ""))
        return failed

    def _note(self, sn, when, title):
        with self._lock:
            if sn not in self._seen or when >= self._seen[sn][0]:
                self._seen[sn] = (when, title)

    def add(self, sns, title, when):
        """A capture was saved at `when` (datetime)."""
        for sn in sns:
            if sn:
                self._note(sn, f"{when:%Y-%m-%d %H:%M:%S}", title)

    def find(self, sn):
        """When and in which capture `sn` was saved last ("2026-12-24 15:12:03, PANEL-7"), or None: never.
        A batch is only named after its first SN, so its name says nothing more and is left out."""
        with self._lock:
            found = self._seen.get(sn)
        if found is None:
            return None
        when, title = found
        return ", ".join(part for part in (when, "" if title.startswith("BATCH_") else title) if part) or "date not known"

    def close(self):
        """Stop reading: the window closes, or another output folder is used."""
        self._closed.set()
