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
