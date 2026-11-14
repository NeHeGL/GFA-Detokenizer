#!/usr/bin/env python3
"""Detokenize GFA-BASIC3 .GFA source files into readable .LST listings.

Port of the relevant format-parsing logic from gfalist (Peter Backes,
GPL-2.0, codeberg.org/kollo/gfalist) -- sky.c's header/identifier-pool/
line-token structure and gf4tp_tp()'s per-line token-to-text conversion --
driven by the keyword/operator tables extracted from its tables.c
(see gfa_token_tables.json).

File layout (version 3 and 4, which share layout -- gfarecl[3] ==
gfarecl[4] == {10, 38} bytes/count):

  offset 0-1:    general info: [type byte (0x00=SAVE/0xFF=PSAVE)][version]
  offset 2-11:   10-byte magic "GFA-BASIC3"
  offset 12+:    38 x 4-byte big-endian "sep" pointers (sep[0] is always 0)
                 sep[0..16]  -> bounds of the identifier pool (16 name groups)
                 sep[16..19] -> bounds of the program listing (tokenized lines)
                 sep[19..35] -> per-group identifier counts (as byte deltas /4)
                 sep[35..37] -> trailing variable-value storage area
  pool_base = 12 + 38*4 = 164  (all sep values are byte offsets from here)

Identifier pool: 16 groups (by sigil: ! $ % # & | !() $() %() #() &() |()
label PROCEDURE FUNCTION FUNCTION$), each a sequence of Pascal strings
([1-byte length][chars]), group population given by sep[19+i..20+i].
Each group's total consumed bytes are padded to an even length.

Program listing: sequence of lines, each [2-byte big-endian size (includes
the 2 size bytes themselves)][size-2 bytes of token content].
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from pathlib import Path

try:
    import PySimpleGUI as sg
    HAS_GUI = True
except ImportError:
    HAS_GUI = False


def _resource_path(name: str) -> Path:
    """Find a data file next to the script, or inside a PyInstaller bundle."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return base / name


_tables = json.loads(_resource_path("gfa_token_tables.json").read_text())
GFALCT: list[str] = _tables["gfalct"]  # indexed by lct = lcp // 4
GFAPFT: list[str] = _tables["gfapft"]  # indexed by primary function token
GFASFT: list[str] = _tables["gfasft"]  # indexed by secondary function token

# Variable-suffix text, by type index (from sky.c gfavst)
GFAVST = ["#", "$", "%", "!", "#(", "$(", "%(", "!(", "&", "|", "", "", "&(", "|(", "", "$"]
GFANCT = "0123456789ABCDEF"

# GFA-BASIC 3.78 (GBE) additions, read from the 3.78 editor's own tables:
# statement names by lcp, single-byte function entries the 3.6 table leaves
# blank, and the two-byte function codes (high byte d1..d4).
_t378 = json.loads(_resource_path("gfa_token_tables_378.json").read_text())
GFALCT378: set[int] = set()
for _k, _v in _t378["lcp"].items():
    _i = int(_k) // 4
    while len(GFALCT) <= _i:
        GFALCT.append("")
    if not GFALCT[_i].strip():
        GFALCT[_i] = _v
        GFALCT378.add(_i)
for _k, _v in _t378["pft"].items():
    if not GFAPFT[int(_k)].strip():
        GFAPFT[int(_k)] = _v
GFASFT378: dict[int, str] = {int(_k): _v for _k, _v in _t378["sft"].items()}

# INLINE data blocks met while detokenizing (one bytes object per INLINE
# statement, in source order). Reset by _detokenize_data.
INLINE_BLOCKS: list[bytes] = []

GFARECL = {3: (10, 38), 4: (10, 38)}  # (magic length, sep count) per version

# The on-disk "version" byte is a coarse *file-format* revision, not the
# GFA-BASIC product release number -- per gfalist's sky.h: 3 = "Atari V3.0",
# 4 = "Atari V3.5". Confirmed empirically too: our older 3.00-era samples are
# all tagged 3, while GFA-Basic Editor 3.60TT's samples are all tagged 4 --
# format 4 covers 3.5 through at least 3.60TT, not a "GFA-BASIC 4.x" product.
VERSION_LABELS = {3: "GFA Basic 3.0", 4: "GFA Basic 3.5+"}


def version_label(vers: int) -> str:
    return VERSION_LABELS.get(vers, f"GFA Basic (format version {vers})")


class GfaFormatError(Exception):
    pass


# ---------------------------------------------------------------------------
# Format parsing
# ---------------------------------------------------------------------------

