from board_tracker import Scene, SceneBoard
from capture_engine import FLASH_SECONDS, SHOT_GIVE_UP_SECONDS, CaptureEngine


def make(delay=2.0, lost=1.5, alert=2.0):
    return CaptureEngine(capture_delay=delay, lost_reset=lost, alert_delay=alert)


def key(*sns, panel=""):
    return (panel, tuple(sns))


def scene_of(*sns, panel=None, unread=0):
    """A scene with one board per SN (plus `unread` boards whose SN is missing)."""
    boards = [SceneBoard(i + 1, i + 1, sn, "read") for i, sn in enumerate(sns)]
    boards += [SceneBoard(len(boards) + j + 1, 100 + j, None, "none") for j in range(unread)]
    problems = tuple(f"Board {b.number}: SN not read - click it to enter" for b in boards if b.sn is None)
    k = (panel or "", tuple(b.sn or f"?{b.number}" for b in boards)) if boards else None
    return Scene(tuple(boards), panel, "read" if panel else "off", problems, bool(boards) and not problems, k)


def sn_of(scene):
    return scene.boards[0].sn if scene is not None and scene.boards else None


def see(engine, now, sn, raw=True, unreadable=False):
    """sn: the board's SN; None + raw = a board in view whose SN is not read; None, not raw = nothing."""
    if sn is not None:
        scene = scene_of(sn)
    elif raw:
        scene = scene_of(unread=1)
    else:
        scene = Scene()
    engine.observe(now, scene, raw_detected=raw, unreadable=unreadable)


def watch(engine, now, sn):
    """One scanner cycle with the barcode still in view, then a tick."""
    see(engine, now, sn)
    return engine.tick(now)


def test_idle_engine_is_watching():
    engine = make()
    assert engine.tick(0.0).status.kind == "watching"


def test_new_barcode_counts_down_then_captures_once():
    engine = make(delay=2.0)
    first = watch(engine, 0.0, "SN1")
    assert first.status.kind == "countdown" and sn_of(first.status.scene) == "SN1"
    assert first.capture is None

    mid = watch(engine, 1.0, "SN1")
    assert mid.status.kind == "countdown"
    assert mid.status.remaining == 1.0 and mid.status.fraction == 0.5

    done = watch(engine, 2.0, "SN1")
    assert sn_of(done.capture) == "SN1"
    engine.report_saved("SN1", 1, now=2.0)

    # the item is still there: must NOT capture again
    see(engine, 2.1, "SN1")
    engine.tick(2.1)
    after = engine.tick(2.0 + FLASH_SECONDS + 0.1)
    assert after.capture is None and after.status.kind == "already"
    assert engine.tick(30.0).capture is None


def test_same_barcode_recaptures_only_after_it_left_view():
    engine = make(delay=1.0, lost=1.5)
    see(engine, 0.0, "SN1")
    engine.tick(0.0)
    assert sn_of(engine.tick(1.0).capture) == "SN1"

    # leaves view, but not long enough yet
    see(engine, 1.5, None, raw=False)
    see(engine, 2.0, "SN1")
    assert engine.tick(2.0).capture is None

    # truly gone for >= lost_reset seconds
    see(engine, 2.1, None, raw=False)
    see(engine, 3.7, None, raw=False)
    see(engine, 3.8, "SN1")
    assert engine.tick(3.8).status.kind == "countdown"
    assert sn_of(engine.tick(4.8).capture) == "SN1"


def test_different_barcode_mid_countdown_restarts_for_the_new_one():
    engine = make(delay=2.0)
    watch(engine, 0.0, "A")
    watch(engine, 1.0, "A")
    status = watch(engine, 1.5, "B").status
    assert sn_of(status.scene) == "B" and status.remaining == 2.0

    assert watch(engine, 3.0, "B").capture is None
    assert sn_of(watch(engine, 3.5, "B").capture) == "B"


def test_stop_cancels_a_countdown_and_nothing_is_captured_while_stopped():
    engine = make(delay=2.0)
    watch(engine, 0.0, "SN1")

    engine.stop()
    stopped = watch(engine, 5.0, "SN1")
    assert stopped.status.kind == "stopped" and stopped.capture is None

    # a board still in view is captured fresh once started again
    engine.start()
    assert watch(engine, 6.0, "SN1").status.kind == "countdown"
    assert watch(engine, 7.0, "SN1").capture is None
    assert sn_of(watch(engine, 8.0, "SN1").capture) == "SN1"


