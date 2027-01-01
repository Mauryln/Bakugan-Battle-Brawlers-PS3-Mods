#!/usr/bin/env python3
"""Bakugan: Battle Brawlers (PS3) texture extractor core for the recomp port.

Extracts decodable RSX/GTF textures from the player's own D00.BIN / D00.ARC and
names every PNG with the 16-character RSX content hash that the port looks up in
    %LOCALAPPDATA%\\BakuganRecomp\\mods\\custom_textures\\

Output is organized into friendly folders (2D/UI, 2D/Cards, 3D/Battlefields...).
Works with both PAL (BLES00758) and NTSC-U (BLUS30356) dumps. No game data is
bundled or derived from any remote source.

Usage:
    python bakugan_texture_extractor.py                         # GUI (gui_app.py)
    python bakugan_texture_extractor.py --list-groups
    python bakugan_texture_extractor.py --mode 2d --out my_2d
    python bakugan_texture_extractor.py --groups fonts,cards --out subset
    python bakugan_texture_extractor.py --install-png edited.png
"""
from __future__ import annotations

import argparse
import ctypes
import os
import re
import shutil
import struct
import sys
import threading
import time
import zlib
from pathlib import Path

VERSION = "2.1.0"
FNV_OFFSET = 0xCBF29CE484222325
FNV_PRIME = 0x100000001B3
MASK64 = 0xFFFFFFFFFFFFFFFF
GTF_VERSIONS = (0x01040000, 0x02020000, 0x02010000, 0x01060000, 0x02000000)
SKIP_PREFIXES = (
    "movie/", "sound/", "moani/", "talk_script/", "shaders/",
    "player/motion/", "bakugan/motion/", "story/cutscene/",
)
MAX_DIM = 4096

# base format -> source bytes per texel (rsx_texture_layout)
FORMAT_BPP = {
    0x85: 4, 0x9E: 4,
    0x8B: 2, 0x8C: 2, 0x8D: 2,
    0x82: 2, 0x83: 2, 0x84: 2, 0x97: 2, 0x9D: 2,
    0x90: 4, 0x9C: 4,
    0x92: 2, 0x94: 2,
    0x95: 4,
    0x9A: 8, 0x9B: 16, 0x9F: 4,
}
COMPRESSED_BLOCK = {0x86: 8, 0x87: 16, 0x88: 16}

try:
    from PIL import Image
except ImportError:
    Image = None


def ensure_streams() -> None:
    if getattr(sys, "stdout", None) is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if getattr(sys, "stderr", None) is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def app_root() -> Path:
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def asset_path(name: str) -> Path:
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / name
    return app_root() / name


class _NativeFnv:
    def __init__(self, fn) -> None:
        self._fn = fn
        self._fn.restype = ctypes.c_uint64
        self._fn.argtypes = [ctypes.c_uint64, ctypes.c_char_p, ctypes.c_size_t]

    def __call__(self, data: bytes, h: int = FNV_OFFSET) -> int:
        return int(self._fn(h, data, len(data)))


_NATIVE_FNV = None
_NATIVE_CHECKED = False


def native_fnv():
    global _NATIVE_FNV, _NATIVE_CHECKED
    if _NATIVE_CHECKED:
        return _NATIVE_FNV
    _NATIVE_CHECKED = True
    if os.environ.get("BAKUGAN_TEX_NATIVE", "1") == "0":
        return None
    candidates = [app_root(), Path(sys.executable).resolve().parent]
    if "__file__" in globals():
        candidates.append(Path(__file__).resolve().parent)
    for base in candidates:
        dll = base / "fast_fnv.dll"
        if not dll.is_file():
            continue
        try:
            lib = ctypes.CDLL(str(dll))
            _NATIVE_FNV = _NativeFnv(lib.fnv_bytes)
            return _NATIVE_FNV
        except (OSError, AttributeError):
            continue
    return None


def fnv1a64(data: bytes, h: int = FNV_OFFSET) -> int:
    fn = native_fnv()
    if fn is not None:
        return fn(data, h)
    for b in data:
        h = ((h ^ b) * FNV_PRIME) & MASK64
    return h


def rsx_content_hash(w: int, h: int, base_fmt: int, tight_bytes: bytes) -> str:
    hv = fnv1a64(struct.pack("<III", w, h, base_fmt))
    return f"{fnv1a64(tight_bytes, hv):016x}"


# ------------------------------------------------------- runtime attribute patch
ATTR_CODES = ("FI", "WA", "EA", "LI", "DA", "WI")
ATTR_NAMES = ("Pyrus", "Aquos", "Subterra", "Haos", "Darkus", "Ventus")
# Store species + all-attribute story species (same roster as the save editor).
EXTRA_ATTR_SPECIES = (
    0, 1, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 25, 26, 27, 28, 29, 30,
    39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 52, 56, 58, 60, 61,
    62, 63, 64, 65,
)

_MODEL_2_RE = re.compile(r"^bakugan/(\d\d)_(.+)_(FI|WA|EA|LI|DA|WI)_2\.bin$", re.IGNORECASE)


class _PortraitBridge:
    def __init__(self, lib) -> None:
        self.lib = lib
        lib.pp_load_cache.argtypes = [ctypes.c_char_p]
        lib.pp_load_cache.restype = ctypes.c_int
        lib.pp_species_loaded.argtypes = []
        lib.pp_species_loaded.restype = ctypes.c_uint
        lib.pp_patch_portrait_par.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
        lib.pp_patch_portrait_par.restype = ctypes.c_uint
        lib.pp_patch_model_container.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint]
        lib.pp_patch_model_container.restype = ctypes.c_uint
        self._cache_root = None

    def ensure_cache(self, usrdir: Path) -> bool:
        key = str(Path(usrdir).resolve()).lower()
        if self._cache_root == key:
            return True
        try:
            self.lib.pp_load_cache(str(usrdir).encode("utf-8"))
            self._cache_root = key
            return int(self.lib.pp_species_loaded()) > 0
        except Exception:
            return False

    def patch_portrait_par(self, buf: bytearray, require_dummy: bool = True) -> int:
        if not buf:
            return 0
        arr = (ctypes.c_ubyte * len(buf)).from_buffer(buf)
        try:
            return int(self.lib.pp_patch_portrait_par(arr, len(buf), 1 if require_dummy else 0))
        finally:
            del arr

    def patch_model_container(self, buf: bytearray, target_attr: int) -> int:
        if not buf:
            return 0
        arr = (ctypes.c_ubyte * len(buf)).from_buffer(buf)
        try:
            return int(self.lib.pp_patch_model_container(arr, len(buf), int(target_attr)))
        finally:
            del arr


_PORTRAIT_BRIDGE = None
_BRIDGE_CHECKED = False


def portrait_bridge():
    global _PORTRAIT_BRIDGE, _BRIDGE_CHECKED
    if _BRIDGE_CHECKED:
        return _PORTRAIT_BRIDGE
    _BRIDGE_CHECKED = True
    if os.environ.get("BAKUGAN_TEX_PATCH_BRIDGE", "1") == "0":
        return None
    candidates = [app_root(), Path(sys.executable).resolve().parent]
    if "__file__" in globals():
        candidates.append(Path(__file__).resolve().parent)
    for base in candidates:
        dll = base / "portrait_patch_bridge.dll"
        if not dll.is_file():
            continue
        try:
            lib = ctypes.CDLL(str(dll))
            _PORTRAIT_BRIDGE = _PortraitBridge(lib)
            return _PORTRAIT_BRIDGE
        except (OSError, AttributeError):
            continue
    return None


# ------------------------------------------------------------------ containers
def parse_d00_bin(path: Path):
    db = path.read_bytes()
    if len(db) < 20 or db[:4] != b"PAA\x00":
        raise ValueError(f"Unexpected D00.BIN magic in {path}: {db[:4]!r}")
    count, table_off, off_tab = struct.unpack(">III", db[8:20])
    entries = []
    for i in range(count):
        eo = table_off + i * 16
        if eo + 16 > len(db):
            break
        name_off, sz, _, _ = struct.unpack_from(">IIII", db, eo)
        if name_off >= len(db):
            continue
        end = db.find(b"\x00", name_off)
        if end < 0:
            end = len(db)
        name = db[name_off:end].decode("latin-1")
        ao_pos = off_tab + i * 4
        if ao_pos + 4 > len(db):
            break
        arc_off = struct.unpack_from(">I", db, ao_pos)[0]
        entries.append((i, name, arc_off, sz))
    return entries


def decompress_segs(raw: bytes) -> bytes:
    if len(raw) < 16 or raw[:4] != b"segs":
        return raw
    chunks = struct.unpack_from(">H", raw, 6)[0]
    unpacked_size = struct.unpack_from(">I", raw, 8)[0]
    out = bytearray()
    for i in range(chunks):
        e = 16 + i * 8
        if e + 8 > len(raw):
            break
        zsize, usize, zoff = struct.unpack_from(">HHI", raw, e)
        if usize == 0:
            usize = 65536
        compressed = bool(zoff & 1)
        off = zoff & ~1
        if compressed:
            size = zsize if zsize else 65536
            chunk = raw[off : off + size]
            data = zlib.decompress(chunk, -15)
            out.extend(data)
        else:
            out.extend(raw[off : off + usize])
        if len(out) > unpacked_size:
            break
    return bytes(out[:unpacked_size])


def be32(blob: bytes, off: int) -> int:
    return struct.unpack_from(">I", blob, off)[0]


def _try_archive(blob: bytes):
    if len(blob) < 12:
        return None
    n = be32(blob, 0)
    if n < 2 or n > 4096 or (n & 1):
        return None
    entries = n // 2
    table_end = 4 + entries * 8
    if table_end > len(blob):
        return None
    chunks = []
    prev_end = table_end
    for i in range(entries):
        off, size = struct.unpack_from(">II", blob, 4 + i * 8)
        if off == 0 and size == 0:
            continue
        if off < table_end or size == 0 or off + size > len(blob):
            return None
        if off < prev_end:
            return None
        chunks.append((off, size))
        prev_end = off + size
    return chunks or None


