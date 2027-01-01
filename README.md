# Bakugan: Battle Brawlers PS3 Recomp — Mods

Optional community content for the **Bakugan: Battle Brawlers PS3 Recomp** port.
This repository holds **mods only**: no game code, no game data, no disc images.

Every game still needs the player's own copy of the game, and the port itself is
at <https://github.com/Mauryln/Bakugan-Battle-Brawlers-PS3-recomp>.

## HD texture pack

Upscaled scenery, HUD and effects (74 textures, BC7, generated from the player's
own dump). It is optional: install it from RecompLauncher's Easy Setup tick, or
download the zip from the release and extract it into the game's `{data}` folder.
Turn it off in RecompLauncher's settings, or remove `hd_textures/`.

| | |
|---|---|
| Release | `hd-textures-1.0` |
| Asset | `bakugan-hd-textures-1.0.zip` (~68 MB) |
| Contents | `hd_textures/manifest.json`, `hd_textures/*.dds`, `readme.txt` |
| Port minimum | 1.5.1.1 |

The pack is derivative artwork of the game. Keep it for personal use with a copy
of the game you own; do not sell it or bundle it with a game image.

## Save editor

Optional, unofficial editor for the player's own `PLAYER.BIN`: BP, Bakugan stats,
G-power, full Bakugan and card unlock, album progress and a byte diff between
snapshots. It finds saves from both the direct GitHub install and the Recomp
Store library (including a custom library path), shows the profile name inside
each save, and lets you pick any other folder. No game code or game data is
shipped.

| | |
|---|---|
| Release | `save-editor-1.1` |
| Asset | `bakugan-save-editor-1.1.zip` |
| Contents | `BakuganSaveEditor.exe`, `README.md`, `LICENSE`, `NOTICE.md`, `source/`, `docs/` |
| Port minimum | any version that writes `PLAYER.BIN` |

Full unlock warns that some combinations can show as `COM_*_DUMMY` entries or not
count in the album; a backup is always written first.

### VirusTotal

Both artifacts returned **0 detections** on VirusTotal.

| File | SHA-256 | VirusTotal |
| --- | --- | --- |
| `bakugan-save-editor-1.1.zip` | `2f9c502238beb999b5683a2db61b2409541690f94f06de48a6abc674dee50752` | [0/66](https://www.virustotal.com/gui/file/2f9c502238beb999b5683a2db61b2409541690f94f06de48a6abc674dee50752) |
| `BakuganSaveEditor.exe` | `746152bbd32d3557e435cd80c73fab9d465c4364fdfa005499851c9bdd93d400` | [0/69](https://www.virustotal.com/gui/file/746152bbd32d3557e435cd80c73fab9d465c4364fdfa005499851c9bdd93d400) |

The executable is not code-signed, so Windows SmartScreen can still ask for
confirmation the first time.

Source code, save layout, build steps and the hash table are in
[`tools/save-editor`](tools/save-editor/README.md).

![Save editor](tools/save-editor/docs/screenshot-bakugan.png)

## Texture extractor

Optional extractor for the player's own `D00.BIN` / `D00.ARC` (and `EBOOT.elf`
for the attribute table). It exports decodable RSX/GTF textures as PNG named
with their exact 16-character RSX content hash, organized into friendly folders
(`2D/UI`, `2D/Cards`, `2D/Bakugan`, `2D/Portraits`, `3D/Bakugan`,
`3D/Playable_Characters`, `3D/Battlefields`, ...). It also reproduces the
port's runtime extra attribute variants bit-for-bit (via a small
`portrait_patch_bridge.dll` built from `portrait_patch.h`), e.g. **Aquos
Dragonoid** portraits and 3D model textures, under `2D/Portraits_Recolored` and
`3D/Bakugan_Recolored`. Works with PAL `BLES00758` and NTSC-U `BLUS30356`; it
never modifies the dump.

The GUI is in English with three sections: **Extract Everything**, **Extract 2D
Elements** and **Extract 3D Elements** (selectable groups including Bakugan,
Playable Characters, Battlefields, extra attribute variants, etc.). Edit an
extracted PNG (same size) and press **Install PNG(s) to custom_textures...**, or
copy it flat as `<hash>.png` into `mods\custom_textures` and restart the game.
No game code or game data is shipped. Installed mod overlays such as White Naga
or Alpha Hydranoid are not part of this D00 extraction.

