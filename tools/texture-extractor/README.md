# Bakugan Texture Extractor

Optional tool for **Bakugan: Battle Brawlers** on the PS3 recomp (`BLES00758` /
`BLUS30356`). It extracts decodable RSX/GTF textures from your own `D00.BIN` /
`D00.ARC` as PNG files named with the exact 16-character RSX content hash used
by `%LOCALAPPDATA%\BakuganRecomp\mods\custom_textures\`.

The tool ships **no game code or game data**, only the extractor. It reads your
own disc dump and never modifies `D00.BIN`, `D00.ARC` or `EBOOT.elf`.

|  |  |
| --- | --- |
| Release | `texture-extractor-2.1.0` |
| Asset | `bakugan-texture-extractor-2.1.0.zip` |
| Contents | `BakuganTextureExtractor/BakuganTextureExtractor.exe` + runtime (`fast_fnv.dll`, `portrait_patch_bridge.dll`), `README.md`, `LICENSE`, `NOTICE.md`, `source/` |
| Port minimum | `1.5.3` (adds `custom_textures` PNG overrides) |
| Version | `2.1.0` |

## Quick start (EXE, no Python needed)

1. Install it from the launcher's **Mods** tab, or download the ZIP and extract
   it. Run `BakuganTextureExtractor\BakuganTextureExtractor.exe`.
2. The game folder is detected automatically (`D00.BIN` + `D00.ARC`). Use
   **Browse...** if your dump is elsewhere.
3. Choose the output folder. For example `Documents\BakuganTextureExtractor`.
4. Pick a section (**All Elements**, **Extract 2D Elements** or **Extract 3D
   Elements**) and tick the groups you want. The 2D and 3D sections have their
   own checkboxes, including the new **Bakugan Portraits (Extra Attributes)**
   and **Bakugan (3D Extra Attributes)** groups for runtime-recolored variants.
   You can also type a path filter such as `spani/shop` or `card/`.
5. Press **Extract textures**. Use **Stop** to cancel at any time.
6. Press **Open output folder** to see the PNGs and `manifest.tsv`.

Extracted files are grouped by their D00 folder and named like:
`837a..._BG_font_a_01_1024x1024_fmt88.png`. The **first 16 characters are the
RSX texture hash** used by the game.

### Extra attribute variants (recolored)

Besides the base textures stored in `D00.BIN`/`D00.ARC`, the port generates
extra attribute Bakugan variants at runtime (for example **Aquos Dragonoid**).
The extractor reproduces that runtime recoloring with
`portrait_patch_bridge.dll`, built from the port's `portrait_patch.h`, so the
resulting hashes match the game exactly. They are saved in separate folders:

- `2D/Portraits_Recolored/<Species>/<Attr>/` — extra attribute portraits
  (e.g. `2D/Portraits_Recolored/00_Dragonoid/Aquos/`). On the PAL test dump
  this adds 333 PNGs.
- `3D/Bakugan_Recolored/<Species>/<Attr>/` — extra attribute 3D Bakugan
  textures (e.g. `3D/Bakugan_Recolored/00_Dragonoid/Aquos/`). On the PAL test
  dump this adds 710 PNGs across 112 species/attribute folders.

The species/attribute mapping comes from the `ModelTable` in `EBOOT.elf` (PAL
and NTSC-U addresses are handled, with a fallback if `EBOOT.elf` is missing).
Species 66 (Naga) is excluded, and the special cases Preyas, Manion, Fortress
Darkus and Terrorclaw Ventus are handled by `portrait_patch.h`. Normal 3D
Bakugan extraction also applies the runtime legacy model patch to native
`bakugan/*_2.bin` containers, so those textures match the game too.

Example exact hashes for Aquos Dragonoid (PAL):
portraits `ba350e3a2d39056d`, `b6ccc1f6a9752ea4`, `198e96f8311c0c7b`; 3D
diffuse `c38cd81ff4ef151c` (`00_Dragonoid_P_WA`),
`502796441e0956f7` (`00_dragonoid_u_1_WA`), `40ea76bcc4c12451`
(`00_dragonoid_u_2_WA`), `5114b5ce4285ec01` (`00_dragonoid_u_3_WA`),
`c10d2ce3078d1a83` (`00_dragonoid_u_4_WA`). Shared normal/ramp hashes
(`1a92db9fd85df30f`, `512a911b17cb0e5b`) stay unchanged.

The extractor reads only the base disc dump (`D00.BIN`, `D00.ARC`, `EBOOT.elf`)
plus those runtime attribute recolors. Optional mod overlays in `mods/` (for
example White Naga or Alpha Hydranoid overlays) are **not** part of D00
extraction and are not read by this tool; those mods use their own overlay
files. If `portrait_patch_bridge.dll` is missing, the two extra groups show a
warning and are skipped.

## Edit a texture and use it in the game

1. Close the game before replacing custom textures.
2. Edit an extracted PNG with Paint, GIMP, Photoshop, Krita, etc. Keep the
   **same width and height** as the original; the game matches the guest texture
   size and hash. Save as PNG (RGBA).
3. Keep the 16-character hash at the start of the filename, or let the tool do
   it for you:
   - In the extractor press **Install PNG(s) to custom_textures...** and select
     your edited PNG(s). The file is copied as `<hash>.png` to
     `%LOCALAPPDATA%\BakuganRecomp\mods\custom_textures\`.
   - Or copy it manually. The custom textures folder must be **flat** (no
     subfolders), and the filename must be `<16-hex-hash>.png`, e.g.
     `537077cfa8b8b7d4.png`.
4. Start the game with `BakuganLauncher.exe`. Custom PNGs work even when the
   HD texture pack is disabled, and override the HD pack for that hash.
5. To remove a custom texture, delete its `<hash>.png` from
   `mods\custom_textures`.

If you use Recomp Store with a custom library/data folder, the launcher may
redirect `data_dir.txt` or `RECOMPLAUNCHER_DATA`. The extractor uses the same
resolution automatically; manually the folder is `<data root>\mods\custom_textures`.

### Where custom textures live

- Standard install: `%LOCALAPPDATA%\BakuganRecomp\mods\custom_textures\`
- If `%LOCALAPPDATA%\BakuganRecomp\data_dir.txt` points elsewhere, use that
  folder instead of `%LOCALAPPDATA%\BakuganRecomp`.
- If `RECOMPLAUNCHER_DATA` is set, use that folder.

The game scans `mods\custom_textures\*.png` with names starting with 16 hex
characters. It does **not** recurse into subfolders, so do not copy the
category subfolders themselves.

## Groups and output

| Section | Group id | Output folder |
| --- | --- | --- |
| 2D | `ui` | `2D/UI` |
| 2D | `portraits` | `2D/Portraits` |
| 2D | `fonts` | `2D/Fonts` |
| 2D | `cards` | `2D/Cards` |
| 2D | `story_2d` | `2D/Story_Backgrounds` |
| 2D | `bakugan_2d` | `2D/Bakugan` |
| 2D | `portraits_recolored` | `2D/Portraits_Recolored/<Species>/<Attr>` |
| 2D | `system` | `2D/System` |
| 2D | `other_2d` | `2D/Other` |
| 3D | `bakugan_3d` | `3D/Bakugan/<Species>` |
| 3D | `bakugan_recolored` | `3D/Bakugan_Recolored/<Species>/<Attr>` |
| 3D | `characters_3d` | `3D/Playable_Characters` |
| 3D | `character_creator` | `3D/Character_Creator` |
| 3D | `battlefields` | `3D/Battlefields` |
| 3D | `story_3d` | `3D/Story_Backgrounds` |
| 3D | `effects` | `3D/Effects` |
| 3D | `shaders` | `3D/Shaders` |
| 3D | `battle_common` | `3D/Battle_Common` |
| 3D | `other_3d` | `3D/Other` |

Each extraction also writes `manifest.tsv`:
`hash  group  d00_path  gtf_name  w  h  fmt  base_fmt  png`.

Known coverage on PAL `BLES00758`: 3435 unique PNGs from the base D00 data,
including all 76 hashes in the known HD pack list, plus 333 extra attribute
portrait PNGs and 710 extra attribute 3D PNGs (112 species/attribute folders)
from the runtime recoloring path. NTSC-U `BLUS30356` uses the same D00 format
and container parser. Non-texture prefixes (`movie/`, `sound/`, `MoAni/`,
`talk_script/`, `shaders/`) are skipped to save time.

## CLI (from source)

Requirements: Python 3.9+ and Pillow (`py -3 -m pip install "pillow>=10"`).
Run `run.cmd` for the GUI, or:

```bat
py -3 bakugan_texture_extractor.py --list-groups
py -3 bakugan_texture_extractor.py --mode 2d --out dumped_2d
py -3 bakugan_texture_extractor.py --groups cards,ui --out dumped_cards_ui
py -3 bakugan_texture_extractor.py --groups portraits_recolored --out dumped_recolored
py -3 bakugan_texture_extractor.py --groups bakugan_recolored --out dumped_recolored_3d
py -3 bakugan_texture_extractor.py --filter "spani/shop" --out dumped_shop
py -3 bakugan_texture_extractor.py --mode all --out dumped_textures
py -3 bakugan_texture_extractor.py --install-png edited.png
py -3 bakugan_texture_extractor.py --selftest
```

Options: `--game PATH`, `--out DIR`, `--mode all|2d|3d`,
`--groups ID[,ID...]`, `--filter TEXT`, `--flat`, `--list-groups`,
`--install-png PNG...`, `--custom-textures-dir`, `--selftest`, `--version`.

## Speed and native DLLs

The exact hash (`ui_tex_content_hash`) is FNV-1a 64-bit over
`<III (w, h, base_format)` plus level-0 bytes. A pure Python loop over the whole
disc is slow, so the release bundles `fast_fnv.dll` (C) next to the EXE. The
script automatically falls back to pure Python if the DLL is absent or
`BAKUGAN_TEX_NATIVE=0` is set.

`portrait_patch_bridge.dll` is the C++ bridge compiled from
`portrait_patch_bridge.cpp` + the port's `portrait_patch.h` snapshot. It
reproduces the port's runtime extra attribute recoloring (portraits and 3D
models) and the legacy model container patch. If it is missing or
`BAKUGAN_TEX_PATCH_BRIDGE=0` is set, base extraction still works and the two
extra attribute groups are skipped with a warning.

## Build and tests

From this folder, with `clang-cl` on `PATH` (Visual Studio LLVM) and Python
3.12 with Pillow + Nuitka:

```powershell
.\build_release.ps1 -Version 2.1.0
```

The script refreshes the `portrait_patch.h` snapshot from
`bakugan-recomp/portrait_patch.h` when it is available, compiles `fast_fnv.dll`
and `portrait_patch_bridge.dll`, builds the standalone EXE folder
`BakuganTextureExtractor\` with both DLLs next to the EXE, runs `--selftest`,
and stages `dist\bakugan-texture-extractor-2.1.0.zip` with `source\`,
`README.md`, `LICENSE` and `NOTICE.md`. The `source\` folder contains
`bakugan_texture_extractor.py`, `gui_app.py`, `fast_fnv.c`,
`portrait_patch_bridge.cpp`, `portrait_patch.h`, `run.cmd`,
`build_release.ps1`, `version.txt`, `README.md`, `tests/` and `assets/`.

Headless tests (no game dump needed):

```bat
py -3 -m unittest discover -s tests -v
```

The integration test for the extra attribute groups runs only when a local
game dump (`D00.BIN`/`D00.ARC`) and `portrait_patch_bridge.dll` are present;
on CI it is skipped cleanly.

## Safety / notes

- The extractor is read-only with respect to the game dump. It only writes into
  the selected output folder, or into `mods\custom_textures` when you press
  **Install PNG(s)** / use `--install-png`.
- No game data is bundled; everything is generated locally from your own dump.
- Mod overlays in `mods/` (e.g. White Naga, Alpha Hydranoid) are not part of
  D00 extraction and are not read by the extractor. Only the base dump and the
  port's runtime attribute recolors are extracted.
- The executable is not code-signed, so Windows SmartScreen may ask for
  confirmation the first time.
- Do not share extracted PNGs unless they come from your own copy of the game.
- If a PNG does not appear in game: check the filename starts with the exact
  16 hex hash, the file is directly inside `mods\custom_textures` (no
  subfolder), dimensions match, and the game was restarted.

---

## Español

Extractor opcional para **Bakugan: Battle Brawlers** del port de PS3
(`BLES00758` / `BLUS30356`), versión **2.1.0**. Extrae las texturas RSX/GTF de
tu propio `D00.BIN` / `D00.ARC` a PNG con el hash RSX exacto de 16 caracteres
que usa `%LOCALAPPDATA%\BakuganRecomp\mods\custom_textures\`. No incluye datos
del juego ni modifica el dump.

### Uso rápido (EXE)

1. Instálalo desde **Mods** del launcher o descomprime el ZIP y ejecuta
   `BakuganTextureExtractor\BakuganTextureExtractor.exe`.
2. La carpeta del juego se detecta sola. Si no, usa **Browse...**.
3. Elige la carpeta de salida, una sección (**All Elements**, **Extract 2D
   Elements** o **Extract 3D Elements**) y las casillas de los grupos que
   quieras. Las secciones 2D y 3D tienen sus propias casillas, incluidas
   **Bakugan Portraits (Extra Attributes)** y **Bakugan (3D Extra Attributes)**
   para las variantes recoloreadas en tiempo de ejecución. También puedes
   escribir un filtro de ruta (`spani/shop`).
4. Pulsa **Extract textures** y luego **Open output folder**.

Los PNG se guardan por carpetas de D00 con un nombre como
`537077cfa8b8b7d4_BG_font_a_02_1024x1024_fmt85.png`. Los **16 primeros
caracteres son el hash RSX**.

### Variantes de atributo extra (recoloreadas)

Además de las texturas base de `D00.BIN`/`D00.ARC`, el port genera en tiempo de
ejecución variantes de atributo extra (por ejemplo **Aquos Dragonoid**). El
extractor reproduce ese recoloreado con `portrait_patch_bridge.dll`, compilado a
partir de `portrait_patch.h` del port, de modo que los hashes coinciden
exactamente con el juego. Se guardan en carpetas propias:

- `2D/Portraits_Recolored/<Species>/<Attr>/` — retratos de atributo extra (p. ej.
  `2D/Portraits_Recolored/00_Dragonoid/Aquos/`). En el dump PAL de prueba añade
  333 PNG.
- `3D/Bakugan_Recolored/<Species>/<Attr>/` — texturas 3D de Bakugan de atributo
  extra (p. ej. `3D/Bakugan_Recolored/00_Dragonoid/Aquos/`). En el dump PAL de
  prueba añade 710 PNG en 112 carpetas especie+atributo.

El mapeo especie/atributo sale de `ModelTable` en `EBOOT.elf` (con direcciones
PAL y NTSC-U, y un fallback si falta `EBOOT.elf`). La especie 66 (Naga) se
excluye y los casos especiales Preyas, Manion, Fortress Darkus y Terrorclaw
Ventus los resuelve `portrait_patch.h`. La extracción 3D normal de Bakugan
también aplica el parche runtime legacy a los contenedores nativos
`bakugan/*_2.bin`, así que esas texturas también coinciden con el juego.

Hashes exactos de ejemplo para Aquos Dragonoid (PAL): retratos
`ba350e3a2d39056d`, `b6ccc1f6a9752ea4`, `198e96f8311c0c7b`; difusas 3D
`c38cd81ff4ef151c` (`00_Dragonoid_P_WA`), `502796441e0956f7`
(`00_dragonoid_u_1_WA`), `40ea76bcc4c12451` (`00_dragonoid_u_2_WA`),
`5114b5ce4285ec01` (`00_dragonoid_u_3_WA`), `c10d2ce3078d1a83`
(`00_dragonoid_u_4_WA`). Los hashes compartidos de normal/ramp
(`1a92db9fd85df30f`, `512a911b17cb0e5b`) no cambian.

El extractor lee solo el dump base (`D00.BIN`, `D00.ARC`, `EBOOT.elf`) más esos
recoloreados de atributo del runtime. Los overlays de mods opcionales en
`mods/` (por ejemplo White Naga o Alpha Hydranoid) **no** forman parte de la
extracción de D00 y este tool no los lee; esos mods usan sus propios archivos
overlay. Si falta `portrait_patch_bridge.dll`, los dos grupos extra muestran un
aviso y se omiten.

### Editar un PNG y aplicarlo

1. Cierra el juego antes de copiar texturas personalizadas.
2. Edita el PNG en Paint, GIMP, Photoshop o Krita manteniendo el **mismo ancho
   y alto**. Guarda en PNG (RGBA).
3. Pulsa **Install PNG(s) to custom_textures...** en el extractor y elige tu
   PNG editado: lo copiará como `<hash>.png` a
   `%LOCALAPPDATA%\BakuganRecomp\mods\custom_textures\`.
   - También puedes copiarlo a mano con el nombre exacto
     `<hash>.png`, por ejemplo `537077cfa8b8b7d4.png`.
   - La carpeta `custom_textures` debe ser **plana, sin subcarpetas**.
4. Abre el juego desde `BakuganLauncher.exe`. Las texturas personalizadas
   funcionan aunque el pack HD esté desactivado y sustituyen al pack HD para ese
   hash.
5. Para quitar una textura personalizada, borra su `<hash>.png` de
   `custom_textures`.

Si usas Recomp Store con otra carpeta de datos, el launcher puede redirigirla
con `data_dir.txt` o `RECOMPLAUNCHER_DATA`; el extractor resuelve la misma ruta
automáticamente. Si copias a mano, usa `<carpeta de datos>\mods\custom_textures`.

### CLI desde código

```bat
py -3 bakugan_texture_extractor.py --list-groups
py -3 bakugan_texture_extractor.py --mode 2d --out texturas_2d
py -3 bakugan_texture_extractor.py --groups cards,ui --out texturas_cartas_ui
py -3 bakugan_texture_extractor.py --groups portraits_recolored --out retratos_recoloreados
py -3 bakugan_texture_extractor.py --groups bakugan_recolored --out bakugan_recoloreado
py -3 bakugan_texture_extractor.py --mode all --out texturas_todas
py -3 bakugan_texture_extractor.py --install-png editada.png
```

Pruebas sin volcado del juego: `py -3 -m unittest discover -s tests -v`.
La prueba de integración de los grupos extra solo se ejecuta si hay dump local
(`D00.BIN`/`D00.ARC`) y `portrait_patch_bridge.dll`; en CI se salta.
Para compilar el EXE y el ZIP: `.\build_release.ps1 -Version 2.1.0` (compila
`fast_fnv.dll` y `portrait_patch_bridge.dll`, y el ZIP incluye ambos DLL en la
app y en `source/` junto a `gui_app.py`, `portrait_patch_bridge.cpp` y el
snapshot `portrait_patch.h`). No se incluye ningún dato del juego; los overlays
de mods en `mods/` no forman parte de la extracción de D00.
