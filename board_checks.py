"""Checks on the boards in view beyond reading their SN, applied to the
scene the operator sees (like the outline buffer):

  * not_in_list   the SN (read or typed) is not in the product's SN list
  * blurred, too_dark, too_bright, overexposed
                  the board's picture is not good enough (see quality.py)

A board with an issue is a problem: the scene is not complete, so
auto-capture waits and the alert follows after the usual delay. 'Capture
anyway' still saves it, and the report records why it was held.
"""
from dataclasses import replace

import quality

ISSUE_LABELS = {
    "not_in_list": "NOT IN LIST",
    "blurred": "BLURRED",
    "too_dark": "TOO DARK",
    "too_bright": "TOO BRIGHT",
    "overexposed": "OVEREXPOSED",
}
IMAGE_ISSUES = ("blurred", "too_dark", "too_bright", "overexposed")


def issue_text(issues) -> str:
    return " · ".join(ISSUE_LABELS.get(i, i.upper()) for i in issues)


def quality_text(board) -> str:
    """A board's image-quality issues for files, "ok" when measured without any, "" when not measured."""
    found = [i for i in board.issues if i in IMAGE_ISSUES]
    return ", ".join(found) or ("ok" if board.quality is not None else "")


def apply(scene, sn_list=None, quality_ref=None, quality_on=False):
    """The scene with each board's SN checked against `sn_list` (None = no
    check) and, with `quality_on`, its picture against the product's
    quality reference."""
    if scene is None or not scene.boards or (sn_list is None and not quality_on):
        return scene
    boards, added = [], []
    for board in scene.boards:
        issues, in_list = board.issues, board.in_list
        if sn_list is not None and board.sn:
            in_list = sn_list.contains(board.sn)
            if not in_list:
                issues += ("not_in_list",)
                added.append(f"Board {board.number}: SN {board.sn} is not in the SN list ({sn_list.name})")
        if quality_on:
            for issue in quality.issues(board.quality, quality_ref):
                issues += (issue,)
                added.append(f"Board {board.number}: {quality.MESSAGES[issue]}")
        if issues != board.issues or in_list != board.in_list:
            board = replace(board, in_list=in_list, issues=issues)
        boards.append(board)
    return replace(scene, boards=tuple(boards), problems=scene.problems + tuple(added),
                   complete=scene.complete and not added)
