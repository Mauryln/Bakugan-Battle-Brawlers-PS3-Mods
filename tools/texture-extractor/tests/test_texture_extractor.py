"""Headless tests for the texture extractor core (no game dump required)."""
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bakugan_texture_extractor as ex  # noqa: E402


def make_gtf(w=4, h=4, fmt=0x86, pixels=None, pitch=0, num=1):
    if pixels is None:
        pixels = b"\x00" * 8
    entry = struct.pack(">3I4BI3H2BI", 0, 0x80, len(pixels), fmt, 1, 2, 0, 0xAAE4,
                        w, h, 1, 0, 0, pitch)
    entry = entry.ljust(40, b"\x00")
    header = struct.pack(">3I", 0x01040000, 0x80 + len(pixels) * num, num)
    return header + entry * num + b"\x00" * (0x80 - len(header) - len(entry) * num) + pixels * num


def make_par(textures, little=False, version=None):
    e = "<" if little else ">"
    version = (0 if little else 2) if version is None else version
    n = len(textures)
    names_at = (16 + n * 4 + 15) & ~15
    gtf_start = names_at + n * 32
    body = bytearray()
    offs = []
    for _name, gtf in textures:
        offs.append(gtf_start + len(body))
        body.extend(gtf)
    header = bytearray(struct.pack(e + "4s3I", f"PAR{chr(version)}".encode("latin-1"),
                                   version, n, 0x03000000))
    header.extend(struct.pack(e + f"{n}I", *offs))
    header.extend(b"\x00" * (names_at - len(header)))
    for name, _gtf in textures:
        raw = name.encode("ascii")[:31]
        header.extend(raw + b"\x00" * (32 - len(raw)))
    return bytes(header) + bytes(body)


def make_segs(raw, compressed=True):
    if compressed:
        co = zlib.compressobj(9, zlib.DEFLATED, -15)
        data = co.compress(raw) + co.flush()
        zoff = 16 + 8 | 1
        return struct.pack(">4sHHII", b"segs", 5, 1, len(raw), 16 + 8 + len(data)) + \
            struct.pack(">HHI", len(data), len(raw), zoff) + data
    zoff = 16 + 8
    return struct.pack(">4sHHII", b"segs", 5, 1, len(raw), 16 + 8 + len(raw)) + \
        struct.pack(">HHI", 0, len(raw), zoff) + raw


def make_archive(chunks):
    header = bytearray(struct.pack(">I", len(chunks) * 2))
    pos = 4 + len(chunks) * 8
    for chunk in chunks:
        header.extend(struct.pack(">II", pos, len(chunk)))
        pos += len(chunk)
    return bytes(header) + b"".join(chunks)


def make_game(tmp: Path, entries):
    """Create minimal D00.BIN/D00.ARC from [(name, bytes)]."""
    names = bytearray()
    arc = bytearray()
    table = bytearray()
    off_tab = bytearray()
    count = len(entries)
    table_off = 20
    off_tab_off = table_off + count * 16
    data_start = off_tab_off + count * 4
    name_cursor = data_start
    for i, (name, data) in enumerate(entries):
        nraw = name.encode("latin-1") + b"\x00"
        table.extend(struct.pack(">IIII", name_cursor, len(data), 0, 0))
        off_tab.extend(struct.pack(">I", len(arc)))
        names.extend(nraw)
        name_cursor += len(nraw)
        arc.extend(data)
        pad = (-len(arc)) & 15
        arc.extend(b"\x00" * pad)
    bin_data = bytearray(20)
    bin_data[:4] = b"PAA\x00"
    struct.pack_into(">III", bin_data, 8, count, table_off, off_tab_off)
    bin_data.extend(table)
    bin_data.extend(off_tab)
    bin_data.extend(names)
    (tmp / "D00.BIN").write_bytes(bytes(bin_data))
    (tmp / "D00.ARC").write_bytes(bytes(arc))