def parse_header(data: bytes) -> tuple[int, list[int], int]:
    """Returns (version, sep[38], pool_base)."""
    if len(data) < 12:
        raise GfaFormatError("File too small to be a GFA-BASIC source file")
    if data[2:10] == b"GfABASIC":
        raise GfaFormatError(
            "This is a GFA-BASIC 1.x/2.x file -- an older, differently-"
            "structured format that this tool doesn't support yet"
        )
    if data[2:12] != b"GFA-BASIC3":
        raise GfaFormatError("Not a GFA-BASIC tokenized source file (magic not found)")
    vers = data[1]
    if vers not in GFARECL:
        raise GfaFormatError(f"Unsupported GFA-BASIC3 file-format version {vers}")
    mag_len, sep_count = GFARECL[vers]
    off = 2 + mag_len
    if len(data) < off + 4 * sep_count:
        raise GfaFormatError("File read error: too short (the header is cut off)")
    sep = [struct.unpack(">i", data[off + 4 * i : off + 4 * i + 4])[0] for i in range(sep_count)]
    pool_base = off + 4 * sep_count
    return vers, sep, pool_base


def find_editor_stamp(data: bytes) -> str | None:
    """Look for an optional "GB32"-tagged [1-byte length][text] record in the
    trailing variable-value storage area. Written by GBE (a third-party
    GFA-BASIC editor, gfabasic.net) when it saves a file -- e.g. "GFA-Basic
    Editor v3.70 68K" -- recording the exact tool/version that last saved
    the file. Not present in files saved by the classic ROM-based editor,
    and not present in every GBE-saved file either (older GBE versions
    apparently didn't always write it) -- so this is a bonus when available,
    not something to rely on.
    """
    idx = data.find(b"GB32")
    if idx == -1 or idx + 5 > len(data):
        return None
    length = data[idx + 4]
    start = idx + 5
    if length == 0 or start + length > len(data):
        return None
    chunk = data[start : start + length]
    if any(b < 0x20 or b > 0x7E for b in chunk):
        return None
    return chunk.decode("latin1")


def _to_lower_ascii(b: int) -> int:
    if 0x41 <= b <= 0x5A:
        return b + 0x20
    return b


