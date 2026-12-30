"""Format Pokémon storage nicknames without any device interaction."""

from __future__ import annotations

import unicodedata


def iv_percentage(attack: int, defense: int, stamina: int) -> int:
    """Return the nearest whole percentage for three IVs between 0 and 15."""
    for label, value in (("attack", attack), ("defense", defense), ("stamina", stamina)):
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 15:
            raise ValueError(f"{label} IV must be an integer from 0 to 15")
    # Integer arithmetic avoids floating point and Python's ties-to-even rounding.
    return ((attack + defense + stamina) * 100 + 22) // 45


def make_nickname(
    species: str,
    gender: str | None,
    attack: int,
    defense: int,
    stamina: int,
    *,
    max_length: int = 12,
) -> str:
    """Build ``species + gender + percentage``, shortening only the species.

    ``gender`` is ``♂``, ``♀``, or ``None``/``""`` for a genderless Pokémon.
    Length is conservatively counted in UTF-16 code units, as used by Android;
    truncation never splits a Unicode code point. Accented names are normalized
    to NFC before counting. The result always contains part of the species name.
    """
    percentage = iv_percentage(attack, defense, stamina)
    if not isinstance(species, str) or not species.strip():
        raise ValueError("species must be a nonempty string")
    if gender not in (None, "", "♂", "♀"):
        raise ValueError("gender must be ♂, ♀, or empty for genderless Pokémon")
    if isinstance(max_length, bool) or not isinstance(max_length, int) or max_length <= 0:
        raise ValueError("max_length must be a positive integer")

    species = unicodedata.normalize("NFC", species.strip())
    if not species.isprintable():
        raise ValueError("species must contain only printable Unicode characters")
    suffix = f"{gender or ''}{percentage}"
    available = max_length - len(suffix)
    prefix: list[str] = []
    used = 0
    for character in species:
        units = len(character.encode("utf-16-le")) // 2
        if used + units > available:
            break
        prefix.append(character)
        used += units
    shortened = "".join(prefix).rstrip()
    if not shortened:
        raise ValueError("max_length must leave room for the species and suffix")
    return shortened + suffix
