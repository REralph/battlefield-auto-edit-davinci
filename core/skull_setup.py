"""
core/skull_setup.py
-------------------
The logic behind the SKULL SETUP drop-down on the BOOKMARKING page -- two quick steps that do what the CALIBRATION
page does in more detail, with no widgets in here:

  1. SKULL IMAGES   -- add (or remove) pictures of the skull, one per colour or look it can take.
  2. WHERE IT APPEARS -- a screenshot, and a box drawn on it. Detection then only looks inside that box, and the
                         app measures how big the skull really is on screen so every skull image is matched at
                         its true size (a zoomed-in picture is far larger than the skull in the kill feed).

Everything lands in the same permanent calibration the CALIBRATION page uses (calibration/references + the
manifest), and in the live session, so the very next START BOOKMARKING uses it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

import core.calibration_store as calibration_store
from core.session import ReferenceImage
from detectors.colour_matcher import FootageObservation, learn_footage_appearance
from detectors.skull_detector import LOCATE_MIN_CONFIDENCE, crop_to_content, locate_reference_in_frame

MIN_BOX_SIZE = 12                          # a search box smaller than this (pixels, either way) is a slip of the mouse
_SCALE_RANGE = (0.01, 20.0)                # the same limits calibration_store accepts when it loads a scale back

Box = Tuple[int, int, int, int]            # x, y, width, height -- in the screenshot's own pixels


class SkullSetupError(Exception):
    """Something the user can fix; the message says what."""


@dataclass
class AddSkullResult:
    added: List[str] = field(default_factory=list)          # labels of the images now in use
    unreadable: List[str] = field(default_factory=list)     # file names that were not images
    sized_from: Optional[str] = None                        # the skull whose on-screen size the new ones were fitted to


@dataclass
class ScreenshotResult:
    region: Box
    screenshot_size: Tuple[int, int]
    found: bool                                             # a skull image was recognised inside the box
    best_label: Optional[str] = None
    best_confidence: float = 0.0
    onscreen_width: float = 0.0                             # the skull's real width on screen, pixels
    matched: List[str] = field(default_factory=list)        # images found in the screenshot itself
    derived: List[str] = field(default_factory=list)        # images sized from the matched one
    oversized: List[str] = field(default_factory=list)      # still too big for the box -> would never match


def read_image(path: str, flags: int = cv2.IMREAD_COLOR) -> Optional[np.ndarray]:
    """cv2.imread, but it also opens files whose path has accented or non-Latin letters (plain imread cannot on
    Windows). None if the file is missing or is not a picture."""
    try:
        data = np.fromfile(path, dtype=np.uint8)
        return cv2.imdecode(data, flags) if data.size else None
    except OSError:
        return None


def _is_sized(ref: ReferenceImage) -> bool:
    """Has this skull image been fitted to its real on-screen size (by a screenshot or by AUTO-DETECT)?"""
    return ref.footage is not None or abs(ref.scale - 1.0) > 1e-6


def onscreen_width(session) -> Optional[Tuple[float, str]]:
    """(the skull's width on screen in pixels at the calibration resolution, which image it came from), or None
    while no skull image has been fitted yet."""
    for ref in session.reference_images:
        if _is_sized(ref):
            return ref.image.shape[1] * ref.scale, ref.label
    return None


def _clamp_scale(value: float) -> float:
    return min(max(float(value), _SCALE_RANGE[0]), _SCALE_RANGE[1])


def _persist(session) -> None:
    calibration_store.save_region(session, include_adjustment=False)


def _build_reference(filename: str, scale: float = 1.0) -> Optional[ReferenceImage]:
    gray = calibration_store.load_reference_gray(filename)
    if gray is None:
        return None
    return ReferenceImage(
        label=os.path.splitext(filename)[0], image=crop_to_content(gray), scale=scale,
        profile=calibration_store.load_reference_profile(filename),
    )


# ----------------------------------------------------------------------------------------------
# Step 1: the skull images
# ----------------------------------------------------------------------------------------------
def add_skull_images(session, paths: Sequence[str]) -> AddSkullResult:
    """Copies each picture into the permanent library and starts using it. A new picture is fitted to the skull's
    real on-screen size straight away when that is already known (from an earlier screenshot or AUTO-DETECT);
    otherwise it waits at its own size until a screenshot is given (step 2). OSError (full drive...) propagates."""
    result = AddSkullResult()
    known = onscreen_width(session)
    for path in paths:
        if read_image(path, cv2.IMREAD_GRAYSCALE) is None:
            result.unreadable.append(os.path.basename(path))
            continue
        filename = calibration_store.add_reference_image(path)
        reference = _build_reference(filename)
        if reference is None:                                    # copied, but unreadable after all: take it back out
            calibration_store.remove_reference_image(filename)
            result.unreadable.append(os.path.basename(path))
            continue
        if known is not None:
            reference.scale = _clamp_scale(known[0] / reference.image.shape[1])
            result.sized_from = known[1]
        session.reference_images = [r for r in session.reference_images if r.label != reference.label] + [reference]
        result.added.append(reference.label)
    if result.added:
        _persist(session)
    return result


def adopt_library_images(session) -> List[str]:
    """Pictures that are in the library (calibration/references) but not in use yet -- added on the CALIBRATION page,
    say, which waits for AUTO-DETECT -- are put to use, fitted to the skull's known on-screen size when there is one.
    Returns their labels, so what the SKULL SETUP list shows is always what detection uses."""
    have = {r.label for r in session.reference_images}
    known = onscreen_width(session)
    adopted: List[str] = []
    fresh: List[ReferenceImage] = []
    for filename in calibration_store.list_reference_images():
        if os.path.splitext(filename)[0] in have:
            continue
        reference = _build_reference(filename)
        if reference is None:
            continue
        if known is not None:
            reference.scale = _clamp_scale(known[0] / reference.image.shape[1])
        fresh.append(reference)
        adopted.append(reference.label)
    if fresh:
        session.reference_images = list(session.reference_images) + fresh      # one assignment: never a half-built list
        _persist(session)
    return adopted


def remove_skull_image(session, filename: str) -> None:
    calibration_store.remove_reference_image(filename)
    label = os.path.splitext(filename)[0]
    session.reference_images = [r for r in session.reference_images if r.label != label]
    _persist(session)


# ----------------------------------------------------------------------------------------------
# Step 2: the screenshot and the box
# ----------------------------------------------------------------------------------------------
def clamp_box(box: Box, image_width: int, image_height: int) -> Box:
    x, y, w, h = box
    x0, y0 = max(0, min(int(x), image_width)), max(0, min(int(y), image_height))
    x1, y1 = max(0, min(int(x + w), image_width)), max(0, min(int(y + h), image_height))
    return x0, y0, x1 - x0, y1 - y0


@dataclass
class ScreenshotPlan:
    """What a screenshot taught us, worked out but not yet applied (the slow part -- matching every skull image over
    the box -- can run on a worker thread; applying it is quick and belongs on the main thread)."""
    result: ScreenshotResult
    updates: Dict[str, Tuple[float, Optional[FootageObservation]]] = field(default_factory=dict)   # label -> (scale, footage)


def plan_from_screenshot(session, screenshot_bgr: np.ndarray, box: Box) -> ScreenshotPlan:
    """Reads the session but never changes it. Raises SkullSetupError for a box that is too small."""
    image_h, image_w = screenshot_bgr.shape[:2]
    region = clamp_box(box, image_w, image_h)
    if region[2] < MIN_BOX_SIZE or region[3] < MIN_BOX_SIZE:
        raise SkullSetupError(f"That box is too small ({region[2]} x {region[3]} px). Drag a bigger one around where the skulls appear.")

    x, y, w, h = region
    crop = screenshot_bgr[y:y + h, x:x + w]
    result = ScreenshotResult(region=region, screenshot_size=(image_w, image_h), found=False)
    plan = ScreenshotPlan(result)

    references = list(session.reference_images)
    found = {}
    for ref in references:
        match = locate_reference_in_frame(crop, ref.image)
        if match is not None and match.confidence > result.best_confidence:
            result.best_label, result.best_confidence = ref.label, match.confidence
        if match is not None and match.confidence >= LOCATE_MIN_CONFIDENCE:
            found[ref.label] = match
    if not found:
        return plan

    best_label = max(found, key=lambda label: found[label].confidence)
    result.found = True
    result.best_label = best_label
    result.best_confidence = found[best_label].confidence
    result.onscreen_width = float(found[best_label].bbox[2])
    for ref in references:
        if ref.label in found:
            scale = _clamp_scale(found[ref.label].scale)
            result.matched.append(ref.label)
        else:
            scale = _clamp_scale(result.onscreen_width / ref.image.shape[1])
            result.derived.append(ref.label)
        # How a COLOURED skull really looks in this footage (its true size and colour), as AUTO-DETECT learns it.
        footage = None
        if ref.profile is not None and ref.profile.signature.chromatic:
            footage = learn_footage_appearance(ref.profile, [crop])
        plan.updates[ref.label] = (scale, footage)
    return plan


def apply_plan(session, plan: ScreenshotPlan) -> ScreenshotResult:
    """Detection will only search inside the box from now on (set on the session and saved at once), and every skull
    image the screenshot taught a size to is fitted to it."""
    result = plan.result
    session.set_detection_region(result.region, *result.screenshot_size)
    for ref in session.reference_images:
        if ref.label in plan.updates:
            ref.scale, ref.footage = plan.updates[ref.label]
    result.oversized = session.oversized_reference_labels()
    _persist(session)
    return result


def learn_from_screenshot(session, screenshot_bgr: np.ndarray, box: Box) -> ScreenshotResult:
    """Both halves in one call. If a skull image is recognised inside the box its true on-screen size is measured and
    every image is fitted to it; if not, the images keep the sizes they had and the result says so."""
    return apply_plan(session, plan_from_screenshot(session, screenshot_bgr, box))


def describe_state(session) -> Tuple[str, bool]:
    """(a short status line for the drop-down's header, whether everything needed is in place)."""
    count = len(session.reference_images)
    noun = "skull image" if count == 1 else "skull images"
    have_box = session.detection_region is not None
    if count and have_box:
        return f"{count} {noun} · search box set", True
    if count:
        return f"{count} {noun} · needs a search box", False
    if have_box:
        return "search box set · needs skull images", False
    return "needs setting up", False