def parse_identifier_pool(data: bytes, sep: list[int], pool_base: int) -> list[list[str]]:
    """Returns ident[16], each a list of variable/array/label/proc names (lowercased)."""
    # Some GBE saves (e.g. ECHELTST.GFA) use sep[16]==0: listing starts at pool_base
    # with no separate name bytes, while sep[20..] still carry slot counts.
    if sep[16] == 0:
        return [
            [""] * ((sep[20 + i] - sep[19 + i]) // 4)
            for i in range(16)
        ]
    if sep[16] < 0 or sep[0] < 0 or pool_base + sep[16] > len(data):
        raise GfaFormatError("File corrupt: the header's offsets point outside the file")
    pool_end = pool_base + sep[16]
    pos = pool_base + sep[0]
    ident: list[list[str]] = []
    ends: list[int] = []
    for i in range(16):
        count = (sep[20 + i] - sep[19 + i]) // 4
        names = []
        # The editor starts group i at the header's own offset sep[i], not where the previous group ended. They are equal in
        # every normal file; CD_45.GFA stores 0 for two groups and the 3.60TT E editor then shows the first group's names
        # for them (a8%, d8%, ... instead of scr%, scr1%).
        if i > 0 and sep[i] != pos - pool_base and 0 <= sep[i] < sep[16]:
            pos = pool_base + sep[i]
        group_start = pos
        for _ in range(count):
            if pos >= len(data):
                raise GfaFormatError("Identifier pool truncated")
            ln = data[pos]
            pos += 1
            raw = data[pos : pos + ln]
            pos += ln
            names.append(bytes(_to_lower_ascii(b) for b in raw).decode("latin1"))
        ends.append(pos)
        consumed = pos - group_start
        if consumed & 1:
            pos += 1  # even-byte padding per group
        ident.append(names)
    if pos > pool_end:
        raise GfaFormatError("Identifier pool overran its declared bounds")
    pool = _Pool(ident)
    pool.data, pool.ends, pool.pool_end = data, ends, pool_end
    return pool


class _Pool(list):
    """The name tables, plus the editor's habit of reading a table as part of one continuous run of names: an index past
    the end of a table carries on into the bytes that follow (the padding byte, then the next table's names). A file
    can refer to such a name (C09 uses 'pvk' this way), so resolve_var falls back to overflow_name()."""
    data: bytes = b""
    ends: list = []
    pool_end: int = 0

    def overflow_name(self, type_: int, var: int) -> str | None:
        pos, n = self.ends[type_], len(self[type_])
        while pos < self.pool_end and pos < len(self.data):
            ln = self.data[pos]
            pos += 1
            if n == var:
                return bytes(_to_lower_ascii(b) for b in self.data[pos : pos + ln]).decode("latin1")
            pos += ln
            n += 1
        return None


def split_listing_lines(data: bytes, sep: list[int], pool_base: int) -> list[bytes]:
    """Returns raw token bytes for each program line."""
    if sep[16] < 0 or pool_base + sep[16] > len(data):
        raise GfaFormatError("File corrupt: the header's offsets point outside the file")
    listing_start = pool_base + sep[16]
    remaining = sep[19] - sep[16]
    pos = listing_start
    lines = []
    while remaining > 0:
        if pos + 2 > len(data):
            raise GfaFormatError("Listing truncated (line size field past EOF)")
        size = struct.unpack(">H", data[pos : pos + 2])[0]
        if size < 2:
            raise GfaFormatError(f"Invalid line size {size} at offset {pos}")
        content = data[pos + 2 : pos + size]
        lines.append(content)
        pos += size
        remaining -= size
    return lines


# The editor hides a variable's type suffix when it equals the DEFxxx default of the name's first letter
# (gbe.prg 0x500fe: default table at 0x4f578, rebuilt before an export by scanning every DEFINT/DEFFLT/DEFBYT/
# DEFWRD/DEFBIT/DEFSTR line in listing order, 0x4563e; type bytes at 0x4fd42; array groups are type+4).
DEF_LCP_TYPE = {1524: 2, 1528: 0, 1532: 9, 1536: 8, 1540: 3, 1544: 1}   # DEFINT DEFFLT DEFBYT DEFWRD DEFBIT DEFSTR
_DEF_TYPES: dict[str, int] = {}     # upper-case first letter -> default scalar group (absent: 0, float)


def scan_def_types(lines_raw: list[bytes]) -> None:
    _DEF_TYPES.clear()
    for raw in lines_raw:
        if len(raw) < 4:
            continue
        lcp = (raw[0] << 8) | raw[1]
        typ = DEF_LCP_TYPE.get(lcp)
        if typ is None or raw[2] != 0xDE:
            continue
        s = raw[4: 4 + raw[3]].decode("latin1")
        i = 0
        while i < len(s):
            c = s[i].upper()
            i += 1
            if not "A" <= c <= "Z":
                continue
            hi = c
            if i + 1 < len(s) and s[i] == "-" and "A" <= s[i + 1].upper() <= "Z":
                hi = s[i + 1].upper()
                i += 2
            lo, hi = min(c, hi), max(c, hi)
            for k in range(ord(lo), ord(hi) + 1):
                _DEF_TYPES[chr(k)] = typ


def resolve_var(ident: list[list[str]], type_: int, var: int) -> str:
    try:
        name = ident[type_][var]
    except IndexError:
        name = ident.overflow_name(type_, var) if hasattr(ident, "overflow_name") else None
        if name is None:
            name = f"v{type_:x}_{var:x}"
    base = type_ - 4 if type_ in (4, 5, 6, 7, 12, 13) else type_
    if type_ not in (10, 11, 14, 15) and name and _DEF_TYPES.get(name[0].upper(), 0) == base:
        return name + ("(" if type_ in (4, 5, 6, 7, 12, 13) else "")      # default type: no suffix
    return name + GFAVST[type_]


def pop16(buf: bytes, pos: int) -> tuple[int, int]:
    return struct.unpack(">H", buf[pos : pos + 2])[0], pos + 2


def pop32(buf: bytes, pos: int) -> tuple[int, int]:
    return struct.unpack(">i", buf[pos : pos + 4])[0], pos + 4


def format_number(num: int, base: int) -> str:
    if num == 0:
        return GFANCT[0]
    sign = ""
    if num < 0:
        if base == 10:
            sign = "-"
            num = -num
        else:
            # Hex/octal/binary literals are the value's raw 32-bit two's
            # complement bit pattern, not a signed magnitude -- GFA-Basic
            # prints them unsigned (e.g. &HFFFFFFFF, never &H-1).
            # Confirmed against the real compiler's own bundled test
            # archive (gb36test_archive/default5.gfa/.lst): 'STR$(&HF)'
            # through 'STR$(&HFFFFFFFF)' round-trips exactly through this
            # path, and the all-ones case is exactly where the old
            # signed formatting broke (came out '&H-1').
            num &= 0xFFFFFFFF
    digits = []
    while num != 0:
        digits.append(GFANCT[num % base])
        num //= base
    return sign + "".join(reversed(digits))


def gfa_float_to_double(raw8: bytes) -> float:
    """Port of dgfabintoieee: GFA3's packed-BE 8-byte float -> IEEE double."""
    src = raw8
    dst = bytearray(8)
    dst[7] = ((src[5] & 0x07) << 5) | (src[6] >> 3)
    dst[6] = ((src[4] & 0x07) << 5) | (src[5] >> 3)
    dst[5] = ((src[3] & 0x07) << 5) | (src[4] >> 3)
    dst[4] = ((src[2] & 0x07) << 5) | (src[3] >> 3)
    dst[3] = ((src[1] & 0x07) << 5) | (src[2] >> 3)
    dst[2] = ((src[0] & 0x07) << 5) | (src[1] >> 3)
    dst[1] = (src[0] & 0x78) >> 3
    dst[0] = (src[6] & 0x07) << 4 | (src[7] >> 4)
    dst[1] |= (src[7] << 4) & 0xFF
    (val,) = struct.unpack(">d", bytes(dst))
    return val


def format_double(v: float) -> str:
    """Text of a real literal as the 3.78 editor's own export writes it: 13 significant digits (the
    packed 48-bit-mantissa floats carry noise below that), E-form like 1.0E-06 / 4.3705E+14."""
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    s = "%.13g" % v
    if "e" in s:
        mant, ex = s.split("e")
        if "." not in mant:
            mant += ".0"
        s = mant + "E" + ex[0] + ex[1:].zfill(2)
    return s


# lcp values that increase indent depth *after* this line (opening constructs)
INDENT_AFTER = {
    0, 8, 16, 24, 32, 40, 48,
    76, 80, 84, 88, 92, 96, 100, 104, 108, 112, 116, 120,
    176, 196, 200, 216,
}
# lcp values that decrease indent depth *before* this line, permanently
DEDENT_BEFORE = {
    4, 12, 20, 28, 36, 44, 52,
    124, 128, 132, 136, 140, 144, 148, 152, 156, 160, 164, 168, 204, 208,
}
# lcp values that dedent for this line only (depth unchanged afterward).
#
# 252 (label declaration) looked like it might not belong in this group
# -- real-world MONITOR.LST (ST Computer 1990/05) has a label inside a
# DO loop ('marke1:') indented same as its siblings, which this formula
# renders flush left instead. But the official gb36test_archive's own
# hell.gfa has labels needing the exact opposite (flush left, matching
# this formula) at the identical lcp/depth. Settled by running the real
# gfalist.exe (codeberg.org/kollo/gfalist, the upstream C reference this
# tool ports) directly against MONITOR.GFA: it also renders 'marke1:'
# flush left, agreeing with this tool and with hell.gfa, disagreeing
# with MONITOR.LST. Two independent authorities outvote the one archived
# file -- MONITOR.LST simply isn't genuine LIST output of its
# neighboring .GFA. Not a bug; grouping is correct as-is.
DEDENT_THIS_LINE_ONLY = {56, 60, 64, 224, 252}

END_OF_PROGRAM = "\x00END_OF_PROGRAM\x00"


def render_line(raw: bytes, ident: list[list[str]], depth: int) -> tuple[str, int]:
    """Port of gf4tp_tp(). Returns (text, new_depth)."""
    pos = 0
    out: list[str] = []

    lcp, pos = pop16(raw, pos)
    lct = lcp // 4

    if lcp == 180:
        return END_OF_PROGRAM, depth

    if lcp in DEDENT_BEFORE:
        depth -= 1
        if depth > 0:
            out.append("  " * depth)
    elif lcp in DEDENT_THIS_LINE_ONLY:
        if depth > 0:
            out.append("  " * (depth - 1))
    else:
        if depth > 0:
            out.append("  " * depth)
        if lcp in INDENT_AFTER:
            depth += 1

    if lct in GFALCT378:
        _nm = GFALCT[lct].strip()
        out.append(_nm)
        if not _nm.endswith(("(", "{", "=")) and pos < len(raw) and raw[pos] != 0x46:
            out.append(" ")
            if lcp in (2080, 1976):          # ENDSEEK, STRPOKE (generated: tools/build_dialect_data.py implicit_hash_378)
                out.append("#")         # ENDSEEK: the editor's print script writes the channel '#' itself (a 4d marker token adds a second one)
    else:
        out.append(GFALCT[lct] if lct < len(GFALCT) else f"<lct{lct}>")

    # --- TYPE switch (statement-specific header decoding) ---
    if lcp in (456, 460, 464, 468, 1644, 1016):  # REM, ', ==>, DATA, $, .
        if lcp in (456, 460, 464, 468) and pos < len(raw) and raw[pos] != 0x0D:
            out.append(" ")
        end = raw.find(b"\x0D", pos)
        if end == -1:
            end = len(raw)
        out.append(raw[pos:end].decode("latin1"))
        pos = end + 1
        pos += pos & 0x01
    elif lcp == 180:
        return END_OF_PROGRAM, depth
    elif lcp in (192, 236, 420, 1020, 1072, 1108, 1128, 1136, 1140, 1144,
                 1236, 1276, 1300, 1364, 1416, 1420, 1592):
        if pos < len(raw) and raw[pos] != 0x46:
            out.append(" ")
    elif lcp in (124, 128, 132):
        pos += 4
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 0, v))
    elif lcp in (136, 140, 144):
        pos += 4
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 2, v))
    elif lcp in (148, 152, 156):
        pos += 4
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 8, v))
    elif lcp in (160, 164, 168):
        pos += 4
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 9, v))
    elif lcp in (304, 76, 80, 84, 256):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 0, v)); out.append("=")
    elif lcp in (308, 260):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 1, v)); out.append("=")
    elif lcp in (312, 88, 92, 96, 264):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 2, v)); out.append("=")
    elif lcp in (316, 268):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 3, v)); out.append("=")
    elif lcp in (320, 100, 104, 108, 272):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 8, v)); out.append("=")
    elif lcp in (324, 112, 116, 120, 276):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 9, v)); out.append("=")
    elif lcp in (328, 280, 656, 688, 720, 752, 784, 816):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 4, v))
    elif lcp in (332, 284):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 5, v))
    elif lcp in (336, 288, 660, 692, 724, 756, 788, 820):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 6, v))
    elif lcp in (340, 292):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 7, v))
    elif lcp in (344, 296, 664, 696, 728, 760, 792, 824):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 12, v))
    elif lcp in (348, 300, 668, 700, 732, 764, 796, 828):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 13, v))
    elif lcp in (24, 216):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 11, v))
        if pos < len(raw) and raw[pos] != 0x46:
            out.append("(")
    elif lcp in (240, 244, 248):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 11, v))
    elif lcp in (588, 1212, 1260):
        if pos < len(raw) and raw[pos] != 0x46:
            out.append(" ")
    elif lcp in (640, 672):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 0, v))
    elif lcp in (644, 676):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 2, v))
    elif lcp in (648, 680):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 8, v))
    elif lcp in (652, 684):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 9, v))
    elif lcp in (704, 736, 768, 800):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 0, v)); out.append(",")
    elif lcp in (708, 740, 772, 804):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 2, v)); out.append(",")
    elif lcp in (712, 744, 776, 808):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 8, v)); out.append(",")
    elif lcp in (716, 748, 780, 812):
        v, pos = pop16(raw, pos)
        out.append(resolve_var(ident, 9, v)); out.append(",")
    elif lcp in (4, 12, 16, 20, 32, 48, 56, 60, 64, 172, 176, 196, 200, 204, 208, 220, 224):
        pos += 4

    # --- token stream loop ---
    while pos < len(raw):
        pft = raw[pos]
        pos += 1
        if pft == 70:  # comment marker / end-of-line sentinel / INLINE marker
            pos += pos & 0x01
            if pos >= len(raw):
                break
            if lcp != 1668:  # trailing "!"-comment attached to this statement
                n = raw[pos]
                pos += 1
                out.append(" " * n)
                out.append("!")
                end = raw.find(b"\x0D", pos)
                if end == -1:
                    end = len(raw)
                out.append(raw[pos:end].decode("latin1"))
                pos = end + 1
                pos += pos & 0x01
            else:  # INLINE data statement: the `,length` is already in the text
                _m = re.search(r",(\d+)$", "".join(out))
                _n = int(_m.group(1)) if _m else len(raw) - pos
                INLINE_BLOCKS.append(bytes(raw[pos:pos + _n]))
                pos = len(raw)
            break
        elif pft in (198, 199):
            if pft == 199:
                pos += 1
            out.append('"')
            end = pos + 4
            while pos < end and raw[pos] == 0x00:
                pos += 1
            out.append(raw[pos:end].decode("latin1"))
            out.append('"')
            pos = end
        elif pft in (200, 201):
            if pft == 201:
                pos += 1
            num, pos = pop32(raw, pos)
            out.append(format_number(num, 10))
        elif pft in (202, 203):
            if pft == 203:
                pos += 1
            num, pos = pop32(raw, pos)
            out.append("&H" + format_number(num, 16))
        elif pft in (204, 205):
            if pft == 205:
                pos += 1
            num, pos = pop32(raw, pos)
            out.append("&O" + format_number(num, 8))
        elif pft in (206, 207):
            if pft == 207:
                pos += 1
            num, pos = pop32(raw, pos)
            out.append("&X" + format_number(num, 2))
        elif pft == 208:
            sft = raw[pos]
            pos += 1
            out.append(GFASFT[sft] if sft < len(GFASFT) and GFASFT[sft] else GFASFT378.get(0xD000 | sft, f"<sft{sft}>"))
        elif 209 <= pft <= 212 and pos < len(raw):
            code = (pft << 8) | raw[pos]
            pos += 1
            out.append(GFASFT378.get(code, f"<sft{code:04x}>"))
        elif pft in (215, 216, 217, 218, 219, 220, 221, 223):
            if pft in (215, 217, 219, 221):
                pos += 1
            raw8 = raw[pos : pos + 8]
            pos += 8
            val = gfa_float_to_double(raw8) if len(raw8) == 8 else 0.0
            if pft in (215, 216, 217, 218, 219, 220) and len(raw8) == 8 and (raw8[6] & 0x80):
                # signed-negative radix literal: magnitude's packed float with
                # the last two bytes negated (e.g. &HFFFFFDF0 = -528)
                _tail = (-int.from_bytes(raw8[6:8], 'big')) & 0xFFFF
                val = (1 << 32) - gfa_float_to_double(raw8[:6] + _tail.to_bytes(2, 'big'))
            if pft in (216, 215):
                out.append("&O" + format_number(int(val), 8))
            elif pft in (218, 217):
                out.append("&X" + format_number(int(val), 2))
            elif pft in (220, 219):
                out.append("&H" + format_number(int(val), 16))
            else:
                out.append(format_double(val))
        elif pft == 222:
            out.append('"')
            n = raw[pos]
            pos += 1
            s = raw[pos : pos + n]
            pos += n
            out.append(s.decode("latin1").replace('"', '""'))
            out.append('"')
        elif 224 <= pft <= 239:
            i = pft - 224
            v = raw[pos]
            pos += 1
            out.append(resolve_var(ident, i, v))
        elif 240 <= pft <= 255:
            i = pft - 240
            v, pos = pop16(raw, pos)
            out.append(resolve_var(ident, i, v))
        else:
            out.append(GFAPFT[pft] if pft < len(GFAPFT) else f"<pft{pft}>")
            if pft == 74 and pos < len(raw) and raw[pos] == 35:    # THEN (..): the editor keeps the blank
                out.append(" ")

    return "".join(out), depth


