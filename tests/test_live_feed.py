"""The live view's own picture thread (ui.workers.LiveFeed): pictures as fast
as the camera delivers them, one at a time, and the camera's frame rate."""
import time

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from frame import BGR, Frame
from ui.workers import LIVE_RESEND_S, LiveFeed

IMAGE = np.full((300, 400, 3), 120, np.uint8)


class EveryCallNewCamera:
    """A new frame every time it is asked: as fast as a camera could ever be."""

    def __init__(self):
        self.calls = 0

    def latest(self):
        self.calls += 1
        return Frame(IMAGE, BGR, frame_id=self.calls)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def until(condition, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def feed(qapp):
    made = LiveFeed(EveryCallNewCamera())
    yield made
    made.requestInterruption()
    made.wait(3000)


def test_only_one_picture_waits_for_the_window_at_a_time(feed):
    got = []
    feed.pictureReady.connect(got.append, Qt.DirectConnection)
    feed.start()
    assert until(lambda: len(got) == 1)
    time.sleep(LIVE_RESEND_S / 3)
    assert len(got) == 1                  # the window has not taken it: nothing piles up
    feed.shown()
    assert until(lambda: len(got) == 2)
    assert got[1].frame_id > got[0].frame_id and got[1].rgb.shape == (300, 400, 3)


def test_a_picture_the_window_never_took_is_replaced_after_a_while(feed):
    got = []
    feed.pictureReady.connect(got.append, Qt.DirectConnection)
    feed.start()
    assert until(lambda: len(got) == 1)
    assert until(lambda: len(got) == 2, timeout=LIVE_RESEND_S * 3)   # the live view cannot freeze for good


def test_the_cameras_frame_rate_comes_from_its_frame_numbers(qapp):
    feed = LiveFeed(None)
    assert feed.camera_fps(0.0, 1) is None                  # too soon to say
    for step in range(1, 31):     # 20 frames a second, but the window only sees every other one
        fps = feed.camera_fps(step * 0.1, 1 + step * 2)
    assert fps == pytest.approx(20.0)
    assert feed.camera_fps(3.1, 1) is None                  # reconnected: the camera counts from 1 again
