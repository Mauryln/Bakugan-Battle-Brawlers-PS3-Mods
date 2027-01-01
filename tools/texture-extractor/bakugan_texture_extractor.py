#!/usr/bin/env python3
"""Bakugan: Battle Brawlers (PS3) texture extractor for the recomp port.

Extracts decodable RSX/GTF textures from the player's own D00.BIN / D00.ARC and
names every PNG with the 16-character RSX content hash that the port looks up in
    %LOCALAPPDATA%\\BakuganRecomp\\mods\\custom_textures\\

Works with both PAL (BLES00758) and NTSC-U (BLUS30356) dumps. No game data is
bundled or derived from any remote source.

Usage:
    python bakugan_texture_extractor.py                 # GUI
    python bakugan_texture_extractor.py --list-categories
    python bakugan_texture_extractor.py --category spani --out my_ui
    python bakugan_texture_extractor.py --category all --out dumped_textures
    python bakugan_texture_extractor.py --install-png edited.png
"""
from __future__ import annotations

import argparse
import ctypes
import os
import queue
import re
import shutil
import struct
import sys
import threading
import time
import zlib
from pathlib import Path

VERSION = "1.0.0"
FNV_OFFSET = 0xCBF29CE484222325
FNV_PRIME = 0x100000001B3
MASK64 = 0xFFFFFFFFFFFFFFFF
GTF_VERSIONS = (0x01040000, 0x02020000, 0x02010000, 0x01060000, 0x02000000)
SKIP_PREFIXES = ("movie/", "sound/", "MoAni/", "talk_script/", "shaders/")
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
    if getattr(sys, "frozen", False):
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
    candidates = [app_root()]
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


# --------------------------------------------------------------------- paths
def _player_ini_path() -> Path | None:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    root = Path(local) / "BakuganRecomp"
    pointer = root / "data_dir.txt"
    if pointer.is_file():
        try:
            line = pointer.read_text(encoding="utf-8").splitlines()[0].strip()
            if line:
                p = Path(line)
                if p.is_dir():
                    root = p
        except (OSError, IndexError):
            pass
    env = os.environ.get("RECOMPLAUNCHER_DATA")
    if env and Path(env).is_dir():
        root = Path(env)
    return root / "player.ini"


def custom_textures_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    root = Path(local) / "BakuganRecomp" if local else Path.home() / ".local" / "share" / "BakuganRecomp"
    pointer = root / "data_dir.txt"
    if pointer.is_file():
        try:
            line = pointer.read_text(encoding="utf-8").splitlines()[0].strip()
            if line and Path(line).is_dir():
                root = Path(line)
        except (OSError, IndexError):
            pass
    env = os.environ.get("RECOMPLAUNCHER_DATA")
    if env and Path(env).is_dir():
        root = Path(env)
    return root / "mods" / "custom_textures"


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


def _as_usrdir(path: Path):
    if path.is_file():
        if path.name.upper() in ("D00.BIN", "D00.ARC"):
            path = path.parent
        elif path.name.lower() == "eboot.elf":
            path = path.parent
        else:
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
        try:
            key = str(Path(p).resolve()).lower()
        except OSError:
            key = str(p).lower()
        if key not in seen:
            seen.add(key)
            candidates.append(Path(p))

    ini_game = _read_player_ini_game_path()
    add(ini_game)
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        for rel in (
            ("BakuganRecomp", "game", "PS3_GAME", "USRDIR"),
            ("Programs", "BakuganRecomp", "game", "PS3_GAME", "USRDIR"),
            ("BakuganRecomp", "game"),
        ):
            add(Path(local).joinpath(*rel))
    for base in (Path.cwd(), app_root(), app_root().parent, Path.cwd().parent):
        add(base / "game" / "PS3_GAME" / "USRDIR")
        add(base / "game")
        add(base / "PS3_GAME" / "USRDIR")
    for lib in _library_dirs():
        game = lib / "bakugan-battle-brawlers-ps3-recomp"
        add(game / "game" / "PS3_GAME" / "USRDIR")
        add(game / "recompdata" / "game" / "PS3_GAME" / "USRDIR")
        add(game / "PS3_GAME" / "USRDIR")
    return candidates


