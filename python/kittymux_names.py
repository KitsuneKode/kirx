"""Session names the way Rex makes them: an adjective and a noun from nature, `quiet-harbor`, `amber-ridge`. Short, easy to say,
easy to type in the palette, and never a path or a hash. Our own word lists. Pure; unit-tested in tests/test_names.py."""
from __future__ import annotations

import random as _random

ADJECTIVES = (
    "amber", "ancient", "autumn", "bright", "calm", "cedar", "clear", "copper", "crimson", "dawn", "deep", "distant", "dusky",
    "early", "emerald", "faded", "frosty", "gentle", "golden", "hazy", "hidden", "hollow", "honey", "ivory", "jade", "late",
    "lazy", "light", "lucky", "misty", "mossy", "night", "northern", "old", "pale", "patient", "quiet", "rapid", "rolling",
    "rustic", "silent", "silver", "slow", "soft", "solar", "spring", "still", "summer", "sunny", "swift", "tidal", "velvet",
    "wandering", "warm", "wild", "winter",
)
NOUNS = (
    "bay", "birch", "bluff", "breeze", "brook", "canyon", "cedar", "cliff", "cloud", "coast", "cove", "creek", "delta", "dune",
    "ember", "falls", "fern", "field", "fjord", "forest", "glade", "glen", "grove", "harbor", "heath", "hill", "island", "lagoon",
    "lake", "leaf", "marsh", "meadow", "mesa", "moon", "moss", "oak", "orchard", "peak", "pine", "pond", "prairie", "rain",
    "reef", "ridge", "river", "shoal", "shore", "sierra", "sky", "spruce", "stone", "summit", "tide", "tundra", "valley", "willow",
)


def session_name(taken=(), rng=None) -> str:
    """A fresh adjective-noun name not in `taken` (adding a number only after many tries, so it never loops)."""
    rng = rng or _random.SystemRandom()
    taken = {str(t).lower() for t in taken}
    for _ in range(64):
        adj, noun = rng.choice(ADJECTIVES), rng.choice(NOUNS)
        name = f"{adj}-{noun}"
        if adj != noun and name not in taken:
            return name
    n = 2
    while f"{name}-{n}" in taken:
        n += 1
    return f"{name}-{n}"
