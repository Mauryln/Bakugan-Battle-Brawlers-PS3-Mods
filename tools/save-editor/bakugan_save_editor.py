#!/usr/bin/env python3
"""Bakugan: Battle Brawlers save editor (PS3 PLAYER.BIN).

Unofficial, standalone tool. It only reads and writes the player's own
PLAYER.BIN; it ships no game code, no game data and no disc image.

Layout (big-endian, magic "BKN\\0"), verified against saves written by the
Bakugan PS3 recomp (BLES00758 / BLUS30356):

  0x00C4  utf-16-be  profile name (read only)
  0x27DC  188 bytes  card collection: 0/1 per card (6 groups, 36/32/31/25/28/36)
  0x2AAC  u32        total accumulated BP
  0x2AB0  u32        current BP
  0x02FF  20 bytes x 471 slots  Bakugan inventory:
            +0   species id (u8)
            +4   attribute (u8, 0=Pyrus 1=Aquos 2=Subterra 3=Haos 4=Darkus 5=Ventus)
            +5   G-power (u16 BE)
            +8   5 stats (u8 each, 10..50)
            +13  level/flag (u8)

The body has no checksum: saves with identical bodies differ only in the header
stamp (0x07/0x14), so editing does not invalidate the save. A backup is written
before every change and the file is replaced atomically.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "Bakugan Save Editor"
APP_VERSION = "1.1"
GAME_SLUG = "bakugan-battle-brawlers-ps3-recomp"
HOME_DIR_NAME = "BakuganSaveEditor"

MAGIC = b"BKN\x00"
NAME_OFFSET = 0xC4
TOTAL_OFFSET = 0x2AAC
BP_OFFSET = 0x2AB0
BKN_BASE = 0x2FF
BKN_STRIDE = 0x14
BKN_SLOTS = 471
CARD_OFFSET = 0x27DC
CARD_COUNT = 188
CARD_GROUPS = (36, 32, 31, 25, 28, 36)
MIN_SIZE = 0x2AB8
MAX_BP = 99_999_999
MAX_G = 9_999
MIN_STAT = 10
MAX_STAT = 50
BACKUPS_KEPT = 10

ATTRS = ("Pyrus", "Aquos", "Subterra", "Haos", "Darkus", "Ventus")

# Species sold by the store (store table, 38 slots), plus the story species and
# the mod's Naga entry. 241 (species, attribute) combinations in total.
STORE_SPECIES = (
    0, 1, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 25, 26, 27, 28, 29, 30,
    39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 52, 56, 58, 60, 61,
    64, 65,
)

# BakuganParam table from EBOOT.elf (VA 0x5FAC70, 24 bytes/species):
#   (G-power, stat1..stat5, avail[6])
PARAMS = {
    0: (340, 20, 20, 40, 10, 40, 1, 0, 0, 0, 0, 0),
    1: (450, 40, 30, 50, 10, 40, 1, 0, 0, 0, 0, 0),
    2: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    3: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    4: (340, 10, 40, 40, 10, 30, 0, 0, 0, 1, 0, 0),
    5: (450, 40, 40, 50, 10, 30, 0, 0, 0, 1, 0, 0),
    6: (400, 40, 20, 30, 30, 20, 0, 1, 0, 0, 0, 0),
    7: (400, 40, 20, 30, 30, 40, 0, 1, 0, 0, 0, 0),
    8: (400, 40, 20, 30, 30, 40, 0, 1, 0, 0, 0, 0),
    9: (380, 40, 40, 40, 10, 10, 0, 0, 1, 0, 0, 0),
    10: (450, 50, 50, 40, 10, 10, 0, 0, 1, 0, 0, 0),
    11: (360, 20, 20, 20, 40, 40, 0, 0, 0, 0, 0, 1),
    12: (450, 20, 40, 20, 40, 50, 0, 0, 0, 0, 0, 1),
    13: (400, 40, 40, 20, 30, 10, 0, 0, 0, 0, 1, 0),
    14: (450, 50, 30, 30, 50, 10, 0, 0, 0, 0, 1, 0),
    15: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    16: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    17: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    18: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    19: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    20: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    21: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    22: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    23: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    24: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    25: (290, 10, 40, 20, 50, 30, 0, 1, 1, 1, 1, 1),
    26: (370, 40, 30, 40, 20, 10, 0, 0, 1, 0, 0, 0),
    27: (370, 30, 20, 20, 40, 20, 0, 1, 0, 0, 0, 0),
    28: (370, 30, 40, 30, 30, 20, 1, 0, 0, 0, 0, 0),
    29: (370, 30, 20, 30, 30, 30, 0, 0, 0, 1, 0, 0),
    30: (370, 20, 20, 20, 40, 40, 0, 0, 0, 0, 0, 1),
    31: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    32: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    33: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    34: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    35: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    36: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    37: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    38: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    39: (170, 10, 40, 20, 40, 20, 1, 1, 1, 1, 1, 1),
    40: (200, 40, 20, 30, 20, 20, 1, 1, 1, 1, 1, 1),
    41: (180, 20, 40, 20, 30, 10, 1, 1, 1, 1, 1, 1),
    42: (150, 20, 30, 30, 20, 40, 1, 1, 1, 1, 1, 1),
    43: (260, 50, 10, 20, 30, 40, 1, 1, 1, 1, 1, 1),
    44: (210, 20, 40, 30, 20, 20, 1, 1, 1, 1, 1, 1),
    45: (230, 20, 20, 40, 20, 30, 1, 1, 1, 1, 1, 1),
    46: (320, 10, 30, 40, 50, 20, 1, 1, 1, 1, 1, 1),
    47: (240, 10, 50, 40, 20, 10, 1, 1, 1, 1, 1, 1),
    48: (270, 40, 30, 30, 30, 20, 1, 1, 1, 1, 1, 1),
    49: (280, 30, 30, 40, 20, 30, 1, 1, 1, 1, 1, 1),
    50: (270, 40, 40, 20, 40, 20, 1, 1, 1, 1, 1, 0),
    51: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    52: (250, 20, 40, 10, 30, 40, 1, 1, 1, 0, 1, 1),
    53: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    54: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    55: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    56: (230, 40, 30, 30, 10, 30, 0, 0, 1, 1, 0, 1),
    57: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    58: (250, 10, 20, 20, 40, 40, 1, 0, 0, 1, 0, 1),
    59: (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    60: (250, 40, 20, 40, 20, 20, 1, 1, 0, 0, 1, 0),
    61: (300, 20, 20, 20, 40, 50, 1, 0, 0, 1, 0, 1),
    62: (340, 30, 20, 20, 30, 30, 1, 1, 1, 1, 1, 1),
    63: (470, 40, 30, 30, 30, 30, 1, 1, 1, 1, 1, 1),
    64: (340, 20, 50, 50, 10, 20, 0, 0, 0, 0, 1, 0),
    65: (470, 30, 50, 50, 20, 30, 0, 0, 0, 0, 1, 0),
    # Naga (mod, BakuganParam VA 0x5FB2A0), Darkus only.
    66: (470, 40, 40, 40, 30, 40, 0, 0, 0, 0, 1, 0),
}


def target_combos() -> frozenset[tuple[int, int]]:
    combos = {(sp, attr) for sp in STORE_SPECIES for attr in range(6)}
    combos |= {(62, attr) for attr in range(6)}
    combos |= {(63, attr) for attr in range(6)}
    combos.add((66, 4))
    return frozenset(combos)


TARGET_COMBOS = target_combos()
TARGET_SPECIES = tuple(sorted({sp for sp, _ in TARGET_COMBOS}))


class SaveError(Exception):
    pass


# ------------------------------------------------------------------- file access
def read_bytes(path: Path) -> bytes:
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise SaveError(f"Cannot read {path}:\n{exc}") from exc
    if len(data) < MIN_SIZE:
        raise SaveError(f"File too small ({len(data)} bytes): {path}")
    if data[:4] != MAGIC:
        raise SaveError(f"No BKN signature in {path}.\nIs this a Bakugan PLAYER.BIN?")
    return data


def u32(data: bytes, offset: int) -> int:
    return struct.unpack_from(">I", data, offset)[0]


def profile_name(data: bytes) -> str:
    chunk = data[NAME_OFFSET:NAME_OFFSET + 64]
    end = 0
    while end + 1 < len(chunk) and chunk[end:end + 2] != b"\x00\x00":
        end += 2
    try:
        return chunk[:end].decode("utf-16-be").strip() or "(unnamed)"
    except UnicodeDecodeError:
        return "(unnamed)"


def backup(path: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.name}.bak-{stamp}")
    n = 1
    while target.exists():
        target = path.with_name(f"{path.name}.bak-{stamp}-{n}")
        n += 1
    shutil.copy2(path, target)
    prune_backups(path)
    return target


def prune_backups(path: Path, keep: int = BACKUPS_KEPT) -> None:
    backups = sorted(path.parent.glob(f"{path.name}.bak-*"), key=lambda p: p.stat().st_mtime)
    for stale in backups[:-keep] if len(backups) > keep else []:
        try:
            stale.unlink()
        except OSError:
            pass


def write_save(path: Path, data: bytes) -> Path:
    path = Path(path)
    original = read_bytes(path)
    if len(data) != len(original):
        raise SaveError("The save size would change; aborted for safety.")
    if data[:4] != MAGIC:
        raise SaveError("The BKN signature is gone; aborted.")
    backup_path = backup(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise SaveError(f"Could not write {path}:\n{exc}\nBackup: {backup_path}") from exc
    if read_bytes(path) != data:
        raise SaveError(f"Verification failed after writing. Backup: {backup_path}")
    return backup_path


# -------------------------------------------------------------- save discovery
@dataclass(frozen=True)
class SaveInfo:
    path: Path
    profile: str
    slot: str
    mtime: float
    size: int
    bp: int
    source: str

    @property
    def label(self) -> str:
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.mtime))
        return f"{self.profile}  |  {self.slot}  |  {stamp}  |  {self.source}"


def describe(path: Path, source: str) -> SaveInfo | None:
    try:
        stat = path.stat()
        data = read_bytes(path)
    except (OSError, SaveError):
        return None
    return SaveInfo(
        path=path,
        profile=profile_name(data),
        slot=path.parent.name,
        mtime=stat.st_mtime,
        size=stat.st_size,
        bp=u32(data, BP_OFFSET),
        source=source,
    )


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


def library_dirs():
    override = os.environ.get("RECOMP_LIBRARY")
    if override:
        yield Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        config = Path(appdata) / "com.recomplauncher.app" / "library.json"
        if config.is_file():
            try:
                found: list[str] = []
                _walk_library_dirs(json.loads(config.read_text(encoding="utf-8")), found)
                for value in found:
                    yield Path(value)
            except (OSError, ValueError):
                pass
    for base in (Path.home(), Path.home() / "Documents", Path.home() / "Games"):
        yield base / "Recomp Library"
    if os.name == "nt":
        for letter in "CDEFGHIJ":
            yield Path(f"{letter}:\\Recomp Library")
    else:
        yield Path.home() / "Recomp Library"


def _is_save_bin(path: Path) -> bool:
    return path.name.upper() == "PLAYER.BIN"


def _scan(base: Path, max_depth: int, source: str, out: list[SaveInfo], budget: list[int]) -> None:
    stack = [(base, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > max_depth or budget[0] <= 0:
            continue
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    budget[0] -= 1
                    if budget[0] <= 0:
                        return
                    try:
                        if entry.is_file():
                            if _is_save_bin(Path(entry.path)):
                                info = describe(Path(entry.path), source)
                                if info:
                                    out.append(info)
                        elif entry.is_dir() and not entry.name.startswith((".", "cache", "shader")):
                            if entry.name.lower() in {"game", "payload", "mods", "trophies"}:
                                continue
                            stack.append((Path(entry.path), depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_path(relative: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative


def ensure_streams() -> None:
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def find_saves(extra: Path | None = None) -> list[SaveInfo]:
    found: dict[str, SaveInfo] = {}

    def add_many(infos):
        for info in infos:
            found.setdefault(str(info.path).lower(), info)

    local = os.environ.get("LOCALAPPDATA")
    if local:
        base = Path(local) / "BakuganRecomp"
        for pattern in ("dev_hdd0/home/*/savedata/*/PLAYER.BIN",
                        "dev_hdd0/home/*/savedata/PLAYER.BIN"):
            add_many(filter(None, (describe(p, "GitHub install") for p in base.glob(pattern))))
    if os.name != "nt":
        base = Path.home() / ".local" / "share" / "BakuganRecomp"
        for pattern in ("dev_hdd0/home/*/savedata/*/PLAYER.BIN",
                        "dev_hdd0/home/*/savedata/PLAYER.BIN"):
            add_many(filter(None, (describe(p, "Linux data") for p in base.glob(pattern))))

    seen_libs = set()
    for lib in library_dirs():
        key = str(lib).lower()
        if key in seen_libs or not lib.is_dir():
            continue
        seen_libs.add(key)
        game = lib / GAME_SLUG
        candidates = [
            game / "recompdata" / "dev_hdd0",
            game / "dev_hdd0",
            game,
        ]
        infos: list[SaveInfo] = []
        for base in candidates:
            if not base.is_dir():
                continue
            for pattern in ("home/*/savedata/*/PLAYER.BIN", "home/*/savedata/PLAYER.BIN"):
                infos.extend(filter(None, (
                    describe(p, "Recomp Store") for p in base.glob(pattern))))
        add_many(infos)

    portable = app_root()
    portable_infos: list[SaveInfo] = []
    _scan(portable, 4, "Portable", portable_infos, [4000])
    add_many(portable_infos)

    if extra is not None:
        path = Path(extra).expanduser()
        if path.is_file():
            info = describe(path, "Manual")
            if info:
                add_many([info])
        elif path.is_dir():
            manual: list[SaveInfo] = []
            _scan(path, 6, "Manual", manual, [20000])
            add_many(manual)

    return sorted(found.values(), key=lambda info: info.mtime, reverse=True)


def detect_save(extra: Path | None = None) -> SaveInfo | None:
    saves = find_saves(extra)
    return saves[0] if saves else None


# ---------------------------------------------------------------- save payload
def game_running() -> bool:
    global _PROC_CACHE
    now = time.monotonic()
    if now - _PROC_CACHE[0] < 2.0:
        return _PROC_CACHE[1]
    running = _detect_game_process()
    _PROC_CACHE = (now, running)
    return running


_PROC_CACHE: tuple[float, bool] = (0.0, False)


def _is_game_process_name(name: str) -> bool:
    flat = name.lower().replace(" ", "").replace("_", "").replace("-", "")
    if flat.startswith("bakugansaveeditor"):
        return False
    return "bakugan" in flat


def _detect_game_process() -> bool:
    def matches(name: str) -> bool:
        return _is_game_process_name(name)

    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            out = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=10, creationflags=flags,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        for line in out.splitlines():
            if line.startswith('"'):
                if matches(line.split('","')[0].strip('"')):
                    return True
        return False

    proc = Path("/proc")
    if proc.is_dir():
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                cmd = (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace")
            except OSError:
                continue
            if any(matches(part) for part in cmd.split()):
                return True
    return False


def bakugan_records(data: bytes) -> list[dict]:
    out: list[dict] = []
    for slot in range(BKN_SLOTS):
        off = BKN_BASE + slot * BKN_STRIDE
        rec = data[off:off + BKN_STRIDE]
        if len(rec) < BKN_STRIDE or not any(rec):
            continue
        out.append({
            "slot": slot,
            "sp": rec[0],
            "attr": rec[4],
            "g": struct.unpack_from(">H", rec, 5)[0],
            "stats": tuple(rec[8:13]),
            "level": rec[13],
        })
    return out


def owned_combos(data: bytes) -> set[tuple[int, int]]:
    return {(rec["sp"], rec["attr"]) for rec in bakugan_records(data)}


def missing_combos(data: bytes) -> list[tuple[int, int]]:
    return sorted(TARGET_COMBOS - owned_combos(data),
                  key=lambda combo: (combo[0] == 0, combo[0], combo[1]))


def free_slots(data: bytes) -> list[int]:
    free = []
    for slot in range(BKN_SLOTS):
        off = BKN_BASE + slot * BKN_STRIDE
        if not any(data[off:off + BKN_STRIDE]):
            free.append(slot)
    return free


def add_bakugan(data: bytearray, combos: list[tuple[int, int]]) -> int:
    free = free_slots(data)
    if len(combos) > len(free):
        raise SaveError(f"Not enough free slots ({len(free)} free, {len(combos)} needed).")
    for slot, (sp, attr) in zip(free, combos):
        params = PARAMS.get(sp)
        if params is None:
            raise SaveError(f"Unknown species {sp}.")
        rec = bytearray(BKN_STRIDE)
        rec[0] = sp
        rec[4] = attr
        struct.pack_into(">H", rec, 5, params[0])
        rec[8:13] = bytes(params[1:6])
        rec[13] = 1
        off = BKN_BASE + slot * BKN_STRIDE
        data[off:off + BKN_STRIDE] = rec
    return len(combos)


def set_stats(data: bytearray, slots: list[int], value: int) -> int:
    if not MIN_STAT <= value <= MAX_STAT:
        raise SaveError(f"Stat out of range: {MIN_STAT}..{MAX_STAT}")
    changed = 0
    for slot in slots:
        off = BKN_BASE + slot * BKN_STRIDE
        if not any(data[off:off + BKN_STRIDE]):
            continue
        data[off + 8:off + 13] = bytes([value] * 5)
        changed += 1
    return changed


def set_g(data: bytearray, slots: list[int], value: int) -> int:
    if not 1 <= value <= MAX_G:
        raise SaveError(f"G out of range: 1..{MAX_G}")
    changed = 0
    for slot in slots:
        off = BKN_BASE + slot * BKN_STRIDE
        if not any(data[off:off + BKN_STRIDE]):
            continue
        struct.pack_into(">H", data, off + 5, value)
        changed += 1
    return changed


def restore_g(data: bytearray, slots: list[int]) -> int:
    changed = 0
    for slot in slots:
        off = BKN_BASE + slot * BKN_STRIDE
        rec = data[off:off + BKN_STRIDE]
        if not any(rec):
            continue
        params = PARAMS.get(rec[0])
        if not params or not params[0]:
            continue
        struct.pack_into(">H", data, off + 5, params[0])
        changed += 1
    return changed


def card_owned(data: bytes) -> int:
    return sum(1 for byte in data[CARD_OFFSET:CARD_OFFSET + CARD_COUNT] if byte)


def card_groups(data: bytes) -> list[int]:
    counts = []
    offset = CARD_OFFSET
    for size in CARD_GROUPS:
        counts.append(sum(1 for byte in data[offset:offset + size] if byte))
        offset += size
    return counts


def unlock_cards(data: bytearray) -> int:
    data[CARD_OFFSET:CARD_OFFSET + CARD_COUNT] = b"\x01" * CARD_COUNT
    return CARD_COUNT


# ----------------------------------------------------------------- app storage
def app_dir() -> Path:
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        base = Path(os.environ["LOCALAPPDATA"]) / HOME_DIR_NAME
    else:
        base = Path.home() / ".local" / "share" / HOME_DIR_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def settings_path() -> Path:
    return app_dir() / "settings.json"


def load_settings() -> dict:
    try:
        return json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def store_settings(values: dict) -> None:
    try:
        settings_path().write_text(json.dumps(values, indent=2), encoding="utf-8")
    except OSError:
        pass


def snapshot_path(save: Path) -> Path:
    folder = app_dir() / "snapshots"
    folder.mkdir(parents=True, exist_ok=True)
    tag = save.parent.name
    return folder / f"{tag}__{save.name}.snapshot"


# ------------------------------------------------------------------------- GUI
P = {
    "bg": "#0F131A",
    "surface": "#161C26",
    "surface2": "#1D2531",
    "surface3": "#273141",
    "border": "#2A3444",
    "text": "#E8EDF6",
    "muted": "#8C97AB",
    "accent": "#F5A623",
    "accent_hover": "#FFB53C",
    "accent_press": "#D98E16",
    "on_accent": "#1A1206",
    "danger": "#E5484D",
    "ok": "#3DD68C",
}


def enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def apply_dark_title_bar(root) -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        enabled = ctypes.c_int(1)
        for attribute in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(enabled),
                    ctypes.sizeof(enabled)) == 0:
                break
    except Exception:
        pass


class ToggleSwitch:
    def __init__(self, master, tk, variable, background: str):
        self.tk = tk
        self.var = variable
        self.background = background
        self.width = 38
        self.height = 20
        self.canvas = self.tk.Canvas(master, width=self.width, height=self.height,
                                     bg=background, highlightthickness=0, bd=0,
                                     cursor="hand2")
        self.canvas.bind("<Button-1>", self.toggle)
        variable.trace_add("write", lambda *_: self.draw())
        self.draw()

    def pack(self, **kwargs):
        self.canvas.pack(**kwargs)
        return self

    def toggle(self, _event=None) -> None:
        self.var.set(not bool(self.var.get()))

    def draw(self) -> None:
        on = bool(self.var.get())
        track = P["accent"] if on else P["surface3"]
        knob = P["on_accent"] if on else P["text"]
        self.canvas.delete("all")
        radius = self.height / 2
        self.canvas.create_oval(0, 0, self.height, self.height, fill=track, outline="")
        self.canvas.create_oval(self.width - self.height, 0, self.width, self.height,
                                fill=track, outline="")
        self.canvas.create_rectangle(radius, 0, self.width - radius, self.height,
                                     fill=track, outline="")
        left = self.width - self.height + 2 if on else 2
        self.canvas.create_oval(left, 2, left + self.height - 4, self.height - 2,
                                fill=knob, outline="")


class EditorGUI:
    def __init__(self, root, initial: Path | None):
        import tkinter as tk
        from tkinter import font as tkfont
        from tkinter import ttk

        self.tk = tk
        self.ttk = ttk
        self.root = root
        self.root.withdraw()
        self.settings = load_settings()
        self.saves: list[SaveInfo] = []
        self.info: SaveInfo | None = None
        self.data: bytes = b""
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96.0)

        families = set(tkfont.families(root))
        ui = next((f for f in ("Segoe UI Variable Display", "Segoe UI", "Noto Sans", "DejaVu Sans")
                   if f in families), "TkDefaultFont")
        mono = next((f for f in ("Cascadia Mono", "Consolas", "DejaVu Sans Mono")
                     if f in families), "TkFixedFont")
        self.f_ui = ui
        self.f_mono = mono
        self.font_title = (ui, 18, "bold")
        self.font_metric = (ui, 24, "bold")
        self.font_body = (ui, 10)
        self.font_body_bold = (ui, 10, "bold")
        self.font_small = (ui, 9)
        self.font_mono = (mono, 9)

        self._init_style()
        self._build(initial)
        self._bind()
        self.scan(initial)
        self.root.deiconify()
        apply_dark_title_bar(root)
        self.root.focus_set()

    # -- styling ---------------------------------------------------------------
    def px(self, value: int) -> int:
        return max(1, int(round(value * self.scale)))

    def _init_style(self) -> None:
        from tkinter import ttk
        style = ttk.Style(self.root)
        style.theme_use("clam")
        body = self.font_body
        style.configure(".", background=P["bg"], foreground=P["text"], font=body,
                        bordercolor=P["border"], focuscolor=P["accent"],
                        troughcolor=P["surface2"], selectbackground=P["surface3"],
                        selectforeground=P["text"])
        style.configure("TFrame", background=P["bg"])
        style.configure("Surface.TFrame", background=P["surface"])
        style.configure("Rail.TFrame", background=P["surface"])
        style.configure("TLabel", background=P["bg"], foreground=P["text"])
        style.configure("Surface.TLabel", background=P["surface"], foreground=P["text"])
        style.configure("Muted.TLabel", background=P["bg"], foreground=P["muted"],
                        font=self.font_small)
        style.configure("SurfaceMuted.TLabel", background=P["surface"], foreground=P["muted"],
                        font=self.font_small)
        style.configure("Title.TLabel", background=P["surface"], foreground=P["text"],
                        font=self.font_title)
        style.configure("Metric.TLabel", background=P["surface"], foreground=P["accent"],
                        font=self.font_metric)
        style.configure("MetricSmall.TLabel", background=P["surface"], foreground=P["text"],
                        font=self.font_body_bold)
        style.configure("TButton", background=P["surface2"], foreground=P["text"],
                        borderwidth=0, relief="flat", padding=(self.px(12), self.px(6)),
                        font=self.font_body, focusthickness=0)
        style.map("TButton",
                  background=[("pressed", P["surface3"]), ("active", P["surface3"]),
                              ("disabled", P["surface"])],
                  foreground=[("disabled", P["muted"])])
        style.configure("Accent.TButton", background=P["accent"], foreground=P["on_accent"],
                        font=self.font_body_bold)
        style.map("Accent.TButton",
                  background=[("pressed", P["accent_press"]), ("active", P["accent_hover"]),
                              ("disabled", P["surface2"])],
                  foreground=[("disabled", P["muted"])])
        style.configure("Ghost.TButton", background=P["surface"], foreground=P["muted"])
        style.map("Ghost.TButton",
                  background=[("active", P["surface2"]), ("pressed", P["surface3"])],
                  foreground=[("active", P["text"])])
        style.configure("Danger.TButton", background=P["surface2"], foreground=P["danger"])
        style.map("Danger.TButton", background=[("active", P["surface3"])])
        style.configure("TEntry", fieldbackground=P["surface2"], foreground=P["text"],
                        insertcolor=P["text"], bordercolor=P["border"],
                        lightcolor=P["surface2"], darkcolor=P["surface2"],
                        padding=(self.px(8), self.px(6)))
        style.map("TEntry", bordercolor=[("focus", P["accent"])])
        style.configure("TCombobox", fieldbackground=P["surface2"], background=P["surface2"],
                        foreground=P["text"], arrowcolor=P["text"], bordercolor=P["border"],
                        lightcolor=P["surface2"], darkcolor=P["surface2"],
                        padding=(self.px(8), self.px(5)))
        style.map("TCombobox",
                  fieldbackground=[("readonly", P["surface2"])],
                  foreground=[("readonly", P["text"])],
                  bordercolor=[("focus", P["accent"])])
        style.configure("TCheckbutton", background=P["bg"], foreground=P["text"],
                        font=self.font_body, focusthickness=0)
        style.map("TCheckbutton", background=[("active", P["bg"])],
                  indicatorcolor=[("selected", P["accent"]), ("!selected", P["surface2"])])
        style.configure("Treeview", background=P["surface"], fieldbackground=P["surface"],
                        foreground=P["text"], rowheight=self.px(26), borderwidth=0,
                        font=self.font_body)
        style.configure("Treeview.Heading", background=P["surface2"], foreground=P["muted"],
                        relief="flat", font=self.font_small, padding=(self.px(8), self.px(6)))
        style.map("Treeview.Heading", background=[("active", P["surface3"])])
        style.map("Treeview", background=[("selected", P["surface3"])],
                  foreground=[("selected", P["text"])])
        style.configure("Vertical.TScrollbar", background=P["surface3"],
                        troughcolor=P["bg"], bordercolor=P["bg"],
                        lightcolor=P["surface3"], darkcolor=P["surface3"],
                        arrowcolor=P["muted"], gripcount=0, relief="flat",
                        arrowsize=self.px(12))
        style.map("Vertical.TScrollbar",
                  background=[("pressed", P["surface3"]), ("active", P["accent"]),
                              ("!active", P["surface3"])],
                  arrowcolor=[("active", P["text"])])
        style.configure("Horizontal.TProgressbar", background=P["accent"],
                        troughcolor=P["surface2"], bordercolor=P["surface2"],
                        lightcolor=P["accent"], darkcolor=P["accent"])
        self.root.option_add("*TCombobox*Listbox.background", P["surface2"])
        self.root.option_add("*TCombobox*Listbox.foreground", P["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", P["accent"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", P["on_accent"])
        self.style = style

    def _button(self, parent, text, command, kind="TButton", **kwargs):
        return self.ttk.Button(parent, text=text, command=command, style=kind, **kwargs)

    def _card(self, parent, title: str, row: int, column: int, span: int = 1):
        from tkinter import ttk
        frame = ttk.Frame(parent, style="Surface.TFrame", padding=self.px(14))
        frame.grid(row=row, column=column, columnspan=span, sticky="nsew",
                   padx=(0, self.px(10)), pady=(0, self.px(10)))
        ttk.Label(frame, text=title.upper(), style="SurfaceMuted.TLabel").grid(
            row=0, column=0, sticky="w")
        return frame

    # -- layout ----------------------------------------------------------------
    def _build(self, initial: Path | None) -> None:
        tk = self.tk
        from tkinter import ttk
        root = self.root
        root.title(f"{APP_NAME}")
        root.configure(bg=P["bg"])
        icon = resource_path("assets/icon.ico")
        if icon.is_file():
            try:
                root.iconbitmap(default=str(icon))
            except Exception:
                pass
        screen_w = root.winfo_screenwidth()
        screen_h = root.winfo_screenheight()
        default_w = min(int(1120 * self.scale), int(screen_w * 0.92))
        default_h = min(int(720 * self.scale), int(screen_h * 0.90))
        geometry = self.settings.get("geometry") or ""
        if geometry:
            try:
                size = geometry.split("+")[0].split("x")
                if int(size[0]) > screen_w * 0.95 or int(size[1]) > screen_h * 0.95:
                    geometry = ""
            except (IndexError, ValueError):
                geometry = ""
        root.geometry(geometry or f"{default_w}x{default_h}")
        root.minsize(int(860 * self.scale), int(560 * self.scale))
        root.columnconfigure(1, weight=1)
        root.rowconfigure(1, weight=1)

        header = tk.Frame(root, bg=P["surface"], highlightthickness=0)
        header.grid(row=0, column=0, columnspan=2, sticky="we")
        header.columnconfigure(1, weight=1)

        brand = tk.Frame(header, bg=P["surface"])
        brand.grid(row=0, column=0, rowspan=3, sticky="nw",
                   padx=self.px(20), pady=(self.px(14), self.px(0)))
        tk.Label(brand, text="BAKUGAN", bg=P["surface"], fg=P["accent"],
                 font=(self.f_ui, 9, "bold")).pack(anchor="w")
        tk.Label(brand, text="Save Editor", bg=P["surface"], fg=P["text"],
                 font=(self.f_ui, 15, "bold")).pack(anchor="w")

        self.profile_label = tk.Label(header, text="No save", bg=P["surface"], fg=P["text"],
                                      font=(self.f_ui, 17, "bold"))
        self.profile_label.grid(row=0, column=1, sticky="sw", padx=self.px(8))
        self.path_label = tk.Label(header, text="Select or detect a PLAYER.BIN", bg=P["surface"],
                                   fg=P["muted"], font=self.font_small, anchor="w")
        self.path_label.grid(row=1, column=1, sticky="w", padx=self.px(8))

        picker = tk.Frame(header, bg=P["surface"])
        picker.grid(row=2, column=1, sticky="we", padx=self.px(8),
                    pady=(self.px(8), self.px(14)))
        picker.columnconfigure(0, weight=1)
        self.save_box = ttk.Combobox(picker, state="readonly", font=self.font_body,
                                     values=[])
        self.save_box.grid(row=0, column=0, sticky="we")
        self.save_box.bind("<<ComboboxSelected>>", self._on_pick)
        self._button(picker, "Open file…", self.browse_file, "Ghost.TButton").grid(
            row=0, column=1, padx=(self.px(6), 0))
        self._button(picker, "Open folder…", self.browse_folder, "Ghost.TButton").grid(
            row=0, column=2, padx=(self.px(6), 0))
        self._button(picker, "Rescan", self.rescan, "Ghost.TButton").grid(
            row=0, column=3, padx=(self.px(6), 0))

        self.status_pill = tk.Label(header, text="", bg=P["surface2"], fg=P["muted"],
                                    font=self.font_small, padx=self.px(10), pady=self.px(4))
        self.status_pill.grid(row=0, column=2, sticky="ne", padx=self.px(20),
                              pady=(self.px(16), 0))

        rail = tk.Frame(root, bg=P["surface"], width=self.px(196))
        rail.grid(row=1, column=0, sticky="ns")
        rail.grid_propagate(False)
        self.nav_buttons = {}
        for index, (key, caption) in enumerate((
                ("overview", "Overview"), ("bakugan", "Bakugan"),
                ("unlock", "Unlock"), ("cards", "Cards"),
                ("advanced", "Advanced"))):
            holder = tk.Frame(rail, bg=P["surface"])
            holder.pack(fill="x", padx=self.px(10), pady=(self.px(4), 0))
            bar = tk.Frame(holder, bg=P["surface"], width=self.px(3))
            bar.pack(side="left", fill="y")
            button = tk.Button(holder, text=caption, anchor="w", bd=0, relief="flat",
                               bg=P["surface"], fg=P["muted"], activebackground=P["surface2"],
                               activeforeground=P["text"], font=self.font_body,
                               padx=self.px(12), pady=self.px(8),
                               command=lambda k=key: self.show_page(k))
            button.pack(side="left", fill="x", expand=True)
            self.nav_buttons[key] = (button, bar)

        footer = tk.Frame(rail, bg=P["surface"])
        footer.pack(side="bottom", fill="x", padx=self.px(16), pady=self.px(16))
        tk.Label(footer, text=f"v{APP_VERSION}", bg=P["surface"], fg=P["muted"],
                 font=self.font_small).pack(anchor="w")
        tk.Label(footer, text="Unofficial tool – no game data", bg=P["surface"],
                 fg=P["muted"], font=self.font_small, justify="left",
                 wraplength=self.px(160)).pack(anchor="w", pady=(self.px(4), 0))

        self.body = tk.Frame(root, bg=P["bg"])
        self.body.grid(row=1, column=1, sticky="nsew", padx=self.px(16),
                       pady=self.px(16))
        self.body.columnconfigure(0, weight=1)
        self.body.rowconfigure(0, weight=1)

        self.pages = {
            "overview": self._page_overview(),
            "bakugan": self._page_bakugan(),
            "unlock": self._page_unlock(),
            "cards": self._page_cards(),
            "advanced": self._page_advanced(),
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")
            page.grid_remove()

        status = tk.Frame(root, bg=P["bg"])
        status.grid(row=2, column=0, columnspan=2, sticky="we",
                    padx=self.px(20), pady=(0, self.px(10)))
        self.status_label = tk.Label(status, text="Ready", bg=P["bg"], fg=P["muted"],
                                     font=self.font_small, anchor="w")
        self.status_label.pack(side="left")
        self.hint_label = tk.Label(status, text="F5 reload  ·  backup on every write",
                                   bg=P["bg"], fg=P["muted"], font=self.font_small)
        self.hint_label.pack(side="right")

        self.show_page("overview")

    def _page_overview(self):
        tk = self.tk
        from tkinter import ttk
        page = ttk.Frame(self.body, style="TFrame")
        page.columnconfigure(0, weight=1)

        metrics = ttk.Frame(page, style="TFrame")
        metrics.grid(row=0, column=0, sticky="we")
        for col in range(4):
            metrics.columnconfigure(col, weight=1)

        bp_card = self._card(metrics, "Current BP", 0, 0)
        self.bp_value = ttk.Label(bp_card, text="–", style="Metric.TLabel")
        self.bp_value.grid(row=1, column=0, sticky="w", pady=(self.px(6), 0))
        total_card = self._card(metrics, "Total earned BP", 0, 1)
        self.total_value = ttk.Label(total_card, text="–", style="Metric.TLabel")
        self.total_value.grid(row=1, column=0, sticky="w", pady=(self.px(6), 0))
        bkn_card = self._card(metrics, "Bakugan", 0, 2)
        self.bakugan_value = ttk.Label(bkn_card, text="–", style="Metric.TLabel")
        self.bakugan_value.grid(row=1, column=0, sticky="w", pady=(self.px(6), 0))
        self.bakugan_sub = ttk.Label(bkn_card, text="", style="SurfaceMuted.TLabel")
        self.bakugan_sub.grid(row=2, column=0, sticky="w")
        owned_card = self._card(metrics, "Collection", 0, 3)
        self.owned_value = ttk.Label(owned_card, text="–", style="Metric.TLabel")
        self.owned_value.grid(row=1, column=0, sticky="w", pady=(self.px(6), 0))
        self.owned_sub = ttk.Label(owned_card, text="", style="SurfaceMuted.TLabel")
        self.owned_sub.grid(row=2, column=0, sticky="w")

        editor = ttk.Frame(page, style="Surface.TFrame", padding=self.px(18))
        editor.grid(row=1, column=0, sticky="we", pady=(self.px(4), 0))
        editor.columnconfigure(1, weight=1)
        ttk.Label(editor, text="Set BP", style="Surface.TLabel",
                  font=self.font_body_bold).grid(row=0, column=0, sticky="w")
        ttk.Label(editor, text="The current BP is the shop currency.",
                  style="SurfaceMuted.TLabel").grid(row=0, column=1, sticky="w",
                                                    padx=(self.px(12), 0))
        self.bp_entry = ttk.Entry(editor, width=16, justify="right")
        self.bp_entry.grid(row=1, column=0, sticky="w", pady=(self.px(10), 0))
        presets = ttk.Frame(editor, style="Surface.TFrame")
        presets.grid(row=1, column=1, sticky="w", padx=(self.px(12), 0),
                     pady=(self.px(10), 0))
        for label, value in (("100,000", 100_000), ("1,000,000", 1_000_000),
                             ("9,999,999", 9_999_999)):
            self._button(presets, label,
                         lambda v=value: self._set_bp_entry(v), "Ghost.TButton").pack(
                side="left", padx=(0, self.px(6)))
        self.total_toggle = tk.BooleanVar(value=True)
        toggle_row = tk.Frame(editor, bg=P["surface"])
        toggle_row.grid(row=2, column=0, columnspan=2, sticky="w", pady=(self.px(12), 0))
        ToggleSwitch(toggle_row, tk, self.total_toggle, P["surface"]).pack(side="left")
        tk.Label(toggle_row, text="Also raise total earned BP", bg=P["surface"],
                 fg=P["text"], font=self.font_body).pack(side="left", padx=self.px(10))
        self._button(editor, "Apply BP", self.apply_bp, "Accent.TButton").grid(
            row=3, column=0, sticky="w", pady=(self.px(14), 0))

        notes = ttk.Frame(page, style="Surface.TFrame", padding=self.px(18))
        notes.grid(row=2, column=0, sticky="we", pady=(self.px(10), 0))
        notes.columnconfigure(0, weight=1)
        ttk.Label(notes, text="How it works", style="Surface.TLabel",
                  font=self.font_body_bold).grid(row=0, column=0, sticky="w")
        for index, line in enumerate((
                "Only PLAYER.BIN is touched. A timestamped backup is written before "
                "every change and the file is replaced atomically.",
                "Close the game first: it rewrites its save on exit and would overwrite "
                "the edit.",
                "Full unlock lives on the Unlock page: it warns about COM_*_DUMMY "
                "entries and keeps a backup so you can restore the previous save.",
        ), start=1):
            ttk.Label(notes, text=f"•  {line}", style="SurfaceMuted.TLabel",
                      wraplength=self.px(820), justify="left").grid(
                row=index, column=0, sticky="w", pady=(self.px(6), 0))
        return page

    def _page_bakugan(self):
        tk = self.tk
        from tkinter import ttk
        page = ttk.Frame(self.body, style="TFrame")
        page.columnconfigure(0, weight=1)
        page.rowconfigure(3, weight=1)

        self.bkn_summary = ttk.Label(page, text="–", style="TLabel",
                                     font=self.font_body_bold)
        self.bkn_summary.grid(row=0, column=0, sticky="w")

        tools = ttk.Frame(page, style="TFrame")
        tools.grid(row=1, column=0, sticky="we", pady=(self.px(8), self.px(6)))
        ttk.Label(tools, text="Attribute").pack(side="left")
        self.filter_var = tk.StringVar(value="All")
        self.filter_box = ttk.Combobox(tools, textvariable=self.filter_var, width=11,
                                       state="readonly", values=("All",) + ATTRS)
        self.filter_box.pack(side="left", padx=(self.px(6), self.px(16)))
        self.filter_box.bind("<<ComboboxSelected>>", lambda _e: self.fill_bakugan())

        ttk.Label(tools, text="Stats").pack(side="left")
        self.stat_entry = ttk.Entry(tools, width=5, justify="right")
        self.stat_entry.insert(0, "50")
        self.stat_entry.pack(side="left", padx=(self.px(6), self.px(4)))
        self._button(tools, "Apply", self.apply_stats_selected).pack(side="left")
        self._button(tools, "All to 50", self.max_all).pack(side="left",
                                                           padx=(self.px(6), 0))

        ttk.Label(tools, text="G").pack(side="left", padx=(self.px(16), 0))
        self.g_entry = ttk.Entry(tools, width=6, justify="right")
        self.g_entry.insert(0, "470")
        self.g_entry.pack(side="left", padx=(self.px(6), self.px(4)))
        self._button(tools, "Apply", self.apply_g_selected).pack(side="left")
        self._button(tools, "Table G", self.restore_g_selected, "Ghost.TButton").pack(
            side="left", padx=(self.px(6), 0))

        table = ttk.Frame(page, style="Surface.TFrame")
        table.grid(row=3, column=0, sticky="nsew")
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        cols = ("slot", "sp", "attr", "g", "s1", "s2", "s3", "s4", "s5", "lvl")
        headings = ("Slot", "Species", "Attribute", "G", "S1", "S2", "S3", "S4", "S5", "Lvl")
        widths = (55, 70, 90, 60, 45, 45, 45, 45, 45, 50)
        self.tree_columns = dict(zip(cols, (self.px(w) for w in widths)))
        self.tree = ttk.Treeview(table, columns=cols, show="headings",
                                 selectmode="extended")
        for col, text in zip(cols, headings):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=self.tree_columns[col], anchor="center",
                             stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.bind("<Configure>", self._resize_tree)
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        return page

    def _page_unlock(self):
        tk = self.tk
        from tkinter import ttk
        page = ttk.Frame(self.body, style="TFrame")
        page.columnconfigure(0, weight=1)
        page.rowconfigure(3, weight=1)

        summary = ttk.Frame(page, style="TFrame")
        summary.grid(row=0, column=0, sticky="we")
        for col in range(2):
            summary.columnconfigure(col, weight=1)

        bkn_card = self._card(summary, "Bakugan roster", 0, 0)
        self.unlock_baku_value = ttk.Label(bkn_card, text="–", style="Metric.TLabel")
        self.unlock_baku_value.grid(row=1, column=0, sticky="w", pady=(self.px(6), 0))
        self.unlock_baku_sub = ttk.Label(bkn_card, text="", style="SurfaceMuted.TLabel")
        self.unlock_baku_sub.grid(row=2, column=0, sticky="w")

        card_card = self._card(summary, "Card album", 0, 1)
        self.unlock_cards_value = ttk.Label(card_card, text="–", style="Metric.TLabel")
        self.unlock_cards_value.grid(row=1, column=0, sticky="w", pady=(self.px(6), 0))
        self.unlock_cards_sub = ttk.Label(card_card, text="", style="SurfaceMuted.TLabel")
        self.unlock_cards_sub.grid(row=2, column=0, sticky="w")

        actions = ttk.Frame(page, style="TFrame")
        actions.grid(row=1, column=0, sticky="we", pady=(self.px(2), self.px(8)))
        self.unlock_baku_button = self._button(
            actions, "Unlock all Bakugan", self.unlock_all, "Accent.TButton")
        self.unlock_baku_button.pack(side="left")
        self.unlock_cards_button = self._button(
            actions, "Unlock all cards", self.unlock_all_cards, "Accent.TButton")
        self.unlock_cards_button.pack(side="left", padx=(self.px(8), 0))
        self._button(actions, "Add 1 test Bakugan", self.unlock_one, "Ghost.TButton").pack(
            side="left", padx=(self.px(8), 0))

        warning = ttk.Frame(page, style="Surface.TFrame", padding=self.px(16))
        warning.grid(row=2, column=0, sticky="we")
        warning.columnconfigure(0, weight=1)
        ttk.Label(warning, text="Read this before unlocking", style="Surface.TLabel",
                  font=self.font_body_bold, foreground=P["danger"]).grid(
            row=0, column=0, sticky="w")
        ttk.Label(
            warning, style="SurfaceMuted.TLabel", justify="left",
            wraplength=self.px(820),
            text="Full unlock writes every supported species/attribute combination, and "
                 "marks all 188 album cards as owned. Some entries may show up as "
                 "COM_BNAME_XX_DUMMY / COM_CNAME_XX_DUMMY, or not count in the album even "
                 "if the modded shop sells them: that is a limitation of the game's name "
                 "and model tables, not of the editor. A backup is written automatically, "
                 "so use Restore in Advanced if the collection looks broken.").grid(
            row=1, column=0, sticky="w", pady=(self.px(6), 0))

        table = ttk.Frame(page, style="Surface.TFrame")
        table.grid(row=3, column=0, sticky="nsew", pady=(self.px(10), 0))
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        cols = ("sp", "attr", "g", "stats")
        self.unlock_tree = ttk.Treeview(table, columns=cols, show="headings",
                                        selectmode="none")
        for col, text, width in (("sp", "Species", 100), ("attr", "Attribute", 140),
                                 ("g", "G", 90), ("stats", "Stats", 260)):
            self.unlock_tree.heading(col, text=text)
            self.unlock_tree.column(col, width=self.px(width), anchor="center",
                                    stretch=col == "stats")
        self.unlock_tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.unlock_tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.unlock_tree.configure(yscrollcommand=scroll.set)
        return page

    def _page_cards(self):
        tk = self.tk
        from tkinter import ttk
        page = ttk.Frame(self.body, style="TFrame")
        page.columnconfigure(0, weight=1)

        card = ttk.Frame(page, style="Surface.TFrame", padding=self.px(18))
        card.grid(row=0, column=0, sticky="we")
        card.columnconfigure(0, weight=1)
        ttk.Label(card, text="Card collection", style="Surface.TLabel",
                  font=self.font_body_bold).grid(row=0, column=0, sticky="w")
        self.cards_value = ttk.Label(card, text="–", style="Metric.TLabel")
        self.cards_value.grid(row=1, column=0, sticky="w", pady=(self.px(6), self.px(8)))
        self.cards_bar = ttk.Progressbar(card, maximum=CARD_COUNT, length=self.px(520))
        self.cards_bar.grid(row=2, column=0, sticky="w")
        self.groups_label = ttk.Label(card, text="", style="SurfaceMuted.TLabel",
                                      justify="left")
        self.groups_label.grid(row=3, column=0, sticky="w", pady=(self.px(12), 0))

        note = ttk.Frame(page, style="Surface.TFrame", padding=self.px(18))
        note.grid(row=1, column=0, sticky="we", pady=(self.px(10), 0))
        note.columnconfigure(0, weight=1)
        ttk.Label(note, text="Unlocking", style="Surface.TLabel",
                  font=self.font_body_bold).grid(row=0, column=0, sticky="w")
        ttk.Label(
            note, style="SurfaceMuted.TLabel", justify="left",
            wraplength=self.px(760),
            text="Use the Unlock page to own all 188 cards. Some album slots have no valid "
                 "name in the game and show up as COM_CNAME_XX_DUMMY; the flags are still "
                 "written, and a backup is kept in case you want to go back.").grid(
            row=1, column=0, sticky="w", pady=(self.px(6), 0))
        return page

    def _page_advanced(self):
        tk = self.tk
        from tkinter import ttk
        page = ttk.Frame(self.body, style="TFrame")
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)

        ttk.Label(page, text="Snapshots live outside the game folder, in "
                             f"{app_dir() / 'snapshots'}",
                  style="TLabel", font=self.font_small, foreground=P["muted"]).grid(
            row=0, column=0, sticky="w")
        tools = ttk.Frame(page, style="TFrame")
        tools.grid(row=1, column=0, sticky="we", pady=(self.px(8), self.px(8)))
        self._button(tools, "Save snapshot", self.save_snapshot).pack(side="left")
        self._button(tools, "Compare", self.compare_snapshot).pack(
            side="left", padx=(self.px(6), 0))
        self._button(tools, "Restore", self.restore_snapshot, "Danger.TButton").pack(
            side="left", padx=(self.px(6), 0))

        table = ttk.Frame(page, style="Surface.TFrame")
        table.grid(row=2, column=0, sticky="nsew")
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.diff_text = tk.Text(table, height=16, wrap="none", bd=0, relief="flat",
                                 bg=P["surface"], fg=P["text"], insertbackground=P["text"],
                                 font=self.font_mono, padx=self.px(10), pady=self.px(8))
        self.diff_text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.diff_text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.diff_text.configure(yscrollcommand=scroll.set)
        return page

    def _resize_tree(self, event) -> None:
        total = sum(self.tree_columns.values())
        available = max(event.width - self.px(4), total)
        factor = available / total
        for col, base in self.tree_columns.items():
            self.tree.column(col, width=max(self.px(40), int(base * factor)))

    def _bind(self) -> None:
        self.root.bind("<F5>", lambda _e: self.refresh())
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def close(self) -> None:
        try:
            self.settings["geometry"] = self.root.geometry()
            store_settings(self.settings)
        finally:
            self.root.destroy()

    def show_page(self, key: str) -> None:
        self.active_page = key
        for name, page in self.pages.items():
            if name == key:
                page.grid()
            else:
                page.grid_remove()
        for name, (button, bar) in self.nav_buttons.items():
            active = name == key
            button.configure(bg=P["surface2"] if active else P["surface"],
                             fg=P["text"] if active else P["muted"])
            bar.configure(bg=P["accent"] if active else P["surface"])

    # -- data flow -------------------------------------------------------------
    def scan(self, preferred: Path | None = None) -> None:
        try:
            self.saves = find_saves(preferred)
        except Exception as exc:  # discovery must never kill the UI
            self.error(f"Could not scan for saves: {exc}")
            self.saves = []
        self.save_box.configure(values=[info.label for info in self.saves])
        target = None
        if preferred:
            target = next((i for i in self.saves
                           if i.path.resolve() == Path(preferred).resolve()), None)
        if target is None and self.info:
            target = next((i for i in self.saves
                           if i.path.resolve() == self.info.path.resolve()), None)
        if target is None and self.saves:
            target = self.saves[0]
        if target is None:
            self.info = None
            self.data = b""
            self.profile_label.configure(text="No save found")
            self.path_label.configure(text="Use Open file… or Open folder… to pick one")
            self.save_box.set("")
            self.toast("No PLAYER.BIN detected", error=True)
            return
        self.load(target)

    def load(self, info: SaveInfo) -> None:
        try:
            self.data = read_bytes(info.path)
        except SaveError as exc:
            self.error(str(exc))
            return
        self.info = info
        self.root.title(f"{APP_NAME} – {info.profile}")
        self.save_box.set(info.label)
        self.refresh()

    def _on_pick(self, _event) -> None:
        label = self.save_box.get()
        info = next((i for i in self.saves if i.label == label), None)
        if info:
            self.load(info)

    def browse_file(self) -> None:
        from tkinter import filedialog
        initial = str(self.info.path.parent) if self.info else str(Path.home())
        chosen = filedialog.askopenfilename(
            title="Select PLAYER.BIN", initialdir=initial,
            filetypes=[("Bakugan save", "PLAYER.BIN"), ("All files", "*.*")])
        if chosen:
            self.scan(Path(chosen))

    def browse_folder(self) -> None:
        from tkinter import filedialog
        from tkinter import messagebox
        initial = str(self.info.path.parent) if self.info else str(Path.home())
        folder = filedialog.askdirectory(title="Select a folder containing savedata",
                                         initialdir=initial)
        if not folder:
            return
        found = find_saves(Path(folder))
        if not found:
            messagebox.showwarning(APP_NAME, "No PLAYER.BIN found in that folder.")
            return
        self.saves = found
        self.save_box.configure(values=[info.label for info in self.saves])
        self.load(found[0])

    def rescan(self) -> None:
        self.scan(None)

    def refresh(self) -> None:
        if self.info is None:
            return
        try:
            self.data = read_bytes(self.info.path)
        except SaveError as exc:
            self.error(str(exc))
            return
        self.profile_label.configure(text=self.info.profile)
        self.path_label.configure(text=f"{self.info.path}  ·  {self.info.size:,} bytes")
        bp = u32(self.data, BP_OFFSET)
        total = u32(self.data, TOTAL_OFFSET)
        self.bp_value.configure(text=f"{bp:,}")
        self.total_value.configure(text=f"{total:,}")
        owned = card_owned(self.data)
        records = bakugan_records(self.data)
        self.owned_value.configure(text=f"{owned}")
        self.owned_sub.configure(text=f"of {CARD_COUNT} cards")
        self.bakugan_value.configure(text=f"{len(records)}")
        in_target = sum(1 for r in records if (r["sp"], r["attr"]) in TARGET_COMBOS)
        self.bakugan_sub.configure(
            text=f"{in_target} of {len(TARGET_COMBOS)} roster")
        self.cards_value.configure(text=f"{owned} / {CARD_COUNT}")
        self.cards_bar.configure(value=owned)
        groups = card_groups(self.data)
        parts = []
        offset = 0
        for index, (got, size) in enumerate(zip(groups, CARD_GROUPS), start=1):
            parts.append(f"Group {index}: {got}/{size}")
            offset += size
        self.groups_label.configure(text="   ·   ".join(parts))
        self.bp_entry.delete(0, "end")
        self.bp_entry.insert(0, f"{bp:,}")
        kept = tuple(self.tree.selection())
        top = self.tree.yview()[0] if self.tree.get_children() else 0.0
        self.fill_bakugan()
        self.fill_unlock()
        valid = [iid for iid in kept if self.tree.exists(iid)]
        if valid:
            self.tree.selection_set(valid)
        self.tree.yview_moveto(top)
        self.update_status()
        self.show_page(self._active_page())

    def _active_page(self) -> str:
        return self.active_page

    def fill_bakugan(self) -> None:
        self.tree.delete(*self.tree.get_children())
        if not self.data:
            self.bkn_summary.configure(text="–")
            return
        records = bakugan_records(self.data)
        wanted = self.filter_var.get()
        visible = []
        for rec in records:
            attr = ATTRS[rec["attr"]] if 0 <= rec["attr"] < len(ATTRS) else f"?{rec['attr']}"
            if wanted != "All" and attr != wanted:
                continue
            visible.append((rec, attr))
        for rec, attr in visible:
            self.tree.insert("", "end", iid=str(rec["slot"]), values=(
                rec["slot"], rec["sp"], attr, rec["g"], *rec["stats"], rec["level"]))
        in_target = sum(1 for r in records if (r["sp"], r["attr"]) in TARGET_COMBOS)
        self.bkn_summary.configure(
            text=f"{len(records)} owned  ·  {in_target} of {len(TARGET_COMBOS)} mod roster "
                 f"combinations  ·  {len(visible)} shown")

    def fill_unlock(self) -> None:
        self.unlock_tree.delete(*self.unlock_tree.get_children())
        if not self.data:
            return
        missing = missing_combos(self.data)
        owned = card_owned(self.data)
        self.unlock_baku_value.configure(text=f"{len(missing)}")
        self.unlock_baku_sub.configure(
            text=f"missing of {len(TARGET_COMBOS)} combinations")
        self.unlock_cards_value.configure(text=f"{CARD_COUNT - owned}")
        self.unlock_cards_sub.configure(text=f"missing of {CARD_COUNT} cards")
        self.unlock_baku_button.configure(
            text=f"Unlock all Bakugan ({len(missing)})",
            state="normal" if missing else "disabled")
        self.unlock_cards_button.configure(
            text=f"Unlock all cards ({CARD_COUNT - owned})",
            state="normal" if owned < CARD_COUNT else "disabled")
        for sp, attr in missing:
            params = PARAMS[sp]
            self.unlock_tree.insert("", "end", values=(
                sp, ATTRS[attr], params[0],
                "/".join(str(v) for v in params[1:6])))

    def update_status(self) -> None:
        if game_running():
            self.status_pill.configure(text="GAME RUNNING", bg="#3A1D1F", fg="#FF7A7F")
            self.status_label.configure(
                text="The game is open. Close it before applying changes.",
                fg=P["danger"])
        else:
            self.status_pill.configure(text="READY", bg="#15301F", fg=P["ok"])
            self.status_label.configure(text="Ready", fg=P["muted"])

    def toast(self, message: str, error: bool = False) -> None:
        self.status_label.configure(text=message, fg=P["danger"] if error else P["accent"])
        self.root.after(6000, lambda: self.status_label.configure(
            text="Ready" if not game_running() else
            "The game is open. Close it before applying changes.",
            fg=P["muted"] if not game_running() else P["danger"]))

    def error(self, message: str) -> None:
        from tkinter import messagebox
        self.toast(message.splitlines()[0], error=True)
        messagebox.showerror(APP_NAME, message)

    # -- actions ---------------------------------------------------------------
    def selected_slots(self) -> list[int]:
        return [int(iid) for iid in self.tree.selection()]

    def _commit(self, data: bytes, message: str) -> None:
        if self.info is None:
            raise SaveError("No save selected.")
        if game_running():
            raise SaveError("The game is running.\n\nClose it (Alt+F4 or save and quit) "
                            "before editing.")
        backup_path = write_save(self.info.path, data)
        self.toast(f"{message}  ·  backup {backup_path.name}")
        self.info = describe(self.info.path, self.info.source) or self.info
        self.refresh()

    def _apply(self, mutate, message: str) -> None:
        if self.info is None:
            self.error("No save selected.")
            return
        try:
            data = bytearray(self.data)
            detail = mutate(data)
            if detail == 0:
                raise SaveError("Nothing to change.")
            self._commit(bytes(data), message.format(detail=detail))
        except SaveError as exc:
            self.error(str(exc))

    def _set_bp_entry(self, value: int) -> None:
        self.bp_entry.delete(0, "end")
        self.bp_entry.insert(0, f"{value:,}")

    def apply_bp(self) -> None:
        raw = self.bp_entry.get().strip().replace(",", "").replace(".", "").replace(" ", "")
        if not raw.isdigit():
            self.error("Enter a whole number of BP (for example 1000000).")
            return
        value = int(raw)
        if not 0 <= value <= MAX_BP:
            self.error(f"Valid range: 0 to {MAX_BP:,}")
            return

        def mutate(data: bytearray) -> int:
            struct.pack_into(">I", data, BP_OFFSET, value)
            if self.total_toggle.get():
                struct.pack_into(">I", data, TOTAL_OFFSET,
                                 max(u32(data, TOTAL_OFFSET), value))
            return 1

        self._apply(mutate, f"BP set to {value:,}")

    def apply_stats_selected(self) -> None:
        raw = self.stat_entry.get().strip()
        if not raw.isdigit() or not MIN_STAT <= int(raw) <= MAX_STAT:
            self.error(f"Stats range: {MIN_STAT}..{MAX_STAT}")
            return
        value = int(raw)
        slots = self.selected_slots()
        if not slots:
            self.error("Select at least one Bakugan first.")
            return
        self._apply(lambda data: set_stats(data, slots, value),
                    f"Stats set to {value} on {{detail}} Bakugan")

    def max_all(self) -> None:
        self._apply(lambda data: set_stats(
            data, [rec["slot"] for rec in bakugan_records(data)], MAX_STAT),
            "Stats set to 50 on {detail} Bakugan")

    def apply_g_selected(self) -> None:
        raw = self.g_entry.get().strip()
        if not raw.isdigit() or not 1 <= int(raw) <= MAX_G:
            self.error(f"G range: 1..{MAX_G}")
            return
        value = int(raw)
        slots = self.selected_slots()
        if not slots:
            self.error("Select at least one Bakugan first.")
            return
        self._apply(lambda data: set_g(data, slots, value),
                    f"G set to {value} on {{detail}} Bakugan")

    def restore_g_selected(self) -> None:
        slots = self.selected_slots()
        if not slots:
            self.error("Select at least one Bakugan first.")
            return
        self._apply(lambda data: restore_g(data, slots),
                    "G restored from the table on {detail} Bakugan")

    def unlock_one(self) -> None:
        def mutate(data: bytearray) -> int:
            missing = missing_combos(data)
            if not missing:
                raise SaveError("The roster is already complete.")
            add_bakugan(data, [missing[0]])
            return 1

        self._apply(mutate, "Added 1 test Bakugan. If it shows as COM_BNAME_XX_DUMMY, "
                            "restore the backup.")

    def unlock_all(self) -> None:
        from tkinter import messagebox
        if self.info is None:
            return
        missing = missing_combos(self.data)
        if not missing:
            self.error("The Bakugan roster is already complete.")
            return
        if not messagebox.askyesno(
                APP_NAME,
                f"{len(missing)} Bakugan will be added to the free slots.\n\n"
                "Some combinations may show as COM_BNAME_XX_DUMMY or not count in the "
                "album if the game has no name/model for them. This is a known limitation "
                "and can make part of the collection look broken.\n\n"
                "A backup is written automatically. Continue?"):
            return
        self._apply(lambda data: add_bakugan(data, missing),
                    f"Added {len(missing)} Bakugan ({{detail}} written)")

    def unlock_all_cards(self) -> None:
        from tkinter import messagebox
        if self.info is None:
            return
        owned = card_owned(self.data)
        if owned >= CARD_COUNT:
            self.error("All cards are already owned.")
            return
        if not messagebox.askyesno(
                APP_NAME,
                f"All {CARD_COUNT} cards will be marked as owned "
                f"({CARD_COUNT - owned} missing).\n\n"
                "Some album slots have no valid name in the game and will show as "
                "COM_CNAME_XX_DUMMY, and the collection screens can look odd afterwards.\n\n"
                "A backup is written automatically. Continue?"):
            return
        self._apply(unlock_cards, f"Card album unlocked: {{detail}}/{CARD_COUNT}")

    def save_snapshot(self) -> None:
        from tkinter import messagebox
        if self.info is None:
            return
        target = snapshot_path(self.info.path)
        if target.exists() and not messagebox.askyesno(
                APP_NAME, f"{target.name} already exists. Overwrite it?"):
            return
        try:
            shutil.copy2(self.info.path, target)
        except OSError as exc:
            self.error(f"Could not save the snapshot:\n{exc}")
            return
        self.toast(f"Snapshot saved: {target.name}")

    def compare_snapshot(self) -> None:
        self.diff_text.delete("1.0", "end")
        if self.info is None:
            return
        target = snapshot_path(self.info.path)
        if not target.is_file():
            self.error("No snapshot yet. Save one first.")
            return
        old = target.read_bytes()
        new = self.data
        if len(old) != len(new):
            self.diff_text.insert("end", f"Different size: {len(old)} vs {len(new)}\n")
            return
        ranges = []
        index = 0
        while index < len(new):
            if old[index] != new[index]:
                start = index
                while index < len(new) and old[index] != new[index]:
                    index += 1
                ranges.append((start, index))
            else:
                index += 1
        self.diff_text.insert("end", f"{len(ranges)} different ranges\n\n")
        for start, end in ranges[:400]:
            self.diff_text.insert("end", f"{start:04X}-{end - 1:04X}  {new[start:end].hex(' ')}\n")
        if len(ranges) > 400:
            self.diff_text.insert("end", f"... and {len(ranges) - 400} more\n")

    def restore_snapshot(self) -> None:
        from tkinter import messagebox
        if self.info is None:
            return
        target = snapshot_path(self.info.path)
        if not target.is_file():
            self.error("No snapshot saved.")
            return
        snap = target.read_bytes()
        if len(snap) != len(self.data):
            self.error("The snapshot has a different size; not restoring.")
            return
        if not messagebox.askyesno(
                APP_NAME, "The snapshot will be restored and the current save backed up. "
                          "Continue?"):
            return
        try:
            self._commit(snap, "Snapshot restored")
        except SaveError as exc:
            self.error(str(exc))


def run_gui(initial: Path | None) -> int:
    import tkinter as tk
    enable_dpi_awareness()
    root = tk.Tk()
    EditorGUI(root, initial)
    root.mainloop()
    return 0


# ------------------------------------------------------------------------- CLI
def print_save(info: SaveInfo) -> None:
    data = read_bytes(info.path)
    print(f"File:     {info.path}")
    print(f"Source:   {info.source}")
    print(f"Profile:  {info.profile}")
    print(f"Slot:     {info.slot}")
    print(f"BP:       {u32(data, BP_OFFSET)} (total {u32(data, TOTAL_OFFSET)})")
    records = bakugan_records(data)
    print(f"Bakugan:  {len(records)} records, {len(missing_combos(data))} of "
          f"{len(TARGET_COMBOS)} roster combinations missing")
    print(f"Cards:    {card_owned(data)}/{CARD_COUNT}")


def cli(argv: list[str]) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="Bakugan: Battle Brawlers save editor")
    parser.add_argument("--file", type=Path, help="path to PLAYER.BIN")
    parser.add_argument("--gui", action="store_true", help="open the window")
    parser.add_argument("--list", dest="list_saves", action="store_true",
                        help="list every detected save and exit")
    parser.add_argument("--print", dest="show", action="store_true")
    parser.add_argument("--set", type=int, metavar="BP")
    parser.add_argument("--no-total", action="store_true")
    parser.add_argument("--max-stats", action="store_true")
    parser.add_argument("--set-g", type=int, metavar="G")
    parser.add_argument("--unlock-one", action="store_true",
                        help="add 1 test Bakugan")
    parser.add_argument("--unlock-bakugan", action="store_true",
                        help="add every missing roster Bakugan")
    parser.add_argument("--unlock-cards", action="store_true",
                        help=f"mark all {CARD_COUNT} cards as owned")
    parser.add_argument("--accept-dummies", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--force", action="store_true", help="ignore the running game")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--version", action="version",
                        version=f"{APP_NAME} {APP_VERSION}")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()

    if args.gui:
        return run_gui(args.file)

    if args.list_saves:
        saves = find_saves(args.file)
        if not saves:
            print("No PLAYER.BIN found.")
            return 2
        for info in saves:
            print(f"{info.label}\n    {info.path}")
        return 0

    info = None
    if args.file:
        path = Path(args.file)
        if path.is_dir():
            saves = find_saves(path)
            info = saves[0] if saves else None
        else:
            info = describe(path, "Manual")
        if info is None:
            print(f"Not a valid save: {args.file}")
            return 2
    else:
        info = detect_save()
        if info is None:
            print("No PLAYER.BIN found. Use --file PATH or --list.")
            return 2

    path = info.path
    data = bytearray(read_bytes(path))

    if args.show or not any((args.set is not None, args.max_stats, args.set_g is not None,
                             args.unlock_one, args.unlock_bakugan, args.unlock_cards)):
        print_save(info)
        return 0

    if not args.force and game_running():
        print("ERROR: the game is running. Close it or use --force.")
        return 3

    if (args.unlock_bakugan or args.unlock_cards) and not args.force:
        print("NOTE: full unlock can leave COM_*_DUMMY entries or odd album counts. "
              "A backup is written first.")

    messages = []
    if args.set is not None:
        if not 0 <= args.set <= MAX_BP:
            print(f"ERROR: BP out of range 0..{MAX_BP}")
            return 2
        old = u32(data, BP_OFFSET)
        struct.pack_into(">I", data, BP_OFFSET, args.set)
        if not args.no_total:
            struct.pack_into(">I", data, TOTAL_OFFSET, max(u32(data, TOTAL_OFFSET), args.set))
        messages.append(f"BP {old} -> {args.set}")

    if args.set_g is not None:
        changed = set_g(data, [rec["slot"] for rec in bakugan_records(data)], args.set_g)
        messages.append(f"G {args.set_g}: {changed}")

    if args.max_stats:
        changed = set_stats(data, [rec["slot"] for rec in bakugan_records(data)], MAX_STAT)
        messages.append(f"Stats to 50: {changed}")

    if args.unlock_one:
        missing = missing_combos(data)
        if not missing:
            print("The roster is already complete.")
            return 0
        add_bakugan(data, [missing[0]])
        messages.append(f"Test Bakugan: {missing[0]}")

    if args.unlock_bakugan:
        missing = missing_combos(data)
        if missing:
            add_bakugan(data, missing)
            messages.append(f"Bakugan added: {len(missing)}")
        else:
            print("The roster is already complete.")

    if args.unlock_cards:
        unlock_cards(data)
        messages.append(f"Cards: {CARD_COUNT}/{CARD_COUNT}")

    backup_path = write_save(path, bytes(data))
    print("; ".join(messages) if messages else "No changes")
    print(f"Backup: {backup_path}")
    return 0


# -------------------------------------------------------------------- selftest
def selftest() -> int:
    def check(condition: bool, message: str) -> None:
        if not condition:
            raise AssertionError(message)

    with tempfile.TemporaryDirectory(prefix="bakugan-save-") as tmp:
        tmpdir = Path(tmp)
        path = tmpdir / "PLAYER.BIN"
        data = bytearray(13936)
        data[:8] = MAGIC + b"\x00\x05\x01\x23"
        struct.pack_into(">I", data, 0x08, len(data))
        struct.pack_into(">I", data, TOTAL_OFFSET, 1000)
        struct.pack_into(">I", data, BP_OFFSET, 1000)
        encoded = "Test".encode("utf-16-be")
        data[NAME_OFFSET:NAME_OFFSET + len(encoded)] = encoded

        off = BKN_BASE + 7 * BKN_STRIDE
        rec = bytearray(BKN_STRIDE)
        rec[0] = 4
        rec[4] = 2
        struct.pack_into(">H", rec, 5, 340)
        rec[8:13] = bytes((10, 40, 40, 10, 30))
        rec[13] = 1
        data[off:off + BKN_STRIDE] = rec
        data[CARD_OFFSET:CARD_OFFSET + 5] = b"\x01\x01\x01\x01\x01"
        path.write_bytes(data)

        state = read_bytes(path)
        check(profile_name(state) == "Test", "profile name")
        check(u32(state, BP_OFFSET) == 1000, "BP read")
        records = bakugan_records(state)
        check(len(records) == 1 and records[0]["sp"] == 4, "record read")
        check(len(missing_combos(state)) == len(TARGET_COMBOS) - 1, "missing combos")

        working = bytearray(state)
        check(set_stats(working, [7], 50) == 1, "stats write")
        check(bakugan_records(bytes(working))[0]["stats"] == (50, 50, 50, 50, 50), "stats read")

        check(set_g(working, [7], 999) == 1, "G write")
        check(bakugan_records(bytes(working))[0]["g"] == 999, "G read")
        check(restore_g(working, [7]) == 1, "G restore")
        check(bakugan_records(bytes(working))[0]["g"] == 340, "G restored")

        missing = missing_combos(bytes(working))
        added = add_bakugan(working, missing)
        check(added == len(missing), "roster fill")
        check(not missing_combos(bytes(working)), "roster complete")
        check(len(bakugan_records(bytes(working))) == 1 + added, "record count")

        unlock_cards(working)
        check(card_owned(bytes(working)) == CARD_COUNT, "cards")
        check(sum(card_groups(bytes(working))) == CARD_COUNT, "card groups")

        backup_path = write_save(path, bytes(working))
        check(backup_path.is_file(), "backup created")
        check(read_bytes(path) == bytes(working), "write verified")
        before = path.stat().st_mtime_ns
        time.sleep(0.01)
        write_save(path, bytes(working))
        check(path.stat().st_mtime_ns != before, "second write replaced the file")
        check(not path.with_name(path.name + ".tmp").exists(), "temp file removed")
        check(len(list(tmpdir.glob("PLAYER.BIN.bak-*"))) >= 2, "backups accumulate")

        for bad in (b"XXXX" + bytes(100), bytes(10)):
            bad_path = tmpdir / "BAD.BIN"
            bad_path.write_bytes(bad)
            try:
                read_bytes(bad_path)
            except SaveError:
                pass
            else:
                raise AssertionError("invalid save accepted")

        try:
            set_stats(working, [7], 51)
        except SaveError:
            pass
        else:
            raise AssertionError("stat out of range accepted")

        try:
            set_g(working, [7], 0)
        except SaveError:
            pass
        else:
            raise AssertionError("G out of range accepted")

        short = bytearray(working)
        short = short[:len(short) - 1]
        try:
            write_save(path, bytes(short))
        except SaveError:
            pass
        else:
            raise AssertionError("size change accepted")

        tiny = tmpdir / "tiny.bin"
        tiny.write_bytes(MAGIC + bytes(16))
        try:
            read_bytes(tiny)
        except SaveError:
            pass
        else:
            raise AssertionError("truncated save accepted")

        check(profile_name(bytes(MIN_SIZE)).startswith("("), "empty profile name")

    print(f"PASS: BP, stats, G, {len(TARGET_COMBOS)} roster combos, {CARD_COUNT} cards, "
          f"atomic write, backups, validation")
    return 0


def main() -> int:
    ensure_streams()
    if len(sys.argv) > 1:
        return cli(sys.argv[1:])
    enable_dpi_awareness()
    initial = None
    found = detect_save()
    if found:
        initial = found.path
    return run_gui(initial)


if __name__ == "__main__":
    raise SystemExit(main())
