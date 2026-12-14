import cv2
import numpy as np
import pytest

from frame import BAYER_TO_BGR, BAYER_TO_BGR_EA, Frame
from helpers import BAYER_BLOCKS, bayer_frame, detail_image

# stripes of pure red / green / blue (BGR order)
RED, GREEN, BLUE = (20, 20, 220), (20, 220, 20), (220, 20, 20)


def _stripes(h=64, w=96):
    img = np.zeros((h, w, 3), np.uint8)
    img[:, :32] = RED
    img[:, 32:64] = GREEN
    img[:, 64:] = BLUE
    return img


@pytest.mark.parametrize("pixel_format", sorted(BAYER_BLOCKS))
def test_every_bayer_pattern_debayers_to_the_right_colours(pixel_format):
    source = _stripes()
    out = bayer_frame(source, pixel_format).bgr()

    assert out.shape == source.shape
    # compare away from the stripe borders, where demosaicing interpolates
    for cols in (slice(6, 26), slice(38, 58), slice(70, 90)):
        got = out[8:-8, cols].reshape(-1, 3).mean(axis=0)
        want = source[8:-8, cols].reshape(-1, 3).mean(axis=0)
        assert np.abs(got - want).max() < 12, f"{pixel_format}: {got} != {want}"


def test_all_supported_bayer_formats_are_mapped():
    assert set(BAYER_TO_BGR) == set(BAYER_BLOCKS)


def test_crop_at_odd_offset_keeps_colour_phase_and_reports_real_rect():
    source = _stripes()
    frame = bayer_frame(source, "BayerGB8")

    crop, rect = frame.crop_bgr((33, 11, 20, 30))  # odd left/top
    left, top, w, h = rect
    assert left % 2 == 0 and top % 2 == 0 and w % 2 == 0 and h % 2 == 0
    assert left <= 33 and top <= 11 and left + w >= 53 and top + h >= 41
    assert crop.shape[:2] == (h, w)

    # green stripe (cols 32..63) must still be green inside the crop
    inner = crop[4:-4, 4:-4].reshape(-1, 3).mean(axis=0)
    assert np.abs(inner - np.array(GREEN)).max() < 12


def test_crop_is_clipped_to_the_frame_and_empty_crop_is_none():
    frame = bayer_frame(_stripes(), "BayerRG8")
    crop, rect = frame.crop_bgr((80, 50, 500, 500))
    assert rect[0] + rect[2] <= 96 and rect[1] + rect[3] <= 64
    assert crop.shape[:2] == (rect[3], rect[2])

    crop, rect = frame.crop_bgr((200, 200, 10, 10))
    assert crop is None and rect == (0, 0, 0, 0)


def test_preview_downscales_and_reports_scale():
    frame = bayer_frame(np.zeros((400, 600, 3), np.uint8), "BayerRG8")
    image, scale = frame.preview(max_dim=300)
    assert scale == pytest.approx(0.5)
    assert image.shape == (200, 300, 3)

    image, scale = frame.preview(max_dim=5000)  # never upscales
    assert scale == 1.0 and image.shape == (400, 600, 3)


def test_bgr_and_mono_frames_pass_through():
    bgr = _stripes()
    assert Frame(bgr, "BGR8").bgr() is bgr
    mono = Frame(np.full((10, 12), 7, np.uint8), "Mono8")
    assert mono.bgr().shape == (10, 12, 3)
    assert (mono.width, mono.height) == (12, 10)


def test_unknown_pixel_format_is_rejected():
    with pytest.raises(ValueError):
        Frame(np.zeros((4, 4), np.uint8), "YUV422")


# ---- edge-aware conversion (used for the saved image) ----

@pytest.mark.parametrize("pixel_format", sorted(BAYER_BLOCKS))
def test_edge_aware_conversion_keeps_the_colours_right(pixel_format):
    source = _stripes()
    out = bayer_frame(source, pixel_format).bgr(best=True)
    assert out.shape == source.shape
    for cols in (slice(6, 26), slice(38, 58), slice(70, 90)):
        got = out[8:-8, cols].reshape(-1, 3).mean(axis=0)
        want = source[8:-8, cols].reshape(-1, 3).mean(axis=0)
        assert np.abs(got - want).max() < 12, f"{pixel_format}: {got} != {want}"


