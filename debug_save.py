"""Diagnostic script to debug save file parsing issues."""

import struct
import sys
from pathlib import Path
from io import BytesIO


def read_u8(f): return struct.unpack("<B", f.read(1))[0]
def read_u16(f): return struct.unpack("<H", f.read(2))[0]
def read_u32(f): return struct.unpack("<I", f.read(4))[0]
def read_u64(f): return struct.unpack("<Q", f.read(8))[0]
def read_f32(f): return struct.unpack("<f", f.read(4))[0]

def read_wstring(f):
    length = read_u16(f)
    data = f.read(length)
    return data.decode("utf-8", errors="replace")


def main():
    if len(sys.argv) < 2:
        print("Usage: python debug_save.py <save_file.fos>")
        sys.exit(1)

    path = Path(sys.argv[1])
    data = path.read_bytes()
    total_size = len(data)
    f = BytesIO(data)

    print(f"File: {path}")
    print(f"Total size: {total_size:,} bytes ({total_size / 1024 / 1024:.2f} MB)")
    print()

    # 1. Magic
    magic = f.read(12)
    print(f"[offset {0:#010x}] Magic: {magic!r}")
    assert magic == b"FO4_SAVEGAME", f"Bad magic: {magic!r}"

    # 2. Header
    header_size = read_u32(f)
    header_start = f.tell()
    print(f"[offset {header_start - 4:#010x}] Header size: {header_size}")

    save_version = read_u32(f)
    save_number = read_u32(f)
    player_name = read_wstring(f)
    player_level = read_u32(f)
    player_location = read_wstring(f)
    play_time = read_wstring(f)
    player_race = read_wstring(f)
    player_gender = read_u16(f)
    current_exp = read_f32(f)
    required_exp = read_f32(f)
    file_time = read_u64(f)
    screenshot_width = read_u32(f)
    screenshot_height = read_u32(f)

    header_end = f.tell()
    print(f"  save_version={save_version}, save_number={save_number}")
    print(f"  player='{player_name}' level={player_level}")
    print(f"  location='{player_location}'")
    print(f"  play_time='{play_time}', race='{player_race}', gender={player_gender}")
    print(f"  exp={current_exp}/{required_exp}")
    print(f"  screenshot={screenshot_width}x{screenshot_height}")
    print(f"  Header consumed: {header_end - header_start} bytes (declared: {header_size})")

    # Check if header_start + header_size matches where we are
    expected_end = header_start + header_size
    if header_end != expected_end:
        print(f"  WARNING: header end mismatch! Expected {expected_end:#x}, got {header_end:#x}")
        print(f"  Seeking to declared end: {expected_end:#x}")
        f.seek(expected_end)

    # 3. Screenshot
    ss_offset = f.tell()
    ss_size = screenshot_width * screenshot_height * 4
    print(f"\n[offset {ss_offset:#010x}] Screenshot: {screenshot_width}x{screenshot_height} = {ss_size:,} bytes")
    f.seek(ss_size, 1)  # Skip screenshot

    # 4. Form version + game version
    fv_offset = f.tell()
    form_version = read_u8(f)
    game_version = read_wstring(f)
    print(f"\n[offset {fv_offset:#010x}] Form version: {form_version}")
    print(f"  Game version: '{game_version}'")

    # 5. Plugin list
    pl_offset = f.tell()
    plugin_list_size = read_u32(f)
    section_start = f.tell()
    print(f"\n[offset {pl_offset:#010x}] Plugin list size: {plugin_list_size}")

    # Regular plugins
    plugin_count = read_u8(f)
    print(f"  Regular plugin count: {plugin_count}")
    plugins = []
    for i in range(plugin_count):
        name = read_wstring(f)
        plugins.append(name)
        if i < 10 or i >= plugin_count - 3:
            print(f"    [{i:3d}] {name}")
        elif i == 10:
            print(f"    ... ({plugin_count - 13} more) ...")

    # Check for plugin2 section
    bytes_read = f.tell() - section_start
    print(f"  Bytes read so far in plugin section: {bytes_read} / {plugin_list_size}")
    plugins2 = []
    if bytes_read < plugin_list_size:
        remaining = plugin_list_size - bytes_read
        print(f"  Remaining bytes for plugin2 section: {remaining}")

        # Try reading plugin2 count as u16
        plugin2_count = read_u16(f)
        print(f"  Plugin2 count (u16): {plugin2_count}")

        for i in range(plugin2_count):
            name = read_wstring(f)
            plugins2.append(name)
            if i < 5 or i >= plugin2_count - 3:
                print(f"    [{i:3d}] {name}")
            elif i == 5:
                print(f"    ... ({plugin2_count - 8} more) ...")

    bytes_read2 = f.tell() - section_start
    print(f"  Total bytes consumed in plugin section: {bytes_read2} / {plugin_list_size}")
    if bytes_read2 != plugin_list_size:
        print(f"  WARNING: plugin section size mismatch! Seeking to declared end.")
        f.seek(section_start + plugin_list_size)

    # 6. File map
    fm_offset = f.tell()
    print(f"\n[offset {fm_offset:#010x}] File Map:")
    ref_id_array_count_offset = read_u32(f)
    unknown_table_offset = read_u32(f)
    gd1_offset = read_u32(f)
    gd2_offset = read_u32(f)
    cf_offset = read_u32(f)
    gd3_offset = read_u32(f)
    gd1_count = read_u32(f)
    gd2_count = read_u32(f)
    gd3_count = read_u32(f)
    cf_count = read_u32(f)

    print(f"  refIDArrayCountOffset = {ref_id_array_count_offset:#010x} ({ref_id_array_count_offset:,})")
    print(f"  unknownTableOffset    = {unknown_table_offset:#010x} ({unknown_table_offset:,})")
    print(f"  globalData1Offset     = {gd1_offset:#010x} ({gd1_offset:,})")
    print(f"  globalData2Offset     = {gd2_offset:#010x} ({gd2_offset:,})")
    print(f"  changeFormsOffset     = {cf_offset:#010x} ({cf_offset:,})")
    print(f"  globalData3Offset     = {gd3_offset:#010x} ({gd3_offset:,})")
    print(f"  globalData1Count      = {gd1_count}")
    print(f"  globalData2Count      = {gd2_count}")
    print(f"  globalData3Count      = {gd3_count}")
    print(f"  changeFormsCount      = {cf_count}")

    # Sanity checks
    for name, offset in [("gd1", gd1_offset), ("gd2", gd2_offset), ("cf", cf_offset),
                          ("gd3", gd3_offset), ("refID", ref_id_array_count_offset),
                          ("unknown", unknown_table_offset)]:
        if offset > total_size:
            print(f"  ERROR: {name} offset {offset:#x} exceeds file size {total_size:#x}!")

    # 7. Global Data 1
    print(f"\n--- Global Data 1 (count={gd1_count}) ---")
    f.seek(gd1_offset)
    for i in range(min(gd1_count, 5)):
        pos = f.tell()
        block_id = read_u32(f)
        block_size = read_u32(f)
        f.seek(block_size, 1)
        print(f"  [{i}] offset={pos:#x} id={block_id} size={block_size:,}")
    if gd1_count > 5:
        # Skip to the end
        print(f"  ... skipping to last block ...")
        for i in range(5, gd1_count):
            block_id = read_u32(f)
            block_size = read_u32(f)
            f.seek(block_size, 1)
        print(f"  After GD1: offset={f.tell():#x}")

    # 8. Global Data 2
    print(f"\n--- Global Data 2 (count={gd2_count}) ---")
    f.seek(gd2_offset)
    for i in range(min(gd2_count, 5)):
        pos = f.tell()
        block_id = read_u32(f)
        block_size = read_u32(f)
        f.seek(block_size, 1)
        print(f"  [{i}] offset={pos:#x} id={block_id} size={block_size:,}")
    if gd2_count > 5:
        print(f"  ... skipping remaining ...")
        for i in range(5, gd2_count):
            block_id = read_u32(f)
            block_size = read_u32(f)
            f.seek(block_size, 1)
    print(f"  After GD2: offset={f.tell():#x}")

    # 9. Change Forms (just first few and last few)
    print(f"\n--- Change Forms (count={cf_count}) ---")
    f.seek(cf_offset)
    for i in range(min(cf_count, 5)):
        pos = f.tell()
        ref_bytes = f.read(3)
        change_flags = read_u32(f)
        type_byte = read_u8(f)
        version = read_u8(f)
        lt = (type_byte >> 6) & 0x03
        if lt == 0:
            defl = read_u8(f)
            infl = read_u8(f)
        elif lt == 1:
            defl = read_u16(f)
            infl = read_u16(f)
        elif lt == 2:
            defl = read_u32(f)
            infl = read_u32(f)
        else:
            print(f"  [{i}] ERROR: unknown length type {lt} at offset {pos:#x}")
            break
        if defl > 0:
            f.seek(defl, 1)
        ref_raw = (ref_bytes[0] << 16) | (ref_bytes[1] << 8) | ref_bytes[2]
        ref_type = (ref_bytes[0] >> 6) & 0x03
        print(f"  [{i}] offset={pos:#x} refID={ref_raw:#08x} type_bits={ref_type} "
              f"type_byte={type_byte:#04x} lt={lt} defl={defl} infl={infl} ver={version}")

    if cf_count > 10:
        print(f"  ... skipping to end ...")
        for i in range(5, cf_count):
            pos = f.tell()
            try:
                ref_bytes = f.read(3)
                if len(ref_bytes) < 3:
                    print(f"  [{i}] EOF at offset {pos:#x} trying to read refID!")
                    break
                change_flags = read_u32(f)
                type_byte = read_u8(f)
                version = read_u8(f)
                lt = (type_byte >> 6) & 0x03
                if lt == 0:
                    defl = read_u8(f)
                    infl = read_u8(f)
                elif lt == 1:
                    defl = read_u16(f)
                    infl = read_u16(f)
                elif lt == 2:
                    defl = read_u32(f)
                    infl = read_u32(f)
                else:
                    print(f"  [{i}] ERROR: unknown length type {lt} at offset {pos:#x}")
                    break
                if defl > 0:
                    remaining_in_file = total_size - f.tell()
                    if defl > remaining_in_file:
                        print(f"  [{i}] offset={pos:#x} refID={(ref_bytes[0]<<16)|(ref_bytes[1]<<8)|ref_bytes[2]:#08x} "
                              f"lt={lt} defl={defl} infl={infl} "
                              f"ERROR: defl exceeds remaining file ({remaining_in_file} bytes left)")
                        break
                    f.seek(defl, 1)
                if i >= cf_count - 3:
                    ref_raw = (ref_bytes[0] << 16) | (ref_bytes[1] << 8) | ref_bytes[2]
                    print(f"  [{i}] offset={pos:#x} refID={ref_raw:#08x} lt={lt} defl={defl} infl={infl}")
            except Exception as e:
                print(f"  [{i}] ERROR at offset {pos:#x}: {e}")
                break

    cf_end = f.tell()
    print(f"  After Change Forms: offset={cf_end:#x}")

    # 10. Global Data 3
    print(f"\n--- Global Data 3 (count={gd3_count}) ---")
    print(f"  Declared offset: {gd3_offset:#x}")
    f.seek(gd3_offset)
    for i in range(min(gd3_count, 5)):
        pos = f.tell()
        block_id = read_u32(f)
        block_size = read_u32(f)
        if block_size > total_size:
            print(f"  [{i}] offset={pos:#x} id={block_id} size={block_size:,} ERROR: too large!")
            break
        f.seek(block_size, 1)
        print(f"  [{i}] offset={pos:#x} id={block_id} size={block_size:,}")
    if gd3_count > 5:
        print(f"  ... skipping remaining ...")
        for i in range(5, gd3_count):
            block_id = read_u32(f)
            block_size = read_u32(f)
            f.seek(block_size, 1)
    print(f"  After GD3: offset={f.tell():#x}")

    # 11. RefID array
    print(f"\n--- RefID Array ---")
    print(f"  Declared offset: {ref_id_array_count_offset:#x}")
    f.seek(ref_id_array_count_offset)
    ref_count = read_u32(f)
    print(f"  Count: {ref_count}")
    print(f"  Expected bytes: {ref_count * 3}")
    print(f"  Remaining file: {total_size - f.tell()}")

    # 12. Unknown table
    print(f"\n--- Unknown Table ---")
    print(f"  Declared offset: {unknown_table_offset:#x}")
    f.seek(unknown_table_offset)
    unk_count = read_u32(f)
    print(f"  Count: {unk_count}")

    print(f"\n--- Summary ---")
    print(f"  File size: {total_size:,} bytes")
    print(f"  Sections order by offset:")
    sections = [
        ("Global Data 1", gd1_offset),
        ("Global Data 2", gd2_offset),
        ("Change Forms", cf_offset),
        ("Global Data 3", gd3_offset),
        ("RefID Array", ref_id_array_count_offset),
        ("Unknown Table", unknown_table_offset),
    ]
    for name, off in sorted(sections, key=lambda x: x[1]):
        print(f"    {off:#010x} = {name}")
    print(f"    {total_size:#010x} = EOF")


if __name__ == "__main__":
    main()
