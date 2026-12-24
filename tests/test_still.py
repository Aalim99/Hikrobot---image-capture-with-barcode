"""Still pictures in place of the live ones: holding a frame, reading picture files."""
import time

import cv2
import numpy as np
import pytest

import still
from frame import BGR, Frame
from orientation import Orientation, TurnedCamera

RNG = np.random.default_rng(3)
PICTURE = RNG.integers(0, 255, (40, 60, 3), np.uint8)
EVERY = [Orientation(turns, flip) for turns in range(4) for flip in (False, True)]


class Live:
    connected = True

    def latest(self):
        return Frame(np.zeros((4, 6, 3), np.uint8), BGR, 900, 5.0)


def write(path, image=PICTURE):
    cv2.imencode(path.suffix, image)[1].tofile(str(path))
    return path


@pytest.mark.parametrize("orientation", EVERY)
def test_undo_turns_a_picture_back(orientation):
    assert np.array_equal(orientation.undo(orientation.apply(PICTURE)), PICTURE)


def test_a_held_frame_replaces_the_cameras_until_released():
    camera = TurnedCamera(Live(), Orientation(1, False))
    camera.hold(Frame(PICTURE, BGR, 7, 123.0))
    first = camera.latest()
    assert np.array_equal(first.data, Orientation(1).apply(PICTURE)), "turned like the camera's pictures"
    time.sleep(0.25)
    second = camera.latest()
    assert second.frame_id > first.frame_id, "read again and again"
    assert second.timestamp == 123.0, "but taken when it was taken"
    camera.hold(None)
    assert camera.latest() is None
    camera.release()
    assert camera.latest().frame_id == 900


@pytest.mark.parametrize("orientation", EVERY)
def test_a_picture_this_app_saved_is_shown_as_it_was_saved(tmp_path, orientation):
    camera = TurnedCamera(Live(), orientation)
    camera.hold(still.read_picture(write(tmp_path / "BATCH_1234_attempt_2_full.png"), orientation))
    assert np.array_equal(camera.latest().data, PICTURE)
    camera.hold(still.read_picture(write(tmp_path / "from the camera.png"), orientation))
    assert np.array_equal(camera.latest().data, orientation.apply(PICTURE)), "any other is a camera picture"


def test_file_names_outside_the_code_page_are_read(tmp_path):
    assert np.array_equal(still.read_picture(write(tmp_path / "папка 图片.png"), Orientation()).data, PICTURE)


def test_files_that_are_no_picture_say_so(tmp_path):
    (tmp_path / "text.jpg").write_text("not a picture")
    (tmp_path / "empty.jpg").touch()
    for name in ("text.jpg", "empty.jpg", "missing.jpg"):
        with pytest.raises(still.PictureError, match=name):
            still.read_picture(tmp_path / name, Orientation())


def test_the_picture_with_outlines_drawn_on_it_is_refused(tmp_path):
    with pytest.raises(still.PictureError, match="_full"):
        still.read_picture(write(tmp_path / "P_attempt_1_labeled.png"), Orientation())


def test_the_bottom_saved_with_a_top_picture_is_found(tmp_path):
    for name in ("P_attempt_1_full", "P_attempt_1_original", "P_attempt_1_bottom", "P_attempt_1_bottom_original",
                 "P_attempt_2_full", "photo_full", "photo_bottom"):
        write(tmp_path / f"{name}.png")

    def found(name):
        path = still.bottom_file(tmp_path / f"{name}.png")
        return path and path.stem

    assert found("P_attempt_1_full") == "P_attempt_1_bottom"
    assert found("P_attempt_1_original") == "P_attempt_1_bottom_original"
    assert found("P_attempt_1_bottom_original") is None
    assert found("P_attempt_2_full") is None and found("photo_full") is None
