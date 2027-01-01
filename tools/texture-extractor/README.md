# Bakugan Texture Extractor

Optional tool for **Bakugan: Battle Brawlers** on the PS3 recomp (`BLES00758` /
`BLUS30356`). It extracts decodable RSX/GTF textures from your own `D00.BIN` /
`D00.ARC` as PNG files named with the exact 16-character RSX content hash used
by `%LOCALAPPDATA%\BakuganRecomp\mods\custom_textures\`.

The tool ships **no game code or game data**, only the extractor. It reads your
own disc dump and never modifies `D00.BIN`, `D00.ARC` or `EBOOT.elf`.

|  |  |
| --- | --- |
| Release | `texture-extractor-1.0.0` |
| Asset | `bakugan-texture-extractor-1.0.0.zip` |
| Contents | `BakuganTextureExtractor/BakuganTextureExtractor.exe` + runtime, `README.md`, `LICENSE`, `NOTICE.md`, `source/` |
| Port minimum | `1.5.3` (adds `custom_textures` PNG overrides) |

## Quick start (EXE, no Python needed)

1. Install it from the launcher's **Mods** tab, or download the ZIP and extract
   it. Run `BakuganTextureExtractor\BakuganTextureExtractor.exe`.
2. The game folder is detected automatically (`D00.BIN` + `D00.ARC`). Use
   **Browse...** if your dump is elsewhere.
3. Choose the output folder. For example `Documents\BakuganTextureExtractor`.
4. Pick **All categories** or one/more categories:
   `spani` (UI screens), `bakugan`, `card`, `battlefield`, `player`, `story`,
   `font`, `effect`, `other`. You can also type a path filter such as
   `spani/shop` or `card/`.
5. Press **Extract textures**. Use **Stop** to cancel at any time.
6. Press **Open output folder** to see the PNGs and `manifest.tsv`.

Extracted files are grouped by their D00 folder and named like:
`837a..._BG_font_a_01_1024x1024_fmt88.png`. The **first 16 characters are the
RSX texture hash** used by the game.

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

## Categories and output

| Category | D00 paths |
| --- | --- |
| `spani` | `spani/` (all localized UI banks: menus, HUD, shop, story UI...) |
| `bakugan` | `bakugan/`, `texture/bakugan/` |
| `card` | `texture/card/` |
| `battlefield` | `battlefield/` |
| `player` | `player/` |
| `story` | `story/`, `story_bg/`, `texture/story_bg_2D/`, `texture/shootorder_bg_2D/` |
| `font` | `font/` |
| `effect` | `effect/`, `model/` |
| `other` | anything else with textures |

Each extraction also writes `manifest.tsv`:
`hash  d00_path  gtf_name  w  h  fmt  base_fmt  png`.

Known coverage on PAL `BLES00758`: 3435 unique PNGs, including all 76 hashes in
the known HD pack list. NTSC-U `BLUS30356` uses the same D00 format and
container parser. Non-texture prefixes (`movie/`, `sound/`, `MoAni/`,
`talk_script/`, `shaders/`) are skipped to save time.

## CLI (from source)

Requirements: Python 3.9+ and Pillow (`py -3 -m pip install "pillow>=10"`).
Run `run.cmd` for the GUI, or:

```bat
py -3 bakugan_texture_extractor.py --list-categories
py -3 bakugan_texture_extractor.py --category spani --out dumped_ui
py -3 bakugan_texture_extractor.py --category bakugan,card --out dumped_bakugan
py -3 bakugan_texture_extractor.py --filter "spani/shop" --out dumped_shop
py -3 bakugan_texture_extractor.py --category all --out dumped_textures
py -3 bakugan_texture_extractor.py --install-png edited.png
py -3 bakugan_texture_extractor.py --selftest
```

Options: `--game PATH`, `--out DIR`, `--category NAME[,NAME...]`,
`--filter TEXT`, `--flat`, `--list-categories`, `--install-png PNG...`,
`--custom-textures-dir`, `--selftest`, `--version`.

## Speed and native FNV

The exact hash (`ui_tex_content_hash`) is FNV-1a 64-bit over
`<III (w, h, base_format)` plus level-0 bytes. A pure Python loop over the whole
disc is slow, so the release bundles `fast_fnv.dll` (C) next to the EXE. The
script automatically falls back to pure Python if the DLL is absent or
`BAKUGAN_TEX_NATIVE=0` is set.

## Build and tests

From this folder, with `clang-cl` on `PATH` (Visual Studio LLVM) and Python
3.12 with Pillow + Nuitka:

```powershell
.\build_release.ps1 -Version 1.0.0
```

The script compiles `fast_fnv.dll`, builds the standalone EXE folder
`BakuganTextureExtractor\`, runs `--selftest`, and stages
`dist\bakugan-texture-extractor-1.0.0.zip` with `source\`, `README.md`,
`LICENSE` and `NOTICE.md`.

Headless tests (no game dump needed):

```bat
py -3 -m unittest discover -s tests -v
```

## Safety / notes

- The extractor is read-only with respect to the game dump. It only writes into
  the selected output folder, or into `mods\custom_textures` when you press
  **Install PNG(s)** / use `--install-png`.
- The executable is not code-signed, so Windows SmartScreen may ask for
  confirmation the first time.
- Do not share extracted PNGs unless they come from your own copy of the game.
- If a PNG does not appear in game: check the filename starts with the exact
  16 hex hash, the file is directly inside `mods\custom_textures` (no
  subfolder), dimensions match, and the game was restarted.

---

## Español

Extractor opcional para **Bakugan: Battle Brawlers** del port de PS3
(`BLES00758` / `BLUS30356`). Extrae las texturas RSX/GTF de tu propio
`D00.BIN` / `D00.ARC` a PNG con el hash RSX exacto de 16 caracteres que usa
`%LOCALAPPDATA%\BakuganRecomp\mods\custom_textures\`. No incluye datos del juego
ni modifica el dump.

### Uso rápido (EXE)

1. Instálalo desde **Mods** del launcher o descomprime el ZIP y ejecuta
   `BakuganTextureExtractor\BakuganTextureExtractor.exe`.
2. La carpeta del juego se detecta sola. Si no, usa **Browse...**.
3. Elige la carpeta de salida y las categorías (`spani`, `bakugan`, `card`,
   `battlefield`, `player`, `story`, `font`, `effect`, `other`) o **All
   categories**. También puedes escribir un filtro de ruta (`spani/shop`).
4. Pulsa **Extract textures** y luego **Open output folder**.

Los PNG se guardan por carpetas de D00 con un nombre como
`537077cfa8b8b7d4_BG_font_a_02_1024x1024_fmt85.png`. Los **16 primeros
caracteres son el hash RSX**.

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
py -3 bakugan_texture_extractor.py --category spani --out texturas_spani
py -3 bakugan_texture_extractor.py --category all --out texturas_todas
py -3 bakugan_texture_extractor.py --install-png editada.png
```

Pruebas sin volcado del juego: `py -3 -m unittest discover -s tests -v`.
Para compilar el EXE y el ZIP: `.\build_release.ps1 -Version 1.0.0`.