def test_barcode_captured_before_stop_does_not_refire_on_start():
    engine = make(delay=1.0)
    see(engine, 0.0, "SN1")
    engine.tick(0.0)
    assert sn_of(engine.tick(1.0).capture) == "SN1"

    engine.stop()
    engine.start()
    see(engine, 2.0, "SN1")
    assert engine.tick(2.0).capture is None


def test_new_barcode_placed_while_stopped_captures_on_start():
    engine = make(delay=1.0)
    engine.stop()
    see(engine, 0.0, "NEW")
    assert engine.tick(0.0).capture is None
    engine.start()
    assert engine.tick(0.1).status.kind == "countdown"
    assert sn_of(engine.tick(1.2).capture) == "NEW"


def test_pause_blocks_capture_and_cancels_countdown():
    engine = make(delay=1.0)
    see(engine, 0.0, "SN1")
    engine.tick(0.0)

    engine.set_paused(True)
    assert engine.tick(5.0).status.kind == "paused"
    assert engine.tick(5.0).capture is None

    engine.set_paused(False)
    see(engine, 6.0, "SN1")
    assert engine.tick(6.0).status.kind == "countdown"


def test_blocked_camera_prevents_and_cancels_capture():
    engine = make(delay=2.0)
    see(engine, 0.0, "SN1")

    blocked = engine.tick(0.0, blocked="camera offline")
    assert blocked.status.kind == "blocked" and blocked.status.detail == "camera offline"
    assert blocked.capture is None

    engine.tick(0.5)  # camera back: countdown starts
    cancelled = engine.tick(1.0, blocked="camera offline")
    assert cancelled.status.kind == "blocked"
    assert engine.tick(10.0, blocked="camera offline").capture is None


def test_manual_capture_marks_barcode_so_it_does_not_double_fire():
    engine = make(delay=1.0)
    engine.begin_capture(key("MANUAL1"), now=0.0)
    see(engine, 0.1, "MANUAL1")
    assert engine.tick(0.1).capture is None


def test_saved_and_failed_flash_then_clear():
    engine = make()
    engine.report_saved("SN1", 2, now=10.0)
    engine.last_captured_key = key("SN1")
    saved = engine.tick(10.5).status
    assert saved.kind == "saved" and "attempt 2" in saved.detail
    assert engine.tick(10.0 + FLASH_SECONDS + 0.1).status.kind == "watching"

    engine.report_failed("disk full", now=20.0)
    failed = engine.tick(20.5).status
    assert failed.kind == "failed" and failed.detail == "disk full"


def test_unreadable_barcode_hint_only_when_nothing_decoded():
    engine = make()
    see(engine, 0.0, None, raw=False, unreadable=True)
    assert engine.tick(0.0).status.kind == "unreadable"

    see(engine, 0.1, None, raw=False, unreadable=False)
    assert engine.tick(0.1).status.kind == "watching"


def test_unstable_read_does_not_start_a_countdown():
    engine = make()
    see(engine, 0.0, None, raw=True)  # a board in view, its SN not confirmed yet
    assert engine.tick(0.0).status.kind == "reading"


def test_saving_state_lasts_until_the_result_is_reported():
    engine = make(delay=1.0)
    see(engine, 0.0, "SN1")
    engine.tick(0.0)
    fired = engine.tick(1.0)
    assert sn_of(fired.capture) == "SN1" and fired.status.kind == "saving"

    # slow disk: still saving, and never fires a second capture meanwhile
    see(engine, 1.5, "SN1")
    waiting = engine.tick(1.5)
    assert waiting.status.kind == "saving" and sn_of(waiting.status.scene) == "SN1" and waiting.capture is None

    engine.report_saved("SN1", 1, now=2.0)
    assert engine.tick(2.1).status.kind == "saved"


