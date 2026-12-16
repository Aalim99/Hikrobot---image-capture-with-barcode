"""Saving captures to disk under barcode-named folders.

One board (save_capture):
    {output_dir}/{barcode}/{barcode}_attempt_{N}.jpg   (or .png)
    {output_dir}/{barcode}/log.txt          (one block appended per attempt)

Several boards at once (save_scene_capture), panel mode ON:
    {out}/{PANEL}/{PANEL}_attempt_N_full.jpg       the whole picture
    {out}/{PANEL}/{PANEL}_attempt_N_labeled.jpg    numbers + SNs drawn on it
    {out}/{PANEL}/{PANEL}_attempt_N_boards.txt     No / SN / how read / file / in SN list / quality
    {out}/{PANEL}/log.txt
    {out}/{PANEL}/01_{SN}/{SN}_attempt_N.jpg       crop of board 1 ...

Panel mode OFF (boards already cut):
    {out}/{SN}/{SN}_attempt_N.jpg  + log.txt        crop, one folder per board
    {out}/BATCH_{first SN}/BATCH_{first SN}_attempt_N_full / _labeled / _boards.txt

With Picture edit settings on (picture.py), every picture is saved through
them and the camera's own full picture is kept too, as ..._attempt_N_original.

Products that capture the bottom too (the second camera, under the glass)
add the bottom camera's picture next to _full, as ..._attempt_N_bottom (and
..._attempt_N_bottom_original with Picture edit settings for the bottom).

Every capture (including the first) is numbered, so a re-scan of the same
barcode just gets the next attempt number and nothing already on disk is
ever overwritten. The number is shared across formats, so switching between
JPEG and PNG never reuses one.
"""
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import cv2

import annotate
from board_checks import quality_text
from board_geometry import crop_board

IMAGE_FORMATS = ("jpg", "png")
PNG_COMPRESSION = 1   # fastest; higher levels barely shrink a 20 MP photo but cost seconds

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                   *(f"LPT{i}" for i in range(1, 10))}


@dataclass(frozen=True)
class SavedCapture:
    folder: Path
    image_path: Path
    attempt: int


def sanitize_sn(raw_sn: str) -> str:
    """Make a decoded barcode value safe to use as a Windows folder name."""
    cleaned = _INVALID_CHARS.sub("_", raw_sn.strip())
    cleaned = cleaned.strip(" .")
    if cleaned.split(".")[0].upper() in _RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned or "UNKNOWN_SN"


def next_attempt_number(folder: Path, clean_sn: str) -> int:
    pattern = re.compile(rf"^{re.escape(clean_sn)}_attempt_(\d+)(?:_(?:full|original|labeled|boards|bottom|bottom_original))?\.(?:jpg|png|txt)$",
                         re.IGNORECASE)
    numbers = []
    if folder.is_dir():
        for entry in folder.iterdir():
            match = pattern.match(entry.name)
            if match:
                numbers.append(int(match.group(1)))
    return max(numbers, default=0) + 1


def _write_atomic(path: Path, data: bytes) -> None:
    """Write via a temp file so a crash never leaves a half-written .jpg."""
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def encode_image(image_bgr, image_format: str = "jpg", quality: int = 95) -> bytes:
    """Encode to JPEG (lossy, `quality` 1-100) or PNG (lossless, quality unused)."""
    if image_format == "jpg":
        params = [cv2.IMWRITE_JPEG_QUALITY, int(quality)]
    elif image_format == "png":
        params = [cv2.IMWRITE_PNG_COMPRESSION, PNG_COMPRESSION]
    else:
        raise ValueError(f"unknown image format {image_format!r} (use one of {IMAGE_FORMATS})")
    ok, buffer = cv2.imencode(f".{image_format}", image_bgr, params)
    if not ok:
        raise OSError(f"could not encode the image as {image_format.upper()}")
    return buffer.tobytes()


def encode_jpeg(image_bgr, quality: int) -> bytes:
    return encode_image(image_bgr, "jpg", quality)


