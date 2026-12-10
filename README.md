# Barcode Image Capture (Hikrobot USB3 cameras)

Photographs boards with a Hikrobot USB3 Vision camera (tested with the
**MV-CH250-90VC**, 5120 x 5120, ~26 MP) and saves every board under its own
serial number. A whole panel or a batch of cut boards is handled at once:

- the app finds **every board** in view and keeps **one SN per board** (the code that
  matches the product's rule; part numbers and other codes on the label are ignored),
- numbers the boards **1, 2, 3…** row by row from the top left,
- with **panel mode ON**, uses the panel's own 2D code as the folder title, with a
  numbered subfolder per board,
- with **panel mode OFF** (boards already cut), finds each board's **outline**
  automatically and saves a **crop of every board** in its own folder,
- marks a board whose label cannot be read in red; the operator **clicks it to type
  or scan** the SN, and a red banner + beep makes sure it is not missed.

> **Ringkas (BM):** `pip install -r requirements.txt` -> pasang MVS Hikrobot ->
> `python list_cameras.py --grab` (semak kamera) -> `python main.py`.
> Pilih **produk** di atas (Profiles… untuk peraturan SN dan panel ON/OFF), letak board,
> tekan **START**. Setiap board dibaca, dinombor 1, 2, 3… dari atas kiri, dan disimpan:
> panel ON -> `folder-output/<kod panel>/01_<SN>/…`; panel OFF -> `folder-output/<SN>/`
> (crop setiap board) + `BATCH_<SN board 1>/`. Board yang tak dapat dibaca jadi merah:
> klik dan taip/scan SN. Cuba tanpa kamera: `python main.py --demo panel` atau `--demo cut`.

## What it looks like

![Panel mode: six boards read, numbered, panel code as title](docs/panel.png)

![Cut boards: outlines found, board 3 not read, red alert](docs/cut-boards.png)

![Zoomed in on board 3's label: full-resolution detail](docs/zoom.png)

<details><summary>Product profiles and settings</summary>

![Product profiles](docs/profiles.png)

![Settings](docs/settings.png)

</details>

## Requirements

- Windows, **64-bit** Python 3.10+
- **Hikrobot MVS** installed (the camera's own software). This app drives the camera
  through MVS's SDK because the camera is USB3 Vision, not a webcam, so OpenCV
  cannot open it. The SDK is Hikrobot's proprietary software and is **not** included
  in this repository.
- The camera on **USB 3.0 ports** with good USB 3 cables (the MV-CH250-90VC uses two;
  it shows up as `#Master`)

## Setup

```
pip install -r requirements.txt
```

Then check the camera before running the app:

```
python list_cameras.py            is MVS found? which cameras are connected?
python list_cameras.py --grab     ...and open the camera, grab one frame, save camera_test.jpg
python list_cameras.py --features ...and list which image settings (white balance, gamma...) this camera supports
```

Each step prints `[OK]` or `[FAIL]` with the reason, so you know exactly what to fix
(SDK not installed, camera not on the USB bus, camera busy in MVS, no frames arriving).

The app finds MVS's Python wrapper (`MvImport`) automatically in
`C:\Program Files (x86)\MVS\Development\Samples\Python\MvImport`. If yours is
elsewhere, set the `HIKROBOT_MVIMPORT_DIR` environment variable to that folder, or
copy the `MvImport` folder next to `main.py` (it is git-ignored on purpose).

**Close MVS itself before starting this app**: only one program can hold the camera.

### Try it without the camera

```
python main.py --demo panel     six boards joined in a panel, with a panel code
python main.py --demo cut       six cut boards on a white table; every second batch has a damaged label
python main.py --demo single    one item at a time
```

Demo mode uses synthetic boards and its own `profiles_demo.json`, so it never touches
your real product profiles.

## Product profiles (the rules)

Every product gets a profile, chosen in the **PRODUCT** box at the top. **Profiles…**
edits them:

| Field | Meaning |
|---|---|
| Board SN is a | **1D barcode** or **2D code** (QR/DataMatrix). One product never mixes them |
| SN pattern | A regular expression the SN must match, e.g. `^\d{8}$` (exactly 8 digits). Presets are in the list; type a code from a label in **Test** to check it |
| Panel | **Panel code required**: the panel's 2D code must be read and becomes the folder title. Turn it off for boards that are already cut |
| Panel pattern | Optional rule for the panel code. Empty = any 2D code that is not on a board |
| Boards in view | How many boards to expect (0 = however many are there). A different count raises the alert |
| Background difference | For cut boards: how different a board must look from the table. Raise it if shadows become "boards", lower it if a board is missed |
| Outline buffer | Extra space round every board outline, on each side, as a % of the board's shorter side (default 10%). The outline on screen **is** the crop that gets saved, so raise it until the whole board, connector included, sits inside the outline |

A label usually has several codes. On a typical memory-module label, for example, there are the SN
(`12349524`), the UPN, the customer part number and `7654321`. With 1D + `^\d{8}$`, only
the SN qualifies. Turn on **Settings → Show every barcode** to see all codes on screen
while you work out a rule.

The scan area (the box you drag with **Edit area**) is stored per profile too.
Profiles live in `profiles.json` next to the app (not tracked by git).

*Planned: importing a list of expected serial numbers per profile.*

## How boards are found and numbered

**Cut boards (panel mode OFF).** Each board's outline is found from the background:
the background colour is measured at the edge of the picture, everything clearly
different is a board, and boards that touch are split at their SN codes. No teach
step, and it works on another plain background colour too. A board-sized shape with
no readable code is still a board, shown as **NOT READ**. Tested on boards cut out of
a real panel photo and scattered at random angles: every board found, overlap with the
true outline 99.5%.

**Joined panels (panel mode ON).** Joined boards have no background between them, so
their outlines cannot be told apart reliably. Instead the app **learns** each product:
every time it captures that product's boards cut (panel OFF), it measures where a board
sits relative to its SN label and stores it in the profile ("Board size learned from N
boards" in Profiles…). From then on panel boards are placed from their labels alone,
get their own crop, and a board-sized gap in a row is reported as an unread board.
Before the product has been learned, panel boards are still read, numbered and named,
but get no crop (their subfolder stays empty and the log says why).

**Numbering.** Rows from the top, left to right within a row: the board nearest the top
left is 1.

**Outline buffer.** The outline drawn on screen is the board's edge plus the profile's
*Outline buffer* all round, and it is exactly what is cropped and saved, so what you see
is what you get. The buffer is only added for display and saving: the board size the app
learns is the real board, so it does not grow from one capture to the next.

**Across scans.** One scan rarely reads every label. Reads add up per board (an SN
counts once it has been read *Identical reads required* times), so a board read in one
scan and missed in the next is not lost.

## Using the app

```
python main.py          (or double-click run.bat)
```

| Control | What it does |
|---|---|
| **PRODUCT** / **Profiles…** | Pick or edit the product profile (rules above) |
| **START / STOP** (F2) | Arms / disarms auto-capture. While stopped nothing is saved, but reading continues on screen |
| **Edit area** (F3) | Draw or adjust the scan area: drag on empty space to draw, drag inside to move, drag a handle to resize; Enter = done, Esc = cancel, **Clear box** = scan the whole picture |
| Click a board | Type or scan its SN (a handheld scanner works like a keyboard). Typed SNs are shown amber and marked `manual` in the files |
| **Zoom**: mouse wheel, **− / + / Fit** above the picture, or `+` `-` `0` keys | Zooms about the mouse. Drag to move the zoomed picture (right-drag also works while editing the scan area); double-click or `0` = whole frame. Zoomed in, the picture comes straight from the full-resolution frame, so you see the real sensor pixels: good for checking focus and labels. Clicking boards and editing the scan area work while zoomed |
| **Enter panel code** / red panel chip | Type or scan the panel code when it cannot be read |
| **Capture anyway** | Save what is in view now, even with unread boards (saved as `NOT_READ`) |
| **Single board, typed** + **Capture now** | For one board whose label cannot be read at all |
| **Reconnect** (F5) | Re-opens the camera, e.g. after re-plugging a cable |
| **Settings** | Output folder, camera, timing, alerts |

### What happens automatically

1. Every board in view is read and numbered; the list on the right shows each board's
   SN (red = not read yet).
2. When **every board has an SN** (and the panel code is there in panel mode, and the
   count is right if the profile sets one), a countdown starts so you can finish
   positioning; then one full-resolution picture is taken and saved (below).
3. If a board stays unread for *Alert after* seconds, the **red banner** appears and the
   app beeps every few seconds until you fix it (click the board, or **Capture anyway**).
4. The same boards are not captured again while they sit there. Take them away for
   *Barcode gone before re-capture* seconds and they can be captured again, as
   `_attempt_2` (nothing is overwritten). If they were captured before, the status says
   so before the shot.

### Saved files

**Panel mode ON**

```
{output}/1234T56T7654321-000626/                      the panel code
    1234T56T7654321-000626_attempt_1_full.jpg         the whole picture
    1234T56T7654321-000626_attempt_1_labeled.jpg      numbers + SNs + outlines drawn on it
    1234T56T7654321-000626_attempt_1_boards.txt       No / SN / read|manual|none / crop file
    log.txt
    01_12349524/12349524_attempt_1.jpg                crop of board 1 (once the product is learned)
    02_12349523/...
```

**Panel mode OFF (cut boards)**

```
{output}/12349524/12349524_attempt_1.jpg   + log.txt     crop of that board
{output}/12349523/...
{output}/BATCH_12349524/                                  named after board 1
    BATCH_12349524_attempt_1_full.jpg / _labeled.jpg / _boards.txt
```

`boards.txt` is tab-separated, so it opens straight in Excel. Characters Windows does
not allow in folder names (`\ / : * ? " < > |`) become `_`; the files keep the original
text.

## Settings

| Setting | Meaning |
|---|---|
| Output folder | Where the folders are created |
| Image format | JPEG (default) or PNG (lossless). See *Image quality* |
| JPEG quality | 1-100. Only used for JPEG |
| Device | Which camera, by serial number. "Automatic" uses the first one found |
| Exposure / Gain | Auto, or fixed values. For repeatable pictures under steady lighting, fixed is better than auto. Changes apply live |
| White balance | *Camera default* leaves it as the camera has it. *Auto* / *Off* are sent to the camera. **Balance now** measures it once (point the camera at a white or grey sheet first) |
| Gamma | Tick *Set* to send a gamma value (0.1-4.0) to the camera |
| Frame rate cap | Default 10 fps; barcodes do not need more and it keeps the USB link comfortable |
| Delay after barcode is read | Countdown before the shot |
| Barcode gone before re-capture | How long the boards must be out of view before they can be captured again |
| Identical reads required | How many times an SN must be read on a board before it counts |
| Alert / Sound / Alert after | The red banner, its beep, and how long a problem must last before it shows |
| Show every barcode | Draws every code, not just the SNs: a setup aid for writing profile rules |

Settings are stored in `settings.json` next to `main.py` (created on first run, not
tracked by git). If the camera refuses a setting, an amber **"N camera settings not
applied"** label appears next to the camera name; `python list_cameras.py --features`
shows what it supports.

## Camera notes

- The MV-CH250-90VC has a **global shutter**, so a still board is captured sharply; the
  countdown is only there to let you finish positioning.
- The app asks the camera for raw **8-bit Bayer** and converts it itself, which is the
  lightest format over USB. Only the scan area is converted for reading and only the
  saved picture at full size, so the window stays responsive. Measured on a 26 MP frame
  in the sandbox: reading the whole picture ~0.5 s, a scan area around a panel ~0.08 s.
- Use manual or fixed focus; autofocus hunting between shots gives inconsistent sharpness.

## Image quality

What makes a picture clear is mostly physical: **lens focus and aperture, lighting,
a short exposure, and distance**. Software cannot add detail that was never captured.
What the app does to the saved picture:

- It converts the raw Bayer data to colour with OpenCV's **edge-aware** method (about 7%
  lower colour error than the plain method on a synthetic test: small but real).
- It does **not** sharpen, denoise or "AI-enhance", on purpose: those can invent detail.

**White balance and gamma.** The app leaves them alone by default. If colours look off,
compare with the same scene in MVS, then try *White balance: Auto* or **Balance now**.

**PNG vs JPEG.** PNG keeps every pixel exactly but files are several times larger and a
26 MP picture can take a few seconds to write. Use it if you need exact pixels (for
example, to train or measure on the images); otherwise JPEG is the sensible default.

## Barcode formats and size

Decoding uses `zxing-cpp` (QR, DataMatrix, Code128, Code39, Aztec, PDF417, EAN/UPC, ITF
and more). If it is not installed the app falls back to pyzbar, then to OpenCV (QR
codes only); the active decoder is shown above the live view.

A linear (1D) barcode needs roughly **2 pixels per narrow bar** to decode. When the app
sees a barcode it cannot read, it says so (**BARCODE UNREADABLE**, amber dashed box). If
labels are too small in the picture, move the camera closer or use a longer lens. A
small panel DataMatrix needs the same: in a 2000-pixel phone photo of the panel it could
not be read, in the 26 MP camera picture it was.

## Troubleshooting

**A board is never found (cut boards)**: make sure it lies on the plain background
inside the picture; lower *Background difference* in the profile. **Shadows or dirt
become boards**: raise it.

**Panel boards get no crop**: the product has not been learned yet. Capture that
product's boards cut once with panel mode OFF; see "Board size learned" in Profiles….

**The wrong code is taken as the SN**: tighten the profile's SN pattern, and check the
code type (1D/2D). Use *Show every barcode* to see what each code contains.

**"Expected 6 boards, found 5"**: one board is not in view or not found; check the scan
area covers all boards, or set *Boards in view* to 0.

**"Hikrobot MVS SDK not found"**: install MVS, make sure the development samples are
included (the folder `...\MVS\Development\Samples\Python\MvImport` must exist), or point
`HIKROBOT_MVIMPORT_DIR` at your copy.

**"could not load the MVS runtime ... MvCameraControl.dll"**: MVS is not installed, or
Python is 32-bit (use 64-bit Python), or MVS was installed after Python started: open a
new terminal.

**"No Hikrobot USB camera found"**: check the cables and USB 3.0 ports. Windows Device
Manager should list the camera under the USB3 Vision devices.

**"Could not open the camera (0x80000203)"**: another program has it. Close MVS or any
other camera software, re-plug, press F5.

**Camera opens but there is no picture / "stopped responding"**: usually a weak USB
link. Use short, good USB 3 cables straight into the PC (not through a hub) and lower the
frame rate cap.

**"N camera settings not applied"**: hover the label for which one, and run
`python list_cameras.py --grab --features`.

## Tests

```
pip install -r requirements-dev.txt
pytest
```

The suite (334 tests) needs no hardware and no display. Board finding, numbering, rules,
tracking, the capture logic and saving run on synthetic boards drawn by
`synthetic_boards.py`; the window is driven end to end with a stage camera. The Hikrobot
layer is tested against `tests/fake_mvimport/`, a stand-in that copies the real
wrapper's API shape. **None of this proves the real camera behaves identically**, so on
the machine with the camera, run `python list_cameras.py --grab --features` once.