def test_failed_save_leaves_the_saving_state():
    engine = make(delay=1.0)
    engine.begin_capture(key("SN1"), now=0.0)
    assert engine.tick(0.1).status.kind == "saving"
    engine.report_failed("disk full", now=0.2)
    assert engine.tick(0.3).status.kind == "failed"


def test_after_a_failed_save_the_boards_say_not_saved_not_already_captured():
    engine = make(delay=1.0)
    see(engine, 0.0, "SN1")
    engine.tick(0.0)
    assert sn_of(engine.tick(1.0).capture) == "SN1"
    engine.report_failed("PermissionError: the output folder is read-only", now=1.2)
    flash = watch(engine, 1.5, "SN1")
    assert flash.status.kind == "failed" and flash.status.detail == "PermissionError: the output folder is read-only"
    later = watch(engine, 1.2 + FLASH_SECONDS * 2 + 1, "SN1")      # the flash is over, the boards still there
    assert later.status.kind == "failed" and later.capture is None
    assert later.status.detail.startswith("Not saved: PermissionError") and "Capture anyway" in later.status.detail


def test_a_failed_save_ends_once_capture_anyway_saves_or_the_boards_go():
    engine = make(delay=1.0)
    engine.begin_capture(key("SN1"), now=0.0)
    engine.report_failed("disk full", now=0.1)
    assert watch(engine, 10.0, "SN1").status.kind == "failed"
    assert sn_of(engine.force_capture(10.1)) == "SN1"           # the operator fixed it: Capture anyway
    engine.report_saved("SN1", 1, now=10.2)
    assert watch(engine, 10.2 + FLASH_SECONDS + 1, "SN1").status.kind == "already"

    engine.report_failed("disk full", now=20.0)
    see(engine, 30.0, None, raw=False)
    see(engine, 32.0, None, raw=False)                            # taken away for longer than lost_reset
    assert watch(engine, 32.1, "SN1").status.kind == "countdown"  # back again: a new attempt


def test_paused_status_shows_no_stale_barcode():
    engine = make()
    see(engine, 0.0, "SN1")
    engine.set_paused(True)
    assert sn_of(engine.tick(0.0).status.scene) is None


def test_barcode_leaving_during_the_countdown_cancels_the_capture():
    engine = make(delay=3.0, lost=1.0)
    assert watch(engine, 0.0, "SN1").status.kind == "countdown"

    see(engine, 0.5, None, raw=False)                     # gone ...
    assert engine.tick(0.5).status.kind == "countdown"    # ... but only briefly so far
    see(engine, 1.2, None, raw=False)
    cancelled = engine.tick(1.2)
    assert cancelled.status.kind == "watching" and cancelled.capture is None

    see(engine, 3.5, None, raw=False)                     # the original deadline passes: nothing fires
    assert engine.tick(3.5).capture is None


def test_a_brief_flicker_does_not_cancel_the_countdown():
    engine = make(delay=2.0, lost=1.5)
    watch(engine, 0.0, "SN1")
    see(engine, 0.4, None, raw=False)     # a hand passes over the label for a moment
    engine.tick(0.4)
    watch(engine, 0.8, "SN1")
    assert sn_of(watch(engine, 2.0, "SN1").capture) == "SN1"


def test_a_stale_scan_result_cannot_start_a_capture():
    engine = make(delay=1.0)
    see(engine, 0.0, "SN1")
    assert engine.tick(60.0).status.kind == "watching"    # scanner went quiet a minute ago


def test_reset_observation_forgets_the_last_reading():
    engine = make(delay=1.0)
    see(engine, 0.0, "SN1", unreadable=True)
    engine.reset_observation()
    assert engine.tick(0.0).status.kind == "watching"
    assert engine.scene.empty and not engine.unreadable


# ---------- several boards at once ----------

SIX = [f"1234952{i}" for i in range(6)]


def test_a_complete_panel_counts_down_then_captures_the_whole_scene():
    engine = make(delay=1.0)
    engine.observe(0.0, scene_of(*SIX, panel="P1"), raw_detected=True)
    assert engine.tick(0.0).status.kind == "countdown"
    engine.observe(1.0, scene_of(*SIX, panel="P1"), raw_detected=True)
    fired = engine.tick(1.0)
    assert fired.capture is not None
    assert [b.sn for b in fired.capture.boards] == SIX and fired.capture.panel == "P1"