def resolve_usrdir(user_path=None) -> Path:
    if user_path:
        found = _as_usrdir(Path(user_path).expanduser())
        if found:
            return found
        raise SystemExit(
            f"Could not find D00.BIN and D00.ARC in or under: {user_path}\n"
            "Pass the game folder, PS3_GAME/USRDIR, or D00.BIN."
        )
    for cand in candidate_game_dirs():
        found = _as_usrdir(cand)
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
def extract_textures(
    game_dir=None,
    out_dir=None,
    categories=None,
    filter_text: str = "",
    flat: bool = False,
    progress=None,
    cancel=None,
):
    if Image is None:
        raise RuntimeError("Pillow is required. Install it with: pip install pillow")
    usrdir = resolve_usrdir(game_dir)
    d00_bin = usrdir / "D00.BIN"
    d00_arc = usrdir / "D00.ARC"
    out = Path(out_dir or Path("extracted_textures")).expanduser()
    entries = parse_d00_bin(d00_bin)
    cats = None
    if categories:
        if isinstance(categories, str):
            cats = [c.strip().lower() for c in categories.split(",") if c.strip()]
        else:
            cats = [str(c).strip().lower() for c in categories if str(c).strip()]
        if "all" in cats or not cats:
            cats = None
    flt = (filter_text or "").casefold()
    selected = []
    for idx, name, arc_off, sz in entries:
        if sz == 0 or name.startswith(SKIP_PREFIXES):
            continue
        if flt and flt not in name.casefold():
            continue
        if cats and not _category_matches(name, cats):
            continue
        selected.append((idx, name, arc_off, sz))

    out.mkdir(parents=True, exist_ok=True)
    manifest = ["hash\td00_path\tgtf_name\tw\th\tfmt\tbase_fmt\tpng\n"]
    seen = set()
    failed = set()
    stats = {
        "usrdir": str(usrdir), "out_dir": str(out.resolve()),
        "entries_total": len(selected), "entries_scanned": 0,
        "gtfs_found": 0, "unique": 0, "written": 0,
        "duplicates": 0, "decode_failed": 0, "canceled": False,
        "errors": [], "elapsed": 0.0, "cat_counts": {},
    }
    started = time.perf_counter()
    arc_size = d00_arc.stat().st_size

    def report(entry_index, current=""):
        if progress:
            try:
                progress(entry_index, len(selected), stats["written"], current)
            except Exception:
                pass

    with d00_arc.open("rb") as arc:
        for pos, (idx, name, arc_off, sz) in enumerate(selected, 1):
            if cancel is not None and cancel.is_set():
                stats["canceled"] = True
                break
            report(pos - 1, name)
            if arc_off + sz > arc_size:
                continue
            arc.seek(arc_off)
            raw = arc.read(sz)
            if raw.startswith(b"segs"):
                try:
                    raw = decompress_segs(raw)
                except (zlib.error, struct.error):
                    continue
            stats["entries_scanned"] += 1
            try:
                records = list(iter_blob_textures(raw, name))
            except Exception as exc:
                if len(stats["errors"]) < 20:
                    stats["errors"].append(f"{name}: {type(exc).__name__}: {exc}")
                continue
            if not records:
                continue
            cat = entry_category(name)
            for rec in records:
                if cancel is not None and cancel.is_set():
                    stats["canceled"] = True
                    break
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
                    if len(stats["errors"]) < 20:
                        stats["errors"].append(f"{name}: {hh}: {exc}")
                    continue
                if img is None:
                    failed.add(hh)
                    stats["decode_failed"] += 1
                    continue
                stem_src = rec["name"] or Path(name).name
                stem = _safe_stem(stem_src)
                fname = f"{hh}_{stem}_{w}x{h}_fmt{bf:02X}.png"
                sub_dir = out if flat else (out / safe_rel_dir(name))
                try:
                    sub_dir.mkdir(parents=True, exist_ok=True)
                    out_path = sub_dir / fname
                    img.save(out_path, format="PNG", compress_level=3)
                    rel = out_path.relative_to(out).as_posix()
                except Exception as exc:
                    failed.add(hh)
                    stats["decode_failed"] += 1
                    if len(stats["errors"]) < 20:
                        stats["errors"].append(f"{out_path}: {exc}")
                    continue
                seen.add(hh)
                stats["written"] += 1
                stats["unique"] = stats["written"]
                stats["cat_counts"][cat] = stats["cat_counts"].get(cat, 0) + 1
                manifest.append(
                    f"{hh}\t{name}\t{rec['name']}\t{w}\t{h}\t0x{rec['fmt']:02X}"
                    f"\t0x{bf:02X}\t{rel}\n"
                )
            if stats["canceled"]:
                break
            report(pos, name)
    stats["elapsed"] = time.perf_counter() - started
    manifest_path = out / "manifest.tsv"
    try:
        manifest_path.write_text("".join(manifest), encoding="utf-8", newline="\n")
        stats["manifest_path"] = str(manifest_path.resolve())
    except OSError as exc:
        stats["manifest_path"] = ""
        stats["errors"].append(f"manifest.tsv: {exc}")
    return stats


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
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except ImportError as exc:
        print(f"Tkinter is not available: {exc}")
        return 1
    root = tk.Tk()
    root.title(f"Bakugan Texture Extractor {VERSION}")
    root.geometry("860x680")
    root.minsize(760, 600)
    try:
        ico = asset_path("assets/icon.ico")
        if ico.is_file():
            root.iconbitmap(default=str(ico))
    except Exception:
        pass

    game_var = tk.StringVar()
    out_var = tk.StringVar()
    filter_var = tk.StringVar()
    flat_var = tk.BooleanVar(value=False)
    all_var = tk.BooleanVar(value=True)
    status_var = tk.StringVar(value="Ready.")
    cat_vars = {}
    cat_boxes = {}
    queue_msgs = queue.Queue()
    cancel_event = threading.Event()
    worker = {"thread": None}

    top = ttk.Frame(root, padding=10)
    top.pack(fill="x")
    ttk.Label(top, text="Game folder (D00.BIN + D00.ARC):").grid(row=0, column=0, sticky="w")
    ttk.Entry(top, textvariable=game_var).grid(row=0, column=1, sticky="ew", padx=6)
    ttk.Button(top, text="Browse...", command=lambda: browse_dir(game_var, "Select game folder")).grid(row=0, column=2)
    ttk.Label(top, text="Output folder:").grid(row=1, column=0, sticky="w", pady=(6, 0))
    ttk.Entry(top, textvariable=out_var).grid(row=1, column=1, sticky="ew", padx=6, pady=(6, 0))
    ttk.Button(top, text="Browse...", command=lambda: browse_dir(out_var, "Select output folder")).grid(row=1, column=2, pady=(6, 0))
    top.columnconfigure(1, weight=1)

    cat_frame = ttk.LabelFrame(root, text="Categories", padding=8)
    cat_frame.pack(fill="x", padx=10, pady=(4, 6))
    ttk.Checkbutton(cat_frame, text="All categories (extract everything)", variable=all_var,
                    command=lambda: toggle_all()).grid(row=0, column=0, columnspan=2, sticky="w")
    row = 1
    for key, (label, _matcher) in list(CATEGORIES.items()) + [("other", ("Other", None))]:
        var = tk.BooleanVar(value=False)
        cat_vars[key] = var
        cb = ttk.Checkbutton(cat_frame, text=label, variable=var)
        cb.grid(row=row, column=0, sticky="w", padx=(18, 20))
        cat_boxes[key] = cb
        row += 1
    filter_row = ttk.Frame(cat_frame)
    filter_row.grid(row=row, column=0, sticky="ew", pady=(6, 0))
    ttk.Label(filter_row, text="Optional path filter:").pack(side="left")
    ttk.Entry(filter_row, textvariable=filter_var, width=34).pack(side="left", padx=6)
    ttk.Label(filter_row, text="e.g. spani/shop, bakugan/00, card/").pack(side="left")
    cat_frame.columnconfigure(0, weight=1)

    opts = ttk.Frame(root, padding=(10, 0))
    opts.pack(fill="x")
    ttk.Checkbutton(opts, text="Save all PNGs in one flat folder", variable=flat_var).pack(side="left")
    ttk.Label(opts, text="").pack(side="left", expand=True)

    actions = ttk.Frame(root, padding=10)
    actions.pack(fill="x")
    extract_btn = ttk.Button(actions, text="Extract textures", command=lambda: start_extract())
    extract_btn.pack(side="left")
    stop_btn = ttk.Button(actions, text="Stop", command=lambda: stop_extract(), state="disabled")
    stop_btn.pack(side="left", padx=6)
    ttk.Button(actions, text="Open output folder", command=lambda: open_output()).pack(side="left", padx=(18, 6))
    ttk.Button(actions, text="Install PNG(s) to custom_textures...", command=lambda: install_pngs()).pack(side="left", padx=6)
    ttk.Button(actions, text="Open custom_textures", command=lambda: open_custom()).pack(side="left", padx=6)

    progress = ttk.Progressbar(root, mode="determinate", maximum=100)
    progress.pack(fill="x", padx=10, pady=(0, 4))
    ttk.Label(root, textvariable=status_var, padding=(10, 0)).pack(fill="x")
    log_frame = ttk.Frame(root, padding=10)
    log_frame.pack(fill="both", expand=True)
    log_box = tk.Text(log_frame, height=12, wrap="word", state="disabled")
    scroll = ttk.Scrollbar(log_frame, command=log_box.yview)
    log_box.configure(yscrollcommand=scroll.set)
    log_box.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")

    def log(line: str):
        log_box.configure(state="normal")
        log_box.insert("end", line + "\n")
        log_box.see("end")
        log_box.configure(state="disabled")

    def toggle_all():
        if all_var.get():
            for var, cb in zip(cat_vars.values(), cat_boxes.values()):
                var.set(False)
                cb.configure(state="disabled")
        else:
            for cb in cat_boxes.values():
                cb.configure(state="normal")

    def browse_dir(var, title):
        start = var.get().strip() or str(Path.home())
        chosen = filedialog.askdirectory(initialdir=start, title=title)
        if chosen:
            var.set(chosen)

    def selected_categories():
        if all_var.get():
            return None
        chosen = [k for k, v in cat_vars.items() if v.get()]
        if not chosen:
            messagebox.showwarning("Categories", "Select at least one category or All categories.")
            return False
        return chosen

    def start_extract():
        if worker["thread"] and worker["thread"].is_alive():
            return
        cats = selected_categories()
        if cats is False:
            return
        if not game_var.get().strip():
            messagebox.showerror("Game folder", "Choose the game folder containing D00.BIN and D00.ARC.")
            return
        if not out_var.get().strip():
            messagebox.showerror("Output folder", "Choose an output folder.")
            return
        cancel_event.clear()
        extract_btn.configure(state="disabled")
        stop_btn.configure(state="normal")
        progress.configure(value=0)
        status_var.set("Scanning...")
        log_box.configure(state="normal")
        log_box.delete("1.0", "end")
        log_box.configure(state="disabled")
        game = game_var.get().strip()
        out = out_var.get().strip()
        flt = filter_var.get().strip()
        flat = bool(flat_var.get())

        def cb(done, total, written, current):
            queue_msgs.put(("progress", done, total, written, current))

        def work():
            try:
                st = extract_textures(game, out, cats, flt, flat, cb, cancel_event)
                queue_msgs.put(("done", st))
            except BaseException as exc:
                queue_msgs.put(("error", f"{type(exc).__name__}: {exc}"))

        t = threading.Thread(target=work, daemon=True)
        worker["thread"] = t
        t.start()
        root.after(80, poll)

    def stop_extract():
        cancel_event.set()
        status_var.set("Stopping...")

    def poll():
        try:
            while True:
                msg = queue_msgs.get_nowait()
                kind = msg[0]
                if kind == "progress":
                    _, done, total, written, current = msg
                    if total:
                        progress.configure(value=(done / total) * 100.0)
                    status_var.set(f"{done}/{total} D00 entries | {written} unique PNG(s) | {Path(current).name}")
                elif kind == "done":
                    st = msg[1]
                    extract_btn.configure(state="normal")
                    stop_btn.configure(state="disabled")
                    progress.configure(value=100 if not st.get("canceled") else progress["value"])
                    if st.get("canceled"):
                        status_var.set(f"Stopped. {st['written']} PNG(s) written.")
                    else:
                        status_var.set(f"Done: {st['written']} unique PNG(s) in {st['elapsed']:.1f}s.")
                    log(f"Written: {st['written']}  GTF records: {st['gtfs_found']}  "
                        f"duplicates skipped: {st['duplicates']}  decode failed: {st['decode_failed']}  "
                        f"time: {st['elapsed']:.1f}s")
                    for cat, n in sorted(st.get("cat_counts", {}).items()):
                        log(f"  {cat}: {n}")
                    log(f"Manifest: {st.get('manifest_path')}")
                    for err in st.get("errors", []):
                        log(f"  warning: {err}")
                    if st["written"]:
                        log(f"\nEdit a PNG, then press 'Install PNG(s) to custom_textures...' "
                            f"or keep its 16-character hash prefix and copy it flat to:\n  {custom_textures_dir()}")
                        log("Close the game before copying files to custom_textures.")
                    return
                elif kind == "error":
                    extract_btn.configure(state="normal")
                    stop_btn.configure(state="disabled")
                    status_var.set("Failed.")
                    log(f"ERROR: {msg[1]}")
                    messagebox.showerror("Extraction failed", msg[1])
                    return
        except queue.Empty:
            pass
        if worker["thread"] and worker["thread"].is_alive() or not queue_msgs.empty():
            root.after(80, poll)

    def open_output():
        out = Path(out_var.get().strip() or default_output_dir()).expanduser()
        try:
            out.mkdir(parents=True, exist_ok=True)
            os.startfile(str(out))
        except OSError as exc:
            messagebox.showerror("Open folder", str(exc))

    def open_custom():
        try:
            d = custom_textures_dir()
            d.mkdir(parents=True, exist_ok=True)
            os.startfile(str(d))
        except OSError as exc:
            messagebox.showerror("Open folder", str(exc))

    def install_pngs():
        files = filedialog.askopenfilenames(
            title="Select edited PNG(s) with the texture hash as filename prefix",
            filetypes=[("PNG", "*.png"), ("All files", "*.*")],
        )
        if not files:
            return
        dest = custom_textures_dir()
        exists = [Path(p).name[:16].lower() + ".png" for p in files
                  if (dest / (Path(p).name[:16].lower() + ".png")).exists()]
        if exists and not messagebox.askyesno(
                "Overwrite", f"{len(exists)} destination file(s) already exist in custom_textures.\nOverwrite?"):
            return
        dest, copied, errors = copy_to_custom_textures(files)
        for c in copied:
            log(f"Installed: {c}")
        for e in errors:
            log(f"Install error: {e}")
            messagebox.showwarning("Install PNG", e)
        if copied:
            status_var.set(f"Installed {len(copied)} PNG(s) to {dest}")

    initial = initial_game or ""
    if not initial:
        for cand in candidate_game_dirs():
            found = _as_usrdir(cand)
            if found:
                initial = str(found)
                break
    game_var.set(initial)
    out_var.set(str(initial_out or default_output_dir()))
    toggle_all()
    log(f"Bakugan Texture Extractor {VERSION}")
    log("Select categories and press Extract. PNGs are named <16-hex-hash>_<name>_<WxH>_fmt<XX>.png.")
    log("Custom textures live in: " + str(custom_textures_dir()))
    root.protocol("WM_DELETE_WINDOW", lambda: (cancel_event.set(), root.destroy()))
    root.mainloop()
    return 0


