"""The auto-capture state machine, free of any GUI code so it can be tested.

It works on a *scene* (board_tracker.Scene): every board in view with its
SN, plus the panel code. A single board is just a scene of one.

States:

  WATCHING   - waiting for a complete scene: every board has an SN, the panel
               code is there when the profile needs it, the board count is
               right. A complete, not-already-captured scene starts a COUNTDOWN.
  COUNTDOWN  - configurable delay before the shot, so the operator has time
               to finish positioning. A different scene mid-countdown restarts
               it; an incomplete one, or the items leaving, cancels it.

After a capture the scene is suppressed (won't retrigger) until the scan area
has been empty for `lost_reset` seconds. That is what lets the same boards be
captured again later as a new attempt_N for a genuine re-scan, without
spamming attempts while they just sit there. When the save failed, those
boards show "failed" (not "already") until they are taken away or saved
(Capture anyway).

A scene whose gaps are set to Ignore (an unread SN, a missing panel code;
see alerts.py) can be captured with them. An SN read a moment later fills
the gap but does not make it new boards: such a scene counts as captured
already (see _filled_in).

A scene that stays incomplete for `alert_delay` seconds turns into an
"attention" status, which the UI shows as the red alert banner.

With auto detect off (set_auto(False)) nothing happens by itself: the
status is "ready" until the operator presses CAPTURE (arm_shot). That shot
reads the boards and captures them as soon as they are complete, at once
(no countdown; the same boards are read and checked again). A shot
whose boards have problems holds with the alert, as above, until the
operator fixes them or presses Capture anyway; one that finds nothing at
all gives up after SHOT_GIVE_UP_SECONDS. Either way one shot is one capture.

Feed it with observe() whenever a scan finishes and call tick() on a timer.
"""
from collections import Counter
from dataclasses import dataclass

from board_tracker import Scene

WATCHING = "WATCHING"
COUNTDOWN = "COUNTDOWN"

FLASH_SECONDS = 2.5
SHOT_GIVE_UP_SECONDS = 5.0        # manual: a CAPTURE that finds no board at all ends after this
STALE_OBSERVATION_SECONDS = 5.0   # a scan result older than this is no longer trusted
EMPTY_SCENE = Scene()


def _filled_in(key, captured) -> bool:
    """`key` is the `captured` scene, or that scene with gaps filled in since
    (a panel code or SNs read after the capture): the same boards."""
    if key is None or captured is None:
        return False
    (panel, sns), (old_panel, old_sns) = key, captured
    return (len(sns) == len(old_sns) and old_panel in ("", panel)
            and all(old == new or old.startswith("?") for new, old in zip(sns, old_sns)))


@dataclass(frozen=True)
class Status:
    """What the UI should show right now. `kind` is one of:

    stopped, paused, countdown, saving, saved, failed, blocked, already,
    attention, reading, unreadable, watching; with auto detect off also
    ready (waiting for CAPTURE), looking (a CAPTURE finding the boards) and
    nothing (a CAPTURE that found no board).
    """
    kind: str
    scene: Scene = EMPTY_SCENE
    detail: str = ""
    remaining: float = 0.0       # seconds left in a countdown
    fraction: float = 0.0        # 0..1 progress through the countdown
    problems: tuple = ()


@dataclass(frozen=True)
class Tick:
    status: Status
    capture: Scene | None = None   # set on the one tick that should save


