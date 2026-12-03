"""Build a local English preview and an IPS patch from the verified Japanese ROM."""

import argparse
import hashlib
import itertools
import json
import re
import struct
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
BASE_SHA256 = "3033ac4911185e37bc3dbc2fcba29dedf424ace2fcb425b5017034d4901bf246"
BASE_ROM = (
    ROOT / "Kikou Seiki Unitron - Sono Tsuide. Hikari Umareru Chi Yori. (Japan).ngc"
)
ROM_BASE = 0x200000
SECOND_BANK = 0x200000
SECOND_BANK_ADDRESS = 0x800000
ROM_SIZE = 0x400000
# The game writes saves at the end of the first bank, starting at CPU $3E0000.
VWF_CODE = 0x3E0000
SHOP_COLUMN = 0x3E00B0
VWF_CONTROL = 0x3E0100
PROLOGUE_CONTROL = 0x3E0180
BATTLE_MOVE_LOOKUP = 0x3E01D0
PROLOGUE_PALETTE = 0x3E01E8
EVENT_CONTROL = 0x3E034C
ITEM_NAME_LOOKUP = 0x3E0280
SKILL_NAME_LOOKUP = 0x3E02B0
ELEMENT_NAME_LOOKUP = 0x3E0300
BATTLE_ENEMY_LOOKUP = 0x3E0320
VWF_ADVANCES = 0x3E0380
VWF_MASKS = 0x3E0400
ITEM_NAME_TABLE = 0x3E0A00
ELEMENT_NAME_TABLE = 0x3E0F48
BATTLE_FOE_TABLE = 0x300000
BATTLE_MOVE_TABLE = 0x304000
SKILL_NAME_TABLE = 0x3E0F80
MENU_TEXT = 0x3E1000
PROLOGUE_TILES = 0x3EA000
VWF_MODE = b"\xff\x08"
NATIVE_MODE = b"\xff\x09"
ALIGN_NATIVE = b"\xff\x0f"
END = b"\xff\x00"
NEWLINE = b"\xff\x01"
PLAYER_NAME = b"\xff\x05"
PLAYER_TOKEN = "{PLAYER}"
NAME_CONTROLS = {
    PLAYER_TOKEN: b"\xff\x0a", "{PARTNER}": b"\xff\x0b", "{EREL}": b"\xff\x0c",
}
BATTLE_FIELDS = {
    "{N}": (1, 5), "{N2}": (2, 5), "{MOVE}": (0x11, 10),
    "{FOE}": (0x20, 8), "{WEAPON}": (0x21, 8), "{WEAPON2}": (0x22, 8),
}
TEXT_TOKENS = re.compile(r"(\{[A-Z0-9]+\})")
PROLOGUE_POINTERS = (
    (0x238A4, 0x21572), (0x238EE, 0x21643), (0x23945, 0x21728),
    (0x2399A, 0x218E2), (0x239F0, 0x21A5B), (0x23A28, 0x21B2C),
    (0x23A7A, 0x21C90), (0x23AB2, 0x21E24), (0x23AF7, 0x22001),
    (0x23B55, 0x2216C), (0x23BA9, 0x222F3), (0x23BEB, 0x22423),
    (0x23C3D, 0x22530), (0x23C81, 0x22768),
)


def font_data(shapes):
    advances = bytearray()
    masks = bytearray()
    for code in range(32, 127):
        char = chr(code)
        rows = shapes[char]
        ink = 0
        for row in rows:
            ink |= row
        left = 5 - ink.bit_length()
        right = (ink & -ink).bit_length() - 1
        advances.append(3 if char == " " else 5 - left - right + 1)

        # K2GE stores eight packed 2-bit pixels in each little-endian word.
        # The renderer shifts this mask by the current pixel offset, then
        # clears one plane of the color 3 background to draw color 1.
        for row in rows:
            mask = 0
            for x in range(left, 5):
                if row & (0x10 >> x):
                    mask |= 2 << (14 - 2 * (x - left))
            masks.extend(struct.pack("<H", mask))
    return advances, masks


def assemble(assembler, converter):
    with tempfile.TemporaryDirectory(prefix="unitron-asm-") as work:
        assembly = Path(work) / "vwf.p"
        binary = Path(work) / "vwf.bin"
        subprocess.run(
            [assembler, "-q", "-o", str(assembly), str(ROOT / "vwf.asm")],
            check=True,
        )
        subprocess.run([converter, str(assembly), str(binary)], check=True)
        return binary.read_bytes()


def write_change(rom, offset, expected, replacement):
    if len(expected) != len(replacement):
        raise ValueError(f"Size mismatch at {offset:#08x}")
    if rom[offset:offset + len(expected)] != expected:
        raise ValueError(f"Unexpected source bytes at {offset:#08x}")
    rom[offset:offset + len(expected)] = replacement


def write_erased(rom, offset, payload):
    end = offset + len(payload)
    if not SECOND_BANK <= offset <= end <= ROM_SIZE:
        raise ValueError("English data must fit outside the reserved cartridge save area")
    write_change(rom, offset, b"\xff" * len(payload), payload)


def address(offset, size):
    mapped = ROM_BASE + offset if offset < SECOND_BANK else SECOND_BANK_ADDRESS + offset - SECOND_BANK
    return mapped.to_bytes(size, "little")


def text_record(lines, advances, columns, *, blank_rows=0, clear=False, battle=False):
    encoded = []
    for line in lines:
        width = 0
        parts = []
        for part in TEXT_TOKENS.split(line):
            if part in NAME_CONTROLS:
                # An eight-cell kana name may need to align to the next tile.
                width = (width + 7) // 8 * 8 + 64
                parts.append(NAME_CONTROLS[part])
                continue
            if battle and part in BATTLE_FIELDS:
                command, cells = BATTLE_FIELDS[part]
                width = (width + 7) // 8 * 8 + cells * 8
                parts.append(ALIGN_NATIVE + bytes((0xFE, command)) + VWF_MODE)
                continue
            if part.startswith("{"):
                raise ValueError(f"Unknown text control {part!r}")
            text = part.encode("ascii")
            if any(not 32 <= code <= 126 for code in text):
                raise ValueError(f"Unsupported text {line!r}")
            width += sum(advances[code - 32] for code in text)
            parts.append(text)
        if width > columns * 8:
            raise ValueError(f"Text is too wide by {width - columns * 8} px: {line!r}")
        encoded.append(b"".join(parts))
    prefix = b"\xff\x02" if clear else b""
    return prefix + VWF_MODE + (NEWLINE * (1 + blank_rows)).join(encoded) + NATIVE_MODE + END


