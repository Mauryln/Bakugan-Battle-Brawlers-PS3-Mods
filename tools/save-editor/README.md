# Bakugan Save Editor

Optional, unofficial save editor for **Bakugan: Battle Brawlers** on the PS3
recomp (`BLES00758` / `BLUS30356`). It edits the player's own `PLAYER.BIN`: BP,
Bakugan stats, G-power and inspection tools. It ships no game code, no game data
and no disc image, and it is not part of the port's build.

|  |  |
| --- | --- |
| Release | `save-editor-1.1` |
| Asset | `bakugan-save-editor-1.1.zip` |
| Contents | `BakuganSaveEditor/BakuganSaveEditor.exe` + runtime, `README.md`, `LICENSE`, `NOTICE.md`, `source/`, `docs/` |
| Port minimum | any version that writes `PLAYER.BIN` |

The zip is self-contained: extract it whole and run
`BakuganSaveEditor\BakuganSaveEditor.exe` (it needs the DLLs and `tcl`/`tk`
folders next to it). `source/` holds the same script plus `run.cmd` if you prefer
to run it with Python instead.

![Overview](docs/screenshot-overview.png)

![Bakugan table](docs/screenshot-bakugan.png)

## Where it finds saves

The editor scans the known install layouts and shows every save it finds in a
dropdown, with the **profile name stored inside the save**, the slot folder and
when it was last written:

- **Installed directly from GitHub:**
  `%LOCALAPPDATA%\BakuganRecomp\dev_hdd0\home\<user>\savedata\*\PLAYER.BIN`
- **Installed through Recomp Store:** the library root is read from
  `%APPDATA%\com.recomplauncher.app\library.json`, so a custom library path is
  picked up automatically:
  `<library>\bakugan-battle-brawlers-ps3-recomp\recompdata\dev_hdd0\home\<user>\savedata\*\PLAYER.BIN`
- **Linux data:** `~/.local/share/BakuganRecomp/dev_hdd0/home/<user>/savedata`
- **Portable installs:** a `savedata` folder next to the editor
- **Anything else:** `Open file…` for a `PLAYER.BIN`, or `Open folder…` to scan a
  folder you point at. `RECOMP_LIBRARY` overrides the library root.

The most recently written save is selected first, and the header always shows
which profile is being edited.

## What it edits

`PLAYER.BIN` is plain text-free binary (magic `BKN\0`, big-endian). Offsets were
verified against saves written by the game and the `BakuganParam` table in the
title:

| Offset | Type | Field |
|---|---|---|
| `0x00C4` | utf-16-be | Profile name (read only, shown in the header) |
| `0x27DC` | 188 bytes | Card collection, 0/1 per card (groups 36/32/31/25/28/36) |
| `0x2AAC` | u32 | Total earned BP |
| `0x2AB0` | u32 | Current BP (shop currency) |
| `0x02FF` | 20 B x 471 | Bakugan inventory |
| `+0` | u8 | Species id |
| `+4` | u8 | Attribute (0 Pyrus, 1 Aquos, 2 Subterra, 3 Haos, 4 Darkus, 5 Ventus) |
| `+5` | u16 BE | G-power |
| `+8` | 5 x u8 | Stats 1-5 (10-50) |
| `+13` | u8 | Level/flag |

- **BP:** set current BP and optionally raise total earned BP.
- **Bakugan:** table of owned entries with an attribute filter. Set stats on the
  selection or on everything (10-50), edit G-power per selection, or restore the
  G value from the game table.
- **Cards:** progress per album group. Flags are displayed but not written.
- **Unlock:** full Bakugan and card unlock (see below).
- **Advanced:** snapshots stored in `%LOCALAPPDATA%\BakuganSaveEditor\snapshots`
  with a byte-range diff.

The body has no checksum, so editing does not invalidate the save. Both bytes
`0x07` and `0x14` exist in the header stamp of otherwise identical saves.

## Safety

- Close the game first. It rewrites its save on exit and would overwrite the
  edit; the editor refuses to write while `*bakugan*` is running (the editor
  itself is excluded).