# ---------------------------------------------------------------------- layout
def rsx_layout(fmt: int, w: int, h: int, pitch: int):
    basef = fmt & 0x9F
    if basef in COMPRESSED_BLOCK:
        bb = COMPRESSED_BLOCK[basef]
        tight_row = ((w + 3) // 4) * bb
        rows = (h + 3) // 4
        row_bytes = pitch if ((fmt & 0x20) and pitch > tight_row) else tight_row
        return basef, True, False, 0, tight_row, row_bytes, rows
    bpp = FORMAT_BPP.get(basef, 1)
    swizzled = (not (fmt & 0x20)) and w > 0 and h > 0 and (w & (w - 1)) == 0 and (h & (h - 1)) == 0
    tight_row = w * bpp
    row_bytes = tight_row
    if (fmt & 0x20) and pitch > row_bytes:
        row_bytes = pitch
    return basef, False, swizzled, bpp, tight_row, row_bytes, h


def _tight_rows(blob: bytes, abs_off: int, rows: int, tight_row: int, row_bytes: int) -> bytes | None:
    if row_bytes < tight_row or abs_off + (rows - 1) * row_bytes + tight_row > len(blob):
        return None
    if row_bytes == tight_row:
        return blob[abs_off : abs_off + rows * tight_row]
    buf = bytearray(rows * tight_row)
    for y in range(rows):
        p = abs_off + y * row_bytes
        buf[y * tight_row : (y + 1) * tight_row] = blob[p : p + tight_row]
    return bytes(buf)


def _printable_name(raw: bytes) -> str:
    name = raw.split(b"\x00", 1)[0]
    if not name or len(name) > 63:
        return ""
    if all(32 <= b <= 126 for b in name):
        return name.decode("ascii")
    return ""


def parse_gtf_at(blob: bytes, start: int, where: str, name_hint: str | None = None):
    records = []
    if start + 12 > len(blob):
        return records
    ver, _total_sz, num_tex = struct.unpack_from(">3I", blob, start)
    if ver not in GTF_VERSIONS or num_tex == 0 or num_tex > 256:
        return records
    for i in range(num_tex):
        eo = start + 12 + i * 40
        if eo + 32 > len(blob):
            break
        (_tid, off, _tsz, fmt, _mips, _dim, cube, _remap,
         w, h, _d, _loc, _pad, pitch) = struct.unpack_from(">3I4BI3H2BI", blob, eo)
        if cube or w == 0 or h == 0 or w > MAX_DIM or h > MAX_DIM:
            continue
        abs_off = start + off
        if off == 0 or off >= len(blob) or abs_off >= len(blob):
            continue
        basef, compressed, swizzled, bpp, tight_row, row_bytes, rows = rsx_layout(fmt, w, h, pitch)
        if compressed:
            tight = _tight_rows(blob, abs_off, rows, tight_row, row_bytes)
            if tight is None:
                continue
        elif swizzled:
            need = w * h * bpp
            if abs_off + need > len(blob):
                continue
            tight = blob[abs_off : abs_off + need]
        else:
            tight = _tight_rows(blob, abs_off, h, tight_row, row_bytes)
            if tight is None:
                continue
        gname = name_hint or ""
        if num_tex > 1:
            gname = f"{gname}#{i}" if gname else f"#{i}"
        records.append({
            "w": w, "h": h, "fmt": fmt, "bf": basef, "tight": tight,
            "swizzled": swizzled, "where": where, "name": gname, "index": i,
        })
    return records


def parse_par(blob: bytes, base: int, where: str, depth: int = 0):
    records = []
    if base + 16 > len(blob) or blob[base : base + 3] != b"PAR":
        return records
    version = blob[base + 3]
    endian = "<" if version == 0 else ">"
    cnt = struct.unpack_from(endian + "I", blob, base + 8)[0]
    if cnt == 0 or cnt > 4096 or base + 16 + cnt * 4 > len(blob):
        return records
    offs = struct.unpack_from(endian + f"{cnt}I", blob, base + 16)
    names_at = (base + 16 + cnt * 4 + 15) & ~15
    for k, o in enumerate(offs):
        p = base + o
        if p <= base or p >= len(blob):
            continue
        name = None
        if names_at + (k + 1) * 32 <= len(blob):
            name = _printable_name(blob[names_at + k * 32 : names_at + (k + 1) * 32]) or None
        records.extend(parse_gtf_at(blob, p, where, name))
    return records


def iter_blob_textures(blob: bytes, where: str, depth: int = 0):
    if depth > 8 or len(blob) < 4:
        return
    if blob[:4] == b"segs":
        try:
            dec = decompress_segs(blob)
        except (zlib.error, struct.error):
            return
        yield from iter_blob_textures(dec, where + ":segs", depth + 1)
        return
    if blob[:3] == b"PAR":
        yield from parse_par(blob, 0, where, depth)
        return
    if be32(blob, 0) in GTF_VERSIONS:
        yield from parse_gtf_at(blob, 0, where)
        return
    chunks = _try_archive(blob)
    if chunks:
        for i, (off, size) in enumerate(chunks):
            yield from iter_blob_textures(blob[off : off + size], f"{where}#{i}", depth + 1)
        return
    # Localized banks (spani/*.dat) wrap their PAR after a small header.
    pos = 0
    found_any = False
    while True:
        pos = blob.find(b"PAR", pos)
        if pos < 0:
            break
        if pos + 4 <= len(blob) and blob[pos + 3] in (0, 1, 2):
            recs = parse_par(blob, pos, where, depth)
            if recs:
                found_any = True
                yield from recs
        pos += 4
    if not found_any:
        return


# --------------------------------------------------------------------- decode
def _unswizzle_morton(src: bytes, w: int, h: int, bpp: int) -> bytes:
    out = bytearray(w * h * bpp)
    log2w = w.bit_length() - 1
    log2h = h.bit_length() - 1
    for y in range(h):
        for x in range(w):
            off = 0
            shift = 0
            lx, ly = x, y
            rw, rh = log2w, log2h
            while rw and rh:
                off |= (lx & 1) << shift
                lx >>= 1
                shift += 1
                rw -= 1
                off |= (ly & 1) << shift
                ly >>= 1
                shift += 1
                rh -= 1
            off |= (lx | ly) << shift
            sp = off * bpp
            dp = (y * w + x) * bpp
            out[dp : dp + bpp] = src[sp : sp + bpp]
    return bytes(out)


def _expand5(v: int) -> int:
    return (v * 255) // 31


def _expand6(v: int) -> int:
    return (v * 255) // 63


def _expand4(v: int) -> int:
    return v * 17


def _clamp_u8(v: float) -> int:
    if v <= 0.0:
        return 0
    if v >= 1.0:
        return 255
    return int(v * 255.0 + 0.5)


def decode_record(rec) -> "Image.Image | None":
    if Image is None:
        return None
    w, h = rec["w"], rec["h"]
    fmt, basef = rec["fmt"], rec["bf"]
    tight = rec["tight"]
    if basef in COMPRESSED_BLOCK:
        mode = {0x86: 1, 0x87: 2, 0x88: 3}[basef]
        try:
            return Image.frombytes("RGBA", (w, h), tight, "bcn", mode)
        except ValueError:
            return None
    bpp = FORMAT_BPP.get(basef, 1)
    src = _unswizzle_morton(tight, w, h, bpp) if rec["swizzled"] else tight
    if len(src) < w * h * bpp:
        return None
    if basef == 0x85 or basef == 0x9E:
        rgba = bytearray(w * h * 4)
        rgba[0::4] = src[1::4]
        rgba[1::4] = src[2::4]
        rgba[2::4] = src[3::4]
        if basef == 0x9E:
            rgba[3::4] = b"\xff" * (w * h)
        else:
            rgba[3::4] = src[0::4]
        return Image.frombytes("RGBA", (w, h), bytes(rgba))
    if basef == 0x81:
        return Image.frombytes("L", (w, h), src[: w * h]).convert("RGBA")
    if basef in (0x8B, 0x8C, 0x8D):
        rgba = bytearray(w * h * 4)
        if basef == 0x8B:
            rgba[0::4] = src[0::2]
            rgba[1::4] = src[0::2]
            rgba[2::4] = src[0::2]
            rgba[3::4] = src[1::2]
        else:
            rgba[0::4] = src[0::2]
            rgba[1::4] = src[1::2]
            rgba[2::4] = b"\x00" * (w * h)
            rgba[3::4] = b"\xff" * (w * h)
        return Image.frombytes("RGBA", (w, h), bytes(rgba))
    if basef in (0x82, 0x83, 0x84, 0x97, 0x9D):
        rgba = bytearray(w * h * 4)
        n = w * h
        for i in range(n):
            v = (src[2 * i] << 8) | src[2 * i + 1]
            if basef == 0x82 or basef == 0x9D:
                r, g, b = _expand5((v >> 10) & 31), _expand5((v >> 5) & 31), _expand5(v & 31)
                a = 255 if (basef == 0x9D or (v & 0x8000)) else 0
            elif basef == 0x83:
                r, g, b = _expand4((v >> 8) & 15), _expand4((v >> 4) & 15), _expand4(v & 15)
                a = _expand4((v >> 12) & 15)
            elif basef == 0x84:
                r, g, b = _expand5((v >> 11) & 31), _expand6((v >> 5) & 63), _expand5(v & 31)
                a = 255
            else:  # 0x97 R5G5B5A1
                r, g, b = _expand5((v >> 11) & 31), _expand5((v >> 6) & 31), _expand5((v >> 1) & 31)
                a = 255 if (v & 1) else 0
            p = i * 4
            rgba[p : p + 4] = bytes((r, g, b, a))
        return Image.frombytes("RGBA", (w, h), bytes(rgba))
    if basef == 0x90:  # DEPTH24_D8
        rgba = bytearray(w * h * 4)
        for i in range(w * h):
            v = be32(src, i * 4) >> 8
            g = (v >> 16) & 0xFF
            p = i * 4
            rgba[p : p + 4] = bytes((g, g, g, 255))
        return Image.frombytes("RGBA", (w, h), bytes(rgba))
    if basef in (0x92, 0x94):
        rgba = bytearray(w * h * 4)
        for i in range(w * h):
            v = (src[2 * i] << 8) | src[2 * i + 1]
            g = v >> 8
            p = i * 4
            rgba[p : p + 4] = bytes((g, g, g, 255))
        return Image.frombytes("RGBA", (w, h), bytes(rgba))
    if basef == 0x95:  # Y16_X16
        rgba = bytearray(w * h * 4)
        for i in range(w * h):
            r = src[4 * i] << 8 | src[4 * i + 1]
            g = src[4 * i + 2] << 8 | src[4 * i + 3]
            p = i * 4
            rgba[p : p + 4] = bytes((r >> 8, g >> 8, 0, 255))
        return Image.frombytes("RGBA", (w, h), bytes(rgba))
    if basef == 0x9C:
        rgba = bytearray(w * h * 4)
        for i in range(w * h):
            v = struct.unpack_from(">f", src, i * 4)[0]
            g = _clamp_u8(v)
            p = i * 4
            rgba[p : p + 4] = bytes((g, g, g, 255))
        return Image.frombytes("RGBA", (w, h), bytes(rgba))
    if basef == 0x9A:
        rgba = bytearray(w * h * 4)
        for i in range(w * h):
            r, g, b, a = struct.unpack_from(">4e", src, i * 8)
            p = i * 4
            rgba[p : p + 4] = bytes((_clamp_u8(r), _clamp_u8(g), _clamp_u8(b), _clamp_u8(a)))
        return Image.frombytes("RGBA", (w, h), bytes(rgba))
    if basef == 0x9B:
        rgba = bytearray(w * h * 4)
        for i in range(w * h):
            r, g, b, a = struct.unpack_from(">4f", src, i * 16)
            p = i * 4
            rgba[p : p + 4] = bytes((_clamp_u8(r), _clamp_u8(g), _clamp_u8(b), _clamp_u8(a)))
        return Image.frombytes("RGBA", (w, h), bytes(rgba))
    if basef == 0x9F:
        rgba = bytearray(w * h * 4)
        for i in range(w * h):
            r, g = struct.unpack_from(">2e", src, i * 4)
            p = i * 4
            rgba[p : p + 4] = bytes((_clamp_u8(r), _clamp_u8(g), 0, 255))
        return Image.frombytes("RGBA", (w, h), bytes(rgba))
    return None


# ------------------------------------------------------------------ categories
CATEGORIES = {
    "spani": ("UI screens (spani/)", lambda n: n.startswith("spani/")),
    "bakugan": ("Bakugan (bakugan/, texture/bakugan/)",
                lambda n: n.startswith(("bakugan/", "texture/bakugan/"))),
    "card": ("Cards (texture/card/)", lambda n: n.startswith("texture/card/")),
    "battlefield": ("Battlefields (battlefield/)", lambda n: n.startswith("battlefield/")),
    "player": ("Players (player/)", lambda n: n.startswith("player/")),
    "story": ("Story backgrounds (story/, story_bg/, texture/story_bg_2D/, texture/shootorder_bg_2D/)",
              lambda n: n.startswith(("story/", "story_bg/", "texture/story_bg_2D/",
                                      "texture/shootorder_bg_2D/"))),
    "font": ("Fonts (font/)", lambda n: n.startswith("font/")),
    "effect": ("Effects & shaders (effect/, model/)", lambda n: n.startswith(("effect/", "model/"))),
}


def entry_category(name: str) -> str:
    for key, (_label, matcher) in CATEGORIES.items():
        if matcher(name):
            return key
    return "other"


def _category_matches(name: str, categories) -> bool:
    if not categories or "all" in categories:
        return True
    for cat in categories:
        if cat == "other":
            if not any(matcher(name) for _label, matcher in CATEGORIES.values()):
                return True
        else:
            info = CATEGORIES.get(cat)
            if info and info[1](name):
                return True
    return False


# ---------------------------------------------------------------------- groups
GROUPS = [
    {
        "id": "ui",
        "label": "UI Elements",
        "section": "2d",
        "description": "Menu, HUD and dialog screens from the spani/ UI banks.",
        "folder": "2D/UI",
    },
    {
        "id": "portraits",
        "label": "Portrait Sheets",
        "section": "2d",
        "description": "UI portrait atlases (character faces and portrait sheets).",
        "folder": "2D/Portraits",
    },
    {
        "id": "fonts",
        "label": "Fonts",
        "section": "2d",
        "description": "Font pages and bitmap font textures.",
        "folder": "2D/Fonts",
    },
    {
        "id": "cards",
        "label": "Bakugan Cards",
        "section": "2d",
        "description": "Card artwork, frames and card faces.",
        "folder": "2D/Cards",
    },
    {
        "id": "story_2d",
        "label": "Story Backgrounds (2D)",
        "section": "2d",
        "description": "2D story and shot-order backgrounds.",
        "folder": "2D/Story_Backgrounds",
    },
    {
        "id": "bakugan_2d",
        "label": "Bakugan 2D (Sphere Mode & Artwork)",
        "section": "2d",
        "description": "Sphere mode sprites, artwork sheets and banners.",
        "folder": "2D/Bakugan",
    },
    {
        "id": "portraits_recolored",
        "label": "Bakugan Portraits (Extra Attributes)",
        "section": "2d",
        "description": "Runtime-recolored extra attribute portraits (e.g. Aquos Dragonoid).",
        "folder": "2D/Portraits_Recolored",
    },
    {
        "id": "system",
        "label": "System Images",
        "section": "2d",
        "description": "Save/system PNG images (ICON0, ICON1, PIC1).",
        "folder": "2D/System",
    },
    {
        "id": "other_2d",
        "label": "Other 2D",
        "section": "2d",
        "description": "Remaining 2D textures such as shared game assets.",
        "folder": "2D/Other",
    },
    {
        "id": "bakugan_3d",
        "label": "Bakugan (3D)",
        "section": "3d",
        "description": "Bakugan monster model textures, one folder per species.",
        "folder": "3D/Bakugan",
    },
    {
        "id": "bakugan_recolored",
        "label": "Bakugan (3D Extra Attributes)",
        "section": "3d",
        "description": "Runtime-recolored extra attribute Bakugan models (e.g. Aquos Dragonoid).",
        "folder": "3D/Bakugan_Recolored",
    },
    {
        "id": "characters_3d",
        "label": "Playable Characters",
        "section": "3d",
        "description": "Playable character model textures.",
        "folder": "3D/Playable_Characters",
    },
    {
        "id": "character_creator",
        "label": "Character Creator (3D)",
        "section": "3d",
        "description": "Character editor faces, eyes, hair, clothing and accessory textures.",
        "folder": "3D/Character_Creator",
    },
    {
        "id": "battlefields",
        "label": "Battlefields",
        "section": "3d",
        "description": "Battlefield arena model textures, one folder per arena.",
        "folder": "3D/Battlefields",
    },
    {
        "id": "story_3d",
        "label": "Story Backgrounds (3D)",
        "section": "3d",
        "description": "3D story background scene textures, one folder per site.",
        "folder": "3D/Story_Backgrounds",
    },
    {
        "id": "effects",
        "label": "Effects",
        "section": "3d",
        "description": "Effect pack textures.",
        "folder": "3D/Effects",
    },
    {
        "id": "shaders",
        "label": "Shaders & Environment",
        "section": "3d",
        "description": "Shared shader and environment helper textures.",
        "folder": "3D/Shaders",
    },
    {
        "id": "battle_common",
        "label": "Battle Common",
        "section": "3d",
        "description": "Shared battle textures (gate cards, power icons, emblems, clips).",
        "folder": "3D/Battle_Common",
    },
    {
        "id": "other_3d",
        "label": "Other 3D",
        "section": "3d",
        "description": "Remaining 3D model and helper textures.",
        "folder": "3D/Other",
    },
]
GROUP_BY_ID = {g["id"]: g for g in GROUPS}
SECTION_GROUPS = {
    "2d": [g["id"] for g in GROUPS if g["section"] == "2d"],
    "3d": [g["id"] for g in GROUPS if g["section"] == "3d"],
}

PORTRAIT_GTF_STEMS = frozenset({
    "cha_256", "main_256", "main_256_2", "main_256_3", "tips_256",
    "tips_chara_01", "ranking_256", "face_ico", "edit_icon_256",
    "edit2_16", "edit2_256", "g_256_3", "staffroll_chara_01",
})
SPANI_LOCALE_TOKENS = {
    "ger": "de",
    "fre": "fr",
    "spa": "es",
    "ita": "it",
    "dut": "nl",
    "swe": "sv",
}
CREATOR_PART_FOLDERS = {
    "base": "Face",
    "face": "Face",
    "eye": "Face",
    "mouth": "Face",
    "hair": "Hair",
    "eyebrow": "Hair",
    "top": "Clothing",
    "bottom": "Clothing",
    "skin": "Clothing",
    "glasses": "Accessories",
    "cap": "Accessories",
    "gloves": "Accessories",
    "mobile": "Accessories",
    "shoes": "Accessories",
}


def classify_entry(name: str) -> str | None:
    """Return the primary group id for a D00 entry path, or None to skip it."""
    n = name.replace("\\", "/")
    low = n.lower()
    base = Path(low).name
    if low.startswith("spani/"):
        return "ui"
    if low.startswith("font/"):
        if base.startswith("common_") and base.endswith(".txb"):
            return None
        return "fonts"
    if low.startswith("texture/card/"):
        return "cards"
    if low.startswith(("texture/story_bg_2d/", "texture/shootorder_bg_2d/")):
        return "story_2d"
    if low.startswith("texture/bakugan/"):
        return "bakugan_2d"
    if low.startswith("player/edit/"):
        return "character_creator"
    if low.startswith("bakugan/motion/"):
        return None
    if low.startswith("bakugan/"):
        return "bakugan_3d"
    if low.startswith("player/motion/") or low.startswith("player/20_edit"):
        return None
    if low.startswith("player/"):
        return "characters_3d"
    if low.startswith("battlefield/"):
        return "battlefields"
    if low.startswith("story_bg/"):
        return "story_3d"
    if low in ("game_common_2.bin", "story/cutscene_resource.bin"):
        return "battle_common"
    if low.startswith("story/cutscene/"):
        return None
    if low.startswith("story/"):
        return None
    if low.startswith("effect/"):
        return "effects"
    if low == "model/shader_tex.bin":
        return "shaders"
    if low.startswith("model/"):
        return "other_3d"
    if low.startswith("system/"):
        return "system" if low.endswith(".png") else None
    if low.startswith("texture/"):
        return "other_2d"
    if "/" not in n and low.endswith(".bin"):
        return "other_2d"
    return None


def entry_groups(name: str) -> set[str]:
    group = classify_entry(name)
    if group is None:
        return set()
    if group == "ui":
        return {"ui", "portraits"}
    return {group}


def record_group(entry_group: str, d00_name: str, gtf_name: str) -> str:
    if entry_group == "ui":
        stem = (gtf_name or "").strip().lower()
        if stem.endswith(".gtf"):
            stem = stem[:-4]
        if stem in PORTRAIT_GTF_STEMS:
            return "portraits"
    return entry_group


def _safe_part(text: str, fallback: str = "Other") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", text).strip(" ._-")
    return cleaned or fallback


def _screen_folder(d00_name: str) -> str:
    parts = d00_name.replace("\\", "/").split("/")
    if len(parts) >= 3 and parts[1]:
        raw = parts[1]
    elif len(parts) == 2 and parts[1]:
        raw = Path(parts[1]).stem
    else:
        raw = "Other"
    title = raw.replace("_", " ").strip().title()
    return _safe_part(title)


def _locale_token(d00_name: str) -> str:
    stem = Path(d00_name.replace("\\", "/")).stem.lower()
    for suffix, token in SPANI_LOCALE_TOKENS.items():
        if stem.endswith("_" + suffix):
            return token
    return "en"


def _strip_index_suffix(stem: str) -> str:
    return re.sub(r"_[12]$", "", stem)


def _character_folder(d00_name: str) -> str:
    stem = Path(d00_name.replace("\\", "/")).stem
    parts = stem.split("_")
    while parts and (parts[-1].isdigit() or parts[-1].upper() == "H"):
        parts.pop()
    name = "_".join(parts) if parts else stem
    return _safe_part(name, "Character")


def _character_creator_folder(d00_name: str) -> str:
    stem = Path(d00_name.replace("\\", "/")).stem.lower()
    prefix = stem.split("_")[0]
    if prefix == "eye" or stem.startswith("eye_shape"):
        return "Face"
    folder = CREATOR_PART_FOLDERS.get(prefix)
    if folder:
        return folder
    if any(key in stem for key in ("color", "palette", "key")):
        return "Palettes"
    return "Other"


def _cards_folder(gtf_name: str) -> str:
    low = (gtf_name or "").lower()
    if low.startswith("card_s_"):
        return "Small"
    if low.startswith("card_l_"):
        return "Large"
    return "Other"


def _bakugan_2d_folder(gtf_name: str) -> str:
    low = (gtf_name or "").lower()
    if low.startswith("baku1"):
        return "Sphere_Mode"
    if low.startswith("baku2"):
        return "Artwork"
    if low.startswith("baku3"):
        return "Banners"
    return "Other"


def _bakugan_3d_folder(d00_name: str) -> str:
    stem = Path(d00_name.replace("\\", "/")).stem
    cleaned = re.sub(r"_(?:FI|WA|EA|LI|DA|WI)(?:_[PU])?_2$", "", stem, flags=re.IGNORECASE)
    if cleaned == stem:
        cleaned = re.sub(r"_(?:[PU])?_2$", "", stem, flags=re.IGNORECASE)
    return _safe_part(cleaned, "Bakugan")


def _battlefield_folder(d00_name: str) -> str:
    stem = Path(d00_name.replace("\\", "/")).stem
    return _safe_part(_strip_index_suffix(stem), "Battlefield")


def _story_bg_folder(d00_name: str) -> str:
    stem = Path(d00_name.replace("\\", "/")).stem
    return _safe_part(_strip_index_suffix(stem), "Story")


def record_subfolder(group_id: str, d00_name: str, gtf_name: str) -> Path:
    base = Path(GROUP_BY_ID[group_id]["folder"])
    if group_id == "ui":
        return base / _screen_folder(d00_name)
    if group_id == "cards":
        return base / _cards_folder(gtf_name)
    if group_id == "bakugan_2d":
        return base / _bakugan_2d_folder(gtf_name)
    if group_id == "bakugan_3d":
        return base / _bakugan_3d_folder(d00_name)
    if group_id == "characters_3d":
        return base / _character_folder(d00_name)
    if group_id == "character_creator":
        return base / _character_creator_folder(d00_name)
    if group_id == "battlefields":
        return base / _battlefield_folder(d00_name)
    if group_id == "story_3d":
        return base / _story_bg_folder(d00_name)
    return base


# --------------------------------------------------------------------- paths
def _data_root() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    root = Path(local) / "BakuganRecomp" if local else Path.home() / ".local" / "share" / "BakuganRecomp"
    pointer = root / "data_dir.txt"
    if pointer.is_file():
        try:
            lines = pointer.read_text(encoding="utf-8", errors="replace").splitlines()
            line = lines[0].strip() if lines else ""
            if line and Path(line).is_dir():
                root = Path(line)
        except OSError:
            pass
    env = os.environ.get("RECOMPLAUNCHER_DATA")
    if env and Path(env).is_dir():
        root = Path(env)
    return root


def _player_ini_path() -> Path | None:
    return _data_root() / "player.ini"


def custom_textures_dir() -> Path:
    return _data_root() / "mods" / "custom_textures"


def _remembered_game_file() -> Path:
    return _data_root() / "texture_extractor_game.txt"


def _remember_game_dir(usrdir: Path) -> None:
    try:
        path = _remembered_game_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(usrdir) + "\n", encoding="utf-8", newline="\n")
    except OSError:
        pass


