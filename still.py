"""A still picture in place of the live one: the Snap button (the cameras'
newest pictures, frozen) and Import image (pictures from files).

The still is put in front of the cameras (orientation.TurnedCamera.hold), so
the barcodes are read, the boards outlined and the pictures saved exactly as
from the live view.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from frame import BGR, Frame

PICTURE_FILES = "Pictures (*.jpg *.jpeg *.png *.bmp *.tif *.tiff);;All files (*)"

# a picture this app saved: it was already rotated / flipped as the operator set the view
_SAVED_BY_APP = re.compile(r"_attempt_\d+(_full|_original|_labeled|_bottom|_bottom_original)?\.(jpg|png)$",
                           re.IGNORECASE)


class PictureError(Exception):
    """The file cannot be used; the message is for the operator."""


@dataclass
class Still:
    name: str                       # shown over the picture: "SNAPSHOT 15:12:03" or the file's name
    imported: bool = False
    details: dict = field(default_factory=dict)          # for _boards.txt: where the top picture is from
    bottom_details: dict = field(default_factory=dict)
    has_bottom: bool = False
    bottom_problem: str = ""        # snapshot: why there is no bottom picture
    captured_key: tuple | None = None   # the scene captured last before the still (for going back unsaved)
    saved: bool = False


def saved_by_app(path) -> bool:
    return _SAVED_BY_APP.search(Path(path).name) is not None


def bottom_file(path):
    """The bottom picture this app saved together with the top picture `path`, or None."""
    path = Path(path)
    for top, bottoms in (("_full", ("_bottom",)),
                         ("_original", ("_bottom_original", "_bottom"))):
        if saved_by_app(path) and path.stem.endswith(top) and not path.stem.endswith("_bottom" + top):
            for bottom in bottoms:
                found = path.with_name(path.stem[:-len(top)] + bottom + path.suffix)
                if found.is_file():
                    return found
    return None


def read_picture(path, orientation) -> Frame:
    """The picture in `path` as a camera frame. `orientation` is how the view it
    is for is rotated / flipped: that is applied to the frame as to every camera
    picture, so a picture this app saved (turned already) is first turned back."""
    path = Path(path)
    if saved_by_app(path) and path.stem.endswith("_labeled"):
        raise PictureError(f"{path.name} has the outlines and SNs drawn on it: choose the _full picture beside it")
    try:
        # not cv2.imread: it cannot open a path with letters outside Windows' own code page
        image = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
        taken = path.stat().st_mtime
    except OSError as exc:
        raise PictureError(f"{path.name} could not be opened: {exc.strerror or exc}") from exc
    except cv2.error as exc:        # an empty file, or a picture too big to load
        raise PictureError(f"{path.name} is not a picture that can be read") from exc
    if image is None:
        raise PictureError(f"{path.name} is not a picture that can be read")
    if saved_by_app(path):
        image = np.ascontiguousarray(orientation.undo(image))
    return Frame(image, BGR, 0, taken)
