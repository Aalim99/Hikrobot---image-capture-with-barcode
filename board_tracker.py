"""Keep track of the boards in view across scans.

One scan rarely reads every label - board 3 is read now, board 5 next time.
The tracker matches each scan's boards to the ones it already knows (by
position), so reads add up instead of flickering:

  * an SN counts once it has been read `stable_reads` times on that board
  * two different SNs both confirmed on one board is a conflict (misread or
    two labels) and blocks the capture until resolved
  * the operator can type an SN for a board (or the panel); that wins
  * a board not seen for `lost_after` seconds is forgotten - the item was
    taken away - together with anything typed for it
  * when no board in view has an SN read at all, but codes are read on the
    boards, the profile is the likely cause (wrong code type or pattern):
    the board says which code it read and that it is not an SN

scene() summarises the current state for the capture engine and the UI.
"""
from collections import Counter, deque
from dataclasses import dataclass, replace

import numpy as np

import board_geometry
import quality as quality_mod
from alerts import Problem
from board_layout import reading_order

QUALITY_SCANS = 3      # a board's image quality is the median of its last few scans


@dataclass(frozen=True)
class SceneBoard:
    number: int
    track_id: int
    sn: str | None
    source: str            # "read" | "manual" | "none" | "conflict"
    box: object = None
    center: tuple = (0.0, 0.0)
    candidates: tuple = ()
    in_list: bool | None = None    # SN in the product's SN list (None = no list, or no SN)
    issues: tuple = ()             # board_checks issue names, e.g. ("not_in_list", "blurred")
    quality: object = None         # quality.Quality (median of the last scans), or None
    ignored: tuple = ()            # alert kinds on this board set to Ignore (alerts.apply): recorded, not held
    rejected: tuple = ()           # (text, symbology) read on the board but not an SN for this profile

    @property
    def needs_operator(self) -> bool:
        """Something on this board holds the capture: shown red, offered for a click."""
        return bool(self.issues) or (self.source == "none" and "sn_not_read" not in self.ignored) or (
            self.source == "conflict" and "sn_conflict" not in self.ignored)


@dataclass(frozen=True)
class Scene:
    boards: tuple = ()
    panel: str | None = None
    panel_source: str = "none"     # "read" | "manual" | "none" | "off"
    problems: tuple = ()           # alerts.Problem: what holds the capture
    complete: bool = False
    key: tuple | None = None       # identity of what would be captured; None = nothing in view
    strategy: str = "codes"
    ignored: tuple = ()            # alerts.Problem set to Ignore: they hold nothing, but are recorded

    @property
    def empty(self) -> bool:
        return not self.boards


def with_buffer(scene: Scene, fraction: float) -> Scene:
    """The scene with every board box grown by the product's outline buffer.

    Applied once to what the operator sees, so the outline on screen, the
    click target, the labeled picture and the saved crop are the same box.
    The tracker and the learned geometry keep the boards' real edges."""
    if scene is None or fraction <= 0:
        return scene
    boards = tuple(replace(b, box=b.box.padded(fraction)) if b.box is not None else b for b in scene.boards)
    return replace(scene, boards=boards)


class _Track:
    def __init__(self, track_id, obs, now):
        self.id = track_id
        self.center = obs.center
        self.box = obs.box
        self.code_length = board_geometry.code_length(obs.sn_code) if obs.sn_code is not None else None
        self.votes = Counter()
        self.others = Counter()    # (text, symbology) of the board's codes that are not SN candidates
        self.manual = None
        self.last_seen = now
        self.qualities = deque(maxlen=QUALITY_SCANS)

    def tolerance(self):
        if self.box is not None:
            return 0.5 * min(self.box.size)
        return 0.8 * (self.code_length or 50.0)