def save_capture(
    output_dir: str,
    sn: str,
    image_bgr,
    details: dict | None = None,
    jpeg_quality: int = 95,
    when: datetime | None = None,
    image_format: str = "jpg",
) -> SavedCapture:
    """Write `image_bgr` as the next attempt for `sn`.

    `details` is a mapping of extra "Label: value" lines for log.txt (camera,
    exposure, scan area...). Encoding goes through cv2.imencode and the file
    is written with pathlib, because cv2.imwrite silently fails on paths with
    non-ASCII characters on Windows.
    """
    clean_sn = sanitize_sn(sn)
    data = encode_image(image_bgr, image_format, jpeg_quality)   # fail on a bad format before touching disk
    folder = Path(output_dir) / clean_sn
    folder.mkdir(parents=True, exist_ok=True)

    attempt = next_attempt_number(folder, clean_sn)
    image_path = folder / f"{clean_sn}_attempt_{attempt}.{image_format}"
    _write_atomic(image_path, data)

    height, width = image_bgr.shape[:2]
    when = when or datetime.now()
    lines = [
        f"=== Attempt {attempt} - {when.strftime('%Y-%m-%d %H:%M:%S')} ===",
        f"Barcode: {sn}",
        f"Image: {image_path.name} ({width}x{height}, "
        + ("PNG lossless" if image_format == "png" else f"JPEG quality {jpeg_quality}") + ")",
    ]
    for label, value in (details or {}).items():
        lines.append(f"{label}: {value}")
    with open(folder / "log.txt", "a", encoding="utf-8") as log:
        log.write("\n".join(lines) + "\n\n")

    return SavedCapture(folder, image_path, attempt)


# ---------- several boards ----------

@dataclass(frozen=True)
class SceneSaved:
    title: str                 # folder title: the panel code, or BATCH_<first SN>
    folder: Path
    attempt: int
    boards: tuple              # (number, sn or None, saved image path or None)
    full_image: Path | None = None
    bottom_image: Path | None = None    # the bottom camera's picture, when there is one


def _first_sn(scene):
    return next((b.sn for b in scene.boards if b.sn), None)


