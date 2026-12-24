"""Checks on the boards in view beyond reading their SN, applied to the
scene the operator sees (like the outline buffer):

  * not_in_list   the SN (read or typed) is not in the product's SN list
  * captured_before
                  the SN was captured before (sn_history.py)
  * blurred, too_dark, too_bright, overexposed
                  the board's picture is not good enough (see quality.py)
  * bottom_not_ready
                  the product captures the bottom too, and the bottom
                  camera cannot take its picture (bottom_check)

A board with an issue is a problem (alerts.Problem, of the issue's kind):
the scene is not complete, so auto-capture waits and the alert follows after
the usual delay, unless Settings -> Alerts says otherwise for that kind (see
alerts.apply). 'Capture anyway' still saves it, and the report records why
it was held.
"""
from dataclasses import replace

import quality
from alerts import Problem

ISSUE_LABELS = {
    "not_in_list": "NOT IN LIST",
    "captured_before": "DUPLICATE",
    "blurred": "BLURRED",
    "too_dark": "TOO DARK",
    "too_bright": "TOO BRIGHT",
    "overexposed": "OVEREXPOSED",
}
IMAGE_ISSUES = ("blurred", "too_dark", "too_bright", "overexposed")


def issue_text(issues) -> str:
    return " · ".join(ISSUE_LABELS.get(i, i.upper()) for i in issues)


def quality_text(board) -> str:
    """A board's image-quality issues for files (held or set to Ignore), "ok"
    when measured without any, "" when not measured."""
    found = [i for i in board.issues + board.ignored if i in IMAGE_ISSUES]
    return ", ".join(found) or ("ok" if board.quality is not None else "")


def apply(scene, sn_list=None, quality_ref=None, quality_on=False, captured=None):
    """The scene with each board's SN checked against `sn_list` (None = no
    check) and the SNs `captured` before (a function: SN -> when, or None if
    never) and, with `quality_on`, its picture against the product's
    quality reference."""
    if scene is None or not scene.boards or (sn_list is None and captured is None and not quality_on):
        return scene
    boards, added = [], []
    for board in scene.boards:
        issues, in_list = board.issues, board.in_list
        if sn_list is not None and board.sn:
            in_list = sn_list.contains(board.sn)
            if not in_list:
                issues += ("not_in_list",)
                added.append(Problem("not_in_list", f"Board {board.number}: SN {board.sn} is not in the SN list "
                                                    f"({sn_list.name})", board.number))
        before = captured(board.sn) if captured is not None and board.sn else None
        if before:
            issues += ("captured_before",)
            added.append(Problem("captured_before", f"Board {board.number}: SN {board.sn} was already captured "
                                                    f"({before})", board.number))
        if quality_on:
            for issue in quality.issues(board.quality, quality_ref):
                issues += (issue,)
                added.append(Problem(issue, f"Board {board.number}: {quality.MESSAGES[issue]}", board.number))
        if issues != board.issues or in_list != board.in_list:
            board = replace(board, in_list=in_list, issues=issues)
        boards.append(board)
    return replace(scene, boards=tuple(boards), problems=scene.problems + tuple(added),
                   complete=scene.complete and not added)


def bottom_check(scene, problem):
    """The scene held while the bottom camera cannot take its picture.
    `problem` says why ("Bottom camera not ready: ..."); None = it can. An
    empty view holds nothing."""
    if problem is None or scene.empty:
        return scene
    return replace(scene, problems=scene.problems + (Problem("bottom_not_ready", problem),), complete=False)
