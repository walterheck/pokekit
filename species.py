"""Exact recognition of English species names from the pinned PokeAPI dataset.

This identifies canonical name strings, not a Pokémon's actual species. A
custom nickname equal to a different species name is indistinguishable from
an original name using this function alone.
"""

from functools import lru_cache
import json
from pathlib import Path
from typing import TypedDict
import unicodedata


class Species(TypedDict):
    id: int
    name: str
    gender_rate: int


@lru_cache(maxsize=1)
def _species_by_name() -> dict[str, Species]:
    path = Path(__file__).resolve().parent / "data" / "species.json"
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeError) as error:
        raise ValueError("Invalid species catalogue JSON") from error
    if not isinstance(records, list) or not records:
        raise ValueError("Species catalogue must be a non-empty list")
    by_name: dict[str, Species] = {}
    ids: set[int] = set()
    for index, row in enumerate(records):
        if not isinstance(row, dict):
            raise ValueError(f"Species record {index} must be an object")
        identifier, name, gender_rate = (row.get(key) for key in ("id", "name", "gender_rate"))
        if type(identifier) is not int or identifier <= 0:
            raise ValueError(f"Species record {index} must have a positive integer id")
        if not isinstance(name, str) or not name or name != name.strip():
            raise ValueError(f"Species record {index} must have a non-empty name without surrounding whitespace")
        if type(gender_rate) is not int or not -1 <= gender_rate <= 8:
            raise ValueError(f"Species record {index} must have an integer gender_rate from -1 to 8")
        normalized = unicodedata.normalize("NFC", name)
        if identifier in ids:
            raise ValueError(f"Duplicate species id: {identifier}")
        if normalized in by_name:
            raise ValueError(f"Duplicate species name: {normalized}")
        ids.add(identifier)
        by_name[normalized] = row
    return by_name


def known_species(name: str) -> Species | None:
    """Return a canonical record only for an exact name match, apart from NFC.

    No trimming, case folding, apostrophe replacement, OCR correction, or fuzzy
    matching is performed. Gender rates are female eighths: -1 genderless,
    0 male-only, 8 female-only, otherwise variable. The returned copy may be
    modified by the caller without changing later lookups.
    """
    record = _species_by_name().get(unicodedata.normalize("NFC", name))
    return dict(record) if record is not None else None