def indent(pixels, advances):
    space = advances[0]
    return " " * ((pixels + space // 2) // space)


def positioned(left, right, left_x, right_x, advances):
    text = indent(left_x, advances) + left
    width = sum(advances[ord(char) - 32] for char in text)
    if width > right_x:
        raise ValueError(f"Overlapping menu choices: {left!r}, {right!r}")
    return text + indent(right_x - width, advances) + right


def choices(yes_x, no_x, advances):
    return positioned("Yes", "No", yes_x, no_x, advances)


def wrap_prologue(paragraph, advances):
    def width(line):
        width = 0
        for index, run in enumerate(line.split(PLAYER_TOKEN)):
            if index:
                # A native name is tile-aligned. Allow up to eight cells.
                width = (width + 7) // 8 * 8 + 64
            width += sum(advances[ord(char) - 32] for char in run)
        return width

    line = ""
    for word in paragraph.split():
        candidate = f"{line} {word}" if line else word
        if width(candidate) <= 144:
            line = candidate
        else:
            if not line or width(word) > 144:
                raise ValueError(f"Prologue word too wide: {word!r}")
            yield line
            line = word
    if line:
        yield line


def render_prologue_run(text, shapes, advances):
    width = sum(advances[ord(char) - 32] for char in text)
    row_width = (width + 7) // 8 * 8
    rows = [0] * 8
    x = 0
    for char in text:
        glyph = shapes[char]
        ink = 0
        for row in glyph:
            ink |= row
        if ink:
            # Trim the side bearings to match the runtime menu font.
            shift = row_width - x - ink.bit_length()
            for y, row in enumerate(glyph):
                rows[y] |= row << shift if shift >= 0 else row >> -shift
        x += advances[ord(char) - 32]

    for column in range(0, row_width, 8):
        words = []
        for y, row in enumerate(rows):
            shadow = (rows[y - 1] >> 1) if y else 0
            word = 0
            for pixel in range(column, column + 8):
                bit = 1 << (row_width - 1 - pixel)
                color = 1 if row & bit else 3 if shadow & bit else 0
                word = (word << 2) | color
            words.append(word)
        yield struct.pack("<8H", *words)


def prologue_data(shapes, advances):
    sections = json.loads((ROOT / "prologue.json").read_text(encoding="utf-8"))
    atlas = {}

    def encode(line):
        runs = []
        for text in line.split(PLAYER_TOKEN):
            tiles = bytearray()
            for tile in render_prologue_run(text, shapes, advances):
                if not any(tile):
                    tiles.append(0)
                else:
                    index = atlas.setdefault(tile, len(atlas))
                    if index >= 2048:
                        raise ValueError("Prologue tile atlas exceeds 11-bit indexes")
                    tiles.extend((0xFF, 0x80 + (index >> 8), index & 0xFF))
            runs.append(tiles)
        return PLAYER_NAME.join(runs)

    records = []
    for paragraphs in sections:
        # At 24 pixels apart, at most seven text rows occupy the scroll
        # window and the incoming row. Seven 18-tile lines fit the 128-tile ring.
        layout = [
            (NEWLINE * 3).join(encode(line) for line in wrap_prologue(paragraph, advances))
            for paragraph in paragraphs
        ]
        records.append((NEWLINE * 4).join(layout) + NEWLINE + END)
    return records, b"".join(atlas)


def build_rom(base, renderer):
    if len(base) != 0x200000 or hashlib.sha256(base).hexdigest() != BASE_SHA256:
        raise ValueError("The input does not match the 2 MiB Japanese retail ROM")
    if not 0x100 < len(renderer) <= VWF_ADVANCES - VWF_CODE:
        raise ValueError("Renderer exceeds its reserved space")

    rom = bytearray(base.ljust(ROM_SIZE, b"\xff"))
    shapes = {
        char: bytes.fromhex(bitmap)
        for char, bitmap in json.loads((ROOT / "font.json").read_text(encoding="utf-8")).items()
    }
    if any(len(rows) != 8 or any(row >= 32 for row in rows) for rows in shapes.values()):
        raise ValueError("Font must contain 5 by 8 bitmaps")
    advances, masks = font_data(shapes)
    write_erased(rom, VWF_CODE, renderer)
    write_erased(rom, VWF_ADVANCES, advances)
    write_erased(rom, VWF_MASKS, masks)

    # Replace the native glyph path and control dispatcher with guarded hooks.
    write_change(rom, 0xA1E0, bytes.fromhex("1d d0 a2 20"), b"\x1b" + address(VWF_CODE, 3))
    write_change(
        rom, 0xA1F3, bytes.fromhex("26 00 eb 12 eb ee 02"),
        b"\x1b" + address(VWF_CONTROL, 3) + b"\0" * 3,
    )
    write_change(
        rom, 0x24321, bytes.fromhex("c9 cc 07 c9 ee 02"),
        b"\x1b" + address(PROLOGUE_CONTROL, 3) + b"\0" * 2,
    )
    write_change(rom, 0x242EA, b"\xd1\xc2\x65\x21", b"\x1b" + address(PROLOGUE_PALETTE, 3))
    write_change(rom, 0x1E712, b"\xc1\x37\x65\x61", b"\x1d" + address(SHOP_COLUMN, 3))
    for command, original, routine in (
        (1, 0x1E790, 0x3E00CD), (8, 0x1E7BB, 0x3E00BB), (9, 0x1E7BB, 0x3E00C0),
        (10, 0x1E7BB, 0x3E00DF), (15, 0x1E7FA, 0x3E02A0),
    ):
        write_change(rom, 0x1E737 + command * 4, address(original, 4), address(routine, 4))
    write_change(
        rom, 0x139EC, bytes.fromhex("eb 62 1d a8 a2 20"),
        b"\x1d" + address(EVENT_CONTROL, 3) + b"\0" * 2,
    )

    crawl_records, crawl_tiles = prologue_data(shapes, advances)
    write_erased(rom, PROLOGUE_TILES, crawl_tiles)
    cursor = MENU_TEXT
    atlas_end = PROLOGUE_TILES + len(crawl_tiles)
    expanded_cursor = SECOND_BANK
    expanded_text = {}

    def store_expanded(payload):
        nonlocal expanded_cursor
        if payload not in expanded_text:
            write_erased(rom, expanded_cursor, payload)
            expanded_text[payload] = expanded_cursor
            expanded_cursor += len(payload)
        return expanded_text[payload]

    def store_text(payload):
        nonlocal cursor
        if cursor < PROLOGUE_TILES < cursor + len(payload):
            cursor = atlas_end
        offset = cursor
        if offset == PROLOGUE_TILES:
            offset = cursor = atlas_end
        write_erased(rom, cursor, payload)
        cursor += len(payload)
        return offset

    def redirect(pointer, original, payload, *, size=4, expanded=False):
        offset = store_expanded(payload) if expanded else store_text(payload)
        write_change(rom, pointer, address(original, size), address(offset, size))

    # Keep these names outside the first expanded page used by inline events.
    for filename, table, columns, directory in (
        ("enemy-names.json", BATTLE_FOE_TABLE, 8, [struct.pack("<I", 0x60A9)] * 256),
        ("enemy-moves.json", BATTLE_MOVE_TABLE, 10, [address(0xEC6E7 + i * 10, 4) for i in range(172)]),
    ):
        names = json.loads((ROOT / filename).read_text(encoding="utf-8"))
        text_start = table + 4 * len(directory)
        records = bytearray()
        for key, name in names.items():
            index = int(key, 16)
            if not 0 <= index < len(directory):
                raise ValueError(f"Invalid ID {key} in {filename}")
            directory[index] = address(text_start + len(records), 4)
            label = text_record([name], advances, columns)
            records.extend(label[:-4] + ALIGN_NATIVE + END)
        write_erased(rom, table, b"".join(directory) + records)
    write_change(rom, 0x132BE, address(0x13325, 4), address(BATTLE_ENEMY_LOOKUP, 4))
    write_change(rom, 0xB30F, b"\xdb\x69\xdb\x08", b"\x1b" + address(BATTLE_MOVE_LOOKUP, 3))

    # Both directories retain a pointer to the original name for any entry
    # with no English line. Descriptions already use native pointer tables.
    for filename, count, names, descriptions, table, hook, routine in (
        ("items.json", 338, 0xE1B12, 0xE25A2, ITEM_NAME_TABLE, 0xB297, ITEM_NAME_LOOKUP),
        ("skills.json", 32, 0xEF755, 0xEF855, SKILL_NAME_TABLE, 0xB2C9, SKILL_NAME_LOOKUP),
    ):
        directory = [address(names + index * 8, 4) for index in range(count)]
        records = json.loads((ROOT / filename).read_text(encoding="utf-8"))
        new_parts = json.loads((ROOT / "equipment.json").read_text(encoding="utf-8")) if count == 338 else {}
        if records.keys() & new_parts.keys():
            raise ValueError("Duplicate IDs across items.json and equipment.json")
        for key, (name, *lines) in (records | new_parts).items():
            index = int(key)
            if not 0 <= index < count:
                raise ValueError(f"Item ID {index} is out of range for {filename}")
            try:
                label = text_record([name], advances, 6)
                if key in new_parts and lines:
                    lines = list(wrap_prologue(lines[0], advances))
                    if len(lines) > 2:
                        raise ValueError(f"Description exceeds two lines: {lines!r}")
                description = text_record(lines, advances, 18, blank_rows=int(count != 32)) if lines else None
            except ValueError as error:
                raise ValueError(f"{filename} entry {index}: {error}") from error
            name_store = store_expanded if key in new_parts else store_text
            name_offset = name_store(label[:-4] + ALIGN_NATIVE + END)
            directory[index] = address(name_offset, 4)
            if description is not None:
                pointer = descriptions + index * 3
                original = int.from_bytes(base[pointer:pointer + 3], "little") - ROM_BASE
                redirect(pointer, original, description, size=3, expanded=key in new_parts)
        write_erased(rom, table, b"".join(directory))
        write_change(rom, hook, base[hook:hook + 4], b"\x1b" + address(routine, 3))

    elements = ["None", "Fire", "Wood", "Wind", "Water", "Earth", "Light", "Dark"]
    pointers = b"".join(
        address(store_text(text_record([element], advances, 6)), 4)
        for element in elements
    )
    write_erased(rom, ELEMENT_NAME_TABLE, pointers)
    write_change(
        rom, 0x12F7E, bytes.fromhex("26 00 db 08 05 00"),
        b"\x1b" + address(ELEMENT_NAME_LOOKUP, 3) + b"\0" * 2,
    )

    redirect(0x14958, 0x14A65, text_record(["   Main Menu"], advances, 8, clear=True))
    labels = ["New Game", "Load Game", "Link", "Options", "Help", "Parts List"]
    redirect(
        0x14976, 0x14A71,
        text_record(["   " + label for label in labels], advances, 10, blank_rows=1, clear=True),
    )
    redirect(0x14B27, 0x14CA5, text_record(["  Options"], advances, 7, clear=True))
    for pointer, original, label, left, right in (
        (0x14B45, 0x14CB1, "Text Speed", "Fast", "Slow"),
        (0x14B63, 0x14CCE, "Battle Animation", "ON", "OFF"),
        (0x14B81, 0x14CEA, "Battle Messages", "Talk", "Normal"),
    ):
        row = positioned(left, right, 56, 92, advances)
        redirect(pointer, original, text_record([label, row], advances, 16, clear=True))
    clear_saves = store_text(text_record(["Clear Save Data", "Deletes saved games."], advances, 16, clear=True))
    for pointer in (0x14B9F, 0x14DA0):
        write_change(rom, pointer, address(0x14D09, 4), address(clear_saves, 4))
    for pointer, original, bottom in (
        (0x14D3C, 0x14DCC, indent(72, advances) + "Select All"),
        (0x14DFF, 0x14ECE, "Erase?" + indent(32, advances) + "Yes   No"),
        (0x14E60, 0x14EEE, "Erasing saves..."),
        (0x14E73, 0x14F0C, "All saves erased."),
    ):
        redirect(pointer, original, text_record(["Clear Save Data", bottom], advances, 16, clear=True))

    redirect(
        0x16619, 0x1BE008,
        text_record(["Body", "Arms", "Legs", "Pack", "Extras", "Back"], advances, 6, blank_rows=1, clear=True),
    )
    # The completion window prints the numbers later at fixed tile columns.
    # Keep the native punctuation in its original columns.
    progress = bytearray()
    for label, start, end in (("Set:", 0x1BE03C, 0x1BE04D), ("Total:", 0x1BE052, 0x1BE061)):
        width = sum(advances[ord(char) - 32] for char in label)
        progress.extend(VWF_MODE + label.encode("ascii") + ALIGN_NATIVE)
        progress.extend(bytes(5 - (width + 7) // 8))
        progress.extend(base[start:end])
    redirect(0x16657, 0x1BE037, progress)
    rows = base[0x1BE061:0x1BE0A0].split(NEWLINE)
    for label, index in (("Attack", 0), ("Defense", 2), ("Speed", 4)):
        rows[index] = VWF_MODE + label.encode("ascii") + NATIVE_MODE
    redirect(0x169F9, 0x1BE061, NEWLINE.join(rows) + END)
    price = "Price"
    price_width = sum(advances[ord(char) - 32] for char in price)
    price_row = VWF_MODE + price.encode("ascii") + ALIGN_NATIVE + bytes(11 - (price_width + 7) // 8)
    redirect(0x16D04, 0x1BE0A2, price_row + base[0x1BE0AD:0x1BE0BB])

    # New Game and Load Game share the same file-picker labels.
    file_picker = cursor
    redirect(
        0x1448C, 0x14630,
        text_record(["Select a File"], advances, 14),
    )
    for pointer in (0x14493, 0x1449A):
        write_change(rom, pointer, address(0x14630, 4), address(file_picker, 4))
    redirect(
        0x144CF, 0x1463E,
        text_record(["", indent(42, advances) + "<Empty>"], advances, 16),
    )

    file_choices = choices(72, 104, advances)
    for pointer, original, prompt in (
        (0x14668, 0x1469E, "Load this file?"),
        (0x14674, 0x146C3, "Delete this file?"),
        (0x1468A, 0x146E8, "Use this file?"),
    ):
        redirect(pointer, original, text_record([prompt, "", file_choices], advances, 16))
    redirect(
        0x14683, 0x1470A,
        text_record(["Save data will be lost.", "Overwrite this file?", file_choices], advances, 16),
    )

    for pointer, original, prompt in (
        (0x20727, 0x20786, "Choose your player"),
        (0x207F0, 0x2086C, "Choose your partner"),
    ):
        redirect(
            pointer, original,
            text_record([prompt, "", indent(56, advances) + "Left / Right"], advances, 18),
        )
    for pointer, original, label in (
        (0x209FA, 0x20A2C, "Player"),
        (0x20A07, 0x20A33, "Partner"),
    ):
        redirect(pointer, original, text_record([label], advances, 6))
    redirect(
        0x208D4, 0x2095C,
        text_record(["Start the game?", "", choices(40, 88, advances)], advances, 18),
    )
    redirect(
        0x20B2E, 0x20B93,
        text_record(["Use this name?", "", choices(40, 88, advances)], advances, 18),
    )
    redirect(0x20BF7, 0x20C0E, text_record(["Erel"], advances, 6))

    for pointer, original, label in (
        (0x20DE9, 0x20DF5, "Player name"),
        (0x20DED, 0x20E0A, "Partner name"),
        (0x20DF1, 0x20E1F, "Erel name"),
    ):
        redirect(pointer, original, text_record([label, "Enter a name"], advances, 11))
    for pointer, original, label in (
        (0x213D3, 0x213B9, "Hirag."),
        (0x213D9, 0x213BF, "Katak."),
        (0x213DF, 0x213C5, "Back"),
        (0x213E5, 0x213CA, "Done"),
    ):
        redirect(pointer, original, text_record([label], advances, 5))

    # Native name entry and save data still store the game's own character codes.
    name_defaults = (
        (0x20CC7, 0x20CCF, "Jess"), (0x20CCB, 0x20CD4, "Nina"),
        (0x20CEB, 0x20D13, "Axel"), (0x20CEF, 0x20D19, "Lumia"),
        (0x20CF3, 0x20D1E, "Veitz"), (0x20CF7, 0x20D24, "Sera"),
        (0x20CFB, 0x20D28, "Gavi"), (0x20CFF, 0x20D2D, "Yuuna"),
        (0x20D03, 0x20D32, "Ryuka"), (0x20D07, 0x20D37, "Phil"),
        (0x20D0B, 0x20D3C, "Lloyd"), (0x20D0F, 0x20D41, "Millie"),
        (0x20D54, 0x20D5C, "Erlu"), (0x20D58, 0x20D61, "Ellie"),
    )
    for pointer, original, name in name_defaults:
        redirect(pointer, original, bytes(0xA4 + ord(char) - ord("A") for char in name.upper()) + END)
    redirect(
        0x2BDE0, 0x2BE55,
        text_record(["Skip the prologue?", choices(88, 120, advances)], advances, 18),
    )
    redirect(
        0xBC45, 0xEFF6A,
        text_record(["Attack", "Special", "Items", "Charge", ""], advances, 9, blank_rows=1, clear=True),
    )
    redirect(
        0xBED4, 0xC15B,
        text_record(
            [
                positioned("Uses:", "No limit", 0, 72, advances),
                positioned("Elem:", "EP Cost:", 0, 88, advances),
            ],
            advances, 18, blank_rows=1, clear=True,
        ),
    )
    for pointer, original, label in (
        (0xBC53, 0xEFF95, "Surrender"),
        (0xBC5A, 0xEFF8E, "Retreat"),
    ):
        redirect(pointer, original, text_record([label], advances, 9))

    battle_prompts = (
        (0xF012C, "What will you do?"),
        (0xF0135, "What's the plan?"),
        (0xF0140, "What will you do?"),
        (0xF014A, "What's your move?"),
        (0xF0153, "What should we do?"),
        (0xF0160, "So, what's the plan?"),
        (0xF016A, "What are we gonna do?"),
        (0xF0175, "What would you like to do?"),
        (0xF0180, "What are you planning?"),
        (0xF018C, "What should we do?"),
        (0xF0196, "Um... what should we do?"),
    )
    for index, (original, label) in enumerate(battle_prompts):
        redirect(0xF010B + index * 3, original, text_record([label], advances, 18, clear=True), size=3)

    for filename, store, bank, command in (
        ("workshop.json", store_text, VWF_CODE, b"\xff\x0c"),
        ("meris.json", store_expanded, SECOND_BANK, b"\xff\x0d"),
        ("albaris.json", store_expanded, SECOND_BANK, b"\xff\x0d"),
        ("bandit-job.json", store_expanded, SECOND_BANK, b"\xff\x0d"),
        ("mirage-briefing.json", store_expanded, SECOND_BANK, b"\xff\x0d"),
        ("postgame-guild.json", store_expanded, SECOND_BANK, b"\xff\x0d"),
        ("postgame-epilogue.json", store_expanded, SECOND_BANK, b"\xff\x0d"),
    ):
        event_text = json.loads((ROOT / filename).read_text(encoding="utf-8"))
        for key, lines in event_text.items():
            start = int(key, 16)
            if base[start - 2:start] not in (b"\x09\x00", b"\x09\x01"):
                raise ValueError(f"Missing inline event opcode at {key}")
            end = base.index(END, start)
            length = end - start
            if length < 4 or not 1 <= len(lines) <= 2:
                raise ValueError(f"Invalid inline event record at {key}")
            try:
                payload = text_record(lines, advances, 18, blank_rows=1)
            except ValueError as error:
                raise ValueError(f"{filename} entry {key}: {error}") from error
            offset = store(payload) - bank
            if not 0 <= offset < 0x10000:
                raise ValueError(f"Inline event text exceeds its bank page at {key}")
            marker = command + offset.to_bytes(2, "little")
            if END in marker:
                raise ValueError(f"Inline marker collides with the event terminator at {key}")
            write_change(rom, start, base[start:end], marker.ljust(length, b"\0"))

    # Allocate the short inline dialogue offsets first. Battle messages use
    # full cartridge pointers and can follow them past the first 64 KiB.
    tables = json.loads((ROOT / "battle.json").read_text(encoding="utf-8"))
    single_rewards = {0xF737D, 0xF7431, 0xF74E5}
    stacked_rewards = {0xF916D, 0xF9239, 0xF9307}
    for key, (normal, *dialogue) in tables.items():
        start = int(key, 16)
        clear = start not in single_rewards | stacked_rewards
        suffix = [""] if start in stacked_rewards else []
        if len(dialogue) not in (0, 1, 10):
            raise ValueError(f"Battle table {key} must have zero, one, or ten Talk variants")
        variants = dialogue if len(dialogue) == 10 else (dialogue or [normal]) * 10
        try:
            records = [
                text_record(lines + suffix, advances, 18, blank_rows=int(clear), clear=clear, battle=True)
                for lines in (normal, *variants)
            ]
        except ValueError as error:
            raise ValueError(f"Battle table {key}: {error}") from error
        for index, record in enumerate(records):
            pointer = start + index * 3
            original = int.from_bytes(base[pointer:pointer + 3], "little") - ROM_BASE
            if (not start + 33 <= original < 0xFC300
                    or (base[original:original + 2] == b"\xff\x02") != clear):
                raise ValueError(f"Unexpected battle table entry at {pointer:#08x}")
            redirect(pointer, original, record, size=3, expanded=True)

    # Move a text-bearing opcode and jump back to the original continuation.
    # This also lets new inline dialogue grow past the 64 KiB marker page.
    event_jump = b"\x02"

    def relocate_event_text(start, text_start, payload):
        resume = base.index(END, text_start) + len(END)
        if resume < start + 4:
            raise ValueError(f"Event record too short to relocate at {start:#08x}")
        record = base[start:text_start] + payload + event_jump + address(resume, 3)
        target = store_expanded(record)
        write_change(rom, start, base[start:start + 4], event_jump + address(target, 3))

    for start, label in (
        (0x1A613A, "Salty"), (0x1A6162, "Arkis"),
        (0x1A61A3, "Sayaka"), (0x1A61AC, "Back"),
        (0x1B9847, "Faina"), (0x1B9851, "Myun"), (0x1B985A, "Back"),
        (0x1B9878, "Talk"), (0x1B9881, "Quiz"), (0x1B988A, "Back"),
        (0x1BA370, "Talk"), (0x1BA379, "Tips"), (0x1BA384, "Back"),
        (0x1BB967, "Raywing"), (0x1BB973, "ArsMagna"),
        (0x59DAD, "Yes"), (0x59DB5, "No"), (0x59E59, "Yes"), (0x59E61, "No"),
        (0x59F12, "Yes"), (0x59F1A, "No"),
        (0x5A428, "Battle"), (0x5A432, "Trade"), (0x5A43C, "Quit"),
        (0x5A574, "Yes"), (0x5A57C, "No"), (0x5A6B4, "Yes"), (0x5A6BC, "No"),
        (0x5A804, "Yes"), (0x5A80C, "No"),
        (0x5AD15, "Start"), (0x5AD1F, "Equip"), (0x5AD28, "Back"),
    ):
        if base[start] != 0x13:
            raise ValueError(f"Missing event choice at {start:#08x}")
        relocate_event_text(start, start + 4, text_record([label], advances, 7))

    # Link battles and trades repeat the Yes/No pair in partner branches.
    # Preserve each pair's original branch targets.
    for text_start in (
        0x5B232, 0x5BF89, 0x5D3EA,
        0x5C709, 0x5C734, 0x5C760, 0x5C78D, 0x5C7B8,
        0x5C7E5, 0x5C811, 0x5C83C, 0x5C866, 0x5C891,
        0x5CD94, 0x5CDC1, 0x5CDEF, 0x5CE1E, 0x5CE4D,
        0x5CE7C, 0x5CEAA, 0x5CED7, 0x5CF03, 0x5CF30,
    ):
        start = text_start - 4
        for native, label in ((b"\x1a\x02", "Yes"), (b"\x02\x02\x04", "No")):
            end = start + 4 + len(native) + len(END)
            if base[start] != 0x13 or base[start + 4:end] != native + END:
                raise ValueError(f"Unexpected Link choice at {start:#08x}")
            relocate_event_text(start, start + 4, text_record([label], advances, 7))
            start = end

    for filename in (
        "yggdrasil-town.json", "palace-arrival.json", "palace-faina.json", "palace-myun.json",
        "palace-quiz-rules.json", "town-arkis.json", "town-sayaka.json", "town-guild.json",
        "town-sirius-guild.json", "town-sirius-rafias.json", "town-sirius-satella.json",
        "town-sayaka-return.json", "town-lanza.json", "town-lanza-arena.json",
        "link-intro.json", "link-lobby.json", "link-wager.json", "link-results.json", "link-trade.json",
    ):
        for key, lines in json.loads((ROOT / filename).read_text(encoding="utf-8")).items():
            text_start = int(key, 16)
            start = text_start - 2
            if base[start:text_start] not in (b"\x09\x00", b"\x09\x01"):
                raise ValueError(f"Missing inline event opcode at {key}")
            if not 1 <= len(lines) <= 2:
                raise ValueError(f"Expected one or two lines for {filename} entry {key}")
            clear = base[text_start:text_start + 2] == b"\xff\x02"
            try:
                payload = text_record(lines, advances, 18, blank_rows=1, clear=clear)
            except ValueError as error:
                raise ValueError(f"{filename} entry {key}: {error}") from error
            relocate_event_text(start, text_start, payload)

    # Three copies of the quiz share their prompts, with separate answer and
    # prize branches. Match the native prompt and keep each copy's branches.
    quiz_scripts = (
        (0x1BBBD1, 0x1BC883), (0x1BC883, 0x1BD44A), (0x1BD44A, 0x1BE010),
    )
    true_false = [text_record([label], advances, 7) for label in ("True", "False")]
    for filename in ("palace-quiz-1-25.json", "palace-quiz-26-50.json"):
        for key, lines in json.loads((ROOT / filename).read_text(encoding="utf-8")).items():
            text_start = int(key, 16)
            start = text_start - 2
            if base[start:text_start] != b"\x09\x00" or not 1 <= len(lines) <= 2:
                raise ValueError(f"Invalid quiz prompt at {key}")
            end = base.index(END, text_start) + len(END)
            original = base[start:end]
            try:
                payload = text_record(lines, advances, 18, blank_rows=1)
            except ValueError as error:
                raise ValueError(f"{filename} entry {key}: {error}") from error
            for script_start, script_end in quiz_scripts:
                question = base.index(original, script_start, script_end)
                relocate_event_text(question, question + 2, payload)
                choice = question + len(original)
                for native, answer in zip((b"\x1a\x02", b"\x02\x02\x04"), true_false):
                    if base[choice] != 0x13 or base[choice + 4:choice + 4 + len(native) + 2] != native + END:
                        raise ValueError(f"Unexpected quiz answer at {choice:#08x}")
                    relocate_event_text(choice, choice + 4, answer)
                    choice += 4 + len(native) + len(END)

    for pointer, original, lines in (
        (0x5E394, 0x5E35A, ["Town"]),
        (0x5E858, 0x5E35A, ["Town"]),
        (0x5E398, 0x5E360, ["Verdant Forest"]),
        (0x5E860, 0x5E360, ["Verdant Forest"]),
        (0xB8257, 0xB820D, ["V. Forest", ""]),
        (0xB81B5, 0xB80F2, ["Green Corridor"]),
        (0xB81B9, 0xB80FC, ["Leaves River"]),
        (0xB81BD, 0xB8105, ["Thorn Barrier"]),
        (0xB81C1, 0xB810F, ["Green Sanctum"]),
        (0x5E3A0, 0x5E374, ["Silver Lake"]),
        (0x5E870, 0x5E374, ["Silver Lake"]),
        (0xB825F, 0xB8225, ["Silver Lake", ""]),
        (0xB81D5, 0xB813D, ["Blue Corridor"]),
        (0xB81D9, 0xB8146, ["Full Moon Sea"]),
        (0xB81DD, 0xB814F, ["White Taiga"]),
        (0xB81E1, 0xB8157, ["Water Sanctum"]),
        (0x5E3A4, 0x5E37F, ["Rafias Ruins"]),
        (0x5E878, 0x5E37F, ["Rafias Ruins"]),
        (0xB8263, 0xB8232, ["Rafias Ruins", ""]),
        (0xB8267, 0xB823E, ["Fallen Ark", ""]),
        (0x27E65, 0xB826F, ["Spirit Shrine", ""]),
        (0xB81E5, 0xB8160, ["Main Street"]),
        (0xB81E9, 0xB816A, ["Spring Park"]),
        (0xB81ED, 0xB8174, ["Castle Town"]),
        (0xB81F1, 0xB817C, ["Arena"]),
        (0x5E39C, 0x5E36A, ["Mirage Tower"]),
        (0x5E868, 0x5E36A, ["Mirage Tower"]),
        (0xB825B, 0xB8219, ["Mirage Tower", ""]),
        (0xB81C5, 0xB8119, ["Wind Corridor"]),
        (0xB81C9, 0xB8122, ["Judgment Hall"]),
        (0xB81CD, 0xB8129, ["Path of Gods"]),
        (0xB81D1, 0xB8133, ["Spirit Altar"]),
        (0x5E3AC, 0x5E389, ["Yggdrasil Gate"]),
        (0x5E888, 0x5E389, ["Yggdrasil Gate"]),
        (0xB826B, 0xB824A, ["Yggdrasil", ""]),
    ):
        redirect(pointer, original, text_record(lines, advances, 11), expanded=True)
    # Fit the longer English labels in their world-map captions.
    write_change(rom, 0x5E85C, b"\x08\x0a", b"\x0b\x07")
    write_change(rom, 0x5E864, b"\x08\x01", b"\x09\x01")
    write_change(rom, 0x5E884, b"\x09\x01", b"\x0a\x01")

    # Destination choices retain the indentation and row advance used by the
    # native world map. The cursor for Yes and No uses fixed tile positions.
    enter = positioned("Enter?", "Yes", 0, 72, advances)
    enter = positioned(enter, "No", 0, 104, advances)
    redirect(0x246AC, 0x5E842, text_record([enter], advances, 16), expanded=True)
    area_prompt = text_record(["Where to start?", "", ""], advances, 14)
    for pointer in (0x24DB1, 0x24DEA):
        redirect(pointer, 0x5E88C, area_prompt, expanded=True)
    for index, (original, label) in enumerate((
        (0x5E8A0, "Green Corridor"), (0x5E8AE, "Leaves River"),
        (0x5E8BB, "Thorn Barrier"), (0x5E93D, "From Start"),
        (0x5E8C9, "Wind Corridor"), (0x5E8D6, "Judgment Hall"),
        (0x5E8E1, "Path of Gods"), (0x5E93D, "From Start"),
        (0x5E8EF, "Blue Corridor"), (0x5E8FC, "Full Moon Sea"),
        (0x5E909, "White Taiga"), (0x5E93D, "From Start"),
        (0x5E915, "Main Street"), (0x5E923, "Spring Park"),
        (0x5E931, "Castle Town"), (0x5E93D, "From Start"),
        (0x5E94C, "Area 05"), (0x5E959, "Area 10"),
        (0x5E966, "Area 15"), (0x5E973, "Area 20"),
        (0x5E980, "Area 25"), (0x5E93D, "From Start"),
    )):
        record = text_record([indent(16, advances) + label, ""], advances, 13)
        redirect(0x5E98D + index * 4, original, record, expanded=True)
    redirect(0x24E59, 0x5E93D, record, expanded=True)

    town_stride = 24
    town_entries = bytearray()
    for index, label in enumerate((
        "Main Street", "Guild", "Arena", "Parts Shop", "Carrier", "Dungeon", "Albaris Palace",
    )):
        original = 0x136F5 + index * 13
        location, width = base[original:original + 2], base[original + 2]
        label_width = sum(advances[ord(char) - 32] for char in label)
        width = max(width, (label_width + 7) // 8 + 2)
        record = location + bytes([width]) + text_record([label], advances, width - 2)
        town_entries.extend(record.ljust(town_stride, b"\0"))
    write_change(rom, 0x136B4, b"\x0d", bytes([town_stride]))
    write_change(rom, 0x136B7, address(0x136F5, 4), address(store_expanded(bytes(town_entries)), 4))

    for index, original in enumerate((
        0xB829C, 0xB82A8, 0xB82B4, 0xB82D8, 0xB82C0, 0xB82E4, 0xB82F0, 0xB82FC,
        0xB82CC, 0xB8314, 0xB8308, 0xB8320, 0xB832C, 0xB8344, 0xB8338, 0xB8350,
    )):
        statuses = ("Rust", "Poison", "Blind", "Drain")
        if index.bit_count() > 2:
            statuses = ("RST", "PSN", "BLD", "DRN")
        label = " ".join(status for bit, status in enumerate(statuses) if index & (1 << bit)) or "Normal"
        label_width = sum(advances[ord(char) - 32] for char in label)
        row = indent(80 - label_width, advances) + label
        redirect(0xB835C + index * 4, original, text_record([row], advances, 11), expanded=True)

    for pointer, original, label in (
        (0x1D742, 0x1D72A, "Buy"), (0x1D748, 0x1D731, "Sell"), (0x1D74E, 0x1D738, "Leave"),
        (0x1D78F, 0x1D77C, "Parts"), (0x1D795, 0x1D781, "Items"), (0x1D79B, 0x1D787, "Back"),
        (0x1D7F2, 0x1D7C9, "Arms"), (0x1D7F8, 0x1D7CE, "Legs"), (0x1D7FE, 0x1D7D3, "Backpack"),
        (0x1D804, 0x1D7DB, "Materials"), (0x1D80A, 0x1D7E2, "Extras"), (0x1D810, 0x1D7EA, "Back"),
        (0x1D860, 0x1D847, "Recovery"), (0x1D866, 0x1D84D, "Combat"),
        (0x1D86C, 0x1D853, "Tools"), (0x1D872, 0x1D858, "Back"),
        (0x1DAB7, 0x1DB17, "Price"), (0x1DA96, 0x1DB1E, "Cash"),
        (0x1DAA4, 0x1DB23, "Owned"), (0x1DC5B, 0x1DD71, "Attack"),
        (0x1DC93, 0x1DD77, "Defense"), (0x1DCCB, 0x1DD7D, "Speed"),
        (0x1AEF5, 0x1AEBB, "Items"), (0x1AEFB, 0x1AEC1, "Save"),
        (0x1AF01, 0x1AEC6, "Escape"), (0x1AF07, 0x1AECD, "Back"),
        (0x1AF23, 0x1AEBB, "Items"), (0x1AF29, 0x1AEC1, "Save"), (0x1AF2F, 0x1AECD, "Back"),
    ):
        redirect(pointer, original, text_record([label], advances, 7), expanded=True)
    for pointer in (0x1AEEF, 0x1AF1D):
        redirect(pointer, 0x1AEB5, text_record(["Hangar"], advances, 7), expanded=True)
    redirect(0x1E8C5, 0x1E8D3, text_record([choices(0, 48, advances)], advances, 16), expanded=True)
    for index, (greeting, prompt, done, lines) in enumerate((
        (0x17897, 0x17A28, 0x17A37, ["Welcome back!", "We're all set."]),
        (0x17BBA, 0x17D54, 0x17D65, ["Welcome back!", "We can leave anytime."]),
        (0x17EEC, 0x18087, 0x1809A, ["Hm? Oh, it's you.", "We're ready to go."]),
        (0x18229, 0x183D4, 0x183E6, ["Welcome back.", "Everything's ready."]),
        (0x18585, 0x1872D, 0x1873C, ["Hey, you're back!", "We're good to go!"]),
        (0x188C6, 0x18A75, 0x18A88, ["Welcome back, meow!", "We're ready to go!"]),
        (0x18C12, 0x18DDC, 0x18DEC, ["Oh, hello there.", "Everything is ready."]),
        (0x18F8E, 0x1913A, 0x1914F, ["Oh, you're back.", "I got everything ready."]),
        (0x192D6, 0x19480, 0x19493, ["Hey! Welcome back!", "Everything's all set!"]),
        (0x19614, 0x197F1, 0x19807, ["Um... welcome back.", "We're... ready to go."]),
    )):
        pointer = 0x19A21 + index * 0xA0
        redirect(pointer - 0x58, greeting, text_record(lines, advances, 18, clear=True, blank_rows=1), expanded=True)
        redirect(pointer, prompt, text_record(["Save your game?"], advances, 18, clear=True), expanded=True)
        saved = text_record(["Game saved."], advances, 18, clear=True)
        redirect(pointer + 4, done, saved[:-2] + b"\xff\x0f" + END, expanded=True)

    shop_dialogue = {
        0x1CF2B: ["Welcome!", "What'll it be today?"],
        0x1CF48: ["Parts or items?"],
        0x1CF63: ["All right!", "Pick a category."],
        0x1CF7B: ["Is that the one you want?"],
        0x1CF98: ["Thanks for your business!"],
        0x1CFA8: ["Oh well. That's too bad."],
        0x1CFBA: ["Your inventory is full.", "Make some room first."],
        0x1CFF2: ["Hold on!", "You don't have enough cash."],
        0x1D022: ["I can't buy that."],
        0x1D035: ["Thanks!", "Come by again!"],
        0x1D04E: ["Don't be shy.", "Pick anything you like!"],
        0x1D072: ["Parts or items, then?"],
        0x1D091: ["Sure thing!", "Go ahead and pick a type."],
        0x1D0AE: ["This the one you want?"],
        0x1D0CB: ["Thanks a bunch!"],
        0x1D0DD: ["Changed your mind? Too bad."],
        0x1D0F2: ["You can't carry any more.", "Make room and come back."],
        0x1D13A: ["You gotta be kidding!", "You're short on cash."],
        0x1D172: ["Sorry, can't buy that."],
        0x1D184: ["Thanks for stopping by!", "Hope to see you again!"],
    }
    for original, lines in shop_dialogue.items():
        record = text_record(lines, advances, 18, blank_rows=1, clear=True)
        end = base.index(END, original)
        if base[end - 2:end] == b"\xff\x0f":
            record = record[:-2] + b"\xff\x0f" + END
        references = list(re.finditer(re.escape(address(original, 4)), base[0x1D1C0:0x1D700]))
        if not references:
            raise ValueError(f"Missing shop dialogue references at {original:#08x}")
        for match in references:
            redirect(0x1D1C0 + match.start(), original, record, expanded=True)

    # Dungeon intros start with a scroll-speed byte and end on a blank row.
    for pointer, original, lines in (
        (0x24BB3, 0x5E40D, ["The Ele-Zaal gang is said", "to be hiding in the forest.",
                             "Their base is reportedly", "deep in the Spirit Temple."]),
        (0x24BC3, 0x5E45D, ["Sacred to the Foresters,", "blessed by a forest spirit.",
                             "Deep in the woods", "lies the Spirit Temple."]),
        (0x24BDC, 0x5E3B9, ["Once sacred to Foresters,", "blessed by a forest spirit.",
                             "This forest is said", "to have survived Ragnarok."]),
        (0x24BE4, 0x5E4FA, ["The Underworld Key", "lies hidden in this tower.",
                             "An altar to the gods", "stands on the top floor."]),
        (0x24BF4, 0x5E540, ["The tower was built", "to commune with spirits.",
                             "A platform at the top", "allowed them to speak."]),
        (0x24C0D, 0x5E4AD, ["The Wind Ruins vanished", "in the Ragnarok calamity.",
                             "Their magic kept this", "twin tower out of sight."]),
        (0x24C15, 0x5E5DF, ["Salty sent you here", "to earn guild membership.",
                             "Somewhere inside", "lies the medal you need."]),
        (0x24C44, 0x5E6C1, ["The Black Knight is said", "to haunt these ruins.",
                             "Nearby stands an iron door", "that no one can open."]),
        (0x24C53, 0x5E70A, ["Regina is believed to have", "brought the key here.",
                             "The Underworld Key", "must be taken back."]),
        (0x24C62, 0x5E750, ["Beneath these ruins lies", "the source of it all.",
                             "The final battle is near."]),
        (0x24C71, 0x5E787, ["...", "Here, Regina lost his life."]),
        (0x24C89, 0x5E679, ["Rafias was once the capital", "of a thriving kingdom.",
                             "Ragnarok left it buried", "in sand and rubble."]),
        (0x24C90, 0x5E7AB, ["Mysterious ruins appeared", "in the sky over the sea.",
                             "Warped space around them", "keeps intruders away."]),
        (0x24C9F, 0x5E7F8, ["This place is said to be", "the source of Ragnarok.",
                             "Here, everything began.", "Here, everything will end."]),
    ):
        intro = text_record(lines, advances, 18, blank_rows=1)
        redirect(pointer, original, b"\x07" + intro[:-4] + NEWLINE + intro[-4:], expanded=True)

    # The dungeon scene scripts use opcodes with full text pointers.
    for filename, scripts in (
        ("shrine.json", ((0xBC520, 0xBE2E2),)),
        ("silver-lake.json", ((0xC09FF, 0xC14E3),)),
        ("verdant-forest.json", ((0xC24FF, 0xC2EE4),)),
        ("rafias.json", ((0xB8E8E, 0xB8F2A), (0xC3E34, 0xC5695))),
        ("mirage-tower.json", ((0xB8F3E, 0xB8FE9), (0xC7EBC, 0xC93EF))),
        ("rafias-return.json", ((0xCB2E4, 0xCCBC4),)),
        ("door-of-fate.json", ((0xCEF2D, 0xCFE7F),)),
        ("postgame-tower.json", ((0xD1524, 0xD1E7D),)),
        ("postgame-gate.json", ((0xBA3DE, 0xBAA71),)),
        ("yggdrasil-trials.json", ((0xD2C35, 0xD2E64),)),
        ("yggdrasil-core.json", ((0xD2E64, 0xD382D),)),
        ("yggdrasil-merchant.json", ((0xB8FFB, 0xB9102),)),
    ):
        records = {}
        for key, lines in json.loads((ROOT / filename).read_text(encoding="utf-8")).items():
            if not 1 <= len(lines) <= 2:
                raise ValueError(f"Expected one or two lines for {filename} entry {key}")
            try:
                records[int(key, 16)] = text_record(lines, advances, 18, blank_rows=1)
            except ValueError as error:
                raise ValueError(f"{filename} entry {key}: {error}") from error
        found = set()
        for script_start, script_end in scripts:
            for match in re.finditer(rb"\x09[\x00-\x07](.{3})\x00", base[script_start:script_end], re.DOTALL):
                original = int.from_bytes(match[1], "little") - ROM_BASE
                if original in records:
                    redirect(script_start + match.start(1), original, records[original], expanded=True)
                    found.add(original)
        if missing := records.keys() - found:
            offsets = ", ".join(f"{key:x}" for key in sorted(missing))
            raise ValueError(f"Missing map script references for {filename}: {offsets}")

    # The field engine assembles chest rewards across separate print calls.
    # Leave the same row advances and keep the native item and number lookups.
    for pointer, original, lines in (
        (0x273A6, 0xB7A87, ["Open the treasure chest?", "", choices(16, 48, advances)]),
        (0x27570, 0xB7AA2, ["", "The chest was empty."]),
        (0x274DE, 0xB7AB3, [" found!", ""]),
        (0x2750A, 0xB7ABD, ["{PLAYER} received", ""]),
        (0x27544, 0xB7ABD, ["{PLAYER} received", ""]),
        (0x2752A, 0xB7AC4, [""]),
        (0x274FB, 0xB7ACD, ["", "Your inventory is full."]),
        (0x27539, 0xB7ADF, ["Found some gold!", ""]),
        (0x27559, 0xB7AEC, [" G."]),
        (0x27584, 0xB7AF5, ["A trap went off!", "A needle pricked your hand.", "You've been poisoned!"]),
        (0x2759E, 0xB7B29, ["A trap went off!", "Smoke pours out!", "You've been blinded!"]),
        (0x275C7, 0xB7B5B, ["A trap went off!", "The chest exploded!", ""]),
        (0x275DB, 0xB7B80, ["A trap went off!", "It drained your energy!", ""]),
        (0x27618, 0xB7BAF, ["A trap went off!", "Your surroundings warped!", "{PLAYER} teleported!"]),
    ):
        redirect(pointer, original, text_record(lines, advances, 18), expanded=True)
    write_change(rom, 0x27600, b"\x21\x05\x23\x03", b"\x1b" + address(0x3E0158, 3))
    write_erased(rom, 0x3E03E0, text_record([" HP lost!"], advances, 18))
    write_erased(rom, 0x3E03F0, text_record([" EP lost!"], advances, 18))

    for pointer, original, label in (
        (0x1AF87, 0x1AF74, "Parts"), (0x1AF8D, 0x1AF79, "Items"), (0x1AF93, 0x1AF7F, "Back"),
        (0x1AFEA, 0x1AFC1, "Arms"), (0x1AFF0, 0x1AFC6, "Legs"), (0x1AFF6, 0x1AFCB, "Backpack"),
        (0x1AFFC, 0x1AFD3, "Materials"), (0x1B002, 0x1AFDA, "Extras"), (0x1B008, 0x1AFE2, "Back"),
        (0x1B058, 0x1B03F, "Recovery"), (0x1B05E, 0x1B045, "Combat"),
        (0x1B064, 0x1B04B, "Tools"), (0x1B06A, 0x1B050, "Back"),
        (0x1B0B9, 0x1B09B, "Equip"), (0x1B0BF, 0x1B0A0, "Develop"),
        (0x1B0C5, 0x1B0A6, "Raise"), (0x1B0CB, 0x1B0AC, "Stats"), (0x1B0D1, 0x1B0B1, "Back"),
        (0x1B127, 0x1B105, "Unitron"), (0x1B12D, 0x1B10C, "Pilot"),
        (0x1B133, 0x1B113, "Engineer"), (0x1B139, 0x1B11A, "Erel"), (0x1B13F, 0x1B11F, "Back"),
        (0x1B19C, 0x1B173, "R Arm"), (0x1B1A2, 0x1B179, "L Arm"), (0x1B1A8, 0x1B17F, "Legs"),
        (0x1B1AE, 0x1B184, "Backpack"), (0x1B1B4, 0x1B18C, "Extras"), (0x1B1BA, 0x1B194, "Back"),
        (0x1B5A1, 0x1B5D4, "Owned"),
        (0x1C496, 0x1C543, "Name:"), (0x1C4B1, 0x1C549, "Class: Pilot"),
        (0x1C4BF, 0x1C554, "Level:"), (0x1C4DD, 0x1C55A, "Rank:"), (0x1C530, 0x1C56C, "Crest:"),
        (0x1C57B, 0x1C5D5, "Legend"), (0x1C588, 0x1C5DC, "M.O.M."), (0x1C595, 0x1C5E3, "High Master"),
        (0x1C5A2, 0x1C5EB, "Lord"), (0x1C5AF, 0x1C5F0, "Duke"), (0x1C5BC, 0x1C5F6, "Marquis"),
        (0x1C5C9, 0x1C5FC, "Viscount"), (0x1C5D0, 0x1C604, "Novice"),
        (0x1C70B, 0x1C79D, "Name:"), (0x1C726, 0x1C7A3, "Class: Engineer"),
        (0x1C734, 0x1C7AE, "Level:"), (0x1C78A, 0x1C7C6, "Crest:"),
        (0x1C8FA, 0x1C9AA, "Name:"), (0x1C915, 0x1C9B0, "Class: ???"),
    ):
        redirect(pointer, original, text_record([label], advances, 10), expanded=True)

    carrier_rows = {
        7: [choices(32, 80, advances)],
        9: [positioned("Use", "Discard", 0, 40, advances)],
    }
    for filename in ("carrier-field.json", "carrier-items.json", "carrier-hangar.json"):
        for key, lines in json.loads((ROOT / filename).read_text(encoding="utf-8")).items():
            row = int(key)
            if not 0 <= row < 40 or row in carrier_rows:
                raise ValueError(f"Invalid Carrier row {key} in {filename}")
            carrier_rows[row] = lines

    # Each partner owns the same 40 dialogue slots. Rows with ten entries
    # retain individual voices. Other rows share English for the same action.
    for row, lines in carrier_rows.items():
        variants = [lines] * 10 if isinstance(lines[0], str) else lines
        if len(variants) != 10:
            raise ValueError(f"Expected ten partners for Carrier row {row}")
        for index, variant in enumerate(variants):
            pointer = 0x199C9 + index * 0xA0 + row * 4
            original = int.from_bytes(base[pointer:pointer + 4], "little") - ROM_BASE
            if not 0x17897 <= original < 0x199C9:
                raise ValueError(f"Unexpected Carrier text pointer at {pointer:#08x}")
            clear = base[original:original + 2] == b"\xff\x02"
            try:
                record = text_record(variant, advances, 18, clear=clear, blank_rows=1)
            except ValueError as error:
                raise ValueError(f"Carrier row {row}, partner {index + 1}: {error}") from error
            # The typewriter uses FF 05 through FF 07 for native names.
            for command, native in zip(NAME_CONTROLS.values(), (5, 6, 7), strict=True):
                record = record.replace(command, b"\xff\x0a" + bytes((0xFF, native)) + VWF_MODE)
            end = base.index(END, original)
            if base[end - 2:end] == b"\xff\x0f":
                record = record[:-2] + b"\xff\x0f" + END
            redirect(pointer, original, record, expanded=True)

    # The Carrier reads the first text pointer in each 13-byte use record.
    # The other pointers select the native effect and battle presentation.
    carrier_effects = json.loads((ROOT / "carrier-effects.json").read_text(encoding="utf-8"))
    for key, label in carrier_effects.items():
        effect = int(key, 16)
        if not 0x18 <= effect <= 0x2A:
            raise ValueError(f"Invalid Carrier item effect {key}")
        for variant in range(11):
            entry = 0xE4612 + ((effect - 0x18) * 11 + 1 + variant) * 13
            original = int.from_bytes(base[entry + 1:entry + 4], "little") - ROM_BASE
            if base[entry] != 0x80 or not 0xE5B4E <= original < 0xE72DF:
                raise ValueError(f"Unexpected Carrier item effect at {entry:#08x}")
            redirect(entry + 1, original, text_record([label], advances, 18), size=3, expanded=True)

    for pointer, original, label, columns in (
        (0x1B83B, 0x1C391, "Attack", 9), (0x1B8C7, 0x1C397, "Defense", 9),
        (0x1B953, 0x1C39D, "Speed", 9), (0x1C285, 0x1C391, "Attack", 9),
        (0x1C2CB, 0x1C397, "Defense", 9), (0x1C311, 0x1C39D, "Speed", 9),
        (0x1C923, 0x1C9BF, "Attack", 9), (0x1C93F, 0x1C9C5, "Defense", 9),
        (0x1C95B, 0x1C9CB, "Speed", 9), (0x1CB3A, 0x1CC50, "Attack", 9),
        (0x1CB72, 0x1CC56, "Defense", 9), (0x1CBAA, 0x1CC5C, "Speed", 9),
        (0x1BA5B, 0x1BA68, "Remove this part.", 18),
        (0x1BAC4, 0x1BB65, positioned("Dev. limit", "/", 0, 88, advances), 18),
        (0x1BAF7, 0x1BB75, positioned("Use limit", "/", 0, 88, advances), 18),
        (0x1BB21, 0x1BB85, "Elem:", 5), (0x1BB49, 0x1BBB7, "EP Cost:", 7),
        (0x1C375, 0x1BB8F, "None", 5),
        (0x1BE9E, 0x1BF35, "Base part", 10),
        (0x1BECF, 0x1BF3D, "Material", 10), (0x1BF00, 0x1BF44, "Success", 10),
    ):
        redirect(pointer, original, text_record([label], advances, columns), expanded=True)
    element_stride = 12
    element_labels = b"".join(
        text_record([label], advances, 4).ljust(element_stride, b"\0") for label in elements
    )
    write_change(rom, 0x1BB34, b"\x05", bytes([element_stride]))
    write_change(rom, 0x1BB36, address(0x1BB8F, 4), address(store_expanded(element_labels), 4))

    arena_text = json.loads((ROOT / "arena.json").read_text(encoding="utf-8"))
    for pointer, original in (
        (0x29542, 0xD56AD), (0x2958D, 0xD56CE), (0x295EF, 0xD56E8), (0x2968A, 0xD5741),
        (0x29695, 0xD5762), (0xD5746, 0xD5762), (0xD574A, 0xD578C), (0xD574E, 0xD57B6),
        (0xD5752, 0xD57E0), (0xD5756, 0xD5809), (0xD575A, 0xD5833), (0xD575E, 0xD585D),
        (0x297A6, 0xD5887), (0x297C2, 0xD5896), (0x29A11, 0xD5911), (0x29A4B, 0xD5924),
        (0x2A427, 0xD5937), (0x2A4FE, 0xD5948),
        (0xD5BB2, 0xD5957), (0xD5BB6, 0xD597C), (0xD5BBA, 0xD5998),
        (0xD5BC2, 0xD59B5), (0xD5BC6, 0xD59DA), (0xD5BCA, 0xD59F4),
        (0xD5BD2, 0xD5A11), (0xD5BD6, 0xD5A36), (0xD5BDA, 0xD5A50),
        (0xD5BE2, 0xD5A6D), (0xD5BE6, 0xD5A93), (0xD5BEA, 0xD5AAC),
        (0xD5BF2, 0xD5AC9), (0xD5BF6, 0xD5AEF), (0xD5BFA, 0xD5B0B),
        (0xD5C02, 0xD5B28), (0xD5C06, 0xD5B4F), (0xD5C12, 0xD5B71), (0xD5C16, 0xD5B97),
    ):
        lines = arena_text[f"{original:x}"]
        redirect(pointer, original, text_record(lines, advances, 18), expanded=True)
    redirect(0x29490, 0xD56D8, text_record([choices(40, 88, advances)], advances, 18), expanded=True)

    # The Arena advances through its grade and match labels by fixed strides.
    arena_stride = 16
    for original, titles, pointers, spans in (
        (0xD5702, [f"Grade {grade}" for grade in "EDCBASX"], (0x29634, 0x2978D),
         ((0x2964F, b"\x09\0\0\0"), (0x2979A, b"\x09"))),
        (0xD58A5, [f"Match {number}" for number in range(1, 7)], (0x299ED,),
         ((0x299FD, b"\x0a\0\0\0"),)),
    ):
        directory = b"".join(
            text_record([title, ""], advances, 8).ljust(arena_stride, b"\0") for title in titles
        )
        destination = address(store_expanded(directory), 4)
        for pointer in pointers:
            write_change(rom, pointer, address(original, 4), destination)
        for operand, expected in spans:
            write_change(rom, operand, expected, arena_stride.to_bytes(len(expected), "little"))
    redirect(0x29665, 0xD5738, text_record(["Grade X", ""], advances, 8), expanded=True)

    # The main-menu Help has 16 content rows and a native page counter.
    # Keep the original elemental glyphs so the glossary matches combat.
    help_icons = {
        "[Light]": 0xE7, "[Dark]": 0xE8, "[Fire]": 0xE9, "[Water]": 0xEA,
        "[Wood]": 0xEB, "[Earth]": 0xEC, "[Wind]": 0xED,
    }
    help_pages = {}
    for filename in ("help-basics.json", "help-combat.json", "help-workshop.json"):
        for key, lines in json.loads((ROOT / filename).read_text(encoding="utf-8")).items():
            page = int(key)
            if page in help_pages:
                raise ValueError(f"Duplicate Help page {key}")
            help_pages[page] = lines
    if set(help_pages) != set(range(1, 18)):
        raise ValueError("Expected all 17 Help pages")

    for page, lines in help_pages.items():
        pointer = 0x5D3FD + (page - 1) * 4
        original = int.from_bytes(base[pointer:pointer + 4], "little") - ROM_BASE
        end = base.index(END, original)
        native_rows = base[original:end].split(NEWLINE)
        if not 1 <= len(lines) <= 16 or len(native_rows) != 17 or not native_rows[0].startswith(b"\xff\x02"):
            raise ValueError(f"Unexpected row layout in Help page {page}")
        rows = []
        for line in lines:
            if not line:
                rows.append(b"")
                continue
            marker, _, remainder = line.partition(" ")
            icon = bytes([help_icons[marker]]) if marker in help_icons else b""
            if icon:
                line = remainder
            try:
                row = text_record([line], advances, 18 - len(icon))
            except ValueError as error:
                raise ValueError(f"Help page {page}: {error}") from error
            rows.append(icon + row[:-2])
        rows.extend([b""] * (16 - len(rows)))
        rows.append(native_rows[-1])
        record = b"\xff\x02" + NEWLINE.join(rows) + END
        redirect(pointer, original, record, expanded=True)

    for (pointer, original), payload in zip(PROLOGUE_POINTERS, crawl_records, strict=True):
        redirect(pointer, original, payload)
    return bytes(rom)


def ips_patch(base, patched):
    if len(base) > len(patched):
        raise ValueError("IPS writer supports fixed-size or expanded cartridges")
    # IPS extends the destination with zeros. Write erased flash explicitly.
    base = base.ljust(len(patched), b"\0")
    records = bytearray(b"PATCH")
    offset = 0
    for changed, pairs in itertools.groupby(zip(base, patched), lambda pair: pair[0] != pair[1]):
        if not changed:
            offset += sum(1 for _ in pairs)
            continue
        payload = bytes(result for _, result in pairs)
        for index in range(0, len(payload), 0xFFFF):
            start = offset + index
            chunk = payload[index:index + 0xFFFF]
            records.extend(start.to_bytes(3, "big"))
            if len(chunk) > 3 and chunk.count(chunk[0]) == len(chunk):
                records.extend(b"\0\0" + len(chunk).to_bytes(2, "big") + chunk[:1])
            else:
                records.extend(len(chunk).to_bytes(2, "big") + chunk)
        offset += len(payload)
    return records + b"EOF"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rom", type=Path, default=BASE_ROM)
    parser.add_argument("--out", type=Path, default=ROOT / "build")
    parser.add_argument("--asw", default="asw")
    parser.add_argument("--p2bin", default="p2bin")
    args = parser.parse_args()

    base = args.rom.read_bytes()
    patched = build_rom(base, assemble(args.asw, args.p2bin))
    args.out.mkdir(parents=True, exist_ok=True)
    rom_path = args.out / "unitron-english-preview.ngc"
    patch_path = args.out / "unitron-english-preview.ips"
    if any(path.resolve() == args.rom.resolve() for path in (rom_path, patch_path)):
        raise ValueError("Choose a separate output directory from the base ROM")
    rom_path.write_bytes(patched)
    patch_path.write_bytes(ips_patch(base, patched))
    print(rom_path)
    print(patch_path)


if __name__ == "__main__":
    main()
