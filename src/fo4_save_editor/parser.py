"""Binary parser for Fallout 4 save files (.fos)."""

from __future__ import annotations

import struct
from io import BytesIO
from pathlib import Path

from .models import (
    ChangeForm,
    FileMap,
    GlobalDataBlock,
    Header,
    PlayerGender,
    RefIDType,
    SaveFile,
)

MAGIC = b"FO4_SAVEGAME"


class FO4ParseError(Exception):
    """Raised when the save file cannot be parsed."""


class FO4SaveParser:
    """Parses a Fallout 4 .fos save file into a SaveFile structure.

    Strategy: we fully parse header, screenshot, plugins, file map,
    Global Data 1, Global Data 2, and Change Forms (these are well-understood).
    Everything from Global Data 3 onwards (GD3, RefID array, unknown table)
    is stored as a raw byte blob ("tail_blob") and preserved as-is.
    We parse the RefID array from within the blob (read-only) for plugin resolution.
    """

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._stream = BytesIO(data)

    @classmethod
    def from_file(cls, path: str | Path) -> FO4SaveParser:
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Save file not found: {path}")
        return cls(path.read_bytes())

    def parse_header_only(self) -> SaveFile:
        """Quick parse: only reads header + plugins. No change forms.

        Useful for listing saves without the overhead of parsing the full file.
        """
        save = SaveFile()
        self._stream.seek(0)

        magic = self._read_bytes(12)
        if magic != MAGIC:
            raise FO4ParseError(f"Invalid magic: {magic!r}")

        save.header = self._read_header()

        # Skip screenshot
        ss_size = save.header.screenshot_width * save.header.screenshot_height * 4
        self._stream.seek(ss_size, 1)

        save.form_version = self._read_u8()
        save.game_version = self._read_wstring()
        self._read_plugin_list(save)

        return save

    def parse(self) -> SaveFile:
        """Parse the entire save file and return a SaveFile object."""
        save = SaveFile()
        self._stream.seek(0)

        # 1. Magic signature
        magic = self._read_bytes(12)
        if magic != MAGIC:
            raise FO4ParseError(
                f"Invalid magic: {magic!r} (expected {MAGIC!r})"
            )

        # 2. Header
        save.header = self._read_header()

        # 3. Screenshot (RGBA pixels, skip but preserve)
        screenshot_size = save.header.screenshot_width * save.header.screenshot_height * 4
        save.screenshot_data = self._read_bytes(screenshot_size)

        # 4. Form version + game version
        save.form_version = self._read_u8()
        save.game_version = self._read_wstring()

        # 5. Plugin list
        self._read_plugin_list(save)

        # 6. File map (10 x uint32)
        save.file_map = self._read_file_map()

        # 6b. Preserve data between file map end and GD1 start
        post_fmap_pos = self._stream.tell()
        gd1_start = save.file_map.global_data1_offset
        if gd1_start > post_fmap_pos:
            save.post_file_map_data = self._read_bytes(gd1_start - post_fmap_pos)

        # 7. Global Data 1
        self._stream.seek(save.file_map.global_data1_offset)
        for _ in range(save.file_map.global_data1_count):
            save.global_data1.append(self._read_global_data_block())

        # 8. Global Data 2
        self._stream.seek(save.file_map.global_data2_offset)
        for _ in range(save.file_map.global_data2_count):
            save.global_data2.append(self._read_global_data_block())

        # 9. Change Forms
        self._stream.seek(save.file_map.change_forms_offset)
        for _ in range(save.file_map.change_forms_count):
            save.change_forms.append(self._read_change_form())

        # 10. Preserve any data between end of change forms and GD3.
        #     Some saves have extra data here (deleted forms, padding, etc.)
        gd3_offset = save.file_map.global_data3_offset
        cf_end_pos = self._stream.tell()
        gap_size = gd3_offset - cf_end_pos
        if gap_size > 0:
            save.change_forms_tail = self._read_bytes(gap_size)
        elif gap_size < 0:
            # Shouldn't happen, but seek to GD3 to be safe
            self._stream.seek(gd3_offset)

        # 11. Tail blob: everything from GD3 offset to EOF
        #     This includes Global Data 3, RefID array, unknown table, and
        #     any other data we might not fully understand.
        self._stream.seek(gd3_offset)
        save.tail_blob = self._stream.read()  # Read to EOF

        # 12. Parse RefID array from within the tail blob (read-only)
        self._parse_ref_id_array(save)

        # 13. Resolve change form plugin ownership
        self._resolve_change_form_plugins(save)

        return save

    def _parse_ref_id_array(self, save: SaveFile) -> None:
        """Parse the RefID array from the tail blob for plugin resolution.

        The RefID array offset is absolute in the file. The tail blob starts
        at global_data3_offset. So the relative offset within the blob is:
            ref_id_offset - gd3_offset
        """
        gd3_offset = save.file_map.global_data3_offset
        ref_id_abs_offset = save.file_map.ref_id_array_count_offset
        rel_offset = ref_id_abs_offset - gd3_offset

        if rel_offset < 0 or rel_offset + 4 > len(save.tail_blob):
            return  # Can't parse, but that's OK - resolution will be partial

        # Read count (u32 little-endian)
        count = struct.unpack_from("<I", save.tail_blob, rel_offset)[0]
        pos = rel_offset + 4

        # Read 3-byte RefID entries
        for _ in range(count):
            if pos + 3 > len(save.tail_blob):
                break
            b0 = save.tail_blob[pos]
            b1 = save.tail_blob[pos + 1]
            b2 = save.tail_blob[pos + 2]
            save.ref_id_array.append((b0 << 16) | (b1 << 8) | b2)
            pos += 3

    def _resolve_change_form_plugins(self, save: SaveFile) -> None:
        """For each change form, determine which plugin it belongs to."""
        all_plugins = save.plugins  # Regular plugins only for index resolution

        for cf in save.change_forms:
            ref_type = cf.ref_id_type
            ref_value = cf.ref_id_value

            if ref_type == RefIDType.DEFAULT:
                # Default plugin = index 0 = Fallout4.esm
                cf.plugin_index = 0
                if len(all_plugins) > 0:
                    cf.plugin_name = all_plugins[0]

            elif ref_type == RefIDType.CREATED:
                # Created at runtime (0xFF prefix) - dynamic objects
                cf.plugin_index = 0xFF
                cf.plugin_name = "<Created>"

            elif ref_type == RefIDType.FORM_ID_ARRAY:
                # Look up in RefID array to get full FormID
                if ref_value < len(save.ref_id_array):
                    raw_ref = save.ref_id_array[ref_value]
                    # The RefID array entry uses the same 2-bit type encoding:
                    # top 2 bits = type, lower 22 bits = value
                    entry_type = (raw_ref >> 22) & 0x03

                    if entry_type == 1:
                        # Default plugin (Fallout4.esm)
                        cf.plugin_index = 0
                        if len(all_plugins) > 0:
                            cf.plugin_name = all_plugins[0]
                    elif entry_type == 2:
                        # Created at runtime
                        cf.plugin_index = 0xFF
                        cf.plugin_name = "<Created>"
                    else:
                        # Type 0: the first byte (after masking type bits)
                        # is the plugin index in the save's plugin list
                        first_byte = (raw_ref >> 16) & 0xFF
                        # For type 0, top 2 bits are 00, so first_byte IS
                        # the plugin index directly
                        plugin_idx = first_byte
                        cf.plugin_index = plugin_idx
                        if plugin_idx < len(all_plugins):
                            cf.plugin_name = all_plugins[plugin_idx]
                        else:
                            cf.plugin_name = f"<Unknown plugin {plugin_idx}>"
                else:
                    cf.plugin_index = -1
                    cf.plugin_name = "<Invalid RefID>"

            else:
                cf.plugin_index = -1
                cf.plugin_name = "<Unknown type>"

    def _read_header(self) -> Header:
        header_size = self._read_u32()
        header_start = self._stream.tell()
        h = Header()
        h.save_version = self._read_u32()
        h.save_number = self._read_u32()
        h.player_name = self._read_wstring()
        h.player_level = self._read_u32()
        h.player_location = self._read_wstring()
        h.play_time = self._read_wstring()
        h.player_race = self._read_wstring()
        h.player_gender = PlayerGender(self._read_u16())
        h.current_exp = self._read_f32()
        h.required_exp = self._read_f32()
        h.file_time = self._read_u64()
        h.screenshot_width = self._read_u32()
        h.screenshot_height = self._read_u32()
        # Seek to declared header end in case there's extra data
        self._stream.seek(header_start + header_size)
        return h

    def _read_plugin_list(self, save: SaveFile) -> None:
        """Read the plugin list section.

        Format:
        - pluginListSize (u32): total byte size of plugin list section
        - count (u8): number of regular plugins
        - wstring[count]: plugin filenames
        - Then if there's remaining data in the section:
          - plugin2Count (u16): number of light/additional plugins
          - wstring[plugin2Count]: plugin filenames
        """
        plugin_list_size = self._read_u32()
        save.plugin_list_raw_size = plugin_list_size
        section_start = self._stream.tell()

        # Regular plugins
        count = self._read_u8()
        for _ in range(count):
            save.plugins.append(self._read_wstring())

        # Check if there's more data (plugin2 section for light masters)
        bytes_read = self._stream.tell() - section_start
        if bytes_read < plugin_list_size:
            count2 = self._read_u16()
            for _ in range(count2):
                save.plugins2.append(self._read_wstring())

        # Ensure we're at the right position
        self._stream.seek(section_start + plugin_list_size)

    def _read_file_map(self) -> FileMap:
        fm = FileMap()
        fm.ref_id_array_count_offset = self._read_u32()
        fm.unknown_table_offset = self._read_u32()
        fm.global_data1_offset = self._read_u32()
        fm.global_data2_offset = self._read_u32()
        fm.change_forms_offset = self._read_u32()
        fm.global_data3_offset = self._read_u32()
        fm.global_data1_count = self._read_u32()
        fm.global_data2_count = self._read_u32()
        fm.global_data3_count = self._read_u32()
        fm.change_forms_count = self._read_u32()
        return fm

    def _read_global_data_block(self) -> GlobalDataBlock:
        block = GlobalDataBlock()
        block.block_id = self._read_u32()
        size = self._read_u32()
        block.data = self._read_bytes(size)
        return block

    def _read_change_form(self) -> ChangeForm:
        cf = ChangeForm()
        cf.ref_id_bytes = self._read_bytes(3)
        cf.change_flags = self._read_u32()
        cf.type_byte = self._read_u8()
        cf.version = self._read_u8()

        lt = cf.length_type
        if lt == 0:
            cf.deflated_size = self._read_u8()
            cf.inflated_size = self._read_u8()
        elif lt == 1:
            cf.deflated_size = self._read_u16()
            cf.inflated_size = self._read_u16()
        elif lt == 2:
            cf.deflated_size = self._read_u32()
            cf.inflated_size = self._read_u32()

        if cf.deflated_size > 0:
            cf.data = self._read_bytes(cf.deflated_size)

        return cf

    # --- Primitive readers ---

    def _read_bytes(self, n: int) -> bytes:
        data = self._stream.read(n)
        if len(data) != n:
            raise FO4ParseError(
                f"Unexpected EOF: wanted {n} bytes at offset {self._stream.tell() - len(data)}, "
                f"got {len(data)}"
            )
        return data

    def _read_u8(self) -> int:
        return struct.unpack("<B", self._read_bytes(1))[0]

    def _read_u16(self) -> int:
        return struct.unpack("<H", self._read_bytes(2))[0]

    def _read_u32(self) -> int:
        return struct.unpack("<I", self._read_bytes(4))[0]

    def _read_u64(self) -> int:
        return struct.unpack("<Q", self._read_bytes(8))[0]

    def _read_f32(self) -> float:
        return struct.unpack("<f", self._read_bytes(4))[0]

    def _read_wstring(self) -> str:
        """Read a length-prefixed string (u16 length + UTF-8 data)."""
        length = self._read_u16()
        data = self._read_bytes(length)
        return data.decode("utf-8", errors="replace")
