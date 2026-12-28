<div align="center">

<img src="assets/app_icon.png" alt="BF5 Edit Tool logo" width="128">

# Battlefield Auto-Edit for DaVinci Resolve (BF5 Edit Tool)

**Bookmark every kill. Cut the dead air between them.**

![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![OpenCV](https://img.shields.io/badge/OpenCV-computer%20vision-5C3EE8?logo=opencv&logoColor=white)
![CustomTkinter](https://img.shields.io/badge/UI-CustomTkinter-1f6feb)
![DaVinci Resolve](https://img.shields.io/badge/DaVinci%20Resolve-scripting%20API-233A51)
![Tests](https://img.shields.io/badge/tests-768%20unittest-brightgreen)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)

</div>

A dark-mode Windows desktop app that automates the "find the kill, mark the kill" part of a
Battlefield V edit -- and the "cut the boring bits" part too. It scans a gameplay recording for the
kill-confirmed skull in the kill feed (any colour you teach it, white **and** gold included), groups each
appearance into one event, creates a marker for each one on your DaVinci Resolve timeline, and can cut the
long stretches with no kill out into a new, shorter timeline. Everything runs locally -- no cloud, no
internet needed after installing the dependencies.

**Highlights**

- **Computer vision pipeline** (OpenCV + NumPy): multi-template shape matching plus colour-aware
  matching, neighbour-frame validation to reject one-frame flashes, and an event state machine that
  turns detections into one bookmark per kill.
- **Video editor automation**: sends the markers straight to the open DaVinci Resolve timeline through
  Resolve's scripting API, and writes CSV/TXT/JSON result files. Lost bookmarks can be loaded back from those files
  and sent again, with no second scan.
- **Dead-air cutting** (the DELETE DEAD AIR tab): finds the long gaps between kills and either splits a Resolve
  timeline there like Ctrl+B (quiet pieces coloured, you delete them) or builds a shorter timeline without them and can
  render it to a video file (adding the recording to Resolve's Media Pool itself if it isn't there). Each join is cut in
  the middle of a turn that carries on in the next scene (phase-correlation camera motion), preferring fast and long
  turns. It also reads the ammo counter, so a cut waits for the reload after a kill and death screens are left out.
  A second button, CUT THE SCENE, cuts after the reload on the next spin and comes back 10 to 15 seconds before the
  next kill, earlier while you are still shooting.
- **YouTube Shorts** (the EDIT YOUTUBE SHORT tab): finds a clip round every kill that loops (it starts halfway through
  a turn before the first shot and ends halfway through a turn the same way after the reload, at least about 15 seconds,
  with kills close together also joined into one clip), shows a short summary, puts start and end bookmarks on your
  timeline when you press SEND TO RESOLVE, then saves every clip as its own vertical 1080 x 1920 video through Resolve.
  Already edited? It works from the timeline you have open instead, with nothing to upload: it finds your kills through
  your cuts, lets you move the bookmarks in Resolve, and saves what is between them.
- **Camera overlay** (the CAMERA tab): matches a webcam recording to the gameplay and lays it over every cut, in a
  corner of the long video or of a Short.
- **Desktop UI** in CustomTkinter: six tabs (UPLOAD, BOOKMARKING, DELETE DEAD AIR, EDIT YOUTUBE SHORT, CAMERA, SETTINGS) with
  drag-and-drop, a
  BOOKMARKING page of three one-row steps (start, kills found, send to Resolve) with every setting beside them -- each
  with a "!" that explains it in plain words -- a marker review page and a CALIBRATION page (the gear on BOOKMARKING)
  whose one-time setup is reused for every video.
  A SKULL SETUP drop-down on BOOKMARKING teaches it the skull in three steps -- add skull images, upload a
  screenshot and drag the search box on it (the skull's real on-screen size is measured from the same screenshot), and
  optionally add clips so it learns how long a skull stays. It also looks above the box, where score lines push it.
- **Robust by design**: atomic saves, tolerance of damaged settings files and full disks, and a
  768-test `unittest` suite that drives the real window against a fake Resolve timeline.

| Bookmarking finished | Reviewing the markers |
|---|---|
| ![The BOOKMARKING tab after an analysis](docs/screenshots/bookmarking.png) | ![The preview page with a detected gold skull](docs/screenshots/preview.png) |

**SKULL SETUP** -- teach it the skull: add skull pictures, then upload a screenshot and drag a box
around where the skulls appear.

![The SKULL SETUP drop-down with a screenshot and its search box](docs/screenshots/skull-setup.png)

*Screenshots use the synthetic test clip from the test suite (a drawn skull on noise), not real footage.*

## Download and run (Windows)

1. Install [Python 3](https://www.python.org/downloads/) (the app is developed on 3.13).
2. Download **Source code (zip)** from the [latest release](https://github.com/REralph/battlefield-auto-edit-davinci/releases/latest)
   and unzip it.
3. Double-click **`setup.bat`** once (it creates a private `.venv` and installs the libraries), then
   **`run.bat`** to start the app.

Finding the kills and writing the result files works on its own. Sending markers to a timeline needs
**DaVinci Resolve Studio** with external scripting switched on (see [Sending to Resolve](docs/USER_GUIDE.md#sending-to-resolve) in the user guide).

## How it works

One pass over the video. For each *sampled* frame (every Nth, see BOOKMARK SETTINGS on the BOOKMARKING tab):

```
crop to the calibrated region
  → grayscale multi-template matching against every reference        (shape; the original detector)
  → colour-aware matching for coloured references such as gold       (structure + colour + edge + luminance,
                                                                       size, aspect, position)
  → merge candidates, name each skull from its own colour evidence
  → require the neighbouring frames to hold up too                   (rejects single-frame flashes)
  → event state machine: an event starts when the skull is confirmed, ends once it has been gone for a
    short grace period
```

Each event keeps four distinct moments -- never confuse them:

* **start** -- when the skull first appeared. **This is the bookmark** sent to Resolve.
* **end** -- the last frame it was still seen.
* **confirmation** -- when enough evidence existed to confirm (always after the end).
* **best frame** -- the clearest frame, used only for preview thumbnails.

Colour is a supporting signal for coloured skulls, never an exact-RGB test, and the global confidence
threshold is never lowered to make something "work".

## Tests

A 768-test standard-library `unittest` suite covers settings and persistence (including full-disk and
damaged-file cases), calibration storage, the detectors, the whole scan loop on generated clips, and the real
window end to end against a fake DaVinci Resolve timeline. GitHub runs all of it on Windows for every update:

```bash
.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

## More

- **[User guide](docs/USER_GUIDE.md)**: calibration, settings, sending to Resolve, troubleshooting,
  project structure, known limits and maintenance notes.

## Licence

[MIT](LICENSE) © 2026 Ralph Estrocio. Battlefield V and DaVinci Resolve are trademarks of their respective owners; this is an independent fan-made tool.
