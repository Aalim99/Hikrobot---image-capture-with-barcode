"""Settings -> Alerts: every kind of problem, and what the operator chose to
do about each one (hold + alert, hold silently, or ignore)."""
import pytest

import alerts
import board_checks
from alerts import ALERT, HOLD, IGNORE, Problem
from board_geometry import BoardBox
from board_layout import BoardObs, PanelScan
from board_tracker import BoardTracker, Scene, SceneBoard
from capture_engine import CaptureEngine
from quality import Quality
from sn_list import SnList

REF = {"sharpness": 20.0, "brightness": 100.0, "clipped": 0.05, "samples": 10, "history": [], "focus": 2}


def tracker_scene(boards, panel_required=False, expected=0, reads=2):
    """The tracker's scene of `boards` = [(x, sn or None or (sn, other sn)), ...] read `reads` times."""
    tracker = BoardTracker(stable_reads=2)
    for t in range(reads):
        obs = []
        for x, sn in boards:
            texts = sn if isinstance(sn, tuple) else ((sn,) if sn else ())
            obs.append(BoardObs(center=(x, 300), box=BoardBox((x, 300), (200, 400), 0),
                                sn=texts[0] if texts else None, sn_candidates=texts))
            if len(texts) > 1:      # a second, different SN read on the same board
                tracker.update(t * 0.1, PanelScan(boards=obs))
                obs[-1] = BoardObs(center=(x, 300), box=BoardBox((x, 300), (200, 400), 0),
                                   sn=texts[1], sn_candidates=(texts[1],))
        tracker.update(t * 0.1 + 0.05, PanelScan(boards=obs))
    return tracker.scene(panel_required, expected)


def every_problem_the_app_raises():
    """One scene for each situation the app holds a capture for."""
    scenes = [
        tracker_scene([(100, "A1"), (400, None)]),                          # SN not read
        tracker_scene([(100, ("A1", "B9"))], reads=2),                       # two SNs on one board
        tracker_scene([(100, "A1"), (400, "A1")]),                           # same SN twice
        tracker_scene([(100, "A1")], panel_required=True),                   # no panel code
        tracker_scene([(100, "A1")], expected=2),                            # wrong count
    ]
    listed = board_checks.apply(tracker_scene([(100, "A1")]), SnList("lot", ["Z9"]))   # not in the list
    scenes.append(listed)
    scenes.append(board_checks.apply(tracker_scene([(100, "A1")]), captured={"A1": "2026-12-01 08:00:00"}.get))
    scenes.append(board_checks.bottom_check(tracker_scene([(100, "A1")]), "Bottom camera not ready: unplugged"))
    for q in (Quality(2.0, 100.0, 0.05), Quality(20.0, 10.0, 0.0), Quality(20.0, 200.0, 0.05),
              Quality(20.0, 100.0, 0.6)):                                    # blurred, dark, bright, burnt out
        board = SceneBoard(1, 1, "A1", "read", quality=q)
        scenes.append(board_checks.apply(Scene((board,), complete=True, key=("", ("A1",))), None, REF, True))
    return [p for scene in scenes for p in scene.problems]


# ---------- the list of alerts ----------

def test_every_problem_the_app_raises_is_in_the_list_and_every_entry_is_used():
    raised = every_problem_the_app_raises()
    assert all(isinstance(p, Problem) for p in raised)
    assert {p.kind for p in raised} == {kind.key for kind in alerts.KINDS}


def test_the_list_is_complete_and_readable():
    keys = [kind.key for kind in alerts.KINDS]
    assert len(keys) == len(set(keys))
    assert all(kind.label and kind.group and "Ignore" in kind.explains for kind in alerts.KINDS)
    assert set(alerts.IMAGE_KINDS) == set(board_checks.IMAGE_ISSUES)


def test_a_problem_is_its_message_and_knows_its_kind():
    problem = Problem("blurred", "Board 2: image blurred", 2)
    assert problem == "Board 2: image blurred" and problem.startswith("Board 2:")
    assert (problem.kind, problem.board) == ("blurred", 2)
    assert " | ".join([problem, Problem("board_count", "Expected 6 boards, found 5")]).count("|") == 1
    with pytest.raises(ValueError):
        Problem("made_up", "an alert nobody can switch")


# ---------- choosing ----------

def test_every_kind_is_hold_and_alert_until_chosen():
    assert alerts.modes_from({}) == {kind.key: ALERT for kind in alerts.KINDS}
    modes = alerts.modes_from({"alert_modes": {"blurred": IGNORE, "too_dark": HOLD, "board_count": "nonsense"}})
    assert (modes["blurred"], modes["too_dark"], modes["board_count"], modes["sn_not_read"]) == (
        IGNORE, HOLD, ALERT, ALERT)


def test_the_old_image_quality_switch_carries_over():
    modes = alerts.modes_from({"quality_check": False})
    assert {modes[k] for k in alerts.IMAGE_KINDS} == {IGNORE} and modes["sn_not_read"] == ALERT
    chosen = alerts.modes_from({"quality_check": False, "alert_modes": {"blurred": ALERT}})
    assert chosen["blurred"] == ALERT and chosen["too_dark"] == IGNORE    # what was chosen since wins


