"""Logic for removing mod-related change forms from a save file."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .models import ChangeForm, RefIDType, SaveFile
from .papyrus import (
    PapyrusContext,
    parse_gd3_blocks,
    parse_papyrus_headers,
    clean_papyrus_instances,
    rebuild_tail_blob,
    get_change_form_ref_ids_set,
)


@dataclass
class CleaningReport:
    """Summary of what was/will be removed from the save."""
    # Per-plugin breakdown: plugin_name -> {form_type: count}
    forms_by_plugin: dict[str, dict[str, int]] = field(default_factory=dict)
    total_forms_removed: int = 0
    total_forms_kept: int = 0
    plugins_cleaned: list[str] = field(default_factory=list)
    papyrus_instances_cleaned: int = 0
    papyrus_total_instances: int = 0


def analyze_mod_forms(
    save: SaveFile,
    mod_plugin_indices: set[int],
) -> dict[str, dict[str, int]]:
    """Analyze change forms belonging to mod plugins.

    Returns:
        Dict of plugin_name -> {form_type_name: count}
    """
    result: dict[str, dict[str, int]] = defaultdict(lambda: Counter())

    for cf in save.change_forms:
        if cf.plugin_index in mod_plugin_indices:
            result[cf.plugin_name][cf.form_type_name] += 1

    # Convert defaultdict/Counter to regular dicts for cleaner output
    return {k: dict(v) for k, v in result.items()}


def clean_save(
    save: SaveFile,
    mod_plugin_indices: set[int],
    remove_plugins_from_list: bool = False,
) -> CleaningReport:
    """Remove change forms belonging to specified mod plugins.

    Args:
        save: The parsed save file to clean (modified in-place).
        mod_plugin_indices: Set of plugin indices to remove.
        remove_plugins_from_list: Whether to also remove the plugins from
            the plugin list. WARNING: This changes plugin indices and may
            cause issues. Default is False (safer).

    Returns:
        CleaningReport with details of what was removed.
    """
    report = CleaningReport()

    # Analyze what we'll remove
    forms_by_plugin: dict[str, dict[str, int]] = defaultdict(lambda: Counter())

    # Separate change forms into keep and remove
    kept_forms: list[ChangeForm] = []
    removed_forms: list[ChangeForm] = []

    for cf in save.change_forms:
        if cf.plugin_index in mod_plugin_indices:
            forms_by_plugin[cf.plugin_name][cf.form_type_name] += 1
            removed_forms.append(cf)
        else:
            kept_forms.append(cf)

    report.forms_by_plugin = {k: dict(v) for k, v in forms_by_plugin.items()}
    report.total_forms_removed = len(removed_forms)
    report.total_forms_kept = len(kept_forms)
    report.plugins_cleaned = [
        save.plugins[i] for i in sorted(mod_plugin_indices)
        if i < len(save.plugins)
    ]

    # Store removed forms temporarily for Papyrus cleaning
    save._removed_change_forms = removed_forms

    # Apply the cleaning
    save.change_forms = kept_forms

    # Clean Papyrus script instances that reference removed change forms
    _clean_papyrus(save, mod_plugin_indices, report)

    # Optionally remove plugins from the plugin list
    # WARNING: This is risky as it shifts all plugin indices
    if remove_plugins_from_list:
        save.plugins = [
            p for i, p in enumerate(save.plugins)
            if i not in mod_plugin_indices
        ]

    return report


def _clean_papyrus(
    save: SaveFile,
    mod_plugin_indices: set[int],
    report: CleaningReport,
) -> None:
    """Clean Papyrus script instances that reference removed change forms.

    This modifies the Papyrus block (GD3 block 1001) inside the tail_blob
    by zeroing out refIDs of script instances that referenced removed forms.
    The game handles instances with zero refIDs gracefully (they become
    "unattached" and are eventually garbage collected).
    """
    gd3_count = save.file_map.global_data3_count

    # Check if tail blob has valid data
    if not save.tail_blob or all(b == 0 for b in save.tail_blob[:100]):
        return  # Corrupted or empty GD3 data, skip

    # Parse GD3 blocks
    try:
        blocks = parse_gd3_blocks(save.tail_blob, gd3_count)
    except Exception:
        return  # Can't parse, skip Papyrus cleaning

    # Find the Papyrus block (ID 1001)
    papyrus_block = None
    for blk in blocks:
        if blk.block_id == 1001:
            papyrus_block = blk
            break

    if papyrus_block is None or len(papyrus_block.data) < 10:
        return

    # Parse Papyrus instance headers
    try:
        ctx, instances = parse_papyrus_headers(
            papyrus_block.data,
            form_version=save.form_version,
        )
    except Exception:
        return  # Parsing failed, skip cleaning

    report.papyrus_total_instances = len(instances)

    if not instances:
        return

    # Build the set of 3-byte RefIDs from removed change forms
    removed_forms = getattr(save, '_removed_change_forms', [])
    if not removed_forms:
        return

    removed_ref_ids = get_change_form_ref_ids_set(
        removed_forms,
        mod_plugin_indices,
    )

    if not removed_ref_ids:
        return

    # Make a mutable copy of the Papyrus block data
    papyrus_mutable = bytearray(papyrus_block.data)

    # Clean instances
    cleaned = clean_papyrus_instances(papyrus_mutable, instances, removed_ref_ids)
    report.papyrus_instances_cleaned = cleaned

    if cleaned > 0:
        # Rebuild tail blob with the modified Papyrus block
        gd3_offset = save.file_map.global_data3_offset
        ref_id_rel_offset = save.file_map.ref_id_array_count_offset - gd3_offset

        save.tail_blob = rebuild_tail_blob(
            save.tail_blob,
            gd3_count,
            {1001: bytes(papyrus_mutable)},
            ref_id_rel_offset,
        )
