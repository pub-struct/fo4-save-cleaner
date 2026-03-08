"""Papyrus VM state parser and cleaner for Fallout 4 save files.

The Papyrus data lives in Global Data 3, block ID 1001. It contains
the serialized Papyrus virtual machine state: script definitions,
instances, references, variables, active threads, etc.

We parse enough of the structure to identify script instances that
reference removed change forms, then zero out their refIDs to mark
them as "unattached". The game handles unattached instances gracefully.

Based on analysis of FallrimTools/ReSaver by Mark Fairchild.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from enum import IntEnum
from io import BytesIO
from typing import Optional


class VarType(IntEnum):
    """Papyrus variable type codes."""
    NULL = 0
    REF = 1
    STRING = 2
    INTEGER = 3
    FLOAT = 4
    BOOLEAN = 5
    VARIANT = 6
    STRUCT = 7
    REF_ARRAY = 8
    STRING_ARRAY = 9
    INTEGER_ARRAY = 10
    FLOAT_ARRAY = 11
    BOOLEAN_ARRAY = 12
    VARIANT_ARRAY = 13
    STRUCT_ARRAY = 14


@dataclass
class PapyrusContext:
    """Context for parsing Papyrus data.

    For FO4 with form_version > 61 (which is the norm for modern FO4):
        str32 = True   (string table indices are 4 bytes)
        eid_size = 8   (Element IDs are 8 bytes / 64-bit)
    """
    str32: bool = True         # Whether string indices are 4 bytes (vs 2)
    eid_size: int = 8          # EID size (4 or 8 bytes) - 8 for FO4/SSE
    string_table: list[str] = field(default_factory=list)

    @classmethod
    def from_form_version(cls, form_version: int) -> "PapyrusContext":
        """Create context based on save file form version.

        Per FallrimTools:
          str32 = form_version > 61  (for FO4)
          eid_size = 8               (for all non-SkyrimLE games)
        """
        return cls(
            str32=(form_version > 61),
            eid_size=8,  # FO4 always uses 64-bit EIDs
        )


@dataclass
class ScriptInstanceHeader:
    """Lightweight header for a script instance."""
    eid: int = 0               # Element ID
    script_name_idx: int = 0   # Index into string table
    unknown2bits: int = 0      # 2-byte flags
    unknown: int = 0           # 2-byte unknown
    ref_id: int = 0            # 3-byte RefID (same format as change form refIDs)
    unknown_byte: int = 0      # 1 byte
    has_fo_byte: bool = False  # Whether the FO4 extra byte is present
    fo_byte: int = 0           # Extra FO4 byte (conditional)

    # File offset of the ref_id field within the Papyrus data
    ref_id_offset: int = -1

    @property
    def script_name(self) -> str:
        """Requires context to resolve."""
        return ""  # Will be resolved externally

    @property
    def is_unattached(self) -> bool:
        """An instance is unattached if its refID is zero."""
        return self.ref_id == 0


@dataclass
class GD3Block:
    """A Global Data 3 block parsed from the tail blob."""
    block_id: int = 0
    data: bytes = b""
    offset_in_blob: int = 0  # Where this block starts in the tail_blob


def parse_gd3_blocks(tail_blob: bytes, gd3_count: int) -> list[GD3Block]:
    """Parse GD3 blocks from the tail blob.

    The tail blob starts at global_data3_offset. GD3 blocks have the same
    format as GD1/GD2: block_id(u32) + size(u32) + data[size].
    """
    blocks = []
    pos = 0

    for _ in range(gd3_count):
        if pos + 8 > len(tail_blob):
            break
        block_offset = pos
        block_id = struct.unpack_from("<I", tail_blob, pos)[0]
        block_size = struct.unpack_from("<I", tail_blob, pos + 4)[0]
        pos += 8

        if block_size > len(tail_blob) - pos:
            # Block extends beyond tail_blob, truncate
            block_size = len(tail_blob) - pos

        data = tail_blob[pos:pos + block_size]
        blocks.append(GD3Block(block_id=block_id, data=data, offset_in_blob=block_offset))
        pos += block_size

    return blocks


def _skip_variable(stream: BytesIO, ctx: PapyrusContext) -> None:
    """Skip over a Variable in the stream without fully parsing it."""
    type_byte = _read_u8(stream)

    if type_byte == VarType.NULL:
        stream.read(4)  # padding
    elif type_byte == VarType.REF or type_byte == VarType.STRUCT:
        _skip_tstring(stream, ctx)  # ref type name
        stream.read(ctx.eid_size)  # EID
    elif type_byte == VarType.STRING:
        stream.read(4 if ctx.str32 else 2)  # string index
    elif type_byte == VarType.INTEGER:
        stream.read(4)
    elif type_byte == VarType.FLOAT:
        stream.read(4)
    elif type_byte == VarType.BOOLEAN:
        stream.read(1)
    elif type_byte == VarType.VARIANT:
        is_ref = _read_u8(stream)
        if is_ref:
            _skip_tstring(stream, ctx)  # ref type
            stream.read(ctx.eid_size)  # EID
        else:
            # Recursive: read inner variable (but without the outer variant wrapper)
            _skip_variable(stream, ctx)
    elif VarType.REF_ARRAY <= type_byte <= VarType.STRUCT_ARRAY:
        # Array types
        if type_byte in (VarType.REF_ARRAY, VarType.STRUCT_ARRAY):
            _skip_tstring(stream, ctx)  # element type name
        count = _read_u32(stream)
        for _ in range(count):
            _skip_variable(stream, ctx)
    else:
        raise ValueError(f"Unknown variable type: {type_byte}")


def _skip_tstring(stream: BytesIO, ctx: PapyrusContext) -> None:
    """Skip a TString (string table index)."""
    stream.read(4 if ctx.str32 else 2)


def _read_tstring_index(stream: BytesIO, ctx: PapyrusContext) -> int:
    """Read a TString index."""
    if ctx.str32:
        return _read_u32(stream)
    else:
        return _read_u16(stream)


def _read_u8(stream: BytesIO) -> int:
    return struct.unpack("<B", stream.read(1))[0]


def _read_u16(stream: BytesIO) -> int:
    return struct.unpack("<H", stream.read(2))[0]


def _read_u32(stream: BytesIO) -> int:
    return struct.unpack("<I", stream.read(4))[0]


def _read_eid(stream: BytesIO, ctx: PapyrusContext) -> int:
    if ctx.eid_size == 4:
        return _read_u32(stream)
    else:
        return struct.unpack("<Q", stream.read(8))[0]


def _read_ref_id(stream: BytesIO) -> int:
    """Read a 3-byte RefID (big-endian, same as change form refIDs)."""
    b = stream.read(3)
    return (b[0] << 16) | (b[1] << 8) | b[2]


def _read_wstring(stream: BytesIO) -> str:
    """Read a WString (u16 length + UTF-8 data).

    Same format as save file strings: u16 byte count + UTF-8 bytes.
    FallrimTools confirms via WStringElement.read().
    """
    length = _read_u16(stream)
    data = stream.read(length)
    return data.decode("utf-8", errors="replace")


def parse_papyrus_headers(
    papyrus_data: bytes,
    form_version: int = 68,
    ctx: Optional[PapyrusContext] = None,
) -> tuple[PapyrusContext, list[ScriptInstanceHeader]]:
    """Parse Papyrus block to extract script instance headers.

    We parse sections 1-5 (header, string table, script defs, struct defs,
    instance headers) to find the refIDs of all script instances. Sections
    6+ are skipped.

    Args:
        papyrus_data: Raw bytes of the Papyrus block (GD3 block 1001).
        form_version: Save file form version (determines str32 and eid_size).
        ctx: Optional pre-configured context.

    Returns:
        Tuple of (context, list of ScriptInstanceHeader)
    """
    if ctx is None:
        ctx = PapyrusContext.from_form_version(form_version)

    stream = BytesIO(papyrus_data)

    # Section 1: Header (2 bytes)
    header_magic = _read_u16(stream)

    # Section 2: String Table
    _parse_string_table(stream, ctx)

    # For FO4: both script count and struct count are read here
    # (before any definitions), per Papyrus.java lines 87-88
    script_count = _read_u32(stream)
    struct_count = _read_u32(stream)  # FO4 only

    # Section 3: Script Definitions (count already read above)
    _skip_script_definitions(stream, ctx, script_count)

    # Section 4: Struct Definitions (count already read above)
    _skip_struct_definitions(stream, ctx, struct_count)

    # Section 5: Script Instance Headers
    instances = _parse_instance_headers(stream, ctx)

    return ctx, instances


def _parse_string_table(stream: BytesIO, ctx: PapyrusContext) -> None:
    """Parse the Papyrus string table."""
    if ctx.str32:
        count = _read_u32(stream)
    else:
        count_raw = _read_u16(stream)
        if count_raw == 0xFFFF:
            count = _read_u32(stream)
        else:
            count = count_raw
            # String table bug detection (FO4): if count < 7000, apply correction
            if count < 7000:
                count |= 0x10000

    ctx.string_table = []
    for _ in range(count):
        s = _read_wstring(stream)
        ctx.string_table.append(s)


def _skip_script_definitions(stream: BytesIO, ctx: PapyrusContext, count: int) -> None:
    """Skip over script definitions (Section 3).

    Per FallrimTools Script.java: tstring(name) + tstring(parent_type)
    + u32(member_count) + [tstring(name) + tstring(type)]...
    No EID, no flags, no default values.
    Count is passed in (read by caller for FO4).
    """
    for _ in range(count):
        _skip_tstring(stream, ctx)      # script name
        _skip_tstring(stream, ctx)      # parent type name
        member_count = _read_u32(stream)
        for _ in range(member_count):
            _skip_tstring(stream, ctx)  # member name
            _skip_tstring(stream, ctx)  # member type name


def _skip_struct_definitions(stream: BytesIO, ctx: PapyrusContext, count: int) -> None:
    """Skip over struct definitions (Section 4, FO4 only).

    Per FallrimTools Struct.java: tstring(name)
    + u32(member_count) + [tstring(name) + tstring(type)]...
    No EID, no flags, no parent type, no default values.
    Count is passed in (read by caller for FO4).
    """
    for _ in range(count):
        _skip_tstring(stream, ctx)      # struct name
        member_count = _read_u32(stream)
        for _ in range(member_count):
            _skip_tstring(stream, ctx)  # member name
            _skip_tstring(stream, ctx)  # member type name


def _parse_instance_headers(
    stream: BytesIO,
    ctx: PapyrusContext,
) -> list[ScriptInstanceHeader]:
    """Parse script instance headers (Section 5)."""
    count = _read_u32(stream)
    instances = []

    for _ in range(count):
        inst = ScriptInstanceHeader()
        inst.eid = _read_eid(stream, ctx)
        inst.script_name_idx = _read_tstring_index(stream, ctx)
        inst.unknown2bits = _read_u16(stream)
        inst.unknown = _read_u16(stream)

        # Record the offset of the refID field (3 bytes)
        inst.ref_id_offset = stream.tell()
        inst.ref_id = _read_ref_id(stream)

        inst.unknown_byte = _read_u8(stream)

        # FO4 conditional extra byte
        if (inst.unknown2bits & 0x3) == 0x3:
            inst.has_fo_byte = True
            inst.fo_byte = _read_u8(stream)

        instances.append(inst)

    return instances


def clean_papyrus_instances(
    papyrus_data: bytearray,
    instances: list[ScriptInstanceHeader],
    removed_ref_ids: set[int],
) -> int:
    """Zero out refIDs of script instances that reference removed forms.

    Modifies papyrus_data in-place.

    Args:
        papyrus_data: Mutable Papyrus block data.
        instances: Parsed instance headers with ref_id_offset fields.
        removed_ref_ids: Set of refIDs (4-byte values) that were removed.

    Returns:
        Number of instances cleaned.
    """
    cleaned = 0
    for inst in instances:
        if inst.ref_id in removed_ref_ids and inst.ref_id != 0:
            # Zero out the 3-byte refID to mark as unattached
            offset = inst.ref_id_offset
            papyrus_data[offset:offset + 3] = b"\x00\x00\x00"
            cleaned += 1
    return cleaned


def rebuild_tail_blob(
    original_tail: bytes,
    gd3_count: int,
    modified_blocks: dict[int, bytes],  # block_id -> new data
    ref_id_array_rel_offset: int,
) -> bytes:
    """Rebuild the tail blob with modified GD3 blocks.

    Only replaces blocks that are in modified_blocks dict.
    Preserves everything else (RefID array, unknown table, etc.) as-is.

    Args:
        original_tail: The original tail blob bytes.
        gd3_count: Number of GD3 blocks.
        modified_blocks: Dict of block_id -> new block data.
        ref_id_array_rel_offset: Relative offset of RefID array in original tail.

    Returns:
        New tail blob bytes.
    """
    result = bytearray()
    pos = 0

    # Write GD3 blocks
    for _ in range(gd3_count):
        if pos + 8 > len(original_tail):
            break
        block_id = struct.unpack_from("<I", original_tail, pos)[0]
        block_size = struct.unpack_from("<I", original_tail, pos + 4)[0]
        old_data = original_tail[pos + 8:pos + 8 + block_size]

        if block_id in modified_blocks:
            new_data = modified_blocks[block_id]
            result.extend(struct.pack("<I", block_id))
            result.extend(struct.pack("<I", len(new_data)))
            result.extend(new_data)
        else:
            # Preserve original block as-is
            result.extend(original_tail[pos:pos + 8 + block_size])

        pos += 8 + block_size

    # Everything after GD3 blocks (RefID array, unknown table, etc.)
    result.extend(original_tail[pos:])

    return bytes(result)


def get_change_form_ref_ids_set(
    change_forms: list,
    mod_plugin_indices: set[int],
) -> set[int]:
    """Build set of raw 3-byte RefID values for mod change forms.

    Both change forms and Papyrus script instances use the same 3-byte
    RefID encoding (top 2 bits = type, lower 22 bits = value), so we
    can match them directly without any conversion.

    The raw 24-bit value is: (byte0 << 16) | (byte1 << 8) | byte2
    """
    result = set()

    for cf in change_forms:
        if cf.plugin_index not in mod_plugin_indices:
            continue

        # Raw 24-bit RefID from the change form's 3-byte ref_id_bytes
        b = cf.ref_id_bytes
        raw_ref_id = (b[0] << 16) | (b[1] << 8) | b[2]
        if raw_ref_id != 0:
            result.add(raw_ref_id)

    return result