def _walk_library_dirs(node, out):
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, str) and key.lower() == "library_dir" and value.strip():
                out.append(value)
            else:
                _walk_library_dirs(value, out)
    elif isinstance(node, list):
        for item in node:
            _walk_library_dirs(item, out)


def _library_dirs():
    override = os.environ.get("RECOMP_LIBRARY")
    if override:
        yield Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        config = Path(appdata) / "com.recomplauncher.app" / "library.json"
        if config.is_file():
            try:
                import json
                found = []
                _walk_library_dirs(json.loads(config.read_text(encoding="utf-8")), found)
                for value in found:
                    yield Path(value)
            except (OSError, ValueError):
                pass
    for base in (Path.home(), Path.home() / "Documents", Path.home() / "Games"):
        yield base / "Recomp Library"


def _read_player_ini_game_path() -> Path | None:
    ini = _player_ini_path()
    if not ini or not ini.is_file():
        return None
    try:
        raw = ini.read_bytes()
    except OSError:
        return None
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = raw.decode("utf-16")
        except UnicodeDecodeError:
            text = raw.decode("latin-1", "replace")
    else:
        text = raw.decode("utf-8", "replace")
    section = ""
    value = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].lower()
            continue
        if section == "game" and "=" in line:
            key, val = line.split("=", 1)
            if key.strip().lower() == "path" and val.strip():
                value = val.strip()
    if not value:
        return None
    p = Path(value)
    return p.parent if p.name.lower() == "eboot.elf" else p


