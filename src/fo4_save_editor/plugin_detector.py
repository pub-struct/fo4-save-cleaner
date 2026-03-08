"""Detect vanilla vs mod plugins in Fallout 4 save files."""

from __future__ import annotations

# All official Bethesda plugins (base game + DLCs)
VANILLA_PLUGINS: set[str] = {
    # Base game
    "fallout4.esm",
    "fallout4.exe",
    # Official DLCs
    "dlcrobot.esm",
    "dlcworkshop01.esm",
    "dlcworkshop02.esm",
    "dlcworkshop03.esm",
    "dlccoast.esm",
    "dlcnukaworld.esm",
    "dlcultraHighresolution.esm",
}

# Creation Club content (cc* prefix) - common ones
# We treat these as "official" since they're distributed by Bethesda
CREATION_CLUB_PREFIXES: tuple[str, ...] = (
    "ccbgsfo4",
    "ccfsvfo4",
    "ccswkfo4",
    "cceejfo4",
    "ccrzrfo4",
    "ccacxfo4",
    "ccbgcfo4",
    "ccfrsfo4",
    "ccgrcfo4",
    "ccjvdfo4",
    "ccmtyfo4",
    "cctosfo4",
    "ccqdrfo4",
    "cczsefo4",
    "ccpewfo4",
    "cckgjfo4",
    "ccotmfo4",
    "ccsbjfo4",
    "ccgcafo4",
    "cccrfo4",
)


def is_vanilla_plugin(name: str) -> bool:
    """Check if a plugin is part of the base game, DLCs, or Creation Club."""
    lower = name.lower().strip()

    # Direct match against known vanilla plugins
    if lower in VANILLA_PLUGINS:
        return True

    # Creation Club content (cc* prefix)
    for prefix in CREATION_CLUB_PREFIXES:
        if lower.startswith(prefix):
            return True

    return False


def classify_plugins(
    plugins: list[str],
) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Classify plugins into vanilla and mod categories.

    Returns:
        Tuple of (vanilla_plugins, mod_plugins) where each is a list of (index, name).
    """
    vanilla: list[tuple[int, str]] = []
    mods: list[tuple[int, str]] = []

    for idx, name in enumerate(plugins):
        if is_vanilla_plugin(name):
            vanilla.append((idx, name))
        else:
            mods.append((idx, name))

    return vanilla, mods


def get_mod_plugin_indices(plugins: list[str]) -> set[int]:
    """Get the set of plugin indices that are mods (not vanilla)."""
    return {idx for idx, name in enumerate(plugins) if not is_vanilla_plugin(name)}
