"""Headless checks for the save format helpers. No Tk, no real save required."""

import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bakugan_save_editor as editor  # noqa: E402

SAVE_SIZE = 13936


def make_save(profile: str = "Tester", bp: int = 1000) -> bytearray:
    data = bytearray(SAVE_SIZE)
    data[:8] = editor.MAGIC + b"\x00\x05\x01\x23"
    struct.pack_into(">I", data, 0x08, len(data))
    struct.pack_into(">I", data, editor.TOTAL_OFFSET, bp)
    struct.pack_into(">I", data, editor.BP_OFFSET, bp)
    encoded = profile.encode("utf-16-be")
    data[editor.NAME_OFFSET:editor.NAME_OFFSET + len(encoded)] = encoded

    off = editor.BKN_BASE + 7 * editor.BKN_STRIDE
    record = bytearray(editor.BKN_STRIDE)
    record[0] = 4
    record[4] = 2
    struct.pack_into(">H", record, 5, 340)
    record[8:13] = bytes((10, 40, 40, 10, 30))
    record[13] = 1
    data[off:off + editor.BKN_STRIDE] = record
    data[editor.CARD_OFFSET:editor.CARD_OFFSET + 5] = b"\x01" * 5
    return data


class SaveFormatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="bakugan-test-")
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "PLAYER.BIN"
        self.path.write_bytes(make_save())

    def tearDown(self):
        self.tmp.cleanup()

    def test_profile_and_bp(self):
        data = editor.read_bytes(self.path)
        self.assertEqual(editor.profile_name(data), "Tester")
        self.assertEqual(editor.u32(data, editor.BP_OFFSET), 1000)

    def test_unnamed_profile(self):
        data = bytearray(editor.MIN_SIZE)
        self.assertTrue(editor.profile_name(bytes(data)).startswith("("))

    def test_records(self):
        records = editor.bakugan_records(editor.read_bytes(self.path))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["slot"], 7)
        self.assertEqual((records[0]["sp"], records[0]["attr"], records[0]["g"]),
                         (4, 2, 340))

    def test_stats_range(self):
        data = bytearray(editor.read_bytes(self.path))
        self.assertEqual(editor.set_stats(data, [7], 50), 1)
        self.assertEqual(editor.bakugan_records(bytes(data))[0]["stats"],
                         (50, 50, 50, 50, 50))
        for bad in (9, 51, 0, 255):
            with self.assertRaises(editor.SaveError):
                editor.set_stats(data, [7], bad)

    def test_g_range_and_restore(self):
        data = bytearray(editor.read_bytes(self.path))
        self.assertEqual(editor.set_g(data, [7], 999), 1)
        self.assertEqual(editor.bakugan_records(bytes(data))[0]["g"], 999)
        self.assertEqual(editor.restore_g(data, [7]), 1)
        self.assertEqual(editor.bakugan_records(bytes(data))[0]["g"], 340)
        for bad in (0, editor.MAX_G + 1):
            with self.assertRaises(editor.SaveError):
                editor.set_g(data, [7], bad)

    def test_roster_fill(self):
        data = bytearray(editor.read_bytes(self.path))
        missing = editor.missing_combos(bytes(data))
        self.assertEqual(len(missing), len(editor.TARGET_COMBOS) - 1)
        self.assertEqual(editor.add_bakugan(data, missing), len(missing))
        self.assertFalse(editor.missing_combos(bytes(data)))

    def test_full_unlock_writes_every_combination(self):
        data = bytearray(editor.read_bytes(self.path))
        missing = editor.missing_combos(bytes(data))
        editor.add_bakugan(data, missing)
        editor.unlock_cards(data)
        records = editor.bakugan_records(bytes(data))
        self.assertEqual(len(records), len(editor.TARGET_COMBOS))
        self.assertEqual({(r["sp"], r["attr"]) for r in records},
                         set(editor.TARGET_COMBOS))
        for record in records:
            params = editor.PARAMS[record["sp"]]
            self.assertEqual(record["g"], params[0])
            self.assertEqual(record["stats"], tuple(params[1:6]))
        self.assertEqual(editor.card_owned(bytes(data)), editor.CARD_COUNT)
        self.assertEqual(editor.missing_combos(bytes(data)), [])

    def test_unlock_needs_free_slots(self):
        data = bytearray(editor.read_bytes(self.path))
        record = bytearray(editor.BKN_STRIDE)
        record[0] = 1
        for slot in range(editor.BKN_SLOTS):
            off = editor.BKN_BASE + slot * editor.BKN_STRIDE
            data[off:off + editor.BKN_STRIDE] = record
        with self.assertRaises(editor.SaveError):
            editor.add_bakugan(data, editor.missing_combos(bytes(data)))

    def test_add_unknown_species_rejected(self):
        data = bytearray(editor.read_bytes(self.path))
        with self.assertRaises(editor.SaveError):
            editor.add_bakugan(data, [(200, 0)])

    def test_cards(self):
        data = bytearray(editor.read_bytes(self.path))
        self.assertEqual(editor.card_owned(bytes(data)), 5)
        self.assertEqual(sum(editor.card_groups(bytes(data))), 5)
        editor.unlock_cards(data)
        self.assertEqual(editor.card_owned(bytes(data)), editor.CARD_COUNT)
        self.assertEqual(sum(editor.card_groups(bytes(data))), editor.CARD_COUNT)

    def test_rejects_bad_magic(self):
        bad = self.dir / "BAD.BIN"
        bad.write_bytes(b"XXXX" + bytes(100))
        with self.assertRaises(editor.SaveError):
            editor.read_bytes(bad)

    def test_rejects_truncated(self):
        tiny = self.dir / "TINY.BIN"
        tiny.write_bytes(editor.MAGIC + bytes(16))
        with self.assertRaises(editor.SaveError):
            editor.read_bytes(tiny)

    def test_atomic_write_and_backup(self):
        data = bytearray(editor.read_bytes(self.path))
        struct.pack_into(">I", data, editor.BP_OFFSET, 777)
        backup = editor.write_save(self.path, bytes(data))
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.read_bytes(), make_save())
        self.assertEqual(editor.read_bytes(self.path), bytes(data))
        self.assertFalse((self.dir / "PLAYER.BIN.tmp").exists())
        self.assertEqual(editor.u32(editor.read_bytes(self.path), editor.BP_OFFSET), 777)

    def test_size_change_rejected(self):
        data = editor.read_bytes(self.path)[:-1]
        with self.assertRaises(editor.SaveError):
            editor.write_save(self.path, data)
        self.assertEqual(editor.read_bytes(self.path), make_save())

    def test_backups_are_pruned(self):
        data = bytes(make_save())
        for value in range(editor.BACKUPS_KEPT + 4):
            payload = bytearray(data)
            struct.pack_into(">I", payload, editor.BP_OFFSET, value)
            editor.write_save(self.path, bytes(payload))
        backups = list(self.dir.glob("PLAYER.BIN.bak-*"))
        self.assertLessEqual(len(backups), editor.BACKUPS_KEPT)

    def test_describe(self):
        info = editor.describe(self.path, "Manual")
        self.assertIsNotNone(info)
        self.assertEqual(info.profile, "Tester")
        self.assertEqual(info.slot, self.dir.name)

    def test_find_saves_in_folder(self):
        root = self.dir / "install"
        save_dir = root / "dev_hdd0" / "home" / "00000001" / "savedata" / "BLES00758-PLAYER-DATA-00"
        save_dir.mkdir(parents=True)
        (save_dir / "PLAYER.BIN").write_bytes(make_save("Yemih", 42))
        found = editor.find_saves(root)
        manual = [info for info in found if info.source == "Manual"]
        self.assertTrue(any(info.profile == "Yemih" for info in manual))

    def test_game_process_filter_ignores_editor(self):
        self.assertTrue(editor._is_game_process_name("BakuganRecomp.exe"))
        self.assertTrue(editor._is_game_process_name("BakuganLauncher.exe"))
        self.assertTrue(editor._is_game_process_name("Bakugan Battle Brawlers.exe"))
        self.assertFalse(editor._is_game_process_name("BakuganSaveEditor.exe"))
        self.assertFalse(editor._is_game_process_name("python.exe"))


if __name__ == "__main__":
    unittest.main()
