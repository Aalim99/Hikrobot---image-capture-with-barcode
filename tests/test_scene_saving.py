"""Saving several boards at once: folder layouts for panel mode ON and OFF."""
import math

import cv2
import numpy as np

from board_geometry import BoardBox
from board_tracker import Scene, SceneBoard, with_buffer
from capture_session import save_scene_capture
from synthetic_boards import cut_scene

SNS = [f"1234952{i}" for i in range(3)]


def _scene(truth, panel=None, unread=(), boxes=True):
    boards = []
    for i, t in enumerate(truth, start=1):
        sn = None if t["sn"] in unread else t["sn"]
        box = BoardBox(t["center"], t["size"], math.radians(-t["angle"])) if boxes else None
        boards.append(SceneBoard(i, i, sn, "read" if sn else "none", box, t["center"]))
    key = (panel or "", tuple(b.sn or "?" for b in boards))
    return Scene(tuple(boards), panel, "read" if panel else "off", (), True, key)


def _read(path):
    return cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)


def test_panel_mode_makes_a_panel_folder_with_a_subfolder_per_board(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 4, -4])
    saved = save_scene_capture(str(tmp_path), _scene(truth, panel="1234T56T7654321-000626"), image, panel_mode=True)

    folder = tmp_path / "1234T56T7654321-000626"
    assert saved.folder == folder and saved.attempt == 1
    names = sorted(p.name for p in folder.iterdir())
    assert names == sorted(["01_12349520", "02_12349521", "03_12349522", "log.txt",
                            "1234T56T7654321-000626_attempt_1_full.jpg",
                            "1234T56T7654321-000626_attempt_1_labeled.jpg",
                            "1234T56T7654321-000626_attempt_1_boards.txt"])
    crop = _read(folder / "02_12349521" / "12349521_attempt_1.jpg")
    assert abs(crop.shape[1] - truth[1]["size"][0]) < 3 and abs(crop.shape[0] - truth[1]["size"][1]) < 3
    assert _read(folder / "1234T56T7654321-000626_attempt_1_full.jpg").shape[:2] == image.shape[:2]

    listing = (folder / "1234T56T7654321-000626_attempt_1_boards.txt").read_text(encoding="utf-8").splitlines()
    assert "No\tSN\tSource\tImage\tIn SN list\tQuality" in listing
    assert "1\t12349520\tread\t1234T56T7654321-000626/01_12349520/12349520_attempt_1.jpg\t-\t-" in listing


def test_the_listing_says_which_boards_were_in_the_sn_list(tmp_path):
    from dataclasses import replace
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 0, 0])
    scene = _scene(truth, panel="P-1")
    scene = replace(scene, boards=(replace(scene.boards[0], in_list=True),
                                   replace(scene.boards[1], in_list=False, issues=("not_in_list",)),
                                   scene.boards[2]))
    saved = save_scene_capture(str(tmp_path), scene, image, panel_mode=True)
    rows = (saved.folder / "P-1_attempt_1_boards.txt").read_text(encoding="utf-8").splitlines()[4:]
    assert [r.split("\t")[-2] for r in rows] == ["yes", "no", "-"]
    assert saved.full_image == saved.folder / "P-1_attempt_1_full.jpg" and saved.full_image.is_file()


def test_the_same_panel_again_is_attempt_2_and_nothing_is_overwritten(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 0, 0])
    first = save_scene_capture(str(tmp_path), _scene(truth, panel="P1"), image, panel_mode=True)
    second = save_scene_capture(str(tmp_path), _scene(truth, panel="P1"), image, panel_mode=True)
    assert (first.attempt, second.attempt) == (1, 2)
    assert (tmp_path / "P1" / "01_12349520" / "12349520_attempt_2.jpg").exists()
    assert (tmp_path / "P1" / "P1_attempt_1_full.jpg").exists()
    log = (tmp_path / "P1" / "log.txt").read_text(encoding="utf-8")
    assert "Attempt 1" in log and "Attempt 2" in log


def test_cut_boards_get_their_own_folders_plus_a_batch_folder(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 4, -4])
    saved = save_scene_capture(str(tmp_path), _scene(truth), image, panel_mode=False,
                               details={"Camera": "test"})
    assert saved.title == "BATCH_12349520"
    for sn in SNS:
        board = tmp_path / sn / f"{sn}_attempt_1.jpg"
        assert board.exists()
        assert _read(board).shape[0] > _read(board).shape[1]     # the upright portrait crop, not the whole picture
        assert "Batch: BATCH_12349520 attempt 1" in (tmp_path / sn / "log.txt").read_text(encoding="utf-8")
    batch = sorted(p.name for p in (tmp_path / "BATCH_12349520").iterdir())
    assert batch == ["BATCH_12349520_attempt_1_boards.txt", "BATCH_12349520_attempt_1_full.jpg",
                     "BATCH_12349520_attempt_1_labeled.jpg", "log.txt"]