def _count_output_lines(lines_raw: list[bytes]) -> int:
    """Count lines the same way detokenize() does: stop before the internal
    end-of-program marker line (lcp == 180), which is never written out.
    """
    count = 0
    for raw in lines_raw:
        if len(raw) >= 2 and struct.unpack(">H", raw[:2])[0] == 180:
            break
        count += 1
    return count


def identify_gfa(data: bytes) -> dict:
    vers, sep, pool_base = parse_header(data)
    lines_raw = split_listing_lines(data, sep, pool_base)
    scan_def_types(lines_raw)
    return {
        "version": vers,
        "line_count": _count_output_lines(lines_raw),
        "size": len(data),
        "editor_stamp": find_editor_stamp(data),
    }


# Line numbers (1-based) of damaged lines the last detokenization had to skip over
DECODE_WARNINGS: list[int] = []


def _detokenize_data(data: bytes) -> list[str]:
    vers, sep, pool_base = parse_header(data)
    if data[0] == 0xFF:
        # Saved with PSAVE: both real editors answer "File contains list protection (PSAVEd)" and show no
        # listing, so there is no source text to reproduce (confirmed in GBE 3.78 on ECHELTST.GFA).
        raise GfaFormatError(
            "This file was saved with PSAVE (list protection). The GFA-BASIC editor shows no listing "
            "for it either, so there is no source to extract")
    ident = parse_identifier_pool(data, sep, pool_base)
    lines_raw = split_listing_lines(data, sep, pool_base)

    INLINE_BLOCKS.clear()
    depth = 0
    out_lines = []
    DECODE_WARNINGS.clear()
    for lineno, raw in enumerate(lines_raw, 1):
        if len(raw) < 2:
            out_lines.append("")
            continue
        try:
            text, depth = render_line(raw, ident, depth)
        except (IndexError, ValueError, ArithmeticError, struct.error):
            # A damaged line (for example a length byte changed by an ASCII-mode file transfer). The editor loads such
            # a file anyway, so keep going and mark the line instead of giving up on the whole file.
            DECODE_WARNINGS.append(lineno)
            out_lines.append(f"' [line {lineno} could not be decoded: damaged line in the file]")
            continue
        if text == END_OF_PROGRAM:
            break
        out_lines.append(text)
    return out_lines