| | |
|---|---|
| Release | `texture-extractor-2.1.0` |
| Asset | `bakugan-texture-extractor-2.1.0.zip` (~18 MB) |
| Contents | `BakuganTextureExtractor/BakuganTextureExtractor.exe` + runtime + DLLs, `README.md`, `LICENSE`, `NOTICE.md`, `source/` |
| Port minimum | 1.5.3 (adds `custom_textures` overrides) |

Verified on PAL BLES00758: 4492 files including 3435 native GTF textures, 333
extra attribute portraits, 710 extra attribute 3D textures (112 species/attr
folders) and 3 system PNGs; all 76 known HD pack hashes included; Aquos
Dragonoid hashes match the runtime `portrait_patch.h` output bit-for-bit. Full
instructions in Spanish and English are in
[`tools/texture-extractor/README.md`](tools/texture-extractor/README.md).

### VirusTotal

Both artifacts returned **0 detections** on VirusTotal.

| File | SHA-256 | VirusTotal |
| --- | --- | --- |
| `bakugan-texture-extractor-2.1.0.zip` | `091c06480718adfd27442a96b373abccd983f9eb2fd6b50f802fd78498621f21` | [0/74](https://www.virustotal.com/gui/file/091c06480718adfd27442a96b373abccd983f9eb2fd6b50f802fd78498621f21) |
| `BakuganTextureExtractor.exe` | `11d7646a94a22f702312c11159eddefbd1f32a24f65c9db8ee8a79e16216288a` | [0/74](https://www.virustotal.com/gui/file/11d7646a94a22f702312c11159eddefbd1f32a24f65c9db8ee8a79e16216288a) |

## Generating the pack

The zip is built by the port's tools from a local dump of the player's own copy:

```powershell
python tools\hd_manifest_union.py
python tools\hd_pack_bake.py --manifest diagnostics\hd_dump\manifest-union.tsv `
    --install bakugan-recomp\assets\hd_textures
python tools\hd_pack_release.py --version 1.0
```

`hd_pack_release.py` prints the `prepare.options` fragment (URL + SHA-256) used by
`recomplauncher.json` in the port. Upload the generated zip to a release in this
repository; nothing else is needed.

## Arena Enhancement

Optional launcher plugin for **Arena Enhancement** (`arena_continua`), created by
**Placionda** (<https://www.youtube.com/@placionda>), author of the PT-BR
translation mod. It keeps players visible during arena presentations, removes
arena depth of field and animates throws with private banks generated from the
player's own D00 dump. Install and enable it from the launcher's Mods tab, then
restart the launcher. Works on Recomp 1.5.3.2 for PAL BLES00758 and NTSC-U
BLUS30356.

| | |
|---|---|
| Release | `arena-enhancement-1.3` |
| Asset | `bakugan-arena-continua-1.3.zip` |
| Contents | `arena_continua/mod.json`, `arena_continua/BakuganArena.dll` |
| Port minimum | 1.5.3.2 |

## Playable White Naga

Playable White Naga (`white_naga`, v1.3) with upgraded articulated model, Phase 2
Void Core + spiraling beam attack VFX and custom SFX banks (`5491.bin` / `5537.bin`).
Compatible with PAL `BLES00758` and NTSC-U `BLUS30356`.

Special thanks and full credit to **`@nsyds0096`** (Discord) for providing the
White Naga model — without her, this mod would not have been possible.

| | |
|---|---|
| Release | `white-naga-1.3` |
| Asset | `bakugan-white-naga-1.3.zip` |
| Credits | `@nsyds0096` (Discord) — White Naga model |
| Port minimum | 1.5.3 |

## Female Protagonist (`female_mc`)

Standalone native GLB modular protagonist mod (`female_mc`, v1.1) with 24 wardrobe
selectors, attribute colors, adapted animations, UI icons and all 137 voices across
7 languages. Requires PAL `BLES00758` and Recomp `1.5.3.3+`.

Special thanks and full credit to **`@nsyds0096`** (Discord) for providing the
outfit designs for the Female MC mod — without her, this mod would not have been
possible.

| | |
|---|---|
| Release | `female-mc-1.1` |
| Asset | `bakugan-female-mc-1.1.zip` |
| Credits | `@nsyds0096` (Discord) — Female MC outfit designs |
| Port minimum | 1.5.3.3 |
