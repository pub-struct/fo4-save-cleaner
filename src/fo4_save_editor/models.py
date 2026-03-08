"""Data models for Fallout 4 save file structures."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum


class PlayerGender(IntEnum):
    MALE = 0
    FEMALE = 1


class RefIDType(IntEnum):
    """Top 2 bits of the 3-byte RefID encode the type."""
    FORM_ID_ARRAY = 0  # Index into the FormID reference table
    DEFAULT = 1        # Default plugin (Fallout4.esm, plugin index 0)
    CREATED = 2        # Created at runtime (0xFF prefix)
    UNKNOWN = 3


@dataclass
class Header:
    save_version: int = 0
    save_number: int = 0
    player_name: str = ""
    player_level: int = 0
    player_location: str = ""
    play_time: str = ""
    player_race: str = ""
    player_gender: PlayerGender = PlayerGender.MALE
    current_exp: float = 0.0
    required_exp: float = 0.0
    file_time: int = 0  # FILETIME as raw 8 bytes
    screenshot_width: int = 0
    screenshot_height: int = 0


@dataclass
class FileMap:
    """Offsets and counts for the major data sections."""
    ref_id_array_count_offset: int = 0
    unknown_table_offset: int = 0
    global_data1_offset: int = 0
    global_data2_offset: int = 0
    change_forms_offset: int = 0
    global_data3_offset: int = 0
    global_data1_count: int = 0
    global_data2_count: int = 0
    global_data3_count: int = 0
    change_forms_count: int = 0


@dataclass
class GlobalDataBlock:
    """A global data block: id(u32) + size(u32) + data[size]."""
    block_id: int = 0
    data: bytes = b""

    @property
    def byte_size(self) -> int:
        return 4 + 4 + len(self.data)


@dataclass
class ChangeForm:
    """A change form entry in the save file.

    RefID is 3 bytes where top 2 bits = type, lower 22 bits = value.
    Type byte encodes the form type (ARMO, WEAP, etc.) in lower 6 bits,
    and the length type (u8, u16, u32) in upper 2 bits.
    """
    ref_id_bytes: bytes = b"\x00\x00\x00"  # Raw 3 bytes
    change_flags: int = 0
    type_byte: int = 0
    version: int = 0
    deflated_size: int = 0
    inflated_size: int = 0
    data: bytes = b""

    # Resolved fields (set after parsing)
    plugin_index: int = -1   # Which plugin this form belongs to (-1 = unknown)
    plugin_name: str = ""    # Resolved plugin name

    @property
    def ref_id_raw(self) -> int:
        """3-byte RefID as a 24-bit integer (big-endian)."""
        return (self.ref_id_bytes[0] << 16) | (self.ref_id_bytes[1] << 8) | self.ref_id_bytes[2]

    @property
    def ref_id_type(self) -> RefIDType:
        """Top 2 bits of first byte."""
        return RefIDType((self.ref_id_bytes[0] >> 6) & 0x03)

    @property
    def ref_id_value(self) -> int:
        """Lower 22 bits of the RefID."""
        return self.ref_id_raw & 0x3FFFFF

    @property
    def form_type_index(self) -> int:
        """Lower 6 bits of type byte = index into type lookup table."""
        return self.type_byte & 0x3F

    @property
    def length_type(self) -> int:
        """Upper 2 bits of type byte = size field encoding (0=u8, 1=u16, 2=u32)."""
        return (self.type_byte >> 6) & 0x03

    @property
    def form_type_name(self) -> str:
        """Human-readable form type name (ARMO, WEAP, NPC_, etc.)."""
        idx = self.form_type_index
        if idx < len(TYPE_LOOKUP):
            type_name_idx = TYPE_LOOKUP[idx]
            if type_name_idx < len(TYPE_NAMES):
                return TYPE_NAMES[type_name_idx]
        return f"UNK_{idx:02X}"

    @property
    def is_compressed(self) -> bool:
        return self.inflated_size != 0

    def to_bytes(self) -> bytes:
        """Serialize this change form back to binary."""
        import struct as _struct
        result = bytearray()
        result.extend(self.ref_id_bytes)
        result.extend(_struct.pack("<I", self.change_flags))
        result.extend(_struct.pack("<B", self.type_byte))
        result.extend(_struct.pack("<B", self.version))

        lt = self.length_type
        if lt == 0:
            result.extend(_struct.pack("<BB", self.deflated_size, self.inflated_size))
        elif lt == 1:
            result.extend(_struct.pack("<HH", self.deflated_size, self.inflated_size))
        elif lt == 2:
            result.extend(_struct.pack("<II", self.deflated_size, self.inflated_size))

        result.extend(self.data)
        return bytes(result)


@dataclass
class SaveFile:
    """Complete parsed Fallout 4 save file."""
    # Parsed structures
    header: Header = field(default_factory=Header)
    screenshot_data: bytes = b""
    form_version: int = 0
    game_version: str = ""

    # Plugin lists
    plugin_list_raw_size: int = 0
    plugins: list[str] = field(default_factory=list)      # Regular plugins (count as u8)
    plugins2: list[str] = field(default_factory=list)      # Light plugins / plugin2 section

    file_map: FileMap = field(default_factory=FileMap)

    # Raw bytes between end of file map and start of GD1.
    # Contains unknown data (visited worldspaces, etc.) that must be preserved.
    post_file_map_data: bytes = b""

    global_data1: list[GlobalDataBlock] = field(default_factory=list)
    global_data2: list[GlobalDataBlock] = field(default_factory=list)
    change_forms: list[ChangeForm] = field(default_factory=list)

    # Raw bytes between end of parsed change forms and start of GD3.
    # Some saves have extra data here (padding, additional forms, etc.)
    # that must be preserved for the game to load correctly.
    change_forms_tail: bytes = b""

    # Everything from GD3 offset to EOF is stored as a raw blob.
    # We parse the RefID array from it (read-only) for plugin resolution,
    # but preserve the entire blob as-is when writing. This avoids needing
    # to understand the exact format of GD3, RefID array, unknown table, etc.
    tail_blob: bytes = b""  # Raw bytes from global_data3_offset to EOF

    # RefID array parsed from within the tail blob (read-only, for resolution)
    ref_id_array: list[int] = field(default_factory=list)  # 3-byte RefIDs as ints

    @property
    def all_plugins(self) -> list[str]:
        """All plugins in load order (regular + light)."""
        return self.plugins + self.plugins2


# Type lookup table: form_type_index -> index into TYPE_NAMES
# From the C# Fallout-4-Save-Tool
TYPE_LOOKUP: list[int] = [
    0x40, 0x41, 0x42, 0x44, 0x45, 0x46, 0x3F, 0x4F, 0x50, 0x2D,
    0x1B, 0x1C, 0x1D, 0x1E, 0x1F, 0x20, 0x21, 0x22, 0x23, 0x24,
    0x26, 0x2A, 0x2B, 0x2C, 0x2F, 0x30, 0x31, 0x32, 0x6A, 0x0D,
    0x0E, 0x52, 0x4C, 0x7A, 0x15, 0x75, 0x7E, 0x6B, 0x7D, 0x49,
    0x48, 0x47, 0x5E, 0x2E, 0x38, 0x55, 0x43, 0x18, 0x37, 0x93,
]

TYPE_NAMES: list[str] = [
    "NONE", "TES4", "GRUP", "GMST", "KYWD", "LCRT", "AACT", "TRNS",
    "CMPO", "TXST", "MICN", "GLOB", "DMGT", "CLAS", "FACT", "HDPT",
    "EYES", "RACE", "SOUN", "ASPC", "SKIL", "MGEF", "SCPT", "LTEX",
    "ENCH", "SPEL", "SCRL", "ACTI", "TACT", "ARMO", "BOOK", "CONT",
    "DOOR", "INGR", "LIGH", "MISC", "STAT", "SCOL", "MSTT", "GRAS",
    "TREE", "FLOR", "FURN", "WEAP", "AMMO", "NPC_", "LVLN", "KEYM",
    "ALCH", "IDLM", "NOTE", "PROJ", "HAZD", "BNDS", "SLGM", "TERM",
    "LVLI", "WTHR", "CLMT", "SPGD", "RFCT", "REGN", "NAVI", "CELL",
    "REFR", "ACHR", "PMIS", "PARW", "PGRE", "PBEA", "PFLA", "PCON",
    "PBAR", "PHZD", "WRLD", "LAND", "NAVM", "TLOD", "DIAL", "INFO",
    "QUST", "IDLE", "PACK", "CSTY", "LSCR", "LVSP", "ANIO", "WATR",
    "EFSH", "TOFT", "EXPL", "DEBR", "IMGS", "IMAD", "FLST", "PERK",
    "BPTD", "ADDN", "AVIF", "CAMS", "CPTH", "VTYP", "MATT", "IPCT",
    "IPDS", "ARMA", "ECZN", "LCTN", "MESG", "RGDL", "DOBJ", "DFOB",
    "LGTM", "MUSC", "FSTP", "FSTS", "SMBN", "SMQN", "SMEN", "DLBR",
    "MUST", "DLVW", "WOOP", "SHOU", "EQUP", "RELA", "SCEN", "ASTP",
    "OTFT", "ARTO", "MATO", "MOVT", "SNDR", "DUAL", "SNCT", "SOPM",
    "COLL", "CLFM", "REVB", "PKIN", "RFGP", "AMDL", "LAYR", "COBJ",
    "OMOD", "MSWP", "ZOOM", "INNR", "KSSM", "AECH", "SCCO", "AORU",
    "SCSN", "STAG", "NOCM", "LENS", "LSPR", "GDRY", "OVIS",
]