def save_scene_capture(
    output_dir: str,
    scene,
    image_bgr,
    panel_mode: bool,
    details: dict | None = None,
    image_format: str = "jpg",
    jpeg_quality: int = 95,
    when: datetime | None = None,
    original_bgr=None,
    bottom_bgr=None,
    bottom_original_bgr=None,
) -> SceneSaved:
    """Write a multi-board capture; see the layouts in the module docstring.

    `image_bgr` is the picture as it is kept (through the Picture edit
    settings, if any); `original_bgr`, when given, is the camera's picture
    before those settings, kept next to it as `..._original`. `bottom_bgr`
    is the bottom camera's picture (None: no bottom), likewise with
    `bottom_original_bgr`.

    Boards without an SN (only possible with 'Capture anyway') are saved as
    NOT_READ. Boards with no outline are listed but get no crop - in panel
    mode OFF their own folder then gets the full picture instead.
    """
    when = when or datetime.now()
    ext = image_format
    first = _first_sn(scene)
    if panel_mode:
        title = sanitize_sn(scene.panel) if scene.panel else f"NO_PANEL_{sanitize_sn(first or 'NO_SN')}"
    else:
        title = f"BATCH_{sanitize_sn(first or 'NO_SN')}"

    folder = Path(output_dir) / title
    folder.mkdir(parents=True, exist_ok=True)
    attempt = next_attempt_number(folder, title)
    stem = f"{title}_attempt_{attempt}"

    full_path = folder / f"{stem}_full.{ext}"
    _write_atomic(full_path, encode_image(image_bgr, ext, jpeg_quality))
    if original_bgr is not None:
        _write_atomic(folder / f"{stem}_original.{ext}", encode_image(original_bgr, ext, jpeg_quality))
    bottom_path = None
    if bottom_bgr is not None:
        bottom_path = folder / f"{stem}_bottom.{ext}"
        _write_atomic(bottom_path, encode_image(bottom_bgr, ext, jpeg_quality))
        if bottom_original_bgr is not None:
            _write_atomic(folder / f"{stem}_bottom_original.{ext}",
                          encode_image(bottom_original_bgr, ext, jpeg_quality))
    labeled = annotate.draw_scene(image_bgr, scene)
    _write_atomic(folder / f"{stem}_labeled.{ext}", encode_image(labeled, ext, jpeg_quality))

    stamp = when.strftime("%Y-%m-%d %H:%M:%S")
    saved_boards = []
    for board in scene.boards:
        crop = crop_board(image_bgr, board.box) if board.box is not None else None
        name = sanitize_sn(board.sn) if board.sn else "NOT_READ"
        if panel_mode:
            sub = folder / f"{board.number:02d}_{name}"
            sub.mkdir(exist_ok=True)
            path = None
            if crop is not None:
                path = sub / f"{name}_attempt_{attempt}.{ext}"
                _write_atomic(path, encode_image(crop, ext, jpeg_quality))
        elif board.sn:
            board_details = {
                "Batch": f"{title} attempt {attempt}, board {board.number} of {len(scene.boards)}",
                "SN source": board.source,
                "Crop": "board outline" if crop is not None else "no outline found - full picture saved",
                **(details or {}),
            }
            path = save_capture(output_dir, board.sn, crop if crop is not None else image_bgr,
                                details=board_details, jpeg_quality=jpeg_quality, when=when,
                                image_format=image_format).image_path
        else:
            path = None
            if crop is not None:
                path = folder / f"{stem}_{board.number:02d}_NOT_READ.{ext}"
                _write_atomic(path, encode_image(crop, ext, jpeg_quality))
        saved_boards.append((board.number, board.sn, path))

    lines = [f"Captured {stamp}", f"Panel: {scene.panel or '-'}", "", "No\tSN\tSource\tImage\tIn SN list\tQuality"]
    for (number, sn, path), board in zip(saved_boards, scene.boards):
        image_name = path.relative_to(Path(output_dir)).as_posix() if path else "-"
        in_list = "-" if board.in_list is None else ("yes" if board.in_list else "no")
        lines.append(f"{number}\t{sn or 'NOT_READ'}\t{board.source}\t{image_name}\t{in_list}\t"
                     f"{quality_text(board) or '-'}")
    _write_atomic(folder / f"{stem}_boards.txt", ("\n".join(lines) + "\n").encode("utf-8"))

    log = [f"=== Attempt {attempt} - {stamp} ===",
           f"Mode: {'panel' if panel_mode else 'cut boards'}",
           f"Panel: {scene.panel or '-'}",
           f"Boards: {len(scene.boards)} ({sum(1 for b in scene.boards if b.sn)} with SN)",
           f"Image: {stem}_full.{ext} ({image_bgr.shape[1]}x{image_bgr.shape[0]}, "
           + ("PNG lossless" if ext == "png" else f"JPEG quality {jpeg_quality}") + ")"]
    if bottom_path is not None:
        log.append(f"Bottom image: {bottom_path.name} ({bottom_bgr.shape[1]}x{bottom_bgr.shape[0]})")
    for label, value in (details or {}).items():
        log.append(f"{label}: {value}")
    if scene.problems:
        log.append("Captured with problems: " + "; ".join(scene.problems))
    if scene.ignored:
        log.append("Problems set to Ignore (Settings -> Alerts): " + "; ".join(scene.ignored))
    if any(b.box is None for b in scene.boards):
        log.append("Crops: not made for every board - the board outline is unknown. For joined panels the "
                   "app learns it after capturing this product's boards cut (panel mode OFF) once.")
    with open(folder / "log.txt", "a", encoding="utf-8") as handle:
        handle.write("\n".join(log) + "\n\n")

    return SceneSaved(title, folder, attempt, tuple(saved_boards), full_path, bottom_path)