class CaptureEngine:
    def __init__(self, capture_delay: float = 1.5, lost_reset: float = 1.5, alert_delay: float = 2.0):
        self.capture_delay = capture_delay
        self.lost_reset = lost_reset
        self.alert_delay = alert_delay

        self.running = True    # operator armed the station (Start/Stop)
        self.paused = False    # a dialog / scan-area edit is in progress
        self.auto = True       # auto detect: capture by itself; off = only when CAPTURE is pressed
        self.shot = False      # auto detect off: CAPTURE was pressed and has not captured yet
        self._shot_started = 0.0

        self.state = WATCHING
        self.current_key = None
        self.countdown_end = 0.0
        self.last_captured_key = None
        self._any_order = False    # the picture was turned since: its boards may come in another order
        self.last_seen_time = None

        self.scene = EMPTY_SCENE
        self.unreadable = False    # a barcode is visible but cannot be decoded
        self._observed_at = None   # when the last scan result arrived
        self._problem_since = None

        self._saving = False       # a capture was requested and is not written yet
        self._flash_until = 0.0
        self._flash_ok = True
        self._flash_kind = "failed"   # what a flash that is not ok shows: failed, or nothing (manual)
        self._flash_text = ""
        self._failed = ""          # why the last capture was not saved ("" once one is saved)

    # ---------- inputs ----------

    def observe(self, now: float, scene: Scene, raw_detected: bool, unreadable: bool = False):
        """Record the tracker's scene after one scan of the scan area."""
        self.scene = scene
        self.unreadable = unreadable
        self._observed_at = now
        # count from the last real sighting, not from the tracker's memory of the
        # boards: otherwise taking them away would take twice `lost_reset`
        if raw_detected:
            self.last_seen_time = now
        elif (
            self.last_captured_key is not None
            and self.last_seen_time is not None
            and now - self.last_seen_time >= self.lost_reset
        ):
            self.last_captured_key = None
        self._note_problem(now)

    def recheck(self, now: float, scene: Scene):
        """The last scan's boards checked again because something outside the
        scan changed (the bottom camera went or came back): the scene changes,
        not when the boards were last seen or how fresh the scan is."""
        if self._observed_at is None:
            return   # forgotten (reset_observation): nothing to check again
        self.scene = scene
        self._note_problem(now)

    def _note_problem(self, now):
        if self.scene.empty or self.scene.complete:
            self._problem_since = None
        elif self._problem_since is None:
            self._problem_since = now

    def reset_observation(self):
        """Forget the last scan result. Call when the scan area changes or
        scanning was switched off, so an old reading cannot start a capture."""
        self.scene = EMPTY_SCENE
        self.unreadable = False
        self._observed_at = None
        self._problem_since = None

    def forget_order(self):
        """The top picture was turned: the same boards are now read in another
        order. The scene captured last stays captured whatever their order."""
        self._any_order = True

    @property
    def saving(self) -> bool:
        """A capture was requested and is not written yet."""
        return self._saving

    def _captured(self, key) -> bool:
        """`key` is the scene captured last (see _filled_in), or what is left of
        it while its boards are taken away one by one."""
        old = self.last_captured_key
        if _filled_in(key, old):
            return True
        if key is not None and old is not None and key[1] and old[0] == key[0] and set(key[1]) <= set(old[1]):
            return True
        if not self._any_order or key is None or old is None:
            return False
        return (len(key[1]) == len(old[1]) and old[0] in ("", key[0])
                and not Counter(sn for sn in old[1] if not sn.startswith("?")) - Counter(key[1]))

    def start(self):
        self.running = True

    def set_auto(self, auto: bool):
        """Auto detect on (capture by itself) or off (only when CAPTURE is pressed)."""
        self.auto = bool(auto)
        self.shot = False
        self._cancel_countdown()

    def arm_shot(self, now: float):
        """Auto detect off: CAPTURE was pressed. Forget what was read before it
        and what was captured last, so these boards are read afresh and
        captured even if they are the same as last time."""
        self.shot = True
        self._shot_started = now
        self.last_captured_key = None
        self._flash_until = 0.0
        self._failed = ""
        self.reset_observation()

    def cancel_shot(self):
        self.shot = False

    def wants_scans(self, now: float) -> bool:
        """Should the boards be read now? Always with auto detect; without it
        only while a CAPTURE is under way, being saved or just saved."""
        return self.auto or self.shot or self._saving or now < self._flash_until

    def stop(self):
        """Disarm. Abandons a countdown in flight rather than firing after Stop."""
        self.running = False
        self._cancel_countdown()
        self._flash_until = 0.0

    def set_paused(self, paused: bool):
        self.paused = paused
        if paused:
            self._cancel_countdown()

    def begin_capture(self, key, now: float):
        """Record that a capture of scene `key` was requested (auto or manual)."""
        self.last_captured_key = key
        self._any_order = False
        self.last_seen_time = now
        self._saving = True
        self.shot = False
        self._cancel_countdown()

    def report_saved(self, title: str, attempt: int, now: float):
        self._saving = False
        self._failed = ""
        self._flash_ok = True
        self._flash_text = f"{title}  attempt {attempt}"
        self._flash_until = now + FLASH_SECONDS

    def report_failed(self, message: str, now: float):
        self._saving = False
        self._failed = message
        self._flash_ok = False
        self._flash_kind = "failed"
        self._flash_text = message
        self._flash_until = now + FLASH_SECONDS * 2

    # ---------- per-tick decision ----------

    def _fresh_scene(self, now):
        fresh = self._observed_at is not None and now - self._observed_at <= STALE_OBSERVATION_SECONDS
        return (self.scene if fresh else EMPTY_SCENE), (self.unreadable and fresh)

    def tick(self, now: float, blocked: str | None = None) -> Tick:
        """Advance the machine. `blocked` is a reason capturing is impossible
        right now (camera offline...), or None."""
        scene, unreadable = self._fresh_scene(now)
        ready = scene.key if scene.complete else None

        if not self.auto:
            return self._manual_tick(now, scene, ready, unreadable, blocked)
        if not self.running:
            return Tick(Status("stopped", scene))

        if self.paused:
            self._cancel_countdown()
            return Tick(Status("paused"))

        if self.state == COUNTDOWN:
            if blocked:
                self._cancel_countdown()
                return Tick(Status("blocked", detail=blocked))
            if self.last_seen_time is None or now - self.last_seen_time >= self.lost_reset:
                # the items left before the shot: don't photograph an empty fixture
                self._cancel_countdown()
                return Tick(Status("watching"))
            if scene.empty:
                # out of view for a moment (a hand over the label): keep the
                # countdown, but never fire on an empty view
                remaining = max(self.countdown_end - now, 0.0)
                return Tick(Status("countdown", scene, remaining=remaining,
                                   fraction=1 - remaining / max(self.capture_delay, 0.001)))
            if ready is None:
                self._cancel_countdown()
                return self._incomplete(now, scene)
            if self._captured(ready):
                self._cancel_countdown()
                return Tick(Status("already", scene))

            if ready != self.current_key:
                self._start_countdown(ready, now)

            remaining = self.countdown_end - now
            if remaining <= 0:
                self.begin_capture(ready, now)
                return Tick(Status("saving", scene), capture=scene)

            return Tick(Status("countdown", scene, remaining=remaining,
                               fraction=1 - remaining / max(self.capture_delay, 0.001)))

        # WATCHING
        if ready is not None and not blocked and not self._captured(ready):
            self._start_countdown(ready, now)
            return Tick(Status("countdown", scene, remaining=self.capture_delay, fraction=0.0))

        if self._saving:
            return Tick(Status("saving", scene))
        if now < self._flash_until:
            kind = "saved" if self._flash_ok else "failed"
            return Tick(Status(kind, scene, detail=self._flash_text))
        if blocked:
            return Tick(Status("blocked", detail=blocked))
        if ready is not None:
            if self._failed:
                return Tick(Status("failed", scene, detail=f"Not saved: {self._failed} - fix it, then press "
                                                           "Capture anyway, or take the boards away"))
            return Tick(Status("already", scene))
        if not scene.empty:
            return self._incomplete(now, scene)
        if unreadable:
            return Tick(Status("unreadable"))
        return Tick(Status("watching"))

    def force_capture(self, now: float):
        """'Capture anyway': the current scene even if incomplete, or None if nothing is in view."""
        scene, _ = self._fresh_scene(now)
        if scene.empty or self._saving:
            return None
        self.begin_capture(scene.key, now)
        return scene

    # ---------- internals ----------

    def _manual_tick(self, now, scene, ready, unreadable, blocked):
        """Auto detect off: one capture for each CAPTURE press."""
        if self.paused:   # a dialog (an SN being typed for this shot) or Barcode edit: the shot waits
            return Tick(Status("paused"))
        if self._saving:
            return Tick(Status("saving", scene))
        if not self.shot:
            if now < self._flash_until:
                return Tick(Status("saved" if self._flash_ok else self._flash_kind, scene, detail=self._flash_text))
            return Tick(Status("ready"))
        if blocked:
            return Tick(Status("blocked", detail=blocked))
        if ready is not None:
            self.begin_capture(ready, now)
            return Tick(Status("saving", scene), capture=scene)
        if not scene.empty:
            return self._incomplete(now, scene)
        if now - self._shot_started >= SHOT_GIVE_UP_SECONDS:
            self.shot = False
            self._flash_ok = False
            self._flash_kind = "nothing"
            self._flash_text = ("Nothing captured: a barcode is in view but too small or blurred to read"
                                if unreadable else "Nothing captured: no board found in view")
            self._flash_until = now + FLASH_SECONDS * 2
            return Tick(Status("nothing", detail=self._flash_text))
        return Tick(Status("unreadable" if unreadable else "looking"))

    def _incomplete(self, now, scene):
        waited = self._problem_since is not None and now - self._problem_since >= self.alert_delay
        kind = "attention" if waited else "reading"
        detail = scene.problems[0] if scene.problems else ""
        return Tick(Status(kind, scene, detail=detail, problems=scene.problems))

    def _start_countdown(self, key, now: float):
        self.state = COUNTDOWN
        self.current_key = key
        self.countdown_end = now + self.capture_delay
        self._flash_until = 0.0

    def _cancel_countdown(self):
        self.state = WATCHING
        self.current_key = None