def detokenize(path: str | Path) -> list[str]:
    return _detokenize_data(Path(path).read_bytes())


def detokenize_file(src: Path, dest: Path) -> tuple[int, dict]:
    data = src.read_bytes()
    info = identify_gfa(data)
    lines = _detokenize_data(data)
    text = "\n".join(lines) + "\n"
    # CRLF, not LF: confirmed against a real GFA-BASIC editor's own
    # saved .lst (the companion GFA Decompiler project's Hatari-based
    # verification) -- an LF-only .lst fails to merge/import into the
    # real editor at all, even though it reads back fine through this
    # project's own tools (same class of gap as the GFA Tokenizer bugs
    # found in the same session: round-tripping through this project's
    # own pair never exercises what the real environment actually
    # requires).
    # Lines end in CRLF, but a line feed INSIDE a string literal (stadegas.gfa) stays a bare LF, as the editor exports it.
    dest.write_bytes(("\r\n".join(lines) + "\r\n").encode("latin1"))
    return len(lines), info


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert GFA Basic tokenized .gfa files into readable .lst source"
    )
    parser.add_argument("input", type=Path, nargs="?", help="Tokenized .gfa file")
    parser.add_argument("-o", "--output", type=Path,
                        help="Output file (default: <name>.lst)")
    parser.add_argument("--identify", action="store_true",
                        help="Show file info and exit")
    parser.add_argument("--var-order-out", type=Path, metavar="FILE",
                        help="also write the file's identifier order (variables, arrays, labels, procedures, "
                             "functions) to FILE; give it to the GFA Tokenizer's --var-order to rebuild the "
                             "exact same variable table (a listing alone only holds first-use order)")
    parser.add_argument("--inline-dir", type=Path, metavar="DIR",
                        help="write each INLINE statement's machine code to DIR/code_NNN.inl "
                             "(NNN = 1, 2, ... in source order); pass the same DIR to the "
                             "GFA Tokenizer's --inline-dir to embed them again")
    args = parser.parse_args(argv)

    if not args.input:
        parser.print_help()
        return 1

    data = args.input.read_bytes()

    if args.identify:
        info = identify_gfa(data)
        print(f"Format             : {version_label(info['version'])}")
        if info["editor_stamp"]:
            print(f"Saved with         : {info['editor_stamp']}")
        print(f"Lines              : {info['line_count']}")
        print(f"File size          : {info['size']:,} bytes")
        return 0

    output = args.output or args.input.with_suffix(".lst")
    try:
        line_count, info = detokenize_file(args.input, output)
    except GfaFormatError as exc:
        print(f"{args.input.name}: {exc}", file=sys.stderr)
        return 1
    if DECODE_WARNINGS:
        print(f"warning: {len(DECODE_WARNINGS)} damaged line(s) could not be decoded and were marked in the output: "
              + ", ".join(map(str, DECODE_WARNINGS[:10])), file=sys.stderr)
    if args.var_order_out:
        _data = args.input.read_bytes()
        _v, _sep, _pb = parse_header(_data)
        _pool = parse_identifier_pool(_data, _sep, _pb)
        _prefix = {10: "label:", 11: "proc:", 14: "func:", 15: "func$:"}
        _lines = []
        for _t, _names in enumerate(_pool):
            for _n in _names:
                _lines.append(_prefix[_t] + _n if _t in _prefix else _n + GFAVST[_t])
        args.var_order_out.write_text("\n".join(_lines) + "\n", encoding="latin1")
        print(f"Names   : {len(_lines)} written to {args.var_order_out}")
    if args.inline_dir and INLINE_BLOCKS:
        args.inline_dir.mkdir(parents=True, exist_ok=True)
        for n, block in enumerate(INLINE_BLOCKS, 1):
            (args.inline_dir / f"code_{n:03d}.inl").write_bytes(block)
        print(f"INLINE  : {len(INLINE_BLOCKS)} block(s) written to {args.inline_dir}")
    print(f"Format  : {version_label(info['version'])}")
    if info["editor_stamp"]:
        print(f"Saved with : {info['editor_stamp']}")
    print(f"Source  : {args.input} ({info['size']:,} bytes)")
    print(f"Listing : {output} ({line_count} lines)")
    return 0


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------

