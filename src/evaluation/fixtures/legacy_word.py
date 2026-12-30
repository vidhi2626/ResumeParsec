"""Bounded reader for the flat CFBF v3 profile written by the fixture DOC exporter."""

from dataclasses import dataclass
import re
from struct import unpack_from

MAX_DOC_BYTES = 1024 * 1024
SECTOR = 512
MINI_SECTOR = 64
MINI_CUTOFF = 4096
FREE, END, FAT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD
MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")


class InvalidWordDocument(ValueError):
    """A malformed or unsupported fixture DOC."""


def _require(condition: bool) -> None:
    if not condition:
        raise InvalidWordDocument("invalid_fixture_doc")


def _u16(data: bytes, offset: int) -> int:
    return unpack_from("<H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return unpack_from("<I", data, offset)[0]


def _words(data: bytes) -> tuple[int, ...]:
    return unpack_from(f"<{len(data)//4}I", data)


def _decode_utf16(data: bytes) -> str:
    try:
        return data.decode("utf-16-le")
    except UnicodeDecodeError:
        raise InvalidWordDocument("invalid_fixture_doc") from None


def _ceil_div(size: int, unit: int) -> int:
    return (size + unit - 1) // unit


def _chain(start: int, table: tuple[int, ...], claimed: set[int],
           count: int | None = None) -> list[int]:
    """Claim each sector once, rejecting cycles, aliases and invalid indices."""
    ids = []
    while start != END:
        _require(0 <= start < len(table) and start not in claimed)
        _require(count is None or len(ids) < count)
        ids.append(start)
        claimed.add(start)
        start = table[start]
    _require(count is None or len(ids) == count)
    return ids


@dataclass(frozen=True)
class _Entry:
    name: str
    color: int
    left: int
    right: int
    child: int
    start: int
    size: int


def _directory(data: bytes) -> tuple[_Entry, list[_Entry]]:
    slots = {}
    for index, offset in enumerate(range(0, len(data), 128)):
        raw = data[offset:offset+128]
        kind = raw[66]
        if kind == 0:
            continue
        name_length = _u16(raw, 64)
        _require(kind == (5 if index == 0 else 2) and raw[67] in (0, 1))
        _require(4 <= name_length <= 64 and name_length % 2 == 0)
        _require(raw[name_length-2:name_length] == b"\0\0" and _u32(raw, 124) == 0)
        name = _decode_utf16(raw[:name_length-2])
        # The supported exporter uses ASCII UTF-16 units for stream names.
        _require(name.isascii() and not any(char in name for char in "\0\\/:!"))
        _require(not any(raw[100:108]))  # Root and stream creation times.
        if kind == 2:
            _require(not any(raw[80:96]) and not any(raw[108:116]))  # Stream CLSID and modified time.
        left, right, child = unpack_from("<III", raw, 68)
        slots[index] = _Entry(name, raw[67], left, right, child, _u32(raw, 116), _u32(raw, 120))
    _require(0 in slots)
    root = slots.pop(0)
    _require(root.name == "Root Entry" and root.left == root.right == FREE)
    # The pinned LibreOffice exporter writes all-red directory entries.
    exporter_colors = root.color == 0 and all(entry.color == 0 for entry in slots.values())
    visited, streams = set(), []
    pending = [(root.child, None, None, False)]
    while pending:
        index, lower, upper, red_parent = pending.pop()
        if index == FREE:
            continue
        _require(index in slots and index not in visited)
        visited.add(index)
        stream = slots[index]
        # MS-CFB sorts by UTF-16 length first, then simple uppercase code units.
        # Within ASCII the code-point count and uppercase mapping are exact.
        key = (len(stream.name), stream.name.upper())
        _require((lower is None or lower < key) and (upper is None or key < upper))
        _require(stream.child == FREE)
        is_red = stream.color == 0
        _require(exporter_colors or not (red_parent and is_red))
        streams.append(stream)
        pending.append((stream.left, lower, key, is_red))
        pending.append((stream.right, key, upper, is_red))
    _require(len(visited) == len(slots))
    return root, streams


def _compound_streams(data: bytes) -> dict[str, bytes]:
    _require(2*SECTOR <= len(data) <= MAX_DOC_BYTES and len(data) % SECTOR == 0)
    _require(data[:8] == MAGIC and not any(data[8:24]))
    minor, major, order, shift, mini_shift = unpack_from("<5H", data, 24)
    # LibreOffice emits minor 0x3B. 0x3E is the conventional CFBF v3 revision.
    _require(minor in (0x3B, 0x3E) and (major, order, shift, mini_shift) == (3, 0xFFFE, 9, 6))
    _require(not any(data[34:44]) and _u32(data, 56) == MINI_CUTOFF)
    sector_count = len(data)//SECTOR - 1
    fat_count, directory_start = unpack_from("<II", data, 44)
    mini_fat_start, mini_fat_count, difat_start, difat_count = unpack_from("<IIII", data, 60)
    _require(difat_start == END and difat_count == 0)
    _require(1 <= fat_count <= 109 and sector_count <= fat_count * (SECTOR//4))

    view = memoryview(data)

    def sector(index):
        return view[(index+1)*SECTOR:(index+2)*SECTOR]

    header_fat = _words(data[76:SECTOR])
    fat_ids = header_fat[:fat_count]
    _require(len(set(fat_ids)) == fat_count and all(index < sector_count for index in fat_ids))
    _require(all(index == FREE for index in header_fat[fat_count:]))
    fat_raw = _words(b"".join(sector(index) for index in fat_ids))
    fat = fat_raw[:sector_count]
    _require(all(value == FREE for value in fat_raw[sector_count:]))
    _require({index for index, value in enumerate(fat) if value == FAT} == set(fat_ids))
    _require(all(value in (FREE, END, FAT) or value < sector_count for value in fat))

    used = set(fat_ids)
    directory = b"".join(sector(i) for i in _chain(directory_start, fat, used))
    root, entries = _directory(directory)
    mini_fat = _words(b"".join(sector(i) for i in _chain(mini_fat_start, fat, used, mini_fat_count)))

    def regular(start, size):
        _require(size <= sector_count * SECTOR)
        return b"".join(sector(i) for i in _chain(start, fat, used, _ceil_div(size, SECTOR)))[:size]

    _require(root.size % MINI_SECTOR == 0)
    mini_stream = memoryview(regular(root.start, root.size))
    mini_count = len(mini_stream)//MINI_SECTOR
    _require(mini_count <= len(mini_fat) and all(value == FREE for value in mini_fat[mini_count:]))
    mini_fat = mini_fat[:mini_count]
    _require(all(value in (FREE, END) or value < mini_count for value in mini_fat))
    mini_used, streams = set(), {}
    for entry in entries:
        start, size = entry.start, entry.size
        if size == 0:
            _require(start in (END, FREE))
            content = b""
        elif size < MINI_CUTOFF:
            indices = _chain(start, mini_fat, mini_used, _ceil_div(size, MINI_SECTOR))
            content = b"".join(mini_stream[i*MINI_SECTOR:(i+1)*MINI_SECTOR] for i in indices)[:size]
        else:
            content = regular(start, size)
        streams[entry.name.lower()] = content
    _require(all(index in used or value == FREE for index, value in enumerate(fat)))
    _require(all(index in mini_used or value == FREE for index, value in enumerate(mini_fat)))
    return streams


def fixture_doc_text(data: bytes) -> str:
    """Return the validated main story, including its native structural delimiters."""
    streams = _compound_streams(data)
    word = streams.get("worddocument", b"")
    _require(len(word) >= 154)
    _require(unpack_from("<HH", word) == (0xA5EC, 0x0101))
    flags = _u16(word, 10)
    _require(flags & 0x1000 and not flags & 0x8100)  # fExtChar, neither encrypted nor obfuscated.
    table = streams.get("1table" if flags & 0x0200 else "0table", b"")
    _require(bool(table))
    _require((_u16(word, 32), _u16(word, 62), _u16(word, 152)) == (14, 22, 136))
    fib_end = 154 + 8 * 136 + 2
    first, limit = unpack_from("<II", word, 24)
    meaningful_size = _u32(word, 64)  # FibRgLw97.cbMac
    _require(fib_end <= first < limit <= meaningful_size <= len(word))
    _require(_u16(word, fib_end-2) == 0)
    main_cp = _u32(word, 76)
    # ccpFtn, ccpHdd, ccpAtn, ccpEdn, ccpTxbx, ccpHdrTxbx. Offset 88 is reserved.
    _require(all(_u32(word, offset) == 0 for offset in (80, 84, 92, 96, 100, 104)))
    clx_offset, clx_size = unpack_from("<II", word, 0x1A2)
    # These tiny exports contain one uncompressed UTF-16 piece and no CLX formatting records.
    _require(clx_size == 21 and clx_offset + clx_size <= len(table))
    clx = table[clx_offset:clx_offset+clx_size]
    _require(clx[0] == 2 and _u32(clx, 1) == 16)
    cp_start, cp_end = unpack_from("<II", clx, 5)
    piece_offset = _u32(clx, 15)
    _require(cp_start == 0 and cp_end == main_cp > 0)
    _require(not _u16(clx, 13) & 0x0005)  # fNoParaLast conflicts with the CR; fDirty must be zero.
    _require(piece_offset == first and first + 2*cp_end == limit)
    text = _decode_utf16(word[first:limit])
    _require(text.endswith("\r"))
    return text


def fixture_doc_lines(data: bytes) -> tuple[str, ...]:
    """Expose the transcription lines without changing authored spaces or tabs."""
    return tuple(line for line in re.split(r"[\r\x07]", fixture_doc_text(data)) if line)