def _vfs_roots_from_logs():
    logs = []
    seen = set()

    def add_log(p):
        try:
            key = str(Path(p)).lower()
        except OSError:
            key = str(p).lower()
        if key not in seen:
            seen.add(key)
            logs.append(Path(p))

    add_log(_data_root() / "BakuganRecomp.out.log")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        add_log(Path(local) / "BakuganRecomp" / "BakuganRecomp.out.log")
    add_log(app_root() / "BakuganRecomp.out.log")
    add_log(Path.cwd() / "BakuganRecomp.out.log")
    for log in logs:
        if not log.is_file():
            continue
        try:
            with log.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - 512 * 1024))
                text = fh.read().decode("utf-8", "replace")
        except OSError:
            continue
        for line in text.splitlines():
            marker = "[boot] VFS root:"
            if marker in line:
                value = line.split(marker, 1)[1].strip().strip('"').strip("'")
                if value:
                    yield value


def _as_usrdir(path: Path):
    if (path.is_file()
            or path.name.upper() in ("D00.BIN", "D00.ARC")
            or path.name.lower() == "eboot.elf"):
        path = path.parent
    candidates = [
        path,
        path / "PS3_GAME" / "USRDIR",
        path / "USRDIR",
        path / "game" / "PS3_GAME" / "USRDIR",
        path / "game",
    ]
    for cand in candidates:
        if (cand / "D00.BIN").is_file() and (cand / "D00.ARC").is_file():
            return cand
    return None


def candidate_game_dirs():
    candidates = []
    seen = set()

    def add(p):
        if p is None:
            return
        text = str(p).strip()
        if not text:
            return
        try:
            path = Path(text).expanduser()
        except OSError:
            return
        try:
            key = str(path.resolve()).lower()
        except OSError:
            key = str(path).lower()
        if key not in seen:
            seen.add(key)
            candidates.append(path)

    def add_tree(base, *tails):
        for tail in tails:
            add(Path(base, *tail))

    remembered = _remembered_game_file()
    if remembered.is_file():
        try:
            lines = remembered.read_text(encoding="utf-8", errors="replace").splitlines()
            if lines and lines[0].strip():
                add(lines[0].strip())
        except OSError:
            pass

    env_root = os.environ.get("PS3_VFS_ROOT")
    if env_root:
        add(env_root)
        add_tree(env_root,
                 ("PS3_GAME", "USRDIR"),
                 ("game", "PS3_GAME", "USRDIR"),
                 ("USRDIR",))

    add(_read_player_ini_game_path())

    for value in _vfs_roots_from_logs():
        add(value)
        add_tree(value, ("PS3_GAME", "USRDIR"), ("USRDIR",))

    data_root = _data_root()
    add(data_root)
    add_tree(data_root,
             ("game", "PS3_GAME", "USRDIR"),
             ("game",),
             ("PS3_GAME", "USRDIR"),
             ("USRDIR",))

    try:
        app = app_root().resolve()
    except OSError:
        app = app_root()
    bases = [app]
    current = app
    for _ in range(5):
        parent = current.parent
        if parent == current:
            break
        bases.append(parent)
        current = parent
    for base in bases:
        add_tree(base,
                 ("game", "PS3_GAME", "USRDIR"),
                 ("game",),
                 ("PS3_GAME", "USRDIR"),
                 ("USRDIR",))

    local = os.environ.get("LOCALAPPDATA")
    if local:
        local_base = Path(local)
        add_tree(local_base,
                 ("BakuganRecomp", "game", "PS3_GAME", "USRDIR"),
                 ("BakuganRecomp", "game"),
                 ("Programs", "BakuganRecomp", "game", "PS3_GAME", "USRDIR"),
                 ("Programs", "BakuganRecomp", "PS3_GAME", "USRDIR"))
    for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env_name)
        if base:
            add_tree(base,
                     ("BakuganRecomp", "game", "PS3_GAME", "USRDIR"),
                     ("BakuganRecomp", "PS3_GAME", "USRDIR"))

    userprofile = os.environ.get("USERPROFILE") or str(Path.home())
    user_base = Path(userprofile)
    add_tree(user_base, ("BakuganRecomp", "game", "PS3_GAME", "USRDIR"))
    for folder in ("Desktop", "Downloads", "Games", "Documents"):
        add_tree(user_base / folder / "BakuganRecomp",
                 ("game", "PS3_GAME", "USRDIR"),
                 ("PS3_GAME", "USRDIR"))

    for drive in ("C:", "D:", "E:"):
        add_tree(drive + "/BakuganRecomp",
                 ("game", "PS3_GAME", "USRDIR"),
                 ("PS3_GAME", "USRDIR"))

    for lib in _library_dirs():
        game = lib / "bakugan-battle-brawlers-ps3-recomp"
        add(game / "game" / "PS3_GAME" / "USRDIR")
        add(game / "recompdata" / "game" / "PS3_GAME" / "USRDIR")
        add(game / "PS3_GAME" / "USRDIR")
        add(game / "game")
        add(game / "recompdata")
        add(game / "PS3_GAME")

    try:
        cwd = Path.cwd()
    except OSError:
        cwd = app
    for base in (cwd, cwd.parent):
        add_tree(base,
                 ("game", "PS3_GAME", "USRDIR"),
                 ("PS3_GAME", "USRDIR"),
                 ("dev", "game", "PS3_GAME", "USRDIR"))
    return candidates


def detect_game_dir() -> Path | None:
    for cand in candidate_game_dirs():
        found = _as_usrdir(cand)
        if found:
            return found
    return None