# ----------------------------------------------------------------------- CLI
def _print_categories():
    print("Categories (use with --category name[,name...] or all):")
    print("  all        All categories")
    for key, (label, _m) in CATEGORIES.items():
        print(f"  {key:<10} {label}")
    print("  other      Everything not listed above")


def main(argv=None) -> int:
    ensure_streams()
    parser = argparse.ArgumentParser(
        description="Extract Bakugan: Battle Brawlers (PS3) textures with exact RSX hashes.")
    parser.add_argument("--game", type=Path, help="Game folder, USRDIR folder, or D00.BIN")
    parser.add_argument("--out", type=Path, help="Output folder (default: extracted_textures for CLI)")
    parser.add_argument("--category", "--categories", dest="category", default=None,
                        help="Category name(s) comma-separated: all, spani, bakugan, card, "
                             "battlefield, player, story, font, effect, other")
    parser.add_argument("--filter", default="", help="Only scan D00 paths containing this text")
    parser.add_argument("--flat", action="store_true", help="Save all PNGs in one flat folder")
    parser.add_argument("--list-categories", action="store_true", help="List categories and exit")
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
    if args.list_categories:
        _print_categories()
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
        args.game is not None, args.out is not None, args.category is not None,
        bool(args.filter), args.flat,
    ))
    if not has_cli_action:
        return run_gui()
    out = args.out if args.out is not None else Path("extracted_textures")
    try:
        stats = extract_textures(args.game, out, args.category, args.filter, args.flat,
                                 progress=None, cancel=None)
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(f"Game: {stats['usrdir']}")
    print(f"Written: {stats['written']} unique textures ({stats['gtfs_found']} GTF records, "
          f"{stats['duplicates']} duplicates skipped, {stats['decode_failed']} decode failed) "
          f"in {stats['elapsed']:.1f}s")
    for cat, n in sorted(stats.get("cat_counts", {}).items()):
        print(f"  {cat}: {n}")
    print(f"Manifest: {stats.get('manifest_path')}")
    for err in stats.get("errors", []):
        print(f"Warning: {err}", file=sys.stderr)
    return 0 if stats["written"] > 0 else 1


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        pass
    raise SystemExit(main())