def test_edge_aware_table_covers_every_pattern_and_matches_opencvs_four_letter_names():
    assert set(BAYER_TO_BGR_EA) == set(BAYER_BLOCKS)
    four_letter = {"BayerRG8": "COLOR_BayerRGGB2BGR_EA", "BayerGR8": "COLOR_BayerGRBG2BGR_EA",
                   "BayerGB8": "COLOR_BayerGBRG2BGR_EA", "BayerBG8": "COLOR_BayerBGGR2BGR_EA"}
    for pixel_format, name in four_letter.items():
        if hasattr(cv2, name):   # newer OpenCV builds also expose these names
            assert BAYER_TO_BGR_EA[pixel_format] == getattr(cv2, name), pixel_format


@pytest.mark.parametrize("pixel_format", sorted(BAYER_BLOCKS))
def test_edge_aware_is_closer_to_the_truth_than_bilinear_on_fine_detail(pixel_format):
    truth = detail_image()
    frame = bayer_frame(truth, pixel_format)

    def error(image):
        return float(np.abs(image.astype(int) - truth.astype(int))[4:-4, 4:-4].mean())

    # a modest gain (a few percent on this image), not a dramatic one - so assert only "better"
    assert error(frame.bgr(best=True)) < error(frame.bgr())


def test_best_flag_changes_nothing_for_frames_that_are_not_bayer():
    bgr = _stripes()
    assert Frame(bgr, "BGR8").bgr(best=True) is bgr
    mono = Frame(np.full((10, 12), 7, np.uint8), "Mono8")
    assert np.array_equal(mono.bgr(best=True), mono.bgr())


# ---------- fast_preview: the live view's picture ----------

def _patches():
    """Big flat patches of red, green, blue and grey (BGR), plus a smooth ramp."""
    img = np.zeros((240, 480, 3), np.uint8)
    img[:120, :120], img[:120, 120:240], img[:120, 240:360], img[:120, 360:] = RED, GREEN, BLUE, (128, 128, 128)
    img[120:] = np.linspace(0, 255, 480, dtype=np.uint8)[None, :, None]
    return img


@pytest.mark.parametrize("pixel_format", sorted(BAYER_BLOCKS))
def test_fast_preview_shows_the_colours_the_full_conversion_shows(pixel_format):
    source = _patches()
    frame = bayer_frame(source, pixel_format)
    rgb, scale = frame.fast_preview(240)
    ref, ref_scale = frame.preview(240)
    assert scale == ref_scale == 0.5 and rgb.shape == ref.shape == (120, 240, 3)
    for cols, bgr in ((slice(10, 50), RED), (slice(70, 110), GREEN), (slice(130, 170), BLUE)):
        got = rgb[10:50, cols].reshape(-1, 3).mean(axis=0)
        assert np.abs(got - np.array(bgr[::-1])).max() < 12, f"{pixel_format}: {got} is not {bgr[::-1]} (RGB)"
    assert float(np.abs(rgb.astype(int) - ref[..., ::-1].astype(int))[4:-4, 4:-4].mean()) < 4


def test_fast_preview_of_frames_that_are_not_bayer():
    bgr = _patches()
    rgb, scale = Frame(bgr, "BGR8").fast_preview(240)
    small, _ = Frame(bgr, "BGR8").preview(240)
    assert scale == 0.5 and np.array_equal(rgb, small[..., ::-1])
    gray = Frame(bgr[..., 1].copy(), "Mono8").fast_preview(240)[0]
    assert gray.shape == (120, 240, 3) and np.array_equal(gray[..., 0], gray[..., 2])


def test_fast_preview_of_an_odd_sized_mosaic_and_one_smaller_than_asked():
    frame = Frame(np.full((101, 151), 90, np.uint8), "BayerGB8")
    rgb, scale = frame.fast_preview(75)
    assert rgb.shape == (round(101 * scale), round(151 * scale), 3) and rgb.flags["C_CONTIGUOUS"]
    rgb, scale = frame.fast_preview(4000)             # never blown up past the sensor
    assert scale == 1.0 and rgb.shape == (101, 151, 3) and int(rgb.mean()) == 90