def resolve_usrdir(user_path=None) -> Path:
    if user_path:
        found = _as_usrdir(Path(user_path).expanduser())
        if found:
            return found
        raise SystemExit(
            f"Could not find D00.BIN and D00.ARC in or under: {user_path}\n"
            "Pass the game folder, PS3_GAME, USRDIR, D00.BIN, D00.ARC, or EBOOT.elf."
        )
    found = detect_game_dir()
    if found:
        return found
    raise SystemExit(
        "Could not find D00.BIN and D00.ARC automatically.\n"
        "Pass your game folder explicitly, e.g.:\n"
        '  python bakugan_texture_extractor.py --game "C:\\path\\to\\game"'
    )


def default_output_dir() -> Path:
    home = Path.home()
    docs = home / "Documents"
    base = docs if docs.is_dir() else home
    return base / "BakuganTextureExtractor"


def safe_rel_dir(d00_name: str) -> Path:
    parts = [re.sub(r"[^A-Za-z0-9._-]+", "_", p)
             for p in d00_name.replace("\\", "/").split("/")[:-1] if p]
    parts = [p for p in parts if p not in ("", ".", "..")]
    return Path(*parts) if parts else Path("_root")


def _safe_stem(name: str) -> str:
    stem = Path(name.replace("\\", "/")).stem or "texture"
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-") or "texture"
    return stem[:60]


# ------------------------------------------------------------------ extraction
def _normalize_mode(mode: str) -> str:
    value = (mode or "all").strip().lower()
    if value not in ("all", "2d", "3d"):
        raise ValueError(f"Unknown mode: {mode!r} (expected all, 2d or 3d)")
    return value


def _selected_group_ids(mode: str, groups) -> list[str]:
    normalized = _normalize_mode(mode)
    if normalized == "all":
        return [g["id"] for g in GROUPS]
    allowed = SECTION_GROUPS[normalized]
    if not groups:
        return list(allowed)
    if isinstance(groups, str):
        wanted = {g.strip().lower() for g in groups.split(",") if g.strip()}
    else:
        wanted = {str(g).strip().lower() for g in groups if str(g).strip()}
    return [gid for gid in allowed if gid in wanted]


def _entry_is_skipped(name: str, names_lower: set[str]) -> bool:
    """Skip entries with no GTF textures and redundant per-language/base variants."""
    n = name.replace("\\", "/")
    low = n.lower()
    base = Path(low).name
    if low.startswith(SKIP_PREFIXES):
        return True
    if low.startswith("font/") and base.startswith("common_") and low.endswith(".txb"):
        return True
    if low.startswith("player/20_edit"):
        return True
    if low.startswith("bakugan/"):
        if base.endswith("_1.bin"):
            return True
        match = re.match(r"^(?P<stem>.+)_[pu]_2\.bin$", base)
        if match and f"bakugan/{match.group('stem')}_2.bin" in names_lower:
            return True
    if low.startswith("player/"):
        if base.endswith("_1.bin") and (low[:-6] + "_2.bin") in names_lower:
            return True
        match = re.match(r"^(?P<stem>.+)_h_2\.bin$", base)
        if match and f"player/{match.group('stem')}_2.bin" in names_lower:
            return True
    if low.startswith("battlefield/") and base.endswith("_1.bin"):
        if (low[:-6] + "_2.bin") in names_lower:
            return True
    if low.startswith("story_bg/") and base.endswith("_1.bin"):
        if (low[:-6] + "_2.bin") in names_lower:
            return True
    return False


# ------------------------------------------------- runtime extra attributes
def _read_elf_va(elf: bytes, va: int, size: int):
    if len(elf) < 64 or elf[:4] != b"\x7fELF" or elf[4] != 2:
        return None
    endian = ">" if elf[5] == 2 else "<"
    try:
        e_phoff = struct.unpack_from(endian + "Q", elf, 32)[0]
        e_phentsize = struct.unpack_from(endian + "H", elf, 54)[0]
        e_phnum = struct.unpack_from(endian + "H", elf, 56)[0]
    except struct.error:
        return None
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        if off + 56 > len(elf):
            break
        p_type = struct.unpack_from(endian + "I", elf, off)[0]
        if p_type != 1:
            continue
        p_offset, p_vaddr, _p_paddr, p_filesz, p_memsz, _p_align = struct.unpack_from(
            endian + "QQQQQQ", elf, off + 8)
        if p_vaddr <= va < p_vaddr + p_memsz:
            rel = va - p_vaddr
            if rel + size > p_filesz:
                return None
            start = p_offset + rel
            if start + size > len(elf):
                return None
            return elf[start : start + size]
    return None


def _bundle_to_2_name(by_idx, by_name, bundle: int):
    ent = by_idx.get(bundle)
    if ent is None:
        return None
    name = ent[1]
    low = name.lower()
    if low.endswith("_1.bin"):
        candidate = name[:-6] + "_2.bin"
        if candidate in by_name:
            return candidate
    if low.endswith("_2.bin") and name in by_name:
        return name
    return None


def _eboot_model_rows(usrdir: Path, entries):
    elf_path = usrdir / "EBOOT.elf"
    if not elf_path.is_file():
        return {}
    try:
        elf = elf_path.read_bytes()
    except OSError:
        return {}
    by_idx = {i: (i, n, o, s) for i, n, o, s in entries}
    by_name = {n: (i, n, o, s) for i, n, o, s in entries}
    best = {}
    best_score = 0
    for table_va in (0x5FDD68, 0x5FDD68 - 0x70):
        raw = _read_elf_va(elf, table_va, 83 * 24)
        if not raw:
            continue
        rows = {}
        score = 0
        for sp in range(83):
            vals = struct.unpack_from(">6I", raw, sp * 24)
            rows[sp] = vals
            prefix = f"bakugan/{sp:02d}_"
            for val in vals:
                nm = _bundle_to_2_name(by_idx, by_name, val)
                if nm and nm.lower().startswith(prefix):
                    score += 1
        if score > best_score:
            best = rows
            best_score = score
    return best if best_score >= 20 else {}


def _species_folder_map(entries):
    names = {}
    for _i, name, _o, _s in entries:
        m = _MODEL_2_RE.match(name.replace("\\", "/"))
        if m:
            sp = int(m.group(1))
            if sp not in names:
                names[sp] = f"{sp:02d}_{_safe_part(m.group(2), 'Bakugan')}"
    return names


def _model_recolor_info(usrdir: Path, entries):
    by_idx = {i: (i, n, o, s) for i, n, o, s in entries}
    by_name = {n: (i, n, o, s) for i, n, o, s in entries}
    native = {}
    for _i, name, _o, _s in entries:
        m = _MODEL_2_RE.match(name.replace("\\", "/"))
        if not m:
            continue
        sp = int(m.group(1))
        attr = ATTR_CODES.index(m.group(3).upper())
        native.setdefault(sp, {})[attr] = name
    rows = _eboot_model_rows(usrdir, entries)
    sources = {}
    for sp in EXTRA_ATTR_SPECIES:
        nat = native.get(sp, {})
        fallback = next(iter(nat.values()), None)
        per_attr = {}
        row = rows.get(sp)
        for attr in range(6):
            src = None
            if row is not None:
                nm = _bundle_to_2_name(by_idx, by_name, row[attr])
                if nm and nm.lower().startswith(f"bakugan/{sp:02d}_"):
                    src = nm
            if not src:
                src = nat.get(attr) or fallback
            if src:
                per_attr[attr] = src
        sources[sp] = per_attr
    return native, sources


def _plan_recolored_tasks(usrdir: Path, entries, want_portraits: bool, want_models: bool,
                          filter_text: str = ""):
    tasks = []
    if not (want_portraits or want_models):
        return tasks
    by_name = {n: (i, n, o, s) for i, n, o, s in entries}
    flt = (filter_text or "").casefold()
    if want_portraits:
        for sp in EXTRA_ATTR_SPECIES:
            src_name = f"texture/bakugan/{sp:02d}.bin"
            ent = by_name.get(src_name)
            if not ent:
                continue
            if flt and flt not in src_name.casefold():
                continue
            tasks.append({
                "kind": "portraits", "sp": sp, "source": src_name,
                "off": ent[2], "sz": ent[3],
            })
    if want_models:
        _native, sources = _model_recolor_info(usrdir, entries)
        for sp in EXTRA_ATTR_SPECIES:
            if sp == 66:
                continue
            for attr in range(6):
                src_name = sources.get(sp, {}).get(attr)
                ent = by_name.get(src_name) if src_name else None
                if not ent:
                    continue
                # A variant whose ModelTable bundle already is the requested
                # attribute is extracted by the normal 3D Bakugan group.
                if _model_file_attr(src_name) == attr:
                    continue
                if flt and flt not in src_name.casefold():
                    continue
                tasks.append({
                    "kind": "model", "sp": sp, "attr": attr,
                    "source": src_name, "off": ent[2], "sz": ent[3],
                })
    return tasks


def _model_file_attr(name: str):
    m = re.search(r"_(FI|WA|EA|LI|DA|WI)(?:_[PU])?_2\.bin$", name, re.IGNORECASE)
    if not m:
        return None
    return ATTR_CODES.index(m.group(1).upper())


