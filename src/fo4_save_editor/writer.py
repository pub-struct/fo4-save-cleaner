"""Write a cleaned Fallout 4 save file back to disk."""

from __future__ import annotations

import struct
from io import BytesIO
from pathlib import Path

from .models import SaveFile

MAGIC = b"FO4_SAVEGAME"


class FO4SaveWriter:
    """Writes a SaveFile structure back to a .fos binary file.

    Strategy: we write header, screenshot, plugins, file map, GD1, GD2,
    and change forms (which may have been modified). Then we write the
    tail blob (GD3 + RefID array + unknown table) as-is, and recalculate
    all file map offsets using a delta approach:

        delta = new_gd3_offset - old_gd3_offset
        new_ref_id_offset = old_ref_id_offset + delta
        new_unknown_offset = old_unknown_offset + delta
    """

    def __init__(self, save: SaveFile) -> None:
        self.save = save

    def write(self, output_path: str | Path) -> None:
        """Write the save file to disk."""
        data = self.to_bytes()
        Path(output_path).write_bytes(data)

    def to_bytes(self) -> bytes:
        """Serialize the entire save file to bytes."""
        buf = BytesIO()
        fm = self.save.file_map

        # 1. Magic
        buf.write(MAGIC)

        # 2. Header
        header_buf = self._write_header()
        buf.write(struct.pack("<I", len(header_buf)))
        buf.write(header_buf)

        # 3. Screenshot
        buf.write(self.save.screenshot_data)

        # 4. Form version + game version
        buf.write(struct.pack("<B", self.save.form_version))
        self._write_wstring(buf, self.save.game_version)

        # 5. Plugin list
        self._write_plugin_list(buf)

        # 6. File map placeholder - we'll fill this in at the end
        file_map_offset = buf.tell()
        buf.write(b"\x00" * 40)  # 10 x u32 = 40 bytes

        # 6b. Post-file-map data (visited worldspaces, etc.)
        if self.save.post_file_map_data:
            buf.write(self.save.post_file_map_data)

        # 7. Global Data 1
        new_gd1_offset = buf.tell()
        for block in self.save.global_data1:
            self._write_global_data_block(buf, block)

        # 8. Global Data 2
        new_gd2_offset = buf.tell()
        for block in self.save.global_data2:
            self._write_global_data_block(buf, block)

        # 9. Change Forms
        new_cf_offset = buf.tell()
        for cf in self.save.change_forms:
            buf.write(cf.to_bytes())

        # 9b. Change forms tail (gap data between CFs and GD3)
        if self.save.change_forms_tail:
            buf.write(self.save.change_forms_tail)

        # 10. Tail blob (GD3 + RefID array + unknown table) - written as-is
        new_gd3_offset = buf.tell()
        buf.write(self.save.tail_blob)

        # 11. Calculate the delta for offset adjustment
        old_gd3_offset = fm.global_data3_offset
        delta = new_gd3_offset - old_gd3_offset

        new_ref_id_offset = fm.ref_id_array_count_offset + delta
        new_unknown_offset = fm.unknown_table_offset + delta

        # 12. Go back and fill in the file map
        buf.seek(file_map_offset)
        buf.write(struct.pack("<I", new_ref_id_offset))                 # refIDArrayCountOffset
        buf.write(struct.pack("<I", new_unknown_offset))                # unknownTableOffset
        buf.write(struct.pack("<I", new_gd1_offset))                    # globalData1Offset
        buf.write(struct.pack("<I", new_gd2_offset))                    # globalData2Offset
        buf.write(struct.pack("<I", new_cf_offset))                     # changeFormsOffset
        buf.write(struct.pack("<I", new_gd3_offset))                    # globalData3Offset
        buf.write(struct.pack("<I", len(self.save.global_data1)))       # globalData1Count
        buf.write(struct.pack("<I", len(self.save.global_data2)))       # globalData2Count
        buf.write(struct.pack("<I", fm.global_data3_count))             # globalData3Count (unchanged)
        buf.write(struct.pack("<I", len(self.save.change_forms)))       # changeFormsCount

        return buf.getvalue()

    def _write_header(self) -> bytes:
        """Serialize the header to bytes (without the size prefix)."""
        buf = BytesIO()
        h = self.save.header
        buf.write(struct.pack("<I", h.save_version))
        buf.write(struct.pack("<I", h.save_number))
        self._write_wstring(buf, h.player_name)
        buf.write(struct.pack("<I", h.player_level))
        self._write_wstring(buf, h.player_location)
        self._write_wstring(buf, h.play_time)
        self._write_wstring(buf, h.player_race)
        buf.write(struct.pack("<H", h.player_gender))
        buf.write(struct.pack("<f", h.current_exp))
        buf.write(struct.pack("<f", h.required_exp))
        buf.write(struct.pack("<Q", h.file_time))
        buf.write(struct.pack("<I", h.screenshot_width))
        buf.write(struct.pack("<I", h.screenshot_height))
        return buf.getvalue()

    def _write_plugin_list(self, buf: BytesIO) -> None:
        """Write the plugin list section."""
        plugin_buf = BytesIO()

        # Regular plugins
        plugin_buf.write(struct.pack("<B", len(self.save.plugins)))
        for plugin in self.save.plugins:
            self._write_wstring(plugin_buf, plugin)

        # Light plugins (plugin2 section)
        if self.save.plugins2:
            plugin_buf.write(struct.pack("<H", len(self.save.plugins2)))
            for plugin in self.save.plugins2:
                self._write_wstring(plugin_buf, plugin)

        plugin_data = plugin_buf.getvalue()
        buf.write(struct.pack("<I", len(plugin_data)))
        buf.write(plugin_data)

    def _write_global_data_block(self, buf: BytesIO, block) -> None:
        buf.write(struct.pack("<I", block.block_id))
        buf.write(struct.pack("<I", len(block.data)))
        buf.write(block.data)

    @staticmethod
    def _write_wstring(buf: BytesIO, value: str) -> None:
        """Write a length-prefixed string (u16 length + UTF-8 data)."""
        encoded = value.encode("utf-8")
        buf.write(struct.pack("<H", len(encoded)))
        buf.write(encoded)
