# Project Sandwich (Hikrobot USB3 cameras)

*Called Barcode Image Capture (`BarcodeCapture.exe`) up to 1.7.0; see
[Updating](#updating) to move an existing installation across.*

Photographs boards with a Hikrobot USB3 Vision camera (tested with the
**MV-CH250-90VC**, 5120 x 5120, ~26 MP) and saves every board under its own
serial number. A whole panel or a batch of cut boards is handled at once:

- the app finds **every board** in view and keeps **one SN per board** (the code that
  matches the product's rule; part numbers and other codes on the label are ignored),
- reads boards lying at **any angle**: a board not read straight-on is turned upright
  by its outline and read again (nothing to set),
- numbers the boards **1, 2, 3…** row by row from the top left,
- with **panel mode ON**, uses the panel's own 2D code as the folder title, with a
  numbered subfolder per board,
- with **panel mode OFF** (boards already cut), finds each board's **outline**
  automatically and saves a **crop of every board** in its own folder,
- marks a board whose label cannot be read in red; the operator **clicks it to type
  or scan** the SN, and a red banner + beep makes sure it is not missed,
- checks every SN against the lot's **SN list** imported from Excel, and holds the
  capture (red banner) for a board that is **not in the list**,
- holds the capture for an SN that was **already captured before** (duplicate check),
- can **take the picture first and scan it after** (**Snap**, F6), or read a picture
  **imported from a file**,
- holds the capture when a board's picture is **blurred, too dark or too bright**,
- lets you choose, **per alert**, to hold and alert, hold silently or ignore it
  (**Settings → Alerts**),
- writes a daily **capture report** (CSV for Excel) and **finds any SN** again (Ctrl+F),
- with a **second camera under a glass plate** (switched on per product), also saves the
  **bottom** of the product, taken together with the top picture: the whole bottom picture
  and **each board's bottom in its SN folder** (see
  [Two cameras](#two-cameras-top-and-bottom)),
- keeps an **error/event log**, and comes as a ready-made **Windows .exe**.

> **Ringkas (BM):** Guna **ProjectSandwich.exe** (lihat [Install the .exe](#install-the-exe-no-python)):
> pasang MVS Hikrobot -> unzip ke `C:\ProjectSandwich` -> jalankan `ProjectSandwich.exe`.
> Dulu nama dia BarcodeCapture: salin `settings.json`, `profiles.json`, folder `sn_lists`
> (dan `MvImport` kalau ada) dari `C:\BarcodeCapture` ke folder baru. Gambar tak perlu dipindah.
> Atau dari kod: `pip install -r requirements.txt` -> `python list_cameras.py --grab` -> `python main.py`.
> Pilih **produk** di atas (Profiles… untuk peraturan SN dan panel ON/OFF), letak board,
> tekan **START**. Setiap board dibaca, dinombor 1, 2, 3… dari atas kiri, dan disimpan:
> panel ON -> `folder-output/<kod panel>/01_<SN>/…`; panel OFF -> `folder-output/<SN>/`
> (crop setiap board) + `BATCH_<SN board 1>/`. Board yang tak dapat dibaca jadi merah:
> klik dan taip/scan SN. Board yang diletak **senget (apa-apa sudut)** pun dibaca: board
> yang tak terbaca secara lurus dipusing tegak ikut outline-nya dan dibaca semula
> (tiada setting khas).
> **SN LIST → Import…** = senarai SN dari Excel (satu kolum); SN yang tiada dalam senarai
> = merah "NOT IN LIST", capture ditahan. Gambar kabur/gelap/terang = merah "BLURRED"
> dll., capture ditahan. **Capture anyway** sentiasa boleh.
> **Snap (F6)** = ambil gambar dulu, baru scan: gambar (atas + bawah) dibekukan, barcode dibaca
> dari gambar tu, dan disimpan sendiri bila semua SN dah dibaca; lepas tu balik ke live. Board
> bermasalah: klik untuk taip SN, atau **Capture anyway**; **CAPTURE (F2)** = baca semula gambar yang
> sama; **Live (F6)** atau Esc = batal. **Import image…** = sama, tapi gambar dari fail (kamera
> tak perlu disambung). **Duplicate SN**: SN yang dah pernah di-capture (ikut laporan dalam folder
> output) jadi merah "DUPLICATE", capture ditahan; **Settings → Alerts →
> Duplicate SNs**: on/off, dan semak dalam gambar ini sahaja atau semua capture yang lepas.
> Atas gambar, board tunjuk nombor sahaja; **hover** (letak mouse atas board) untuk tengok SN penuh.
> Nak tekan butang sendiri? **Settings → Auto-capture → Auto detect** OFF: butang jadi
> **CAPTURE (F2)**; selagi tak tekan, tiada apa dibaca (tiada outline). Tekan sekali = baca
> board dalam view dan capture sekali (board tanpa SN ditahan dengan alert merah macam
> biasa; tekan lagi = CANCEL). Default ON. Gambar nak lebih tajam/jelas? **Picture edit (F4)**
> (butang bawah kanan): Sharpen, Noise reduction, Local contrast, Brightness, Contrast, Gamma,
> Colour; live view tunjuk gambar sebiji macam yang akan disimpan (zoom untuk tengok pixel
> sebenar, tahan *Hold: original* untuk banding dengan gambar asal). **Done** = simpan untuk semua
> produk. Bila ada setting ON, gambar asal kamera juga disimpan sebagai `…_original`.
> Fokus, lampu dan exposure tetap paling penting. **Settings → tab Alerts**:
> setiap alert (contoh *Image blurred*) boleh pilih **Hold + alert** (tahan, banner
> merah + bunyi), **Hold silently** (tahan, board merah, tiada banner/bunyi) atau
> **Ignore** (bukan masalah: capture terus, tapi tetap direkod dalam laporan dan log).
> Alert baru pada masa depan akan muncul sendiri dalam tab itu. Laporan harian:
> `folder-output/_reports/captures_<tarikh>.csv`; cari SN dengan **Ctrl+F**. Log ralat:
> `logs\app.log` (Settings → Open log folder). Cuba tanpa kamera: `--demo panel` / `--demo cut`.
>
> **Dua kamera (atas + bawah kaca), 2.0.0:** kamera kedua (Hikrobot USB3, MP lain pun boleh)
> di bawah kaca ambil gambar **bawah** produk serentak dengan gambar atas. ON/OFF ikut produk:
> **Profiles… → "Capture the bottom too"**. Produk lain tak sentuh kamera bawah langsung.
> Setup sekali: **Settings → Bottom camera** → pilih kamera (bukan kamera atas), exposure dll.
> Live view: kamera bawah kecil di sudut, **klik** untuk tukar besar/kecil. Fail: nama sama,
> tambah `_bottom` (`BATCH_<SN>_attempt_1_bottom.jpg` sebelah `_full`). **Calibrate…** (tab yang
> sama): letak SATU board atas kaca → **Add place** → alih ke penjuru/tengah → ulang 4-6 kali →
> **Save**. Lepas tu setiap board dapat gambar bawah sendiri dalam folder SN:
> `<SN>/<SN>_attempt_N_bottom.jpg` (dipusing macam board diterbalikkan, tulisan boleh dibaca),
> dan live view kamera bawah tunjuk outline + SN setiap board (kalau tak kena atas board =
> kamera teralih, calibrate semula). Kamera bawah tercabut/tiada gambar = alert merah
> **"Bottom camera not ready"**, capture ditahan; **Capture anyway** = simpan atas sahaja.
> **Picture edit (F4)** ada **TOP / BOTTOM**: setting sendiri untuk gambar bawah. Barcode
> dibaca dari kamera atas sahaja. Lampu bawah kaca: dari tepi, elak pantulan kamera dalam kaca.
>
> **Rotate / flip + padankan bottom (2.2.0):** butang **⟲ ⟳ ⇆ ⇅** atas live view pusing / terbalikkan
> gambar kamera yang tengah **besar** (klik gambar kecil untuk tukar kamera). Gambar yang disimpan ikut
> sama macam di skrin; scan area dan calibration ikut berpusing sendiri. **Tanpa calibrate pun** setiap
> board bottom boleh masuk folder SN yang betul: flip/rotate view **BOTTOM** sampai susunan board nampak
> **sama macam TOP** (selalunya sekali **⇆**), nanti keluar **"BOTTOM · 6 of 6 matched"** dan outline + SN
> yang sama atas board bottom. Kali pertama, letak satu board di satu penjuru dan pastikan ia di penjuru
> yang sama dalam dua-dua view. Kalau app tak pasti (**NOT MATCHED**), crop bottom tak disimpan
> langsung daripada tersilap folder; gambar penuh bottom tetap disimpan.
>
> **Beauty (2.1.0, suka-suka):** dalam **Picture edit (F4)** tekan **✨ Beauty** → keluar
> setting muka: Smooth skin, Brighter skin, Skin tone, Blush, Lip colour, Bright eyes, Bigger
> eyes, Slim face. **Quick look…** = Natural / Soft / Glam sekali tekan. Hanya muka yang
> berubah, board tak terusik.

## What it looks like

![Panel mode: six boards read, numbered, panel code as title](docs/panel.png)

![Cut boards: outlines found, board 3 not read, red alert](docs/cut-boards.png)

![SN list: board 4's SN is not in the lot's list, capture held](docs/sn-list.png)

![Image quality: board 2 is out of focus, capture held](docs/quality-alert.png)

![Search by SN: every capture of the boards, with the files one click away](docs/search.png)

![Zoomed in on board 3's label: full-resolution detail](docs/zoom.png)

<details><summary>Product profiles and settings</summary>

![Product profiles](docs/profiles.png)

![Settings](docs/settings.png)

![Settings → Alerts: hold and alert, hold silently, or ignore each problem](docs/settings-alerts.png)

![Two cameras: the bottom camera under the glass, small in the corner (click to swap)](docs/two-cameras.png)

</details>

## Install the .exe (no Python)

Every push to GitHub builds the Windows app automatically: the whole test suite runs
on Windows, `ProjectSandwich.exe` is built, and the built exe must pass its own
self-test before it is published.

1. **Download**: on GitHub, open **Actions → Build Windows exe**, click the newest run
   with a green tick, and under **Artifacts** download `ProjectSandwich-<version>-windows`
   (a zip; you must be signed in to GitHub; kept for 30 days).
2. **Install Hikrobot MVS** on that PC (the camera's own software; see Requirements).
   It is not inside the zip.
3. **Unzip to a folder you can write to**, e.g. `C:\ProjectSandwich`, not
   `C:\Program Files`. The app keeps `settings.json`, `profiles.json`, `sn_lists\` and
   `logs\` next to the exe.
4. Run **ProjectSandwich.exe**. The exe is not signed, so Windows may show "Windows
   protected your PC": click **More info → Run anyway**.

Check an installation without the camera (the exe has no console window, so the result
goes to a file):

```
ProjectSandwich.exe --self-test --report self-test.txt
```

`self-test.txt` lists each check with PASS/FAIL: decoder, a synthetic panel and cut
boards (lying at up to 60 degrees) through saving, the report and search, an Excel SN
list, the window, and whether MVS is installed (reported, not required).

### Updating

Unzip the new version into a new folder, copy `settings.json`, `profiles.json`, the
`sn_lists` folder and `MvImport` (if you have one) across from the old one, and run the
new exe. Up to 1.7.0 the app was called **BarcodeCapture** (`C:\BarcodeCapture\BarcodeCapture.exe`):
copy those files from that folder into `C:\ProjectSandwich` the same way. The pictures
stay where they are (Settings → output folder, by default `Barcode_Captures` in your user
folder), so the report and search keep finding the old captures.

**Building it yourself** on a Windows PC with 64-bit Python 3.10+: run
`build_exe.bat`. It makes its own `.build-venv`, builds `dist\ProjectSandwich\` and runs
the self-test on the result. The Hikrobot SDK is never put inside the exe: it is loaded
from the MVS installation when the app starts.

## Requirements

- Windows, **64-bit** Python 3.10+ (not needed for the .exe)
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
copy the `MvImport` folder next to `main.py` or `ProjectSandwich.exe` (it is git-ignored on purpose).

**Close MVS itself before starting this app**: only one program can hold the camera.

### Try it without the camera

```
python main.py --demo panel     six boards joined in a panel, with a panel code
python main.py --demo cut       six cut boards on a white table; every second batch has a damaged label
python main.py --demo single    one item at a time
```

The exe takes the same option: `ProjectSandwich.exe --demo panel`. Demo mode uses
synthetic boards and its own `profiles_demo.json`, so it never touches your real
product profiles.

## Product profiles (the rules)

Every product gets a profile, chosen in the **PRODUCT** box at the top. **Profiles…**
edits them:

| Field | Meaning |
|---|---|
| Board SN is a | **1D barcode** or **2D code** (QR/DataMatrix). One product never mixes them |
| SN pattern | A regular expression the SN must match, e.g. `^\d{8}$` (exactly 8 digits). Presets are in the list (*Letters and digits (no -)* takes no dash; *Letters, digits and -* does); type a code from a label in **Test** to check it |
| Codes in view | The codes the camera read in the last 10 seconds. Picking one puts it in **Test**, which also checks its type (1D/2D). **Use as SN** sets *Board SN is a* and the *SN pattern* from it: the same digits, letters and other characters in the same places, e.g. `1234B56B7654321-000008` gives `^\d{4}[A-Z]\d{2}[A-Z]\d{7}-\d{6}$`. Edit the pattern if the SN's length can vary |
| Panel | **Panel code required**: the panel's 2D code must be read and becomes the folder title. Turn it off for boards that are already cut |
| Panel pattern | Optional rule for the panel code. Empty = any 2D code that is not on a board |
| Boards in view | How many boards to expect (0 = however many are there). A different count raises the alert |
| Background difference | For cut boards: how different a board must look from the table. Raise it if shadows become "boards", lower it if a board is missed |
| Outline buffer | Extra space round every board outline, on each side, as a % of the board's shorter side (default 10%). The outline on screen **is** the crop that gets saved, so raise it until the whole board, connector included, sits inside the outline |

A label usually has several codes. On a typical memory-module label, for example, there are the SN
(`12349524`), the UPN, the customer part number and `7654321`. With 1D + `^\d{8}$`, only
the SN qualifies. Turn on **Settings → Show every barcode** to see all codes on screen
while you work out a rule.

**Setting up a new product**: put one of its boards under the camera, open **Profiles…**,
pick the board's SN under **Codes in view** and press **Use as SN**. When codes are read
on the boards but the profile takes none of them as SN (wrong code type or pattern),
each board shows the code it read with **NOT AN SN**, and the alert says which code and
which rule, e.g. *Board 1: read 1234B56B7654321-000008 (DataMatrix), but it is not an SN
for this product (2D code, pattern ^[A-Z0-9]+$)*. That is only said while no board in
view has its SN read; otherwise a board without SN is simply **NOT READ**.

The scan area and the barcode image settings (both set in **Barcode edit**), the learned board size and the
learned normal picture (see *Image quality check*) are stored per profile too.
Profiles live in `profiles.json` next to the app (not tracked by git). Each profile
also has its own SN list (see *SN list*).

## How boards are found and numbered

**Cut boards (panel mode OFF).** Each board's outline is found from the background:
the background colour is measured at the edge of the picture, everything clearly
different is a board, and boards that touch are split at their SN codes. No teach
step, and it works on another plain background colour too. A board-sized shape with
no readable code is still a board, shown as **NOT READ**. So is a **bigger** one lying wholly
in the picture: boards of several kinds on one tray (e.g. a memory module 4 times the size of
the labelled strips beside it). A big shape that comes in from the edge of the picture (a
hand, a cable) is not a board. A white label running right across a narrow board on a
white tray looks like background, so on its own it would cut the board in two; round every
code read, the board on both sides of the label is joined up again (tested on synthetic
strip boards only, not yet on the real camera). Tested on boards cut out of
a real panel photo and scattered at random angles: every board found, overlap with the
true outline 99.5%.

**Boards at any angle.** A long, thin 1D barcode is read along straight lines across
the picture. Once a board lies more than a few degrees off square, no such line crosses
all of its bars, so the label is missed **however sharp the picture is** (on synthetic
boards: every SN read up to 12 degrees, a third at 20, none at 30 or 45). Blur is not the
cause, which is why a blurred picture of straight boards can still be read while a sharp
picture of tilted boards is not. So every board that has an outline but no SN yet is
**turned upright by its own outline and read again** from the full-resolution frame:
on the same synthetic boards, all six read at every angle (about 25 ms for six boards).
A scan spends at most 0.25 s on this; a board not reached is first in line next scan,
and reads add up across scans as usual. There is nothing to set, and boards read
straight-on cost nothing extra. Two tilted boards that touch are split once both SNs
are read. It works from outlines: always for cut boards; a joined panel is expected to
lie square (in a jig), since a panel turned so far that none of its SNs is read
straight-on has no outlines to turn.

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
python main.py          (or double-click run.bat, or ProjectSandwich.exe)
```

| Control | What it does |
|---|---|
| **PRODUCT** / **Profiles…** | Pick or edit the product profile (rules above) |
| **START / STOP** (F2) | Arms / disarms auto-capture. While stopped nothing is saved, but reading continues on screen |
| **CAPTURE / CANCEL** (F2) | In place of START / STOP when *Auto detect* is off (see *Capturing at the press of a button*): reads the boards in view and captures them once; pressed again while it is still reading, cancels |
| **Snap** (F6) | Takes the picture first, then reads and captures it (see *Snap and Import image*). Pressed again (**Live**), or Esc: back to the live view |
| **Import image…** | The same with a picture from a file |
| **Picture edit** (F4), bottom right | Sharpen, noise reduction, local contrast… for the saved pictures (see *Picture edit* below). Reads **Picture edit: ON** while any setting is on. **TOP / BOTTOM** for a product with the bottom camera |
| The small view in the corner | Only for a product that captures the bottom too: the other camera. **Click** it to make it big (the big one keeps zoom); outlines, clicking boards and Barcode edit are on the top camera |
| **Barcode edit** (F3) | The product's scan area and barcode image settings (see *Barcode edit* below). Drag on empty space to draw the scan area, drag inside to move, drag a handle to resize; Enter or **Done** = keep, Esc or **Cancel** = keep the old ones, **Clear box** = scan the whole picture |
| Hover a board | Shows its full SN. Otherwise a board shows only its number, and what is wrong with it if anything, so that long SNs do not cover the picture. The saved `_labeled` picture has every SN on it |
| Click a board | Type or scan its SN (a handheld scanner works like a keyboard). Typed SNs are shown amber and marked `manual` in the files |
| **Zoom**: mouse wheel, **− / + / Fit** above the picture, or `+` `-` `0` keys | Zooms about the mouse. Drag to move the zoomed picture (right-drag also works while editing the scan area); double-click or `0` = whole frame. Zoomed in, the picture comes straight from the full-resolution frame, so you see the real sensor pixels: good for checking focus and labels. Clicking boards and editing the scan area work while zoomed |
| **Enter panel code** / red panel chip | Type or scan the panel code when it cannot be read |
| **Capture anyway** | Save what is in view now, even with unread boards (saved as `NOT_READ`) |
| **Single board, typed** + **Capture now** | For one board whose label cannot be read at all |
| **SN LIST**: **Import… / Missing… / Clear** | The lot's expected SNs (see *SN list*) |
| **Find** box, or Ctrl+F | Search the capture reports for an SN or panel code (see *Capture report and search*) |
| **Reconnect** (F5) | Re-opens the camera, e.g. after re-plugging a cable |
| **Settings** | **General**: output folder, camera, timing, **Open log folder**. **Alerts**: the banner and sound, and what to do about each problem. **Bottom camera**: the second camera and its calibration |

### Barcode edit

**Barcode edit** (F3) sets, per product, where to look for barcodes (the scan area) and
how the picture is adjusted before its barcodes are read. While it is on, the live view
shows the picture **the way the barcode reader sees it** (grey, with the settings
applied, e.g. inverted when *Invert* is ticked), marks every code read, and the panel on
the right says how many codes are read in the scan area **with these settings and
without them** (green = better, amber = worse). Nothing is captured meanwhile.

![Barcode edit: noise reduction makes the specked labels readable, 12 codes instead of 3](docs/barcode-edit.png)

| Setting | For |
|---|---|
| Invert | Light code on a dark surface (white print, laser-etched). Needed for **1D** barcodes with light bars; it stops ordinary dark-on-light 1D barcodes being read. QR and DataMatrix are read either way |
| Brightness | A picture that is too dark or too light |
| Contrast | A pale, washed-out print |
| Gamma (mid-tones) | Above 1 lifts dark tones, below 1 darkens light ones, without clipping black or white |
| Sharpen | A slightly blurred code. Too much makes noise look like code |
| Even out lighting | Glare or shadow across a glossy label (local contrast) |
| Noise reduction | Specks: dust, a rough print, sensor noise. **Light** for any code; **Strong** for 2D codes only (it smears thin 1D bars) |

**Done** saves the scan area and the settings into the product's profile; **Cancel**
(Esc) keeps the old ones; **Reset all** turns every setting off. When a
product has settings, the live view says so above the picture (e.g. *barcode image:
noise reduction light, brightness -60*).

**Only what the barcode reader sees changes.** The live view in production, the board
outlines, the quality check (blur / exposure) and the saved pictures all stay the
camera's own picture. Start with the camera itself (exposure, focus, light; see *Getting
a clear picture*) and use these settings for what is left. Each setting costs a little
time on every scan; on a 26 MP frame read straight on: brightness / contrast / gamma
about +10 ms, sharpen +20 ms, light noise reduction +15 ms, strong +35 ms, even out
lighting +45 ms (about 90 ms without settings, 165 ms with all of them).

### Picture edit

**Picture edit** (F4, or the button at the bottom right) sets how the **saved pictures**
are made sharper and clearer. While it is on, the live view shows the picture **exactly as
it will be saved**: zoom in on a label or a solder joint (mouse wheel) to judge it at the
real pixels, and hold **Hold: original** to see the camera's own picture.
Nothing is read or captured meanwhile, so the picture has no outlines over it.

![Picture edit: a soft, grainy label zoomed to 400 %, with light noise reduction and sharpen 1.0](docs/picture-edit.png)

| Setting | For | Start with |
|---|---|---|
| Sharpen | Crisper edges, print and solder joints. Too much gives bright halos along edges and makes grain look like detail | 0.5-1.0 |
| Sharpen radius | The size of the detail sharpened: 1 px for a picture in focus, 1.5-2 px for a slightly soft one | 1.0 px |
| Noise reduction | Grain (sensor noise, high gain). Edge-preserving: edges and print stay. Comes before sharpening, which makes grain stronger. **Strong** also smooths very faint print: for a grainy picture only | Light |
| Local contrast | Brings out faint print and markings, in shadow and in light alike. It makes grain stronger too: use it with noise reduction | 1-2 |
| Brightness / Contrast / Gamma | A picture that is too dark, flat or light (better: exposure or light) | - |
| Colour | Colour strength: above 1 more vivid, below 1 paler, 0 grey | 1.0 |

**Done** (or F4 again) saves the settings for **every product** (in `settings.json`,
under `picture`); **Cancel** (Esc) keeps the old ones; **Reset all** turns every setting
off. With any setting on:

- every picture of a capture (full, labeled and every board's crop) is saved through
  them, and the camera's own full picture is kept too, as `…_attempt_N_original.jpg`;
- each capture's `log.txt` says which settings were used;
- saving takes a little longer, in the background: on a 26 MP picture sharpen is about
  0.1 s, light noise reduction 0.15 s, strong 0.2 s, local contrast 0.2 s, everything at
  once about 0.5 s (plus writing the extra `_original` file).

**A product with the bottom camera** gets **TOP / BOTTOM** at the top of the panel: each
camera has its own settings (the bottom one's in `settings.json` under
`bottom_camera.picture`). **BOTTOM** makes the bottom camera big and shows its picture as
it will be saved; clicking the small view does the same. **Done** keeps both, **Cancel**
neither. With a bottom setting on, the bottom camera's own picture is kept too, as
`…_bottom_original`.

#### Beauty (faces), just for fun

**✨ Beauty ▸** under the colour settings opens a section of its own, for pictures of
people: it changes **only the faces** in the picture (found by themselves), never the boards.

| Setting | Does |
|---|---|
| Smooth skin | Softens pores, spots and fine lines; eyes, brows and lips stay sharp (30-60 looks natural) |
| Brighter skin | Lighter, more even skin |
| Skin tone | Cooler (left) or warmer, rosier (right) skin |
| Blush | Soft pink on the cheeks |
| Lip colour | Redder, fuller lips |
| Bright eyes | Brighter, crisper eyes and lashes |
| Bigger eyes | A gentle zoom on each eye (above 60 looks like a cartoon) |
| Slim face | Pulls the cheeks and jaw gently inwards |

**Quick look…** sets them all at once (*Natural*, *Soft*, *Glam*) to fine-tune from;
**Reset beauty** turns them off and keeps the other settings. The button reads
**✨ Beauty: ON** while any of them is on, and the section then always shows. They are kept
with the other Picture edit settings (per camera) and go into `log.txt` as `beauty: …`.
The faces are found by YuNet, a small face finder that comes with the app
(`assets/models`, MIT licence) and runs in OpenCV: no extra install. A picture without a
face is saved exactly as without these settings.

With every setting off (the default) the pictures are saved exactly as before.
**Software cannot add detail the lens and sensor never caught**: focus, aperture, light
and a short exposure come first (see *Getting a clear picture*). The blur and exposure
check keeps judging the camera's own picture, so sharpening never hides a focus problem.

### What happens automatically

1. Every board in view is read and numbered; the list on the right shows each board's
   SN (red = not read yet).
2. When **every board has an SN** (and the panel code is there in panel mode, the
   count is right if the profile sets one, every SN is in the SN list if one is
   imported, and every picture is sharp and well exposed), a countdown starts so you can
   finish positioning; then one full-resolution picture is taken and saved (below).
3. If a problem lasts *Alert after* seconds (a board unread, an SN not in the list, a
   blurred picture...), the **red banner** says which board and why, and the app beeps
   every few seconds until it is fixed (click the board, or **Capture anyway**, which
   saves anyway and records the problem in the report and the log). What each kind of
   problem does is up to you: see *Alerts*.
4. The same boards are not captured again while they sit there. Take them away for
   *Barcode gone before re-capture* seconds and they can be captured again, as
   `_attempt_2` (nothing is overwritten). By default they are then held as duplicates
   first (see *Duplicate SNs*); with that alert on *Ignore* the status only says so
   before the shot.

### Capturing at the press of a button (Auto detect off)

**Settings → Auto-capture → Auto detect** (on by default) can be switched off when the
operator wants to decide when the picture is taken. START / STOP then becomes
**CAPTURE (F2)**:

- **Before the press nothing is read**: no outlines, no labels, no countdown, and the PC
  is idle. The live view still moves. The status says **READY**.
- **CAPTURE** reads the boards in view from that moment and captures them **once**, as
  soon as every board has its SN (and everything else in step 2 above is right), with no
  countdown. The same boards still in view are read again by the next press: they are
  held as duplicates, and **Capture anyway** saves them as `_attempt_2`.
- **A problem holds the press, the same as in auto**: a board without an SN, an SN not
  in the SN list, a blurred picture... turns red and, after *Alert after*, the red banner
  and beep say why. Click the board to type its SN, or **Capture anyway**. The button
  says **CANCEL (F2)** meanwhile; pressing it gives up without saving.
- If no board is found within 5 s, the status says **NOTHING CAPTURED** and why (no
  board in view, or a barcode too small or blurred to read), and nothing is saved.
- After the capture the result is shown for a moment, then reading stops and the
  outlines go until the next press.

*Delay after barcode is read* and *Barcode gone before re-capture* only apply to auto
detect, so they are greyed out while it is off. *Single board, typed* + **Capture now**
works either way. The report's *Trigger* column says `CAPTURE button` for these captures.

### Snap and Import image

**Snap (F6)** freezes the newest picture of the camera (and of the bottom camera, for a
product that captures the bottom, at the same moment) and then reads the barcodes from
that still. The boards can be moved away at once.

- When every board has its SN and nothing is wrong, the still is captured by itself, with
  no countdown, and the live view comes back. It works while the app is STOPPED too, and
  START / STOP is afterwards as it was.
- A problem holds it, as with CAPTURE: click a board to type its SN, or **Capture anyway**.
  **CAPTURE (F2)** reads the same picture again, for example after a change in *Barcode
  edit*. **Live (F6)** or Esc drops the picture without saving.
- If the bottom camera was not ready at that moment, the snapshot is held for it. It is
  never saved with a bottom picture taken later.

**Import image…** does the same with a file (jpg, png, bmp, tif), also with no camera
connected. For a product that captures the bottom it then asks for the bottom picture;
Cancel means without one. Choosing a `…_full` or `…_original` picture this app saved takes
the `…_bottom` picture beside it without asking.

- *Rotate / flip* is applied to an imported picture as to the camera's, except to pictures
  this app saved (`…_attempt_N…`): those were turned already.
- The product's scan area applies too. If it does not fit the picture, change it in *Barcode
  edit* or use another product.
- The bottom boards are matched by their outlines, never by the calibration.
- An imported picture does not teach the product's normal picture or board size.

The report's *Trigger* says `snapshot` or `imported picture`, and `log.txt` names the file.

### Duplicate SNs

An SN that was captured before is marked red, **DUPLICATE**, and the capture is held; the
banner says when it was saved (and under which panel code). **Capture anyway** saves it as a new
attempt. *Single board, typed* asks first.

**Settings → Alerts → Duplicate SNs**:

| Setting | What is checked |
|---|---|
| **Check for duplicate SNs** off | Nothing: two boards with one SN in the same picture are not held either (the report still marks those `(ignored)`) |
| On, **This picture only** | The same SN on two boards in the live view, snapshot or imported picture. Earlier captures do not matter |
| On, **This picture + all earlier captures** (default) | Also every SN captured before |

*What to do about each problem* in the same tab sets *Hold silently* or *Ignore* for each of
the two kinds. For earlier captures:

- Every capture report in the output folder counts (`_reports/captures_*.csv`), for all
  products and all days. Deleting a board's pictures does not make its SN new again. Another
  output folder starts afresh.
- The boards just captured are not duplicates while they still lie in view.
- An SN on two boards in the same picture is its own alert (*Same SN on more than one
  board*).
- PCs that save to different output folders do not know each other's SNs. With a shared
  folder, each reads the others' reports when it starts.

### Saved files

**Panel mode ON**

```
{output}/1234T56T7654321-000626/                      the panel code
    1234T56T7654321-000626_attempt_1_full.jpg         the whole picture
    1234T56T7654321-000626_attempt_1_labeled.jpg      numbers + SNs + outlines drawn on it
    1234T56T7654321-000626_attempt_1_boards.txt       No / SN / source / crop file / in SN list / quality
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

**With Picture edit settings on**, the folder with the `_full` picture (the panel's, or
`BATCH_…`) also gets `…_attempt_1_original.jpg`: the camera's picture before the
settings.

**A product with the bottom camera** (see *Two cameras*) adds, with the same names:

```
{output}/BATCH_12349524/BATCH_12349524_attempt_1_bottom.jpg   the bottom camera's whole picture
{output}/12349524/12349524_attempt_1_bottom.jpg               board's bottom (matched or calibrated)
{output}/1234T56T7654321-000626/01_12349524/12349524_attempt_1_bottom.jpg     the same, panel mode
```

**Every capture** also adds its boards to the day's report:

```
{output}/_reports/captures_2026-12-11.csv                 one row per board, see below
```

`boards.txt` is tab-separated, so it opens straight in Excel. Characters Windows does
not allow in folder names (`\ / : * ? " < > |`) become `_`; the files keep the original
text.

## SN list

For a lot whose serial numbers are known in advance, import the list and the app
checks every board against it.

**Import**: **SN LIST → Import…** and pick an Excel file (`.xlsx`/`.xlsm`), a `.csv` or
a `.txt`. The file needs **one column of SNs**; other columns and header rows are fine.
The app reads every sheet, takes the column where most cells match the product's
**SN pattern**, and shows what it found before using it ("119 SNs found in sheet 'Lot',
column B", plus repeated SNs, cells left out, and numbers it repaired). Repairs: an SN
that Excel stored as a number (`12349524.0`) or that lost up to two leading zeros
(`12349524` back to `0012349524` when the SN pattern needs 10 digits) is put back as text. SNs are compared ignoring case
and surrounding spaces.

**While capturing**:

- A board whose SN (read or typed) is **not in the list** turns red with
  **NOT IN LIST**. Auto-capture waits and, after *Alert after*, the red banner says
  "Board 4: SN 12349503 is not in the SN list (lot_0612.xlsx)". Take the wrong board
  away, or press **Capture anyway** to save it (recorded as *In SN list = no*).
- Typing an SN for a board warns at once when it is not in the list (the board then
  waits like any other board outside the list). **Single board, typed** asks before
  saving an SN that is not in the list.
- The card shows the progress, **"36 / 119 captured · 83 to go"**. **Missing…** lists
  the SNs not captured yet, with **Save as…** (`.txt` or `.csv`).

**One list per product**: switching the product switches the list. Importing again
(the next lot) replaces the list; SNs that are in both keep their "captured" mark.
**Clear** stops checking. Lists are kept in `sn_lists\<product>.json` next to the app,
so progress survives a restart. Without a list, every SN that matches the pattern is
accepted, as before.

## Image quality check

Every board is measured in every scan:

- **sharpness** of its SN label, cut from the full-resolution frame (variance of the
  isotropic Laplacian over the label's own area, divided by the label's contrast so a
  lighting change does not look like blur; a label lying at 45 degrees scores the same
  as a straight one),
- **brightness** of the board, and how much of it is **burnt out** (pure white).

The app **learns the product's normal picture** by itself, from boards in captures that
had no problems (the median of the last 40 boards). Until 5 boards are learned, only the
absolute limits apply. A board is held when, compared with normal:

| Problem | Rule |
|---|---|
| **BLURRED** | sharpness below 50% of normal (board or hand still moving, or the lens is out of focus) |
| **TOO DARK** | brightness below 60% of normal, or below 25 out of 255 at any time |
| **TOO BRIGHT** | brightness above 140% of normal |
| **OVEREXPOSED** | more than 30% of the board burnt out, or 15 points more than normal |

A held board is red with its problem (e.g. **BLURRED**), auto-capture waits and the red
banner follows, as for an unread board. Each board's value is the median of its last 3
scans, so one jerky frame does not trigger it. **Capture anyway** saves it and the
report records the quality.

**Focus meter**: zoom in on a board and the chip under the picture shows
**FOCUS 98% of normal** (before the normal picture is learned: the raw score, e.g.
"FOCUS 25.3 (learning normal, 3/5)"). Turn the lens focus ring for the highest value.

**After changing the lens, focus, lighting or exposure on purpose**, open
**Profiles…** and press **Forget** next to "Normal picture learned from N boards"; the
next good captures teach it again. The normal picture is only as good as the captures it
was learned from: **if a product's first captures were blurred, blurred is "normal"** and
is not held. Then press Forget, focus the lens with the focus meter, and capture 5 good
boards. To capture blurred, dark or bright pictures anyway, set those problems to
**Ignore** in **Settings → Alerts** (the report still records the quality).

**Updating from 1.4**: since 1.5 the sharpness is measured so that a tilted label is not
taken for a blurred one. The numbers are on the same scale, but each product's normal
picture is learned again from its next 5 good boards (until then only the absolute
limits apply).

## Alerts: what to do about each problem

**Settings → Alerts** lists every problem the app can find and, for each one, what it
does about it. The choice is the same for every product. The tab's left card,
**Banner and sound**, is the banner itself: **Alert** (red banner on or off), **Sound**
(beep while it shows) and **Alert after** (how long a problem must last before it shows);
switching the banner off makes every problem silent.

| Choice | The capture | The board | Banner and beep | Report and log |
|---|---|---|---|---|
| **Hold + alert** (default) | Waits until fixed, or **Capture anyway** | Red | Yes, after *Alert after* | Recorded |
| **Hold silently** | Waits until fixed, or **Capture anyway** | Red, and the status line says why | No | Recorded |
| **Ignore** | Goes ahead after the countdown, as if nothing were wrong | Normal colour (an unread board: amber) | No | Recorded, marked `(ignored)` |

| Group | Problem | With **Ignore** |
|---|---|---|
| Reading | SN not read | The boards are captured after the countdown; a board still unread is saved as `NOT_READ` |
| | Two different SNs on one board | The board is saved as `NOT_READ`; both SNs are in the log |
| | Same SN on more than one board | Both boards are saved under that SN (separate attempts, nothing overwritten) |
| | SN already captured before | The board is captured again as a new attempt (see *Duplicate SNs*) |
| | Panel code not read | Panel mode: the capture is saved as `NO_PANEL_<first SN>` |
| | Wrong number of boards | Only when the product sets *Boards in view*: the boards in view are captured |
| SN list | SN not in the SN list | The board is captured; the report says *In SN list = no* |
| Image quality | Image blurred / too dark / too bright / overexposed | Captured; the report's *Quality* column still names the problem |
| Cameras | Bottom camera not ready | Only for a product with *Capture the bottom too*: captured with the top picture only; the log says the bottom is missing |

Hover a problem in the tab for when it happens and what Ignore does. **All back to Hold + alert** undoes
every choice. Ignored problems are written to the report's *Problems* column with
`(ignored)`, the *Trigger* says `automatic (ignored: Image blurred)`, and the capture's
`log.txt` lists them. Boards with an ignored problem do not teach the product's normal
picture.

**Ignoring "SN not read"**: the countdown (*Delay after barcode is read*) is then the
time the app gives every label to be read, so keep it long enough for the slowest
board. An SN read just after the capture does not make the same boards a new capture.

A problem added in a later version appears in the tab by itself, set to **Hold +
alert**. **Updating from 1.5**: *Check blur and exposure* turned off becomes the four
image problems set to **Ignore**.

## Two cameras: top and bottom

The product lies on a **glass plate**. The main camera above it reads the barcodes and takes
the pictures as always; a **second Hikrobot camera under the glass** takes the product's
**bottom** with every capture. It is switched on **per product**: a product without
*Capture the bottom too* never opens the bottom camera, and its files are exactly as before.

![Two cameras: the bottom camera big, each board's outline and SN mapped onto it, the top camera small](docs/two-cameras-bottom.png)

### Setting it up

1. **Wiring.** Both cameras on USB 3.0, each on its **own USB controller** if the PC has one
   (a PCIe USB 3.0 card for the second one is cheap). The bottom camera only takes still
   pictures, so its default **3 fps** is plenty and leaves the USB link to the top camera.
   Any Hikrobot USB3 camera works; it may have a different resolution from the top one.
2. **Light under the glass.** Light the bottom from the sides (a ring or two bars at a low
   angle), keep the space under the glass dark, and tilt or shade so the camera does not see
   itself or the lamp mirrored in the glass. A plain, dark background **above** the glass
   (or the top light switched to the product) helps the bottom picture too.
3. **Settings → Bottom camera.** Choose the device (it is never picked by itself, and it can
   not be the top camera), then exposure, gain, white balance and gamma, like the top camera.
   **Save**. The top camera's *first camera found* never takes the bottom camera.
4. **Profiles… →** the product → tick **Capture the bottom too (bottom camera)** → **Save**.
   Choose that product: the bottom camera opens and shows small in the corner of the live
   view (**BOTTOM**). Click it to make it big; click the small top view to swap back.
5. **Turn the bottom view to look like the top view** (⟲ ⟳ ⇆ ⇅), or **calibrate**: see below.

### Rotate / flip a view

**⟲ ⟳ ⇆ ⇅** above the live view turn the picture of the camera shown **big**: 90° left, 90°
right, flip left - right, flip top - bottom. Each camera keeps its own setting. The picture is
turned as it comes from the camera, so the **saved pictures are as shown**, and the scan area,
the outlines and a calibration move along (nothing has to be drawn or calibrated again).
Barcodes are read in a flipped picture too. Not available during Barcode edit / Picture edit.

### Each board's bottom without calibrating

The bottom camera looks up, so its picture is a **mirror image** of the top one. Make the bottom
big and flip / rotate it until the boards lie as in the top view (usually one **⇆**). The app then
finds the outlines in the bottom picture, recognises the pattern of the top boards in them and
puts the same outline and SN on each: **BOTTOM · 6 of 6 matched**. Every capture then saves each
board's bottom in its SN folder. A board not found in the bottom picture gets its place from the
others.

![The bottom view flipped to look like the top: each bottom board has its SN](docs/bottom-matched.png)

- **Check it once**: put one board in a corner; it must be in the same corner in both views.
  Equal boards in a regular pattern look the same upside down, and the app cannot tell.
- When it is not sure (**NOT MATCHED**, with the reason when the bottom view is big), **no**
  board's bottom is saved, rather than one in the wrong folder; the whole bottom picture still is.
- Round boards work too: without a clear long side they are matched by where they lie and how big
  they are.
- It needs boards lying **separately** on a plain background in both pictures. For boards joined in
  a panel, or a busy background under the glass, calibrate: a calibration always comes first.

### Calibrate: each board's own bottom

Calibrated, the app knows where every spot of the glass is in the bottom picture, whatever
lies on it: it cuts out **each board's bottom** and saves it in that board's SN folder, and the
big bottom view shows every board's outline and SN (a quick check that it is still right).

![Calibrate: one board at several places on the glass; both cameras side by side](docs/calibrate.png)

1. Choose a product with *Capture the bottom too*, then **Settings → Bottom camera →
   Calibrate…**
2. Put **ONE** board on the glass, where both cameras see it whole.
3. **Add place**: both pictures get a numbered dot where the board is. Move the board to
   another place (the corners and the middle of the glass, turned a little each time) and
   **Add place** again: at least **4** places, 5-6 is better.
4. From 4 places the dialog shows the error of each place in px and draws every place's
   outline on the bottom picture: each outline should sit on its board. A place that does not
   fit is left out (and marked); a too large error says *high: calibrate again*. **Remove last**
   undoes a place.
5. **Save** in the dialog, then **Save** in Settings.

When the board is not found by itself in the bottom picture (a busy background under the
glass), tick **Click the board in the bottom picture myself** and click its middle after
**Add place**.

![Settings → Bottom camera: the camera, and the calibration's state](docs/settings-bottom.png)

A calibration belongs to one pair of cameras at one resolution each: after a camera is
changed, or its picture size is, the app says *calibrate again* (on the Bottom camera tab,
in the log, and in the capture's log.txt) and matches the boards by their pattern instead (above).

### What is saved

The top files are unchanged. The bottom ones have the same names plus `_bottom`:

| File | What |
|---|---|
| `…_attempt_1_bottom.jpg` next to `…_attempt_1_full.jpg` | The bottom camera's whole picture |
| `…_attempt_1_bottom_original.jpg` | Only with a bottom Picture edit setting on: the camera's picture before it |
| `<SN>/<SN>_attempt_N_bottom.jpg` (panel mode: `<PANEL>/01_<SN>/…`) | That board's bottom (matched or calibrated), with the same N as its top picture |
| `…_01_NOT_READ_bottom.jpg` | The bottom of a board whose code was not read |

Each board's bottom is **turned over left to right**, like the board in your hand turned over,
so its print reads normally, and it is at the **bottom camera's own resolution** (so its size in
pixels differs from the top crop's). `_boards.txt` gets a *Bottom image* column, `log.txt`
says when the bottom picture was taken against the top one (e.g. `Bottom taken: +0.12 s from
the top picture`), and the capture
report has *Bottom image* / *Bottom full image* columns (Search → **Open bottom**).

### When the bottom camera is not ready

Unplugged, still opening, or no picture for 2 s: the capture is held with the red banner
**Bottom camera not ready** (and its beep). Plug it back or press **F5 Reconnect**; the capture
then goes ahead by itself. **Capture anyway** saves the top only, and the log says *Bottom: not
captured*. *Settings → Alerts → Bottom camera not ready* can hold silently or ignore it instead.

### Picture edit for the bottom

**Picture edit (F4)** shows **TOP / BOTTOM** for such a product: the bottom has its own
settings (sharpen, noise reduction…), kept with the bottom camera in Settings. See *Picture
edit*.

### Troubleshooting two cameras

| Problem | What to do |
|---|---|
| *Choose the bottom camera in Settings → Bottom camera* | No device chosen yet, see step 3 |
| The top camera's live view stutters with both cameras | Lower the bottom camera's frame rate (2 fps), or put it on another USB controller |
| *Calibrate…* is greyed out | Choose a product with *Capture the bottom too* first (the camera opens then) |
| **BOTTOM · NOT MATCHED** | Make the bottom big to read why: flip / rotate it to look like the top view, spread the boards out, light the bottom so every board stands out, or calibrate |
| The outlines in the bottom view miss the boards | A camera or the glass moved: calibrate again |
| *Bottom crops: not made - calibrated for … pictures* | A camera or its resolution changed: calibrate again |
| The bottom picture shows the camera or lamp mirrored | Move the light further to the side, darken under the glass |

## Capture report and search

After every capture, one row per board is added to
`{output}/_reports/captures_YYYY-MM-DD.csv` (a new file each day). It opens straight in
Excel (UTF-8 with BOM; text that Excel would run as a formula is written with a leading
`'`).

| Column | |
|---|---|
| Date, Time, Product | When, and the product profile |
| Capture, Panel | The capture's folder name (panel code, `BATCH_<SN>`, or the SN of a single board) and the panel code |
| Board No, SN, SN source | Board number, its SN, and `read`, `typed` or `not read` |
| In SN list | `yes`, `no`, or empty when no list is imported |
| Sharpness, Brightness, Quality | The measured values, and `ok` or the problems (`blurred`...); empty when not measured |
| Trigger, Attempt | `automatic (every board read)`, `capture anyway (operator)` or `manual entry` (single board, typed); the attempt number |
| Crop image, Full image | The files, relative to the output folder |
| Problems | What was wrong with that board (or the whole capture) when it was saved |
| Bottom image, Bottom full image | The board's bottom and the bottom camera's whole picture (*Two cameras*); empty without |

A day's file started by an older version (without the last columns) is left as it is: that
day's new rows go to `captures_YYYY-MM-DD_2.csv`. Search reads both.

**If the report is open in Excel**, Windows locks it. The app keeps the new rows,
shows an amber note, and writes them as soon as the file is closed (it retries every 20
seconds and on the next capture). Rows that are still waiting when the app closes are
written into the log, so nothing is lost.

**Search**: type part of an SN or panel code in the **Find** box (RECENT CAPTURES) or
press **Ctrl+F**. Every report in the output folder is searched, newest capture first
(up to 500 rows). Select a row and **Open image** (or double-click), **Open full
picture**, **Open bottom** (the board's bottom, else the whole bottom picture) or **Open
folder**.

## Log

`logs\app.log` next to the app records what happened and every error: start-up
(version, camera settings), the camera connecting, disconnecting and reconnecting, each
capture saved (boards, trigger), failed saves, each alert with its problems, typed SNs
and panel codes, **Capture anyway**, product and settings changes, SN list imports, and
any unexpected error with its details. One file per day, the last 30 days are kept.
**Settings → Open log folder** opens it. When reporting a problem, send that day's log.

## Settings

| Setting | Meaning |
|---|---|
| Output folder | Where the folders are created |
| Image format | JPEG (default) or PNG (lossless). See *Getting a clear picture* |
| JPEG quality | 1-100. Only used for JPEG |
| Device | Which camera, by serial number. "Automatic" uses the first one found |
| Exposure / Gain | Auto, or fixed values. For repeatable pictures under steady lighting, fixed is better than auto. Changes apply live |
| White balance | *Camera default* leaves it as the camera has it. *Auto* / *Off* are sent to the camera. **Balance now** measures it once (point the camera at a white or grey sheet first) |
| Gamma | Tick *Set* to send a gamma value (0.1-4.0) to the camera |
| Frame rate cap | Default 10 fps; barcodes do not need more and it keeps the USB link comfortable |
| Auto detect | On (default): the boards are read all the time and captured by themselves once START is pressed. Off: nothing is read until **CAPTURE** (F2) is pressed (see *Capturing at the press of a button*) |
| Delay after barcode is read | Countdown before the shot (auto detect only) |
| Barcode gone before re-capture | How long the boards must be out of view before they can be captured again (auto detect only) |
| Identical reads required | How many times an SN must be read on a board before it counts |
| **Alerts** tab | The red banner, its beep, *Alert after*, and Hold + alert / Hold silently / Ignore for each problem (see *Alerts*) |
| **Bottom camera** tab | The camera under the glass: device (chosen by hand, never the top one), exposure, gain, white balance, gamma, frame rate (default 3 fps), and **Calibrate…** (see *Two cameras*) |
| Show every barcode | Marks every code, not just the SNs (hover one to see its text), and reads every barcode type on every scan (slower): a setup aid for writing profile rules |
| **Open log folder** | Opens `logs\` (see *Log*) |

Settings are stored in `settings.json` next to the app (created on first run, not
tracked by git). It is written whole and then swapped in, so a power cut while saving
leaves the old file; one that cannot be read is kept as `settings.json.bak` and the
defaults are used (the same goes for `profiles.json`). If the camera refuses a setting,
an amber **"N camera settings not applied"** label appears next to the camera name;
`python list_cameras.py --features` shows what it supports.

## Camera notes

- The MV-CH250-90VC has a **global shutter**, so a still board is captured sharply; the
  countdown is only there to let you finish positioning.
- The app asks the camera for raw **8-bit Bayer** and converts it itself, which is the
  lightest format over USB. Only the scan area is converted for reading and only the
  saved picture at full size, so the window stays responsive. Measured on a 26 MP frame
  in the sandbox (4 cores), whole picture: nine cut boards, four of them at an angle,
  ~0.19 s a scan with the outlines (~0.8 s in 1.6.0, which looked for every barcode
  type); a panel of eight with its 2D code ~0.27 s. A scan area round the boards is
  faster still.
- Use manual or fixed focus; autofocus hunting between shots gives inconsistent sharpness.

## Getting a clear picture

What makes a picture clear is mostly physical: **lens focus and aperture, lighting,
a short exposure, and distance**. Software cannot add detail that was never captured.
What the app does to the saved picture:

- It converts the raw Bayer data to colour with OpenCV's **edge-aware** method (about 7%
  lower colour error than the plain method on a synthetic test: small but real).
- It does **not** sharpen or denoise unless you turn that on in **Picture edit** (F4),
  and then it keeps the camera's own picture too (`…_original`). It never "AI-enhances":
  that invents detail.

**The camera's own Sharpness setting** (in MVS) does not apply here: the app takes the
camera's raw Bayer data, which carries all the detail and keeps the USB link fast, and the
camera only sharpens the colour formats it makes itself. Picture edit does that job on
the PC instead.

**In order, for a sharper picture:** focus on the labels (zoom in, watch the focus meter),
close the aperture a little (more depth of field), add light so the exposure can be short
(no motion blur) and the gain low (no grain), and only then Picture edit: a little noise
reduction, then *Sharpen* 0.5-1.0.

**White balance and gamma.** The app leaves them alone by default. If colours look off,
compare with the same scene in MVS, then try *White balance: Auto* or **Balance now**.

**PNG vs JPEG.** PNG keeps every pixel exactly but files are several times larger and a
26 MP picture can take a few seconds to write. Use it if you need exact pixels (for
example, to train or measure on the images); otherwise JPEG is the sensible default.

## Barcode formats and size

Decoding uses `zxing-cpp` (QR, DataMatrix, Code128, Code39, Aztec, PDF417, EAN/UPC, ITF
and more). If it is not installed the app falls back to pyzbar, then to OpenCV (QR
codes only); the active decoder is shown above the live view.

Looking for every type zxing-cpp knows takes most of a scan's time on a 26 MP picture,
so a scan looks only for the types the product needs: every 1D type for a 1D SN,
DataMatrix and QR (Micro QR and rMQR included) for a 2D SN, and DataMatrix and QR for
the panel code. While something is missing (no boards, a board without SN, no panel
code) every type is read once every 3 seconds; an SN or panel code of another type found
that way (a PDF417 panel code, say) is read on every scan from then on, and the log
says so. *Show every barcode* reads every type on every scan. (zxing-cpp older than 3.0
cannot be told which types to read, so it reads every type: `pip install -U zxing-cpp`.)

A linear (1D) barcode needs roughly **2 pixels per narrow bar** to decode. When the app
sees a barcode it cannot read, it says so (**BARCODE UNREADABLE**, amber dashed box). If
labels are too small in the picture, move the camera closer or use a longer lens. A
small panel DataMatrix needs the same: in a 2000-pixel phone photo of the panel it could
not be read, in the 26 MP camera picture it was.

## Troubleshooting

**The saved pictures look soft or grainy**: first focus, light and exposure (see
*Getting a clear picture*); then **Picture edit** (F4): *Noise reduction* Light for
grain, *Sharpen* 0.5-1.0 for soft edges, *Local contrast* 1-2 for faint print. Zoom in
on a label and hold **Hold: original**. Bright halos along edges
mean too much *Sharpen* or too big a radius.

**Codes on a noisy, pale, glossy or dark label are not read** (the camera is already as
good as it gets): open **Barcode edit** (F3), try *Noise reduction*, *Sharpen*, *Even out
lighting* or *Contrast*, and keep what turns the count green. Light codes on a dark
surface: *Invert* (1D barcodes need it; QR and DataMatrix do not).

**The live view is slow or lags**: read the chip at the top right of the live view,
e.g. `LIVE · 10 fps · 2.3 scans/s`.
- *fps* is how many pictures a second the live view shows. The picture has its own
  thread, so it follows the camera (its frame rate cap) and never waits for the barcode
  reading.
- *scans/s* is how often the boards' barcodes are read. Many boards, boards lying at an
  angle and a slower PC make each scan take longer. The outlines and SN labels then
  follow a moving board a little behind the picture, and line up again as soon as it
  lies still. Capturing waits for the scans as before.
- **`camera only 3 fps`** in amber (also written to the log): the camera itself
  delivers few frames, so a faster PC will not help. Plug it into a blue USB 3 port
  straight on the PC (no hub or extension), and check that the exposure time is not
  long.

(Up to 1.7.1 the live view showed a picture only after each scan, so it moved at the
scan rate.)

**A board is never found (cut boards)**: make sure it lies on the plain background
wholly inside the picture (a board much bigger than the others is only taken when it does
not touch the edge); lower *Background difference* in the profile. **Shadows or dirt
become boards**: raise it. **Every outline is one huge shape, or boards' outlines run into
the table**: the background is measured at the edge of the picture, so dark corners (a lens
that does not light the whole sensor) or two sheets of a different white make it uneven:
raise *Background difference* (around 50 for dark corners), or better, one evenly lit sheet.

**Panel boards get no crop**: the product has not been learned yet. Capture that
product's boards cut once with panel mode OFF; see "Board size learned" in Profiles….

**The wrong code is taken as the SN**: tighten the profile's SN pattern, and check the
code type (1D/2D). Use *Show every barcode* and hover a code to see what it contains.

**Every board shows NOT AN SN (or NOT READ) though the codes are clearly there**: the
profile's SN rule does not take them. Most often the pattern leaves out a character the
SN has: `^[A-Z0-9]+$` takes no `-`, so `1234B56B7654321-000008` is not an SN for it. Or
*Board SN is a* is 1D while the SN is a DataMatrix (or the other way round). In the panel
mode, a 2D SN the profile does not take is read as the panel code instead. Fix: Profiles…
→ **Codes in view** → pick the SN → **Use as SN** → Save.

**"Expected 6 boards, found 5"**: one board is not in view or not found; check the scan
area covers all boards, or set *Boards in view* to 0.

**"Hikrobot MVS SDK not found"**: install MVS, make sure the development samples are
included (the folder `...\MVS\Development\Samples\Python\MvImport` must exist), or point
`HIKROBOT_MVIMPORT_DIR` at your copy.

**"could not load the MVS runtime ... MvCameraControl.dll"**: MVS is not installed, or
Python is 32-bit (use 64-bit Python; the .exe is always 64-bit), or MVS was installed
after the app or the terminal was started: start it again.

**"No Hikrobot USB camera found"**: check the cables and USB 3.0 ports. Windows Device
Manager should list the camera under the USB3 Vision devices.

**"Could not open the camera (0x80000203)"**: another program has it. Close MVS or any
other camera software, re-plug, press F5.

**Camera opens but there is no picture / "stopped responding"**: usually a weak USB
link. Use short, good USB 3 cables straight into the PC (not through a hub) and lower the
frame rate cap.

**"N camera settings not applied"**: hover the label for which one, and run
`python list_cameras.py --grab --features`.

**SN list import finds 0 SNs, or the wrong column**: the SN column is the one whose
cells match the product's *SN pattern*; type an SN from the file into **Test** in
Profiles… to check the pattern. If Excel dropped more than two leading zeros, format
the column as Text in Excel and enter the SNs again (or export them as `.csv` from the
original source).

**A tilted board stays NOT READ**: it is turned upright and read again within a scan or
two. If it stays red, its outline is wrong (shown on screen; adjust *Background
difference*) or the label is too small or blurred to read at all. Laying the board
square always helps, and the operator can still click it and scan the SN.

**Blurred pictures are captured without a BLURRED warning**: the normal picture was
learned from blurred captures. Press **Forget** in Profiles…, focus the lens (zoom in,
focus meter), and capture 5 good boards.

**A board shows BLURRED / TOO DARK but looks fine**: the normal picture was learned
under a different focus or light. Press **Forget** in Profiles… so it is learned again,
and check the lens with the focus meter (zoom in). As a last resort, set that problem
to **Ignore** in **Settings → Alerts**.

**Amber "The capture report is open in another program"**: close the report in Excel;
the waiting rows are written within 20 seconds. To look at today's report while
capturing, open a copy of it.

**SAVE FAILED stays on**: the picture was not saved, and the message says why (the output
folder is missing or read-only, the disk is full...). Fix it, then press **Capture
anyway**; or take the boards away and put them back. If `profiles.json` or
`settings.json` cannot be written, the change still applies until the app is closed and
`logs\app.log` says why.

**The .exe does not start, or closes at once**: look in `logs\app.log` next to the exe,
run `ProjectSandwich.exe --self-test --report self-test.txt`, and make sure the folder is
writable (not under `C:\Program Files`).

## Tests

```
pip install -r requirements-dev.txt
pytest
```

The suite (675 tests) needs no hardware and no display, and runs on Windows on every
push (GitHub Actions, before the .exe is built). Board finding, numbering, rules,
tracking, the capture logic and saving run on synthetic boards drawn by
`synthetic_boards.py`; the window is driven end to end with a stage camera. The Hikrobot
layer is tested against `tests/fake_mvimport/`, a stand-in that copies the real
wrapper's API shape. SN lists are tested with real `.xlsx` files written by openpyxl,
the quality check with boards blurred, darkened and brightened on purpose. **None of
this proves the real camera behaves identically**, so on the machine with the camera,
run `python list_cameras.py --grab --features` once (from source) and do a first real
capture before production.
