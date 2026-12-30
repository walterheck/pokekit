"""Locate the movable appraisal on the calibrated 1080 x 2404 detail card.

A partial panel blocks navigation. Only positive, unambiguous layout evidence
permits dismissal. IV measurement and identity verification are separate.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re


LABELS = ('Attack', 'Defense', 'HP')


def confident(entry):
    value = entry.get('confidence')
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and .90 <= value <= 1)


@dataclass(frozen=True)
class AppraisalPanel:
    labels: tuple
    greeting: bool
    catch: bool
    blocked: bool
    aligned: bool
    text_top: float

    @property
    def visible(self):
        return bool(self.labels) or self.catch

    @property
    def can_close(self):
        return self.aligned and not self.blocked and not self.greeting

    @property
    def complete(self):
        return self.can_close and len(self.labels) == 3

    def diagnostics(self):
        # Never include the trainer, nickname, or catch location.
        return [{'label': e['text'], 'x': round(e['bbox']['x']), 'y': round(e['bbox']['y']),
                 'confidence': e.get('confidence')} for e in self.labels]


def locate_panel(entries):
    # The name sits near y=960. Label-like nicknames are not overlays.
    labels = tuple(sorted((e for e in entries if e['text'] in LABELS
                           and e['bbox']['y'] >= 1380), key=lambda e: e['bbox']['y']))
    blocked = any(e['text'] in ('APPRAISE', 'Set Nickname')
                  or (e['text'] in ('CANCEL', 'OK') and e['bbox']['y'] >= 1000)
                  for e in entries)
    # A long catch paragraph (e.g. a size record) moves all three rows up.
    # Match the column, order, and relative spacing, not a fixed row origin.
    aligned = (tuple(e['text'] for e in labels) in (LABELS[:2], LABELS)
               and all(confident(e) for e in labels))
    text_top = 1900
    if aligned:
        boxes = [e['bbox'] for e in labels]
        gap = boxes[1]['y'] - boxes[0]['y']
        aligned = (75 <= boxes[0]['x'] <= 220 and 1450 <= boxes[0]['y'] <= 1950
                   and 80 <= gap <= 120
                   and max(b['x'] for b in boxes) - min(b['x'] for b in boxes) <= gap * .12
                   and (len(boxes) == 2 or abs(boxes[2]['y'] - boxes[1]['y'] - gap) <= gap * .15))
        if aligned:
            text_top = boxes[1]['y'] + gap * 1.65
    bottom = ' '.join(e['text'] for e in sorted(
        (e for e in entries if e['bbox']['y'] >= 1900),
        key=lambda e: (e['bbox']['y'], e['bbox']['x'])))
    return AppraisalPanel(labels, 'check out' in bottom,
                          bool(re.search(r'\bThis .+? was (?:caught|hatched)\b', bottom)),
                          blocked, aligned, text_top)
