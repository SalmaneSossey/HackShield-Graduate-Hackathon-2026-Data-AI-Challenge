"""Coarse vehicle damage locations shared by the form, repair-document and photo readers.

Every reader maps its own wording (French or English) to the same small vocabulary so the
decision rules can compare sources without reading raw files: front, rear, left, right, side.
"""

import re
import unicodedata

ZONES = ("front", "rear", "left", "right", "side")
_KEYWORDS = {
    "front": ("avant", "front", "face", "capot", "hood", "bonnet", "calandre", "grille", "pare-brise", "windshield"),
    "rear": ("arriere", "rear", "back", "coffre", "trunk", "hayon", "tailgate"),
    "left": ("gauche", "left"),
    "right": ("droit", "droite", "right"),
    "side": ("lateral", "laterale", "side", "cote", "portiere", "door", "flanc", "aile", "wing", "fender"),
}
_PATTERNS = {zone: re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")s?\b") for zone, words in _KEYWORDS.items()}


def _plain(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in text if not unicodedata.combining(char))


def zones_in(text):
    """Return the sorted zone labels named in text, or [] when none is named."""
    if not isinstance(text, str):
        return []
    plain = _plain(text)
    found = {zone for zone, pattern in _PATTERNS.items() if pattern.search(plain)}
    if found & {"left", "right"}:
        found.add("side")
    return sorted(found)


def compatible(first, second):
    """True when two zone sets can describe the same damage. Unknown (empty) sets are compatible."""
    first, second = set(first), set(second)
    for axis in ({"left", "right"}, {"front", "rear"}):
        a, b = first & axis, second & axis
        if a and b and not a & b:
            return False
    return True


def valid_zones(value):
    return isinstance(value, list) and all(zone in ZONES for zone in value)