class BoardTracker:
    def __init__(self, stable_reads: int = 2, lost_after: float = 1.5):
        self.stable_reads = max(1, stable_reads)
        self.lost_after = lost_after
        self.reset()

    def reset(self):
        self._tracks = {}
        self._next_id = 1
        self._panel_votes = Counter()
        self._panel_manual = None
        self._panel_last_seen = None
        self.strategy = "codes"

    # ---------- feeding ----------

    def update(self, now: float, scan):
        self.strategy = scan.strategy
        for tid in [t.id for t in self._tracks.values() if now - t.last_seen > self.lost_after]:
            del self._tracks[tid]

        # greedy nearest matching, closest pairs first
        pairs = []
        for i, obs in enumerate(scan.boards):
            for track in self._tracks.values():
                d = float(np.hypot(obs.center[0] - track.center[0], obs.center[1] - track.center[1]))
                if d <= track.tolerance():
                    pairs.append((d, i, track.id))
        used_obs, used_tracks = set(), set()
        for _, i, tid in sorted(pairs):
            if i in used_obs or tid in used_tracks:
                continue
            used_obs.add(i)
            used_tracks.add(tid)
            self._refresh(self._tracks[tid], scan.boards[i], now)
        for i, obs in enumerate(scan.boards):
            if i not in used_obs:
                track = _Track(self._next_id, obs, now)
                self._next_id += 1
                self._tracks[track.id] = track
                self._refresh(track, obs, now)

        if scan.panel is not None:
            self._panel_votes[scan.panel.text] += 1
            self._panel_last_seen = now
        elif self._panel_last_seen is not None and now - self._panel_last_seen > self.lost_after:
            self._panel_votes.clear()
            self._panel_last_seen = None
        if not self._tracks:
            self._panel_manual = None

    def _refresh(self, track, obs, now):
        track.center = obs.center
        if obs.box is not None:
            track.box = obs.box
        if obs.sn_code is not None:
            track.code_length = board_geometry.code_length(obs.sn_code)
        sn_texts = obs.sn_candidates or ((obs.sn,) if obs.sn else ())
        for text in sn_texts:
            track.votes[text] += 1
        for key in dict.fromkeys((d.text, d.symbology) for d in obs.codes if d.text not in sn_texts):
            track.others[key] += 1
        if obs.quality is not None:
            track.qualities.append(obs.quality)
        track.last_seen = now

    # ---------- operator input ----------

    def set_manual(self, track_id: int, sn: str | None):
        if track_id in self._tracks:
            self._tracks[track_id].manual = (sn or "").strip() or None

    def set_panel_manual(self, text: str | None):
        self._panel_manual = (text or "").strip() or None

    def track_at(self, point):
        """The board under `point` (frame pixels), or None."""
        best, best_d = None, None
        for track in self._tracks.values():
            if track.box is not None and track.box.contains(point):
                return track.id
            d = float(np.hypot(point[0] - track.center[0], point[1] - track.center[1]))
            if d <= track.tolerance() and (best_d is None or d < best_d):
                best, best_d = track.id, d
        return best

    # ---------- summary ----------

    def _resolve(self, track):
        if track.manual:
            return track.manual, "manual", ()
        confirmed = [sn for sn, n in track.votes.most_common() if n >= self.stable_reads]
        if len(confirmed) == 1:
            return confirmed[0], "read", ()
        if len(confirmed) > 1:
            return None, "conflict", tuple(confirmed)
        return None, "none", ()

    def panel(self):
        if self._panel_manual:
            return self._panel_manual, "manual"
        confirmed = [t for t, n in self._panel_votes.most_common() if n >= self.stable_reads]
        if confirmed:
            return confirmed[0], "read"
        return None, "none"

    def _rejected(self, track):
        """The codes read steadily on the board that the profile does not take as its SN (at most 2)."""
        return tuple(key for key, n in track.others.most_common(2) if n >= self.stable_reads)

    def scene(self, panel_required: bool = False, expected_boards: int = 0, sn_rule: str = "") -> Scene:
        """`sn_rule` describes the profile's SN (e.g. "2D code, pattern ^\\d{8}$") for the
        message on a board whose codes were read but none of them is an SN."""
        ordered = reading_order(list(self._tracks.values()))
        # an SN read on any board means the profile fits what is in view: a board without
        # one just has its SN label unread, whatever else was read on it
        profile_reads = any(track.votes for track in ordered)
        boards = []
        for number, track in enumerate(ordered, start=1):
            sn, source, candidates = self._resolve(track)
            rejected = self._rejected(track) if source == "none" and not profile_reads else ()
            boards.append(SceneBoard(number, track.id, sn, source, track.box, track.center, candidates,
                                     quality=quality_mod.combine(track.qualities), rejected=rejected))

        panel, panel_source = self.panel() if panel_required else (None, "off")
        problems = []
        for board in boards:
            if board.source == "none" and board.rejected:
                read = " / ".join(f"{text} ({symbology})" for text, symbology in board.rejected)
                rule = f" ({sn_rule})" if sn_rule else ""
                what = "it is not an SN" if len(board.rejected) == 1 else "none of them is an SN"
                problems.append(Problem("sn_not_read", f"Board {board.number}: read {read}, but {what} for this "
                                                       f"product{rule} - fix the SN type or pattern in Profiles, "
                                                       f"or click to enter", board.number))
            elif board.source == "none":
                problems.append(Problem("sn_not_read", f"Board {board.number}: SN not read - click it to enter",
                                        board.number))
            elif board.source == "conflict":
                problems.append(Problem("sn_conflict", f"Board {board.number}: two different SNs read "
                                                       f"({' / '.join(board.candidates)})", board.number))
        sns = [b.sn for b in boards if b.sn]
        for dup in sorted({sn for sn in sns if sns.count(sn) > 1}):
            problems.append(Problem("sn_duplicate", f"SN {dup} appears on more than one board"))
        if boards and panel_required and not panel:
            problems.append(Problem("panel_not_read", "Panel barcode not read - click 'Enter panel code'"))
        if boards and expected_boards and len(boards) != expected_boards:
            problems.append(Problem("board_count", f"Expected {expected_boards} boards, found {len(boards)}"))

        complete = bool(boards) and not problems
        key = None
        if boards:
            key = (panel or "", tuple(b.sn or f"?{b.number}" for b in boards))
        return Scene(tuple(boards), panel, panel_source, tuple(problems), complete, key, self.strategy)