def test_unread_boards_saved_with_capture_anyway_are_marked_not_read(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 0, 0])
    save_scene_capture(str(tmp_path), _scene(truth, panel="P2", unread=("12349521",)), image, panel_mode=True)
    assert (tmp_path / "P2" / "02_NOT_READ" / "NOT_READ_attempt_1.jpg").exists()
    assert "2\tNOT_READ\tnone" in (tmp_path / "P2" / "P2_attempt_1_boards.txt").read_text(encoding="utf-8")

    save_scene_capture(str(tmp_path / "off"), _scene(truth, unread=("12349521",)), image, panel_mode=False)
    assert (tmp_path / "off" / "BATCH_12349520" / "BATCH_12349520_attempt_1_02_NOT_READ.jpg").exists()
    assert not (tmp_path / "off" / "NOT_READ").exists()


def test_missing_panel_code_still_saves_under_a_clear_name(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 0, 0])
    saved = save_scene_capture(str(tmp_path), _scene(truth, panel=None), image, panel_mode=True)
    assert saved.title == "NO_PANEL_12349520"


def test_boards_without_an_outline_get_the_full_picture_in_their_folder(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 0, 0])
    save_scene_capture(str(tmp_path), _scene(truth, boxes=False), image, panel_mode=False)
    assert _read(tmp_path / "12349520" / "12349520_attempt_1.jpg").shape[:2] == image.shape[:2]
    assert "no outline found" in (tmp_path / "12349520" / "log.txt").read_text(encoding="utf-8")


def test_png_format_applies_to_every_file(tmp_path):
    image, truth = cut_scene(SNS[:1], size=(900, 900), cols=1, angles=[0])
    save_scene_capture(str(tmp_path), _scene(truth, panel="P3"), image, panel_mode=True, image_format="png")
    assert (tmp_path / "P3" / "P3_attempt_1_full.png").exists()
    assert (tmp_path / "P3" / "01_12349520" / "12349520_attempt_1.png").exists()


def test_the_outline_buffer_is_in_the_crop_on_every_side(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 0, 0])
    w, h = truth[0]["size"]
    border = 0.10 * min(w, h)
    saved = save_scene_capture(str(tmp_path), with_buffer(_scene(truth, panel="P1"), 0.10), image, panel_mode=True)

    crop = _read(saved.folder / "01_12349520" / "12349520_attempt_1.jpg")
    assert abs(crop.shape[1] - (w + 2 * border)) < 3 and abs(crop.shape[0] - (h + 2 * border)) < 3
    # the border is background (white table) all round, and the board itself is inside it
    edge = int(border * 0.6)
    for strip in (crop[:edge], crop[-edge:], crop[:, :edge], crop[:, -edge:]):
        assert strip.mean() > 200
    assert crop[int(border) + 5: -int(border) - 5, int(border) + 5: -int(border) - 5].mean() < 200


# ---------- the bottom camera's picture (products that capture the bottom too) ----------

def test_the_bottom_picture_is_saved_next_to_the_full_one_with_the_same_name(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 0, 0])
    bottom = np.full((600, 800, 3), 90, np.uint8)
    saved = save_scene_capture(str(tmp_path), _scene(truth, panel="P1"), image, panel_mode=True, bottom_bgr=bottom)
    assert saved.bottom_image == tmp_path / "P1" / "P1_attempt_1_bottom.jpg"
    assert _read(saved.bottom_image).shape[:2] == (600, 800)          # its own size: the other camera's MP
    assert not (tmp_path / "P1" / "P1_attempt_1_bottom_original.jpg").exists()
    assert "Bottom image: P1_attempt_1_bottom.jpg (800x600)" in (tmp_path / "P1" / "log.txt").read_text(encoding="utf-8")

    # the next capture of the same panel is attempt 2 for the top and the bottom alike
    again = save_scene_capture(str(tmp_path), _scene(truth, panel="P1"), image, panel_mode=True, bottom_bgr=bottom)
    assert again.attempt == 2 and again.bottom_image.name == "P1_attempt_2_bottom.jpg"


def test_cut_boards_get_the_bottom_picture_in_the_batch_folder_with_its_original(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 0, 0])
    bottom, camera = np.full((600, 800, 3), 50, np.uint8), np.full((600, 800, 3), 90, np.uint8)
    saved = save_scene_capture(str(tmp_path), _scene(truth), image, panel_mode=False, image_format="png",
                               bottom_bgr=bottom, bottom_original_bgr=camera)
    batch = tmp_path / "BATCH_12349520"
    assert saved.bottom_image == batch / "BATCH_12349520_attempt_1_bottom.png"
    assert np.array_equal(_read(batch / "BATCH_12349520_attempt_1_bottom_original.png"), camera)
    assert np.array_equal(_read(saved.bottom_image), bottom)
    assert not any("bottom" in p.name for p in (tmp_path / SNS[0]).iterdir())   # per-board bottoms need calibration