def test_an_incomplete_scene_waits_then_raises_the_alert():
    engine = make(delay=1.0, alert=2.0)
    incomplete = scene_of(*SIX[:5], unread=1)
    engine.observe(0.0, incomplete, raw_detected=True)
    first = engine.tick(0.0)
    assert first.status.kind == "reading" and first.capture is None
    engine.observe(1.9, incomplete, raw_detected=True)
    assert engine.tick(1.9).status.kind == "reading"
    engine.observe(2.0, incomplete, raw_detected=True)
    alert = engine.tick(2.0).status
    assert alert.kind == "attention" and "SN not read" in alert.detail and len(alert.problems) == 1

    # operator fixes it: the alert clears and the countdown starts
    engine.observe(2.5, scene_of(*SIX), raw_detected=True)
    assert engine.tick(2.5).status.kind == "countdown"


def test_a_scene_turning_incomplete_cancels_the_countdown():
    engine = make(delay=2.0)
    engine.observe(0.0, scene_of(*SIX), raw_detected=True)
    engine.tick(0.0)
    engine.observe(1.0, scene_of(*SIX[:5], unread=1), raw_detected=True)
    assert engine.tick(1.0).status.kind == "reading"
    engine.observe(2.5, scene_of(*SIX[:5], unread=1), raw_detected=True)
    assert engine.tick(2.5).capture is None


def test_capture_anyway_takes_an_incomplete_scene_once():
    engine = make(delay=1.0)
    incomplete = scene_of(*SIX[:5], unread=1)
    engine.observe(0.0, incomplete, raw_detected=True)
    forced = engine.force_capture(0.1)
    assert forced is incomplete
    assert engine.tick(0.2).status.kind == "saving"
    assert engine.force_capture(0.3) is None          # still saving
    engine.report_saved("P", 1, 0.4)
    engine.observe(0.5, incomplete, raw_detected=True)
    assert engine.tick(5.0).capture is None


def test_capture_anyway_needs_something_in_view():
    engine = make()
    assert engine.force_capture(0.0) is None


def test_a_different_panel_after_a_capture_counts_down_again():
    engine = make(delay=1.0)
    engine.observe(0.0, scene_of(*SIX, panel="P1"), raw_detected=True)
    engine.tick(0.0)
    assert engine.tick(1.0).capture is not None
    engine.report_saved("P1", 1, 1.0)
    other = [f"5859952{i}" for i in range(6)]
    engine.observe(1.2, scene_of(*other, panel="P2"), raw_detected=True)
    assert engine.tick(1.2).status.kind == "countdown"


def test_boards_taken_away_can_be_recaptured_after_lost_reset_not_twice_that():
    """The tracker still remembers boards for a moment after they leave; the
    engine must count from the last real sighting, not from that memory."""
    engine = make(delay=0.5, lost=1.0)
    engine.observe(0.0, scene_of(*SIX), raw_detected=True)
    engine.tick(0.0)
    assert engine.tick(0.5).capture is not None
    engine.report_saved("B", 1, 0.5)
    # boards lifted at 0.6: nothing is seen, but the tracker keeps the scene until 1.6
    for t in (0.7, 1.0, 1.3, 1.6):
        engine.observe(t, scene_of(*SIX), raw_detected=False)
    engine.observe(1.7, Scene(), raw_detected=False)
    assert engine.last_captured_key is None, "1.1 s without a sighting must be enough with lost_reset=1.0"


# ---------- auto detect off: one capture for each CAPTURE press ----------

def manual(**kw):
    engine = make(**kw)
    engine.set_auto(False)
    return engine


def test_without_auto_detect_nothing_is_captured_until_capture_is_pressed():
    engine = manual()
    for now in (0.0, 1.0, 5.0, 30.0):
        tick = watch(engine, now, "SN1")
        assert tick.capture is None and tick.status.kind == "ready"
    assert not engine.wants_scans(30.0)
    engine.arm_shot(31.0)
    assert engine.wants_scans(31.0)


