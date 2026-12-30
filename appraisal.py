"""Read the three segmented IV bars from a Pokémon GO appraisal screenshot.

Only reads supplied image pixels and OCR results; never interacts with a device.
The detector fails closed when labels, geometry, or a whole-number IV disagree.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np
from PIL import Image


class AppraisalError(ValueError):
    """The screenshot does not support a confident appraisal reading."""


@dataclass(frozen=True)
class BarReading:
    label: str
    value: int
    estimate: float
    bbox: tuple[int, int, int, int]
    sampled_rows: int
    row_spread: float


@dataclass(frozen=True)
class Appraisal:
    attack: int
    defense: int
    stamina: int
    bars: tuple[BarReading, BarReading, BarReading]

    @property
    def ivs(self) -> tuple[int, int, int]:
        return self.attack, self.defense, self.stamina


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    edges = np.diff(np.r_[False, mask, False].astype(np.int8))
    return list(zip(np.flatnonzero(edges == 1).tolist(), np.flatnonzero(edges == -1).tolist()))


def _close_small_gaps(mask: np.ndarray, maximum: int) -> np.ndarray:
    result = mask.copy()
    runs = _runs(mask)
    for (_, end), (start, _) in zip(runs, runs[1:]):
        if start - end <= maximum:
            result[end:start] = True
    return result


def _masks(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    pixels = rgb.astype(np.int16)
    r, g, b = pixels[..., 0], pixels[..., 1], pixels[..., 2]
    orange = (r >= 205) & (g >= 100) & (g <= 205) & (b <= 155) & (r - g >= 30) & (g - b >= 30)
    pink = (r >= 185) & (g >= 80) & (g <= 195) & (b >= 80) & (b <= 200) & (r - g >= 40) & (np.abs(g - b) <= 30)
    grey = (pixels.min(axis=-1) >= 175) & (pixels.max(axis=-1) <= 242) & (pixels.max(axis=-1) - pixels.min(axis=-1) <= 22)
    fill = orange | pink
    return fill | grey, fill


def _read_bar(rgb: np.ndarray, label: str, anchor: dict[str, float], spacing: float) -> BarReading:
    height, width = rgb.shape[:2]
    scale = spacing / 100
    x0 = max(0, int(anchor["x"] - spacing * 0.25))
    x1 = min(width, int(anchor["x"] + spacing * 5.2))
    y0 = max(0, int(anchor["y"] + anchor["height"]))
    y1 = min(height, int(y0 + spacing * 0.65))
    if y1 <= y0 or x1 <= x0:
        raise AppraisalError(f"{label}: label is outside the image")
    full_mask, fill_mask = _masks(rgb[y0:y1, x0:x1])
    candidates: list[tuple[int, list[tuple[int, int]], float]] = []
    for row in range(y1 - y0):
        runs = _runs(_close_small_gaps(full_mask[row], max(1, round(2 * scale))))
        runs = [(start, end) for start, end in runs if end - start >= spacing * 0.55]
        for first in range(len(runs) - 2):
            segments = runs[first:first + 3]
            lengths = np.array([end - start for start, end in segments])
            gaps = [segments[index + 1][0] - segments[index][1] for index in (0, 1)]
            span = segments[-1][1] - segments[0][0]
            if not spacing * 2.8 <= span <= spacing * 4.8:
                continue
            if abs(segments[0][0] + x0 - anchor["x"]) > spacing * 0.2:
                continue
            if lengths.max() - lengths.min() > max(4, lengths.mean() * 0.1):
                continue
            if not all(max(1, scale) <= gap <= spacing * 0.12 for gap in gaps):
                continue
            fractions = []
            valid = True
            for start, end in segments:
                filled = np.flatnonzero(fill_mask[row, start:end])
                if len(filled) == 0:
                    fractions.append(0.0)
                    continue
                # Filled pixels must start at the left edge and remain a prefix.
                if filled[0] > max(2, round(2 * scale)):
                    valid = False
                    break
                if np.any(np.diff(filled) > max(2, round(2 * scale)) + 1):
                    valid = False
                    break
                fractions.append((int(filled[-1]) + 1) / (end - start))
            if not valid:
                continue
            if any(fractions[index] < 0.97 and fractions[index + 1] > 0 for index in (0, 1)):
                continue
            estimate = sum(fractions) * 5
            candidates.append((y0 + row, [(x0 + start, x0 + end) for start, end in segments], estimate))
    if not candidates:
        raise AppraisalError(f"{label}: could not locate three complete bar segments")

    # The widest rows pass through the centers of the rounded end caps.
    widest = max(segments[-1][1] - segments[0][0] for _, segments, _ in candidates)
    central = [item for item in candidates if item[1][-1][1] - item[1][0][0] >= widest - max(1, round(scale))]
    row_numbers = [item[0] for item in central]
    if len(central) < max(3, round(3 * scale)) or max(row_numbers) - min(row_numbers) > spacing * 0.35:
        raise AppraisalError(f"{label}: too few consistent central pixel rows")
    if any(right - left > 2 for left, right in zip(row_numbers, row_numbers[1:])):
        raise AppraisalError(f"{label}: ambiguous or interrupted bar rows")
    estimates = np.array([item[2] for item in central])
    estimate = float(np.median(estimates))
    value = int(round(estimate))
    spread = float(np.ptp(estimates))
    if spread > 0.20 or np.any(np.abs(estimates - value) > 0.25):
        raise AppraisalError(f"{label}: fill does not identify an integer IV ({estimate:.2f}, spread {spread:.2f})")
    left = int(round(float(np.median([item[1][0][0] for item in central]))))
    right = int(round(float(np.median([item[1][-1][1] for item in central]))))
    return BarReading(label, value, estimate, (left, min(row_numbers), right, max(row_numbers) + 1), len(central), spread)


def parse_appraisal(image: Image.Image, ocr: dict[str, Any] | list[dict[str, Any]]) -> Appraisal:
    """Read IVs using exact Attack/Defense/HP OCR labels with pixel bboxes.

    OCR may be the complete JSON object from ``tools/ocr`` or its ``entries``
    list. Bounding boxes use top-left pixel coordinates. An ``HP`` label must
    be exactly that text, so the separate Pokémon health readout is ignored.
    """
    if isinstance(ocr, dict):
        for key, expected in zip(("width", "height"), image.size):
            if key in ocr and (type(ocr[key]) is not int or ocr[key] != expected):
                raise AppraisalError("OCR dimensions do not match the image")
        entries = ocr.get("entries")
    else:
        entries = ocr
    if not isinstance(entries, list):
        raise AppraisalError("OCR entries must be a list")
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("text"), str):
            raise AppraisalError("Each OCR entry must contain text")
        confidence = entry.get("confidence", 1.0)
        if (type(confidence) not in (int, float) or not 0 <= confidence <= 1):
            raise AppraisalError("OCR confidence must be a finite number between 0 and 1")
    anchors = []
    for label in ("Attack", "Defense", "HP"):
        matches = [entry for entry in entries if entry["text"].strip().casefold() == label.casefold()]
        if len(matches) != 1 or matches[0].get("confidence", 1.0) < 0.8:
            raise AppraisalError(f"Expected one confident {label} label")
        try:
            raw_box = matches[0]["bbox"]
            if not isinstance(raw_box, dict):
                raise ValueError("bbox must be an object")
            box = {}
            for key in ("x", "y", "width", "height"):
                if type(raw_box[key]) not in (int, float):
                    raise ValueError("bbox coordinates must be numbers")
                box[key] = float(raw_box[key])
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise AppraisalError(f"Invalid {label} label coordinates") from error
        if (not all(math.isfinite(value) for value in box.values())
                or box["width"] <= 0 or box["height"] <= 0
                or box["x"] < 0 or box["y"] < 0
                or box["x"] + box["width"] > image.width
                or box["y"] + box["height"] > image.height):
            raise AppraisalError(f"Invalid {label} label coordinates")
        anchors.append(box)
    spacings = [anchors[index + 1]["y"] - anchors[index]["y"] for index in (0, 1)]
    spacing = float(np.mean(spacings))
    if spacing < 20 or max(spacings) - min(spacings) > spacing * 0.15:
        raise AppraisalError("Appraisal labels are not three evenly spaced rows")
    if max(box["x"] for box in anchors) - min(box["x"] for box in anchors) > spacing * 0.12:
        raise AppraisalError("Appraisal labels do not align horizontally")
    rgb = np.array(image.convert("RGB"))
    bars = tuple(_read_bar(rgb, label, anchor, spacing) for label, anchor in zip(("Attack", "Defense", "HP"), anchors))
    widths = [bar.bbox[2] - bar.bbox[0] for bar in bars]
    lefts = [bar.bbox[0] for bar in bars]
    if max(widths) - min(widths) > max(3, float(np.mean(widths)) * 0.015) or max(lefts) - min(lefts) > max(3, spacing * 0.04):
        raise AppraisalError("Appraisal bar widths or left edges disagree")
    centers = [(bar.bbox[1] + bar.bbox[3]) / 2 for bar in bars]
    if any(abs(centers[index + 1] - centers[index] - spacing) > spacing * 0.12 for index in (0, 1)):
        raise AppraisalError("Appraisal bars are not evenly spaced")
    return Appraisal(*(bar.value for bar in bars), bars=bars)