def _run_recolored_tasks(usrdir, out, arc, arc_size, tasks, sp_folders, flat,
                         stats, manifest, add_error, cancel, report,
                         base_step, total_steps, failed_global):
    if not tasks:
        return
    bridge = portrait_bridge()
    if bridge is None:
        add_error("Extra attribute variants need portrait_patch_bridge.dll (not found).")
        report(base_step + len(tasks), "")
        return
    if not bridge.ensure_cache(usrdir):
        add_error("Could not load the runtime attribute cache from D00.BIN / D00.ARC.")
        report(base_step + len(tasks), "")
        return
    local_seen = {}
    step = base_step
    for task in tasks:
        if cancel is not None and cancel.is_set():
            stats["canceled"] = True
            break
        kind = task["kind"]
        sp = task["sp"]
        src_name = task["source"]
        sp_folder = sp_folders.get(sp, f"{sp:02d}_Bakugan")
        report(step, src_name)
        if task["off"] + task["sz"] > arc_size:
            step += 1
            continue
        try:
            arc.seek(task["off"])
            raw = arc.read(task["sz"])
        except OSError as exc:
            add_error(f"{src_name}: {exc}")
            step += 1
            continue
        if raw[:4] == b"segs":
            try:
                raw = decompress_segs(raw)
            except (zlib.error, struct.error):
                step += 1
                continue
        stats["entries_scanned"] += 1
        if kind == "portraits":
            original = bytes(raw)
            patched = bytearray(original)
            try:
                changed = bridge.patch_portrait_par(patched, True)
            except Exception as exc:
                add_error(f"{src_name}: runtime portrait patch failed: {exc}")
                step += 1
                continue
            if changed <= 0:
                step += 1
                continue
            try:
                orig_records = parse_par(original, 0, src_name)
                patched_records = parse_par(bytes(patched), 0, src_name)
            except Exception as exc:
                add_error(f"{src_name}: {type(exc).__name__}: {exc}")
                step += 1
                continue
            orig_hashes = {}
            for rec in orig_records:
                orig_hashes[(rec.get("name") or "")] = rsx_content_hash(
                    rec["w"], rec["h"], rec["bf"], rec["tight"])
            for rec in patched_records:
                if cancel is not None and cancel.is_set():
                    stats["canceled"] = True
                    break
                gname = rec.get("name") or ""
                m = re.match(r"^baku([123])_(\d\d)_(FI|WA|EA|LI|DA|WI)(?:\.gtf)?$",
                             gname, re.IGNORECASE)
                if not m or int(m.group(2)) != sp:
                    continue
                attr = ATTR_CODES.index(m.group(3).upper())
                w, h, bf = rec["w"], rec["h"], rec["bf"]
                hh = rsx_content_hash(w, h, bf, rec["tight"])
                if orig_hashes.get(gname) == hh:
                    continue
                stats["gtfs_found"] += 1
                if flat:
                    sub_dir = out
                else:
                    sub_dir = out / "2D" / "Portraits_Recolored" / sp_folder / ATTR_NAMES[attr]
                dir_key = str(sub_dir)
                seen_dir = local_seen.setdefault(dir_key, set())
                if hh in seen_dir:
                    stats["duplicates"] += 1
                    continue
                try:
                    img = decode_record(rec)
                except Exception as exc:
                    stats["decode_failed"] += 1
                    add_error(f"{src_name}: {hh}: {exc}")
                    continue
                if img is None:
                    stats["decode_failed"] += 1
                    continue
                stem = _safe_stem(gname or f"baku{m.group(1)}_{sp:02d}_{m.group(3)}")
                fname = f"{hh}_{stem}_{w}x{h}_fmt{bf:02X}.png"
                out_path = sub_dir / fname
                try:
                    sub_dir.mkdir(parents=True, exist_ok=True)
                    img.save(out_path, format="PNG", compress_level=3)
                    rel = out_path.relative_to(out).as_posix()
                except Exception as exc:
                    stats["decode_failed"] += 1
                    add_error(f"{out_path}: {exc}")
                    continue
                seen_dir.add(hh)
                stats["written"] += 1
                counts = stats["group_counts"]
                counts["portraits_recolored"] = counts.get("portraits_recolored", 0) + 1
                manifest.append(
                    f"{hh}\tportraits_recolored\t{src_name}\t{gname}\t{w}\t{h}"
                    f"\t0x{rec['fmt']:02X}\t0x{bf:02X}\t{rel}\n"
                )
        else:
            attr = task["attr"]
            buf = bytearray(raw)
            try:
                changed = bridge.patch_model_container(buf, attr)
            except Exception as exc:
                add_error(f"{src_name}: runtime model patch failed: {exc}")
                step += 1
                continue
            if changed <= 0:
                step += 1
                continue
            try:
                records = list(iter_blob_textures(bytes(buf), src_name))
            except Exception as exc:
                add_error(f"{src_name}: {type(exc).__name__}: {exc}")
                step += 1
                continue
            if flat:
                sub_dir = out
            else:
                sub_dir = out / "3D" / "Bakugan_Recolored" / sp_folder / ATTR_NAMES[attr]
            dir_key = str(sub_dir)
            seen_dir = local_seen.setdefault(dir_key, set())
            for rec in records:
                if cancel is not None and cancel.is_set():
                    stats["canceled"] = True
                    break
                gname = rec.get("name") or ""
                w, h, bf = rec["w"], rec["h"], rec["bf"]
                hh = rsx_content_hash(w, h, bf, rec["tight"])
                stats["gtfs_found"] += 1
                if hh in seen_dir:
                    stats["duplicates"] += 1
                    continue
                try:
                    img = decode_record(rec)
                except Exception as exc:
                    stats["decode_failed"] += 1
                    add_error(f"{src_name}: {hh}: {exc}")
                    continue
                if img is None:
                    stats["decode_failed"] += 1
                    continue
                stem = _safe_stem(gname or Path(src_name).stem)
                fname = f"{hh}_{stem}_{w}x{h}_fmt{bf:02X}.png"
                out_path = sub_dir / fname
                try:
                    sub_dir.mkdir(parents=True, exist_ok=True)
                    img.save(out_path, format="PNG", compress_level=3)
                    rel = out_path.relative_to(out).as_posix()
                except Exception as exc:
                    stats["decode_failed"] += 1
                    add_error(f"{out_path}: {exc}")
                    continue
                seen_dir.add(hh)
                stats["written"] += 1
                counts = stats["group_counts"]
                counts["bakugan_recolored"] = counts.get("bakugan_recolored", 0) + 1
                manifest.append(
                    f"{hh}\tbakugan_recolored\t{src_name}\t{gname}\t{w}\t{h}"
                    f"\t0x{rec['fmt']:02X}\t0x{bf:02X}\t{rel}\n"
                )
        step += 1
        report(step, src_name)
    report(max(step, total_steps), "")


def _extract_impl(usrdir: Path, out, selected_group_ids, filter_text: str = "",
                  flat: bool = False, progress=None, cancel=None):
    if Image is None:
        raise RuntimeError("Pillow is required. Install it with: pip install pillow")
    out = Path(out).expanduser()
    allowed_groups = set(selected_group_ids)
    d00_bin = usrdir / "D00.BIN"
    d00_arc = usrdir / "D00.ARC"
    entries = parse_d00_bin(d00_bin)
    names_lower = {n.replace("\\", "/").lower() for _i, n, _o, _s in entries}
    flt = (filter_text or "").casefold()
    selected = []
    seen_entry_keys = set()
    for idx, name, arc_off, sz in entries:
        key = (name, sz)
        if key in seen_entry_keys:
            continue
        seen_entry_keys.add(key)
        if sz == 0 or _entry_is_skipped(name, names_lower):
            continue
        groups = entry_groups(name)
        if not groups or not (groups & allowed_groups):
            continue
        if flt and flt not in name.casefold():
            continue
        selected.append((idx, name, arc_off, sz, classify_entry(name)))

    want_portraits = "portraits_recolored" in allowed_groups
    want_models = "bakugan_recolored" in allowed_groups
    recolor_tasks = []
    sp_folders = {}
    if want_portraits or want_models:
        recolor_tasks = _plan_recolored_tasks(
            usrdir, entries, want_portraits, want_models, filter_text or "")
        sp_folders = _species_folder_map(entries)
    total_steps = len(selected) + len(recolor_tasks)

    out.mkdir(parents=True, exist_ok=True)
    manifest = ["hash\tgroup\td00_path\tgtf_name\tw\th\tfmt\tbase_fmt\tpng\n"]
    seen = set()
    failed = set()
    stats = {
        "written": 0,
        "entries_total": total_steps,
        "entries_scanned": 0,
        "gtfs_found": 0,
        "duplicates": 0,
        "decode_failed": 0,
        "raw_copied": 0,
        "canceled": False,
        "elapsed": 0.0,
        "usrdir": str(usrdir),
        "out_dir": str(out.resolve()),
        "manifest_path": "",
        "group_counts": {},
        "errors": [],
    }
    started = time.perf_counter()
    try:
        arc_size = d00_arc.stat().st_size
    except OSError as exc:
        stats["errors"].append(f"D00.ARC: {exc}")
        stats["elapsed"] = time.perf_counter() - started
        return stats

    def report(entry_index, current=""):
        if progress:
            try:
                progress(entry_index, max(1, total_steps), stats["written"], current)
            except Exception:
                pass

    def add_error(message: str) -> None:
        if len(stats["errors"]) < 20:
            stats["errors"].append(message)

    with d00_arc.open("rb") as arc:
        for pos, (idx, name, arc_off, sz, group) in enumerate(selected, 1):
            if cancel is not None and cancel.is_set():
                stats["canceled"] = True
                break
            report(pos - 1, name)
            if arc_off + sz > arc_size:
                continue
            try:
                arc.seek(arc_off)
                raw = arc.read(sz)
            except OSError as exc:
                add_error(f"{name}: {exc}")
                continue
            if group == "system" and name.replace("\\", "/").lower().endswith(".png"):
                stats["entries_scanned"] += 1
                sub_dir = out if flat else (out / record_subfolder(group, name, "-"))
                raw_name = Path(name.replace("\\", "/")).stem + ".png"
                out_path = sub_dir / raw_name
                try:
                    sub_dir.mkdir(parents=True, exist_ok=True)
                    out_path.write_bytes(raw)
                    rel = out_path.relative_to(out).as_posix()
                except Exception as exc:
                    add_error(f"{out_path}: {exc}")
                    continue
                pw = ph = 0
                if len(raw) >= 24 and raw[:8] == b"\x89PNG\r\n\x1a\n":
                    pw, ph = struct.unpack_from(">II", raw, 16)
                stats["written"] += 1
                stats["raw_copied"] += 1
                counts = stats["group_counts"]
                counts[group] = counts.get(group, 0) + 1
                manifest.append(
                    f"raw\t{group}\t{name}\t-\t{pw or ''}\t{ph or ''}\tPNG\t-\t{rel}\n"
                )
                report(pos, name)
                continue
            if raw.startswith(b"segs"):
                try:
                    raw = decompress_segs(raw)
                except (zlib.error, struct.error):
                    continue
            if (group == "bakugan_3d"
                    and name.replace("\\", "/").lower().startswith("bakugan/")
                    and name.lower().endswith("_2.bin")):
                attr = _model_file_attr(name)
                bridge = portrait_bridge()
                if attr is not None and bridge is not None:
                    buf = bytearray(raw)
                    try:
                        if bridge.patch_model_container(buf, attr) > 0:
                            raw = bytes(buf)
                    except Exception as exc:
                        add_error(f"{name}: runtime model patch failed: {exc}")
            stats["entries_scanned"] += 1
            try:
                records = list(iter_blob_textures(raw, name))
            except Exception as exc:
                add_error(f"{name}: {type(exc).__name__}: {exc}")
                continue
            if not records:
                continue
            for rec in records:
                if cancel is not None and cancel.is_set():
                    stats["canceled"] = True
                    break
                gtf_name = rec.get("name") or ""
                actual_group = record_group(group, name, gtf_name)
                if actual_group not in allowed_groups:
                    continue
                stats["gtfs_found"] += 1
                w, h, bf = rec["w"], rec["h"], rec["bf"]
                hh = rsx_content_hash(w, h, bf, rec["tight"])
                if hh in seen or hh in failed:
                    stats["duplicates"] += 1
                    continue
                try:
                    img = decode_record(rec)
                except Exception as exc:
                    failed.add(hh)
                    stats["decode_failed"] += 1
                    add_error(f"{name}: {hh}: {exc}")
                    continue
                if img is None:
                    failed.add(hh)
                    stats["decode_failed"] += 1
                    continue
                stem_src = gtf_name or Path(name).name
                stem = _safe_stem(stem_src)
                if name.replace("\\", "/").lower().startswith("spani/"):
                    fname = f"{hh}_{stem}_{_locale_token(name)}_{w}x{h}_fmt{bf:02X}.png"
                else:
                    fname = f"{hh}_{stem}_{w}x{h}_fmt{bf:02X}.png"
                if flat:
                    sub_dir = out
                else:
                    sub_dir = out / record_subfolder(actual_group, name, gtf_name)
                out_path = sub_dir / fname
                try:
                    sub_dir.mkdir(parents=True, exist_ok=True)
                    img.save(out_path, format="PNG", compress_level=3)
                    rel = out_path.relative_to(out).as_posix()
                except Exception as exc:
                    failed.add(hh)
                    stats["decode_failed"] += 1
                    add_error(f"{out_path}: {exc}")
                    continue
                seen.add(hh)
                stats["written"] += 1
                counts = stats["group_counts"]
                counts[actual_group] = counts.get(actual_group, 0) + 1
                manifest.append(
                    f"{hh}\t{actual_group}\t{name}\t{gtf_name}\t{w}\t{h}\t0x{rec['fmt']:02X}"
                    f"\t0x{bf:02X}\t{rel}\n"
                )
            if stats["canceled"]:
                break
            report(pos, name)
        if recolor_tasks and not stats["canceled"]:
            _run_recolored_tasks(
                usrdir, out, arc, arc_size, recolor_tasks, sp_folders, flat,
                stats, manifest, add_error, cancel, report,
                len(selected), total_steps, failed)
    stats["elapsed"] = time.perf_counter() - started
    manifest_path = out / "manifest.tsv"
    try:
        manifest_path.write_text("".join(manifest), encoding="utf-8", newline="\n")
        stats["manifest_path"] = str(manifest_path.resolve())
    except OSError as exc:
        add_error(f"manifest.tsv: {exc}")
    return stats