def blurred_and_unread():
    boards = (SceneBoard(1, 1, "A1", "read", issues=("blurred",)), SceneBoard(2, 2, None, "none"))
    problems = (Problem("blurred", "Board 1: image blurred", 1), Problem("sn_not_read", "Board 2: SN not read", 2))
    return Scene(boards, problems=problems, key=("", ("A1", "?2")))


def test_ignored_problems_hold_nothing_but_are_kept():
    scene = alerts.apply(blurred_and_unread(), {"blurred": IGNORE, "sn_not_read": IGNORE})
    assert scene.complete and scene.problems == ()
    assert [p.kind for p in scene.ignored] == ["blurred", "sn_not_read"]
    one, two = scene.boards
    assert (one.issues, one.ignored, one.needs_operator) == ((), ("blurred",), False)
    assert (two.ignored, two.needs_operator) == (("sn_not_read",), False)
    assert board_checks.quality_text(one) == "blurred"         # still written to the report


def test_only_the_ignored_ones_are_taken_out():
    scene = alerts.apply(blurred_and_unread(), {"blurred": IGNORE})
    assert not scene.complete and [p.kind for p in scene.problems] == ["sn_not_read"]
    assert scene.boards[1].needs_operator and not scene.boards[0].needs_operator


def test_held_silently_still_holds_but_raises_no_alert():
    modes = {"blurred": HOLD}
    scene = alerts.apply(blurred_and_unread(), modes)
    assert not scene.complete and len(scene.problems) == 2 and scene.boards[0].needs_operator
    assert [p.kind for p in alerts.alerting(scene.problems, modes)] == ["sn_not_read"]
    assert alerts.apply(blurred_and_unread(), {}) == blurred_and_unread()


# ---------- the capture with an ignored gap ----------

def gap_and_filled():
    """Board 2 unread (set to Ignore) at first; the same boards with board 2 read a moment later."""
    gap = alerts.apply(blurred_and_unread(), {"blurred": IGNORE, "sn_not_read": IGNORE})
    filled = Scene((SceneBoard(1, 1, "A1", "read"), SceneBoard(2, 2, "A2", "read")), complete=True,
                   key=("", ("A1", "A2")))
    return gap, filled


def test_an_sn_read_after_the_capture_is_the_same_boards_not_a_new_capture():
    engine = CaptureEngine(capture_delay=0.5, lost_reset=1.0)
    gap, filled = gap_and_filled()
    engine.observe(0.0, gap, True)
    assert engine.tick(0.0).status.kind == "countdown"
    engine.observe(0.6, gap, True)
    assert engine.tick(0.6).capture is not None
    engine.report_saved("BATCH_A1", 1, 0.6)
    for t in (3.7, 4.0, 4.6, 5.0):          # board 2's SN is read now; still the same boards
        engine.observe(t, filled, True)
        tick = engine.tick(t)
        assert (tick.status.kind, tick.capture) == ("already", None)


def test_a_countdown_that_settles_back_on_the_captured_boards_stops():
    engine = CaptureEngine(capture_delay=0.5, lost_reset=1.0)
    gap, filled = gap_and_filled()
    engine.observe(0.0, gap, True)
    engine.tick(0.0)
    engine.observe(0.6, gap, True)
    assert engine.tick(0.6).capture is not None
    engine.report_saved("BATCH_A1", 1, 0.6)
    misread = Scene((SceneBoard(1, 1, "X1", "read"), SceneBoard(2, 2, "A2", "read")), complete=True,
                    key=("", ("X1", "A2")))
    engine.observe(3.7, misread, True)       # board 1 misread for a moment: looks like new boards
    assert engine.tick(3.7).status.kind == "countdown"
    for t in (3.8, 4.0, 4.5):                # then read right again, with board 2's SN now read too
        engine.observe(t, filled, True)
        tick = engine.tick(t)
        assert (tick.status.kind, tick.capture) == ("already", None)


def test_other_boards_after_an_ignored_gap_are_captured():
    engine = CaptureEngine(capture_delay=0.5, lost_reset=1.0)
    gap, _ = gap_and_filled()
    engine.observe(0.0, gap, True)
    engine.tick(0.0)
    engine.observe(0.6, gap, True)
    assert engine.tick(0.6).capture is not None
    engine.report_saved("BATCH_A1", 1, 0.6)
    other = Scene((SceneBoard(1, 1, "B1", "read"), SceneBoard(2, 2, "A2", "read")), complete=True,
                  key=("", ("B1", "A2")))        # board 1 was read before: a different SN is other boards
    engine.observe(3.7, other, True)
    assert engine.tick(3.7).status.kind == "countdown"


def test_the_bottom_camera_holds_boards_in_view_only_and_ignore_lets_them_go():
    ready = tracker_scene([(100, "A1")])
    assert ready.complete
    assert board_checks.bottom_check(ready, None) is ready
    assert board_checks.bottom_check(Scene(), "Bottom camera not ready: unplugged").problems == ()
    held = board_checks.bottom_check(ready, "Bottom camera not ready: unplugged")
    assert not held.complete and held.problems == ("Bottom camera not ready: unplugged",)
    assert held.problems[0].kind == "bottom_not_ready" and held.problems[0].board is None
    ignored = alerts.apply(held, {"bottom_not_ready": alerts.IGNORE})
    assert ignored.complete and ignored.ignored == held.problems