def test_capture_reads_the_boards_and_captures_at_once_without_a_countdown():
    engine = manual(delay=2.0)
    engine.arm_shot(0.0)
    assert engine.tick(0.0).status.kind == "looking"            # the earlier reading was forgotten
    tick = watch(engine, 0.3, "SN1")
    assert sn_of(tick.capture) == "SN1" and tick.status.kind == "saving"
    assert not engine.shot and watch(engine, 0.4, "SN1").capture is None     # one press, one capture
    engine.report_saved("SN1", 1, now=0.5)
    assert engine.tick(0.6).status.kind == "saved" and engine.wants_scans(0.6)
    assert engine.tick(0.6 + FLASH_SECONDS).status.kind == "ready"
    assert not engine.wants_scans(0.6 + FLASH_SECONDS)


def test_pressing_capture_again_captures_the_same_boards_again_as_a_new_attempt():
    engine = manual()
    engine.arm_shot(0.0)
    assert sn_of(watch(engine, 0.1, "SN1").capture) == "SN1"
    engine.report_saved("SN1", 1, now=0.2)
    engine.arm_shot(1.0)                       # the boards never left
    assert sn_of(watch(engine, 1.1, "SN1").capture) == "SN1"


def test_a_board_without_sn_holds_the_shot_with_the_alert_until_it_is_fixed():
    engine = manual(alert=2.0)
    engine.arm_shot(0.0)
    assert watch(engine, 0.2, None).status.kind == "reading"
    late = watch(engine, 2.5, None)
    assert late.status.kind == "attention" and late.capture is None and engine.shot
    engine.set_paused(True)                    # the operator clicks the board to type its SN
    assert engine.tick(3.0).status.kind == "paused" and engine.shot
    engine.set_paused(False)
    assert sn_of(watch(engine, 9.0, "SN1").capture) == "SN1"     # the shot did not give up meanwhile


def test_capture_anyway_ends_the_shot_too():
    engine = manual(alert=0.5)
    engine.arm_shot(0.0)
    see(engine, 1.0, None)
    assert engine.tick(1.6).status.kind == "attention"
    assert engine.force_capture(1.7) is not None and not engine.shot
    assert engine.tick(1.8).status.kind == "saving"


def test_a_capture_that_finds_nothing_gives_up_and_says_so():
    engine = manual()
    engine.arm_shot(0.0)
    see(engine, 1.0, None, raw=False)
    assert engine.tick(1.0).status.kind == "looking"
    tick = engine.tick(SHOT_GIVE_UP_SECONDS + 0.1)
    assert tick.status.kind == "nothing" and "no board found" in tick.status.detail and not engine.shot
    assert engine.tick(SHOT_GIVE_UP_SECONDS + 1.0).status.kind == "nothing"      # said for a while
    engine.arm_shot(10.0)
    see(engine, 10.5, None, raw=False, unreadable=True)
    assert engine.tick(10.5).status.kind == "unreadable"
    assert "too small or blurred" in engine.tick(10.0 + SHOT_GIVE_UP_SECONDS + 0.1).status.detail


def test_switching_auto_detect_back_on_captures_by_itself_again():
    engine = manual(delay=1.0)
    engine.arm_shot(0.0)
    engine.set_auto(True)
    assert not engine.shot and engine.wants_scans(0.0)
    assert watch(engine, 1.0, "SN1").status.kind == "countdown"
    assert sn_of(watch(engine, 2.0, "SN1").capture) == "SN1"


def test_a_recheck_changes_the_scene_but_not_how_fresh_the_scan_is():
    from dataclasses import replace
    engine = make(delay=2.0)
    engine.observe(0.0, scene_of(*SIX), raw_detected=True)
    engine.tick(0.0)
    held = replace(scene_of(*SIX), problems=("Bottom camera not ready: unplugged",), complete=False)
    engine.recheck(1.0, held)                                   # the bottom camera went: no new scan
    assert engine.scene is held and engine.tick(2.5).capture is None
    assert engine.last_seen_time == 0.0
    assert engine.tick(6.0).status.kind == "watching"          # still the scan of 0.0: stale by now

    engine.reset_observation()
    engine.recheck(7.0, scene_of(*SIX))                         # nothing to check again once forgotten
    assert engine.scene.empty