def extract_selection(game_dir, out_dir, mode, groups=None, progress=None, cancel=None,
                      *, filter_text: str = "", flat: bool = False):
    """Extract a mode ("all", "2d", "3d") or group subset into organized folders."""
    selected_ids = _selected_group_ids(mode, groups)
    usrdir = resolve_usrdir(game_dir)
    out = Path(out_dir).expanduser() if out_dir else Path("extracted_textures").expanduser()
    return _extract_impl(usrdir, out, selected_ids, filter_text=filter_text,
                         flat=flat, progress=progress, cancel=cancel)


# Legacy category names -> new group ids (kept for old tests/scripts).
LEGACY_CATEGORY_GROUPS = {
    "spani": ["ui", "portraits"],
    "ui": ["ui", "portraits"],
    "portraits": ["portraits"],
    "bakugan": ["bakugan_2d", "bakugan_3d"],
    "card": ["cards"],
    "cards": ["cards"],
    "battlefield": ["battlefields"],
    "battlefields": ["battlefields"],
    "player": ["characters_3d", "character_creator"],
    "story": ["story_2d", "story_3d"],
    "font": ["fonts"],
    "fonts": ["fonts"],
    "effect": ["effects", "shaders"],
    "effects": ["effects", "shaders"],
    "system": ["system"],
    "other": ["other_2d", "other_3d", "battle_common", "system"],
}
LEGACY_GROUP_CATEGORY = {
    "ui": "spani",
    "portraits": "spani",
    "cards": "card",
    "fonts": "font",
    "battlefields": "battlefield",
    "effects": "effect",
    "shaders": "effect",
    "bakugan_2d": "bakugan",
    "bakugan_3d": "bakugan",
    "portraits_recolored": "bakugan",
    "bakugan_recolored": "bakugan",
    "characters_3d": "player",
    "character_creator": "player",
    "story_2d": "story",
    "story_3d": "story",
    "battle_common": "other",
    "system": "other",
    "other_2d": "other",
    "other_3d": "other",
}


def extract_textures(
    game_dir=None,
    out_dir=None,
    categories=None,
    filter_text: str = "",
    flat: bool = False,
    progress=None,
    cancel=None,
):
    """Backward-compatible wrapper around extract_selection."""
    ids = None
    if categories:
        if isinstance(categories, str):
            cats = [c.strip().lower() for c in categories.split(",") if c.strip()]
        else:
            cats = [str(c).strip().lower() for c in categories if str(c).strip()]
        if cats and "all" not in cats:
            ids = []
            for cat in cats:
                for gid in LEGACY_CATEGORY_GROUPS.get(cat, []):
                    if gid not in ids:
                        ids.append(gid)
        else:
            ids = [g["id"] for g in GROUPS]
    else:
        ids = [g["id"] for g in GROUPS]
    usrdir = resolve_usrdir(game_dir)
    out = Path(out_dir or Path("extracted_textures")).expanduser()
    stats = _extract_impl(usrdir, out, ids, filter_text=filter_text,
                          flat=flat, progress=progress, cancel=cancel)
    legacy = dict(stats)
    cat_counts = {}
    for gid, count in stats["group_counts"].items():
        key = LEGACY_GROUP_CATEGORY.get(gid, gid)
        cat_counts[key] = cat_counts.get(key, 0) + count
    legacy["cat_counts"] = cat_counts
    legacy["unique"] = stats["written"]
    return legacy


# --------------------------------------------------------------- custom textures
def copy_to_custom_textures(paths, dest_dir=None):
    dest = Path(dest_dir) if dest_dir else custom_textures_dir()
    dest.mkdir(parents=True, exist_ok=True)
    copied = []
    errors = []
    for raw_path in paths:
        src = Path(raw_path)
        if not src.is_file():
            errors.append(f"Not a file: {src}")
            continue
        name = src.name
        if len(name) < 16 or not re.fullmatch(r"[0-9A-Fa-f]{16}", name[:16]):
            errors.append(f"Filename must start with the 16-character texture hash: {name}")
            continue
        if not name.lower().endswith(".png"):
            errors.append(f"Only PNG files are supported: {name}")
            continue
        hh = name[:16].lower()
        dst = dest / f"{hh}.png"
        try:
            shutil.copy2(src, dst)
            copied.append(str(dst))
        except OSError as exc:
            errors.append(f"{src}: {exc}")
    return dest, copied, errors


# ------------------------------------------------------------------- selftest
def _make_test_gtf(w=4, h=4, fmt=0x86, pixels=b"\x00" * 8, num=1):
    entry = struct.pack(">3I4BI3H2BI", 0, 0x80, len(pixels), fmt, 1, 2, 0, 0xAAE4,
                        w, h, 1, 0, 0, 0)
    entry += b"\x00" * (40 - len(entry))
    header = struct.pack(">3I", 0x01040000, 0x80 + len(pixels) * num, num)
    return header + entry * num + b"\x00" * (0x80 - len(header) - len(entry) * num) + pixels * num


def _make_par_2(textures):
    offsets = []
    pos = 16 + len(textures) * 4
    names_at = (pos + 15) & ~15
    gtf_start = names_at + len(textures) * 32
    data = bytearray()
    body = bytearray()
    for name, gtf in textures:
        off = gtf_start + len(body)
        offsets.append(off)
        body.extend(gtf)
    header = bytearray(struct.pack(">4s3I", b"PAR\x02", 2, len(textures), 0x03000000))
    header.extend(struct.pack(f">{len(textures)}I", *offsets))
    if len(header) < names_at:
        header.extend(b"\x00" * (names_at - len(header)))
    for name, _ in textures:
        raw = name.encode("ascii")[:31]
        header.extend(raw + b"\x00" * (32 - len(raw)))
    return bytes(header) + bytes(body)