def test_a_bottom_file_alone_still_counts_for_the_next_attempt(tmp_path):
    # the top files of attempt 1 moved away by hand: the bottom one is still attempt 1
    image, truth = cut_scene(SNS[:1], size=(900, 900), cols=1, angles=[0])
    (tmp_path / "P4").mkdir()
    (tmp_path / "P4" / "P4_attempt_1_bottom_original.jpg").write_bytes(b"x")
    assert save_scene_capture(str(tmp_path), _scene(truth, panel="P4"), image, panel_mode=True).attempt == 2


def test_without_a_bottom_picture_nothing_about_the_bottom_is_written(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 0, 0])
    saved = save_scene_capture(str(tmp_path), _scene(truth, panel="P5"), image, panel_mode=True)
    assert saved.bottom_image is None
    assert not any("bottom" in p.name.lower() for p in (tmp_path / "P5").rglob("*"))
    assert "Bottom" not in (tmp_path / "P5" / "log.txt").read_text(encoding="utf-8")


def _bottom_of(image):
    """The demo bottom camera's picture of `image` (mirrored, other size) and its true mapping."""
    from demo_source import BOTTOM_SIZE, bottom_mapping, underside
    h = bottom_mapping((image.shape[1], image.shape[0]), BOTTOM_SIZE)
    return cv2.warpPerspective(underside(image), h, BOTTOM_SIZE, borderValue=(200, 200, 200)), h


def _is_board(image):
    b, g, r = (float(v) for v in image.reshape(-1, 3).mean(axis=0))
    return g > r + 25 and g > b + 25                     # board green, not the background around it


def test_with_a_calibration_each_boards_bottom_goes_next_to_its_top_crop_in_panel_mode(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 4, -4])
    bottom, h = _bottom_of(image)
    saved = save_scene_capture(str(tmp_path), _scene(truth, panel="P6"), image, panel_mode=True,
                               bottom_bgr=bottom, bottom_mapping=h)
    for number, sn in enumerate(SNS, start=1):
        under = tmp_path / "P6" / f"{number:02d}_{sn}" / f"{sn}_attempt_1_bottom.jpg"
        assert (number, under) in saved.bottom_boards and _is_board(_read(under))
    top = _read(tmp_path / "P6" / "02_12349521" / "12349521_attempt_1.jpg")
    under = _read(tmp_path / "P6" / "02_12349521" / "12349521_attempt_1_bottom.jpg")
    assert abs(under.shape[0] / top.shape[0] - under.shape[1] / top.shape[1]) < 0.02   # upright, same shape
    listing = (tmp_path / "P6" / "P6_attempt_1_boards.txt").read_text(encoding="utf-8").splitlines()
    assert "No\tSN\tSource\tImage\tIn SN list\tQuality\tBottom image" in listing
    assert listing[-1].endswith("\tP6/03_12349522/12349522_attempt_1_bottom.jpg")


def test_with_a_calibration_cut_boards_get_their_bottom_with_their_own_attempt_number(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 0, 0], unreadable=(SNS[2],))
    bottom, h = _bottom_of(image)
    (tmp_path / SNS[1]).mkdir(parents=True)
    (tmp_path / SNS[1] / f"{SNS[1]}_attempt_3.jpg").write_bytes(b"x")       # captured 3 times before
    saved = save_scene_capture(str(tmp_path), _scene(truth, unread=(SNS[2],)), image, panel_mode=False,
                               bottom_bgr=bottom, bottom_mapping=h)
    assert _is_board(_read(tmp_path / SNS[0] / f"{SNS[0]}_attempt_1_bottom.jpg"))
    assert (tmp_path / SNS[1] / f"{SNS[1]}_attempt_4.jpg").exists()
    assert (tmp_path / SNS[1] / f"{SNS[1]}_attempt_4_bottom.jpg").exists()
    log = (tmp_path / SNS[1] / "log.txt").read_text(encoding="utf-8")
    assert f"Bottom image: {SNS[1]}_attempt_4_bottom.jpg (" in log
    not_read = tmp_path / "BATCH_12349520" / "BATCH_12349520_attempt_1_03_NOT_READ_bottom.jpg"
    assert not_read.exists() and (3, not_read) in saved.bottom_boards
    assert [n for n, _ in saved.bottom_boards] == [1, 2, 3]


def test_without_an_outline_a_board_gets_no_bottom_crop(tmp_path):
    image, truth = cut_scene(SNS, size=(1800, 900), cols=3, angles=[0, 0, 0])
    bottom, h = _bottom_of(image)
    saved = save_scene_capture(str(tmp_path), _scene(truth, boxes=False), image, panel_mode=False,
                               bottom_bgr=bottom, bottom_mapping=h)
    assert saved.bottom_boards == () and saved.bottom_image.exists()
    assert not (tmp_path / SNS[0] / f"{SNS[0]}_attempt_1_bottom.jpg").exists()