- Every write creates `PLAYER.BIN.bak-<timestamp>` next to the save, keeps the
  last 10, verifies the result byte by byte and replaces the file atomically.
- Size, magic and range checks abort before touching the file.
- The partner (Leonidas) is stored separately and is never modified.

## Full unlock

The **Unlock** page writes every supported species/attribute combination into the
free slots (241 entries for the current mod, using the G-power and stats from the
game's `BakuganParam` table) and marks all 188 album cards as owned. Both actions
are available from the CLI too.

> **Warning:** some entries can show up as `COM_BNAME_XX_DUMMY` /
> `COM_CNAME_XX_DUMMY`, or not count in the Bakugan album, when the game has no
> name, model or portrait for that combination. That is a limit of the game's
> tables, not a bug in the editor: the save is still valid and the shop keeps
> working, but part of the collection can look odd. A backup is written
> automatically, and **Advanced → Restore** puts the previous save back.

Both buttons ask for confirmation first. If the save has fewer free slots than
missing combinations, the editor aborts before writing anything.

![Unlock page](docs/screenshot-unlock.png)

## Command line

```bat
BakuganSaveEditor.exe --list
BakuganSaveEditor.exe --print
BakuganSaveEditor.exe --file "D:\copy\PLAYER.BIN" --set 9999999
BakuganSaveEditor.exe --max-stats --set-g 470
BakuganSaveEditor.exe --unlock-bakugan --unlock-cards
BakuganSaveEditor.exe --selftest
```

`--gui` opens the window with an optional `--file`. `--force` ignores the
running-game check. The mass unlocks print the `COM_*_DUMMY` warning but run;
they always write a backup first.

## Run from source

Python 3.8+ with Tkinter (the stock python.org Windows installer includes it):

```bat
py -3 bakugan_save_editor.py
run.cmd
```

## Build the executable and the zip

The executable is built with Nuitka in standalone mode (it compiles the Python
code with MSVC), which also keeps the antivirus heuristics quiet. Python 3.12,
Nuitka and a Visual Studio C++ toolchain are required.

```powershell
py -3.12 -m pip install --upgrade nuitka ordered-set zstandard
.\build_release.ps1 -Version 1.1
```

The script regenerates `assets/icon.ico` if needed, builds the standalone
`BakuganSaveEditor` folder with link-time optimization and the version resource,
runs `--selftest` on the result, stages `README.md`, `LICENSE`, `NOTICE.md`,
`docs/` and `source/`, and writes `dist\bakugan-save-editor-<version>.zip`,
printing its SHA-256. No UPX and no one-file packer: both trigger antivirus
heuristics.

## VirusTotal

The release was checked with the VirusTotal API:

| File | SHA-256 | VirusTotal |
| --- | --- | --- |
| `BakuganSaveEditor.exe` | `746152bbd32d3557e435cd80c73fab9d465c4364fdfa005499851c9bdd93d400` | [0/69](https://www.virustotal.com/gui/file/746152bbd32d3557e435cd80c73fab9d465c4364fdfa005499851c9bdd93d400) |

The zip is scanned per release; its SHA-256 and report are on the release page.

## Tests

```bat
py -3.12 bakugan_save_editor.py --selftest
py -3.12 -m unittest discover -s tests
```

They build a synthetic save and check parsing, BP, stats, G range, roster fill,
cards, rejection of bad magic/truncated files, size-change protection, atomic
replacement and backup pruning. No real save is touched.

## Troubleshooting

- **Windows SmartScreen / antivirus warning.** The executable is not code-signed.
  Choose "More info" → "Run anyway", or use the source in `source/` with Python.
  The release notes publish the SHA-256 for verification.
- **Save not detected.** Use `Open folder…` and pick the folder that contains
  `savedata`, or `Open file…` and pick `PLAYER.BIN` directly.
- **Several profiles.** Pick the one you want in the dropdown; the profile name
  in the header is the one that will be edited.
- **Edited values do not show in game.** The game may have overwritten the save
  on exit. Close it, edit, then start it again.

## License

MIT, see `LICENSE`. Not affiliated with the game's developers or publishers;
keep it for personal use with a copy of the game you own.