def run_selftest(verbose=False) -> bool:
    try:
        if Image is None:
            raise RuntimeError("Pillow missing")
        # FNV test vector
        got = fnv1a64(b"hello")
        expected = 0xA430D84680AABD0B
        if got != expected:
            raise AssertionError(f"FNV mismatch: {got:016x}")
        tex = _make_test_gtf(4, 4, 0x86, b"\x00" * 8)
        par = _make_par_2([("test.gtf", tex)])
        recs = list(iter_blob_textures(par, "selftest"))
        if len(recs) != 1 or recs[0]["w"] != 4 or recs[0]["bf"] != 0x86:
            raise AssertionError(f"PAR/GTF parse failed: {recs}")
        hh = rsx_content_hash(recs[0]["w"], recs[0]["h"], recs[0]["bf"], recs[0]["tight"])
        if len(hh) != 16:
            raise AssertionError("hash length")
        img = decode_record(recs[0])
        if img is None or img.size != (4, 4):
            raise AssertionError("decode failed")
        # Archive wrapper + segs round-trip
        chunk = _make_test_gtf(4, 4, 0x86, b"\x00" * 8)
        arch = struct.pack(">I", 4) + struct.pack(">II", 0x20, len(chunk))
        arch += b"\x00" * (0x20 - len(arch)) + chunk
        if len(list(iter_blob_textures(arch, "arch"))) != 1:
            raise AssertionError("archive parse failed")
        # PAR\x00 little-endian
        le = bytearray(par)
        le[3] = 0
        cnt = struct.unpack_from(">I", par, 8)[0]
        offs = struct.unpack_from(f">{cnt}I", par, 16)
        struct.pack_into("<3I", le, 4, 2, cnt, 0x03000000)
        struct.pack_into(f"<{cnt}I", le, 16, *offs)
        if len(list(iter_blob_textures(bytes(le), "par0"))) != 1:
            raise AssertionError("PAR0 parse failed")
        # category filter helper
        if not _category_matches("spani/game/game.dat", ["spani"]):
            raise AssertionError("category filter")
        if _category_matches("spani/game/game.dat", ["card"]):
            raise AssertionError("category negative")
        # group / folder classification
        group_ids = [g["id"] for g in GROUPS]
        if len(group_ids) != len(set(group_ids)):
            raise AssertionError("duplicate group ids")
        for g in GROUPS:
            for key in ("id", "label", "section", "description", "folder"):
                if not g.get(key):
                    raise AssertionError(f"group {g.get('id')} missing {key}")
            if g["section"] not in ("2d", "3d"):
                raise AssertionError(f"bad section {g['section']}")
            if not g["folder"].startswith(g["section"].upper() + "/"):
                raise AssertionError(f"bad folder {g['folder']}")
        if "2d" not in SECTION_GROUPS or "3d" not in SECTION_GROUPS:
            raise AssertionError("sections missing")
        checks = (
            ("spani/shop/shop.dat", "ui"),
            ("font/font.bin", "fonts"),
            ("font/common_English.txb", None),
            ("texture/card/001.bin", "cards"),
            ("texture/story_bg_2D/st_haikei_01.bin", "story_2d"),
            ("texture/bakugan/00.bin", "bakugan_2d"),
            ("player/edit/base.bin", "character_creator"),
            ("player/20_Edit_2.bin", None),
            ("game_common_2.bin", "battle_common"),
            ("story/cutscene_resource.bin", "battle_common"),
            ("story/cutscene/script_mev_000.bin", None),
            ("bakugan/00_Dragonoid_FI_2.bin", "bakugan_3d"),
            ("bakugan/motion/x.bin", None),
            ("player/00_Dan_2.bin", "characters_3d"),
            ("player/motion/00_Dan/dan_01.bin", None),
            ("battlefield/00_Standard_2.bin", "battlefields"),
            ("story_bg/park_2.bin", "story_3d"),
            ("effect/pack_TEST.bin", "effects"),
            ("model/shader_tex.bin", "shaders"),
            ("system/save/ICON0.PNG", "system"),
            ("MoAni/bakugan/x.bin", None),
        )
        for path, expected in checks:
            got = classify_entry(path)
            if got != expected:
                raise AssertionError(f"classify_entry({path}) = {got}, expected {expected}")
        if GROUP_BY_ID["character_creator"]["section"] != "3d":
            raise AssertionError("character_creator must be 3d")
        if entry_groups("spani/shop/shop.dat") != {"ui", "portraits"}:
            raise AssertionError("spani entry groups")
        if record_group("ui", "spani/tips/tips.dat", "tips_256.gtf") != "portraits":
            raise AssertionError("portrait routing")
        if record_group("ui", "spani/shop/shop.dat", "shop_256.gtf") != "ui":
            raise AssertionError("UI routing")
        if _locale_token("spani/shop/shop_spa.dat") != "es":
            raise AssertionError("locale token spa")
        if _locale_token("spani/shop/shop.dat") != "en":
            raise AssertionError("locale token base")
        if record_subfolder("ui", "spani/shop/shop.dat", "x.gtf") != Path("2D/UI/Shop"):
            raise AssertionError("UI screen folder")
        if record_subfolder("ui", "spani/my_room/my_room.dat", "x") != Path("2D/UI/My Room"):
            raise AssertionError("UI underscore folder")
        if record_subfolder("cards", "texture/card/001.bin", "card_S_001.gtf") != Path("2D/Cards/Small"):
            raise AssertionError("cards small folder")
        if record_subfolder("cards", "texture/card/001.bin", "card_L_001.gtf") != Path("2D/Cards/Large"):
            raise AssertionError("cards large folder")
        if record_subfolder("portraits", "spani/tips/tips.dat", "tips_256.gtf") != Path("2D/Portraits"):
            raise AssertionError("portraits folder")
        if record_subfolder("bakugan_2d", "texture/bakugan/00.bin", "baku1_00_FI.gtf") != Path("2D/Bakugan/Sphere_Mode"):
            raise AssertionError("bakugan 2D sphere folder")
        if record_subfolder("bakugan_2d", "texture/bakugan/00.bin", "baku2_00_FI.gtf") != Path("2D/Bakugan/Artwork"):
            raise AssertionError("bakugan 2D artwork folder")
        if record_subfolder("bakugan_2d", "texture/bakugan/00.bin", "baku3_00_FI.gtf") != Path("2D/Bakugan/Banners"):
            raise AssertionError("bakugan 2D banners folder")
        if record_subfolder("bakugan_3d", "bakugan/00_Dragonoid_FI_2.bin", "00_Dragonoid_P_FI.gtf") != Path("3D/Bakugan/00_Dragonoid"):
            raise AssertionError("bakugan 3D species folder")
        if record_subfolder("bakugan_3d", "bakugan/75_PM_Hydranoid_DA_2.bin", "x.gtf") != Path("3D/Bakugan/75_PM_Hydranoid"):
            raise AssertionError("bakugan 3D PM folder")
        if record_subfolder("characters_3d", "player/18_Hal_G_2.bin", "x.gtf") != Path("3D/Playable_Characters/18_Hal_G"):
            raise AssertionError("character folder")
        if record_subfolder("characters_3d", "player/00_Dan_H_2.bin", "x.gtf") != Path("3D/Playable_Characters/00_Dan"):
            raise AssertionError("character H folder")
        if record_subfolder("character_creator", "player/edit/base.bin", "x") != Path("3D/Character_Creator/Face"):
            raise AssertionError("creator face folder")
        if record_subfolder("character_creator", "player/edit/hair_00.bin", "x") != Path("3D/Character_Creator/Hair"):
            raise AssertionError("creator hair folder")
        if record_subfolder("character_creator", "player/edit/top_00.bin", "x") != Path("3D/Character_Creator/Clothing"):
            raise AssertionError("creator clothing folder")
        if record_subfolder("character_creator", "player/edit/glasses_00.bin", "x") != Path("3D/Character_Creator/Accessories"):
            raise AssertionError("creator accessories folder")
        if record_subfolder("battlefields", "battlefield/00_Standard_2.bin", "x.gtf") != Path("3D/Battlefields/00_Standard"):
            raise AssertionError("battlefield arena folder")
        if record_subfolder("story_3d", "story_bg/park_2.bin", "x.gtf") != Path("3D/Story_Backgrounds/park"):
            raise AssertionError("story site folder")
        if _selected_group_ids("2d", None) != SECTION_GROUPS["2d"]:
            raise AssertionError("mode 2d group selection")
        if _selected_group_ids("all", ["fonts"]) != [g["id"] for g in GROUPS]:
            raise AssertionError("mode all ignores groups")
        if _selected_group_ids("2d", ["fonts", "cards"]) != ["fonts", "cards"]:
            raise AssertionError("group subset selection")
        if _selected_group_ids("3d", ["character_creator"]) != ["character_creator"]:
            raise AssertionError("3d creator selection")
        # custom texture filename validation uses a temp dir
        import tempfile
        with tempfile.TemporaryDirectory(prefix="bakugan-tex-selftest-") as td:
            src = Path(td) / f"{hh}_test.png"
            img.save(src, format="PNG")
            dest, copied, errors = copy_to_custom_textures([src], Path(td) / "out")
            if errors or not (dest / f"{hh}.png").is_file():
                raise AssertionError(f"install copy failed: {errors}")
        if verbose:
            print("selftest: PASS (native fnv=%s)" % (native_fnv() is not None))
        return True
    except Exception as exc:
        if verbose:
            print(f"selftest: FAIL: {exc}")
        return False


# ------------------------------------------------------------------------ GUI
def run_gui(initial_game=None, initial_out=None) -> int:
    for base in (app_root(), Path(__file__).resolve().parent):
        entry = str(base)
        if entry not in sys.path:
            sys.path.insert(0, entry)
    try:
        import gui_app
    except Exception as exc:  # noqa: BLE001
        print(f"Could not load gui_app.py: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    fn = getattr(gui_app, "run_gui", None)
    if not callable(fn):
        print("gui_app.py does not define run_gui().", file=sys.stderr)
        return 1
    result = fn()
    return int(result) if isinstance(result, int) else 0


# ----------------------------------------------------------------------- CLI
def _print_groups():
    print("Groups (use with --groups id1,id2 or --mode all|2d|3d):")
    for g in GROUPS:
        print(f"  {g['id']:<18} [{g['section']}] {g['label']} -> {g['folder']}")
        print(f"  {'':<18} {g['description']}")


def main(argv=None) -> int:
    ensure_streams()
    parser = argparse.ArgumentParser(
        description="Extract Bakugan: Battle Brawlers (PS3) textures with exact RSX hashes.")
    parser.add_argument("--game", type=Path, help="Game folder, PS3_GAME, USRDIR, D00.BIN or EBOOT.elf")
    parser.add_argument("--out", type=Path, help="Output folder (default: extracted_textures)")
    parser.add_argument("--mode", choices=("all", "2d", "3d"), default=None,
                        help="Extraction mode: all, 2d or 3d (default: all)")
    parser.add_argument("--groups", default=None,
                        help="Comma-separated group ids (see --list-groups)")
    parser.add_argument("--filter", default="", help="Only scan D00 paths containing this text")
    parser.add_argument("--flat", action="store_true", help="Save all PNGs in one flat folder")
    parser.add_argument("--list-groups", action="store_true", help="List groups and exit")
    parser.add_argument("--install-png", nargs="+", metavar="PNG",
                        help="Copy edited PNG(s) to mods/custom_textures as <hash>.png and exit")
    parser.add_argument("--custom-textures-dir", action="store_true",
                        help="Print the custom_textures folder and exit")
    parser.add_argument("--selftest", action="store_true", help="Run built-in self-test and exit")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    args = parser.parse_args(argv)

    if args.selftest:
        ok = run_selftest(verbose=True)
        return 0 if ok else 1
    if args.list_groups:
        _print_groups()
        return 0
    if args.custom_textures_dir:
        print(custom_textures_dir())
        return 0
    if args.install_png:
        dest, copied, errors = copy_to_custom_textures(args.install_png)
        for c in copied:
            print(f"Installed: {c}")
        for e in errors:
            print(f"Error: {e}", file=sys.stderr)
        return 1 if errors else 0

    has_cli_action = any((
        args.game is not None, args.out is not None, args.mode is not None,
        args.groups is not None, bool(args.filter), args.flat,
    ))
    if not has_cli_action:
        return run_gui()

    try:
        if args.groups:
            requested = [g.strip().lower() for g in args.groups.split(",") if g.strip()]
            unknown = [g for g in requested if g not in GROUP_BY_ID]
            if unknown:
                print(f"Unknown group id(s): {', '.join(unknown)}. Use --list-groups.",
                      file=sys.stderr)
                return 2
            if args.mode in ("2d", "3d"):
                allowed = set(SECTION_GROUPS[args.mode])
                selected_ids = [g for g in requested if g in allowed]
            else:
                selected_ids = requested
        else:
            mode = args.mode or "all"
            if mode == "all":
                selected_ids = [g["id"] for g in GROUPS]
            else:
                selected_ids = list(SECTION_GROUPS[mode])
        usrdir = resolve_usrdir(args.game)
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if args.game is not None:
        _remember_game_dir(usrdir)
    out = args.out if args.out is not None else Path("extracted_textures")
    try:
        stats = _extract_impl(usrdir, out, selected_ids, filter_text=args.filter,
                              flat=args.flat, progress=None, cancel=None)
    except Exception as exc:  # noqa: BLE001
        print(f"Extraction failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    print(f"Game: {stats['usrdir']}")
    print(f"Written: {stats['written']} textures ({stats['gtfs_found']} GTF records, "
          f"{stats['duplicates']} duplicates skipped, {stats['decode_failed']} decode failed) "
          f"in {stats['elapsed']:.1f}s")
    for g in GROUPS:
        count = stats["group_counts"].get(g["id"])
        if count:
            print(f"  {g['id']}: {count}")
    print(f"Manifest: {stats.get('manifest_path')}")
    for err in stats.get("errors", []):
        print(f"Warning: {err}", file=sys.stderr)
    return 0 if stats["written"] > 0 else 1


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        pass
    raise SystemExit(main())