GFA_THEME = {
    "BACKGROUND": "#20262E",       # dark charcoal-navy window background
    "TEXT": "#E8EAED",             # near-white body text
    "INPUT": "#FFFFFF",            # white input fields
    "TEXT_INPUT": "#1C2430",       # dark text inside input fields
    "SCROLL": "#20262E",
    "BUTTON": ("#FFFFFF", "#3B5170"),  # white text on muted steel-blue
    "PROGRESS": ("#000000", "#000000"),
    "BORDER": 1,
    "SLIDER_DEPTH": 0,
    "PROGRESS_DEPTH": 0,
}
ACCENT_COLOR = "#6FB1E8"   # subtitle / accent blue
MUTED_COLOR = "#8A93A0"    # de-emphasized secondary text (credit line)
INFO_TEXT = "#3D9E99"      # classic Atari ST GEM-desktop teal, for the stats line


def run_gui() -> None:
    if not HAS_GUI:
        raise SystemExit("PySimpleGUI not installed; use CLI mode.")

    sg.theme_add_new("GFADark", GFA_THEME)
    sg.theme("GFADark")

    layout = [
        [sg.Text("GFA Detokenizer", font=("Helvetica", 16, "bold"))],
        [sg.Text("Convert GFA Basic tokenized .gfa files into readable .lst source",
                 font=("Helvetica", 10), text_color=ACCENT_COLOR)],
        [sg.Text("")],  # Spacing
        [
            sg.Text("Source:", size=(8, 1)),
            sg.Input(key="-SRC-", enable_events=True, size=(45, 1),
                     disabled=True, use_readonly_for_disable=False),
            sg.FileBrowse(file_types=(("GFA-BASIC3 source", "*.gfa;*.GFA"),)),
        ],
        [sg.Text("", size=(8, 1)), sg.Text("-", key="-INFO-", size=(58, 1),
                                            font=("Helvetica", 9), text_color=INFO_TEXT)],
        [
            sg.Text("Output:", size=(8, 1)),
            sg.Input(key="-DEST-", size=(45, 1)),
            sg.Button("Convert", key="-CONVERT-", disabled=True),
        ],
        [sg.Text("", size=(8, 1)), sg.Text("-", key="-STATUS-", size=(58, 1),
                                            font=("Helvetica", 9), text_color=INFO_TEXT)],
        [sg.Text("")],  # Spacing
        [sg.Button("Exit"), sg.Push(), sg.Text("by Jeff Molofee (NeHe)", font=("Helvetica", 8), text_color=MUTED_COLOR)],
    ]
    icon_path = _resource_path("icon.ico")
    window = sg.Window(
        "GFA Detokenizer", layout, finalize=True,
        icon=str(icon_path) if icon_path.exists() else None,
    )
    src_full_path = None
    dest_full_path = None

    while True:
        event, values = window.read()
        if event in (sg.WIN_CLOSED, "Exit"):
            break

        if event == "-SRC-" and values["-SRC-"]:
            # -SRC- is Browse-only (readonly), so this is always a real,
            # dialog-selected file -- no "still typing" state to handle.
            src_full_path = Path(values["-SRC-"])
            try:
                info = identify_gfa(src_full_path.read_bytes())
                dest_full_path = src_full_path.with_suffix(".lst")
                window["-SRC-"].update(src_full_path.name)
                fmt = info["editor_stamp"] or version_label(info["version"])
                window["-INFO-"].update(
                    f"{fmt}  |  {info['line_count']} lines  |  "
                    f"{info['size']:,} bytes"
                )
                window["-DEST-"].update(dest_full_path.name)
                window["-CONVERT-"].update(disabled=False)
                window["-STATUS-"].update("")
            except Exception as exc:
                window["-INFO-"].update(f"Not a valid GFA-BASIC file: {exc}")
                window["-DEST-"].update("")
                window["-CONVERT-"].update(disabled=True)

        if event == "-CONVERT-" and src_full_path:
            dest_name = values["-DEST-"].strip()
            if not dest_name:
                sg.popup_error("Output filename can't be empty.")
                continue
            # User may have edited just the filename -- keep it alongside
            # the source file, same as the default behavior.
            dest_full_path = src_full_path.with_name(dest_name)
            try:
                line_count, info = detokenize_file(src_full_path, dest_full_path)
                window["-DEST-"].update(dest_full_path.name)
                window["-STATUS-"].update(
                    f"DONE - {line_count} lines written to {dest_full_path.name}"
                )
            except Exception as exc:
                sg.popup_error(str(exc))

    window.close()


# ---------------------------------------------------------------------------

def _attach_console_if_cli() -> None:
    """On Windows, the compiled .exe is built windowed (no console of its
    own) so double-clicking it for GUI mode never flashes an extra window
    -- and, unlike a console-subsystem build, closing a console can't take
    the GUI down with it. But that means stdout/stderr start out unusable
    for CLI mode. When launched with args from an existing terminal, attach
    to *that* console instead of owning one, so output is actually visible.
    """
    if sys.platform != "win32" or len(sys.argv) <= 1:
        return
    try:
        import ctypes

        ATTACH_PARENT_PROCESS = -1
        if ctypes.windll.kernel32.AttachConsole(ATTACH_PARENT_PROCESS):
            sys.stdout = open("CONOUT$", "w")
            sys.stderr = open("CONOUT$", "w")
    except Exception:
        pass


def main() -> int:
    _attach_console_if_cli()
    if len(sys.argv) > 1:
        return run_cli()
    if HAS_GUI:
        run_gui()
        return 0
    print(
        "Usage: gfa_detokenizer.py source.gfa [-o out.lst] [--identify]",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