class CoreTests(unittest.TestCase):
    def test_fnv_vector(self):
        self.assertEqual(ex.fnv1a64(b"hello"), 0xA430D84680AABD0B)
        self.assertEqual(ex.fnv1a64(b""), ex.FNV_OFFSET)
        # Native and pure-Python fallback must agree.
        old = ex._NATIVE_FNV
        old_checked = ex._NATIVE_CHECKED
        try:
            ex._NATIVE_FNV = None
            ex._NATIVE_CHECKED = True
            pure = ex.fnv1a64(b"abc\x00def")
        finally:
            ex._NATIVE_FNV = old
            ex._NATIVE_CHECKED = old_checked
        self.assertEqual(pure, 0xE34A003877932188)

    def test_content_hash_shape(self):
        h = ex.rsx_content_hash(4, 4, 0x86, b"\x00" * 8)
        self.assertEqual(len(h), 16)
        int(h, 16)

    def test_parse_par_gtf_and_names(self):
        gtf = make_gtf(4, 4, 0x86, b"\x00" * 8)
        par = make_par([("test.gtf", gtf)], little=False)
        recs = list(ex.iter_blob_textures(par, "unit"))
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["name"], "test.gtf")
        self.assertEqual((recs[0]["w"], recs[0]["h"], recs[0]["bf"]), (4, 4, 0x86))

    def test_parse_par0_little_endian(self):
        gtf = make_gtf(4, 4, 0x86, b"\x00" * 8)
        par = make_par([("shader.gtf", gtf)], little=True)
        recs = list(ex.iter_blob_textures(par, "unit"))
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["name"], "shader.gtf")

    def test_segs_and_archive(self):
        gtf = make_gtf(4, 4, 0x86, b"\x00" * 8)
        par = make_par([("inside.gtf", gtf)])
        for blob in (make_segs(par, True), make_segs(par, False)):
            recs = list(ex.iter_blob_textures(blob, "unit"))
            self.assertEqual(len(recs), 1)
        arch = make_archive([par, make_par([("second.gtf", gtf)])])
        recs = list(ex.iter_blob_textures(arch, "unit"))
        self.assertEqual([r["name"] for r in recs], ["inside.gtf", "second.gtf"])

    def test_embedded_par_after_header(self):
        par = make_par([("wrapped.gtf", make_gtf())])
        wrapped = struct.pack(">I", 4) + b"\x00" * 28 + par
        recs = list(ex.iter_blob_textures(wrapped, "wrapped"))
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["name"], "wrapped.gtf")

    def test_layout_linear_pitch_and_swizzle(self):
        # A8R8G8B8 linear with pitch must strip row padding before hashing/decoding.
        w, h = 2, 2
        row = bytes((0, 10, 20, 30, 0, 40, 50, 60))
        padded = row + b"\x00" * 8 + row + b"\x00" * 8
        gtf = make_gtf(w, h, 0xA5, padded, pitch=16)
        rec = list(ex.iter_blob_textures(gtf, "pitch"))[0]
        self.assertEqual(rec["tight"], row + row)
        img = ex.decode_record(rec)
        self.assertEqual(img.getpixel((0, 0)), (10, 20, 30, 0))
        # NPOT non-compressed with LN clear is linear, not swizzled (rsx_texture_layout).
        basef, compressed, swizzled, _bpp, row_bytes, _rb, _rows = ex.rsx_layout(0x85, 3, 2, 0)
        self.assertEqual(basef, 0x85)
        self.assertFalse(compressed)
        self.assertFalse(swizzled)
        self.assertEqual(row_bytes, 12)

    def test_swizzled_decode(self):
        # 2x2 B8 swizzled: Morton order indexes (0,0)=0,(1,0)=1,(0,1)=2,(1,1)=3 for 2x2.
        # 4x4 has a nontrivial swizzle: fill source by inverse mapping.
        w = h = 4
        src = bytearray(16)
        for y in range(h):
            for x in range(w):
                off = ex._unswizzle_morton  # noqa: F841
                # linear value in byte = y*4+x, compute Morton offset manually
        # Build swizzled B8 by using the same Morton formula.
        def morton(x, y, log2w, log2h):
            off = shift = 0
            lx, ly = x, y
            while log2w and log2h:
                off |= (lx & 1) << shift
                lx >>= 1
                shift += 1
                log2w -= 1
                off |= (ly & 1) << shift
                ly >>= 1
                shift += 1
                log2h -= 1
            off |= (lx | ly) << shift
            return off
        for y in range(h):
            for x in range(w):
                src[morton(x, y, 2, 2)] = y * 4 + x
        gtf = make_gtf(w, h, 0x81, bytes(src))
        rec = list(ex.iter_blob_textures(gtf, "swz"))[0]
        self.assertTrue(rec["swizzled"])
        img = ex.decode_record(rec)
        self.assertEqual(img.getpixel((2, 1))[:3], (6, 6, 6))

    def test_categories(self):
        self.assertTrue(ex._category_matches("spani/game/game.dat", ["spani"]))
        self.assertTrue(ex._category_matches("texture/card/001.bin", ["card"]))
        self.assertTrue(ex._category_matches("texture/bakugan/00.bin", ["bakugan"]))
        self.assertFalse(ex._category_matches("spani/game/game.dat", ["card"]))
        self.assertTrue(ex._category_matches("foo/bar.bin", ["other"]))
        self.assertEqual(ex.entry_category("texture/card/001.bin"), "card")

    def test_extract_end_to_end(self):
        with tempfile.TemporaryDirectory(prefix="bakugan-tex-test-") as td:
            root = Path(td)
            game = root / "game"
            game.mkdir()
            gtf = make_gtf(4, 4, 0x86, b"\x00" * 8)
            par = make_par([("test.gtf", gtf)])
            make_game(game, [("spani/game/game.dat", make_segs(par)), ("texture/card/1.bin", par)])
            out = root / "out"
            stats = ex.extract_textures(game, out, categories="card")
            self.assertEqual(stats["written"], 1)
            self.assertIn("card", stats["cat_counts"])
            manifest = (out / "manifest.tsv").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(manifest), 2)
            pngs = list(out.rglob("*.png"))
            self.assertEqual(len(pngs), 1)
            self.assertRegex(pngs[0].name, r"^[0-9a-f]{16}_.*\.png$")

    def test_install_png_validation(self):
        with tempfile.TemporaryDirectory(prefix="bakugan-tex-install-") as td:
            root = Path(td)
            img = ex.Image.new("RGBA", (4, 4), (255, 0, 0, 255))
            good = root / "0123456789abcdef_edited.png"
            bad = root / "edited.png"
            img.save(good)
            img.save(bad)
            dest, copied, errors = ex.copy_to_custom_textures([good, bad], root / "ct")
            self.assertEqual(len(copied), 1)
            self.assertTrue((dest / "0123456789abcdef.png").is_file())
            self.assertEqual(len(errors), 1)

    def test_selftest(self):
        self.assertTrue(ex.run_selftest())


if __name__ == "__main__":
    unittest.main()
