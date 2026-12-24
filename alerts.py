"""Every kind of alert the app can raise, and what the operator chose to do
about each one (Settings -> Alerts).

Each problem that keeps a capture from going ahead has a kind. Per kind the
operator picks one of:

  alert   hold the capture, mark the board red, and after the alert delay
          show the red banner and beep (the default, as before)
  hold    hold the capture and mark the board red, but no banner and no beep
          (the status line still says why; 'Capture anyway' saves it)
  ignore  not a problem: the capture goes ahead and the board is not marked;
          the problem is still written to the report and the log, as
          "(ignored)"

A new kind of alert needs only an entry in KINDS and a Problem of that kind
where it is found: it then appears in the Settings tab, set to 'alert' until
the operator changes it.
"""
from dataclasses import dataclass, replace

ALERT, HOLD, IGNORE = "alert", "hold", "ignore"
MODES = (ALERT, HOLD, IGNORE)
MODE_LABELS = {ALERT: "Hold + alert", HOLD: "Hold silently", IGNORE: "Ignore"}
MODE_TIPS = {
    ALERT: "Wait for the operator; red banner and beep after 'Alert after' seconds.",
    HOLD: "Wait for the operator; the board is red, but no banner and no beep.",
    IGNORE: "Not a problem: capture as usual. Still written to the report and the log.",
}


@dataclass(frozen=True)
class Kind:
    key: str          # stored in settings.json; never rename
    label: str
    group: str
    explains: str     # when it happens, and what Ignore does


KINDS = (
    Kind("sn_not_read", "SN not read", "Reading",
         "A board's SN has not been read yet.\nIgnore: the boards are captured after the capture delay; "
         "a board still unread is saved as NOT_READ."),
    Kind("sn_conflict", "Two different SNs on one board", "Reading",
         "Two different SNs were each read several times on the same board.\nIgnore: the board is saved "
         "as NOT_READ; both SNs are in the log."),
    Kind("sn_duplicate", "Same SN on more than one board", "Reading",
         "One SN was read on two boards in view.\nIgnore: both boards are saved under that SN "
         "(as separate attempts, nothing is overwritten)."),
    Kind("captured_before", "SN already captured before", "Reading",
         "The SN is in this output folder's capture reports: the board was captured before.\n"
         "Ignore: it is captured again as a new attempt (nothing is overwritten)."),
    Kind("panel_not_read", "Panel code not read", "Reading",
         "Panel mode only: the panel's own code was not read.\nIgnore: the capture is saved as "
         "NO_PANEL_<first SN>."),
    Kind("board_count", "Wrong number of boards", "Reading",
         "Only when the product sets 'Boards in view': more or fewer boards were found.\n"
         "Ignore: the boards in view are captured."),
    Kind("not_in_list", "SN not in the SN list", "SN list",
         "The SN is not in the product's imported SN list.\nIgnore: the board is captured; the report "
         "says 'In SN list: no'."),
    Kind("blurred", "Image blurred", "Image quality",
         "The SN label is much less sharp than this product's normal picture.\nIgnore: captured; the "
         "report's Quality column still says 'blurred'."),
    Kind("too_dark", "Image too dark", "Image quality",
         "The board is much darker than normal (or nearly black).\nIgnore: captured; the report still "
         "says 'too_dark'."),
    Kind("too_bright", "Image too bright", "Image quality",
         "The board is much brighter than normal.\nIgnore: captured; the report still says 'too_bright'."),
    Kind("overexposed", "Image overexposed", "Image quality",
         "Much of the board is burnt out (pure white).\nIgnore: captured; the report still says "
         "'overexposed'."),
    Kind("bottom_not_ready", "Bottom camera not ready", "Cameras",
         "Only for products with 'Capture the bottom too': the bottom camera is not connected, or has sent "
         "no picture lately.\nIgnore: captured with the top picture only; the log says the bottom is missing."),
)
BY_KEY = {kind.key: kind for kind in KINDS}
IMAGE_KINDS = tuple(kind.key for kind in KINDS if kind.group == "Image quality")


class Problem(str):
    """One problem's message, carrying its alert kind and, when it is about
    one board, that board's number. It is a str, so it shows, logs and joins
    like the message it is."""

    kind: str
    board: int | None

    def __new__(cls, kind: str, text: str, board: int | None = None):
        if kind not in BY_KEY:   # every problem must be one the operator can choose about
            raise ValueError(f"unknown alert kind {kind!r}: add it to alerts.KINDS")
        problem = super().__new__(cls, text)
        problem.kind = kind
        problem.board = board
        return problem


def kind_of(problem) -> str | None:
    return getattr(problem, "kind", None)


def modes_from(settings: dict) -> dict:
    """{kind key: mode} for every kind, from settings["alert_modes"]. A kind
    not set yet (new in this version) is 'alert'."""
    stored = settings.get("alert_modes")
    stored = stored if isinstance(stored, dict) else {}
    modes = {}
    for kind in KINDS:
        mode = stored.get(kind.key)
        if mode not in MODES:
            # before 1.6 the image checks had one switch, "Check blur and exposure"
            off = kind.key in IMAGE_KINDS and settings.get("quality_check") is False
            mode = IGNORE if off else ALERT
        modes[kind.key] = mode
    return modes


def duplicate_scope(settings: dict) -> str:
    """Where duplicate SNs are looked for (Settings -> Alerts): "off", "picture"
    (boards in the same picture) or "all" (also every earlier capture)."""
    if settings.get("duplicate_check") is False:
        return "off"
    return "picture" if settings.get("duplicate_scope") == "picture" else "all"


def apply(scene, modes: dict):
    """The scene with every problem set to Ignore moved out of the way: it no
    longer holds the capture, marks its board or raises the alert. It is kept
    in `scene.ignored` (and the board's `ignored`) for the report and the log."""
    ignored = [p for p in scene.problems if modes.get(kind_of(p), ALERT) == IGNORE]
    if not ignored:
        return scene
    held = tuple(p for p in scene.problems if modes.get(kind_of(p), ALERT) != IGNORE)
    boards = []
    for board in scene.boards:
        gone = tuple(p.kind for p in ignored if p.board == board.number)
        if gone:
            board = replace(board, issues=tuple(i for i in board.issues if i not in gone),
                            ignored=board.ignored + gone)
        boards.append(board)
    return replace(scene, boards=tuple(boards), problems=held, ignored=scene.ignored + tuple(ignored),
                   complete=bool(scene.boards) and not held)


def alerting(problems, modes: dict) -> tuple:
    """The problems that raise the banner and beep (set to 'alert')."""
    return tuple(p for p in problems if modes.get(kind_of(p), ALERT) == ALERT)

