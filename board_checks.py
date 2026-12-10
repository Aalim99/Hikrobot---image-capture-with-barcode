"""Checks on the boards in view beyond reading their SN, applied to the
scene the operator sees (like the outline buffer):

  * not_in_list   the SN (read or typed) is not in the product's SN list

A board with an issue is a problem: the scene is not complete, so
auto-capture waits and the alert follows after the usual delay. 'Capture
anyway' still saves it, and the report records why it was held.
"""
from dataclasses import replace

ISSUE_LABELS = {
    "not_in_list": "NOT IN LIST",
}


def issue_text(issues) -> str:
    return " · ".join(ISSUE_LABELS.get(i, i.upper()) for i in issues)


def apply(scene, sn_list=None):
    """The scene with each board's SN checked against `sn_list` (None = no check)."""
    if scene is None or not scene.boards or sn_list is None:
        return scene
    boards, added = [], []
    for board in scene.boards:
        if board.sn:
            inside = sn_list.contains(board.sn)
            issues = board.issues
            if not inside:
                issues += ("not_in_list",)
                added.append(f"Board {board.number}: SN {board.sn} is not in the SN list ({sn_list.name})")
            board = replace(board, in_list=inside, issues=issues)
        boards.append(board)
    return replace(scene, boards=tuple(boards), problems=scene.problems + tuple(added),
                   complete=scene.complete and not added)
