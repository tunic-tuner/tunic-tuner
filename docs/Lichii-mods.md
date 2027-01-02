# Lichii mods (research)

Can the Remake tunic colors work **offline**, as a Lichii mod, without the [Tunic Bridge](Lichii.md) and its GDB stub? This page is the research (checked 2027-01-02 against Lichii [`build-457`](https://github.com/zortos293/Lichii/tree/build-457), and the public Mod Store listing). Nothing here is built yet.

**Short answer:** yes, as a **romfs mod that a small generator writes from the picker's colors and your own `.nup`**. The Mod Store and cheats cannot do it.

## The Mod Store

- **What it is:** a catalog browser. The default server is `https://lichii-api.zortos.me` (setting `mod_store_api_url`, shown as *Mod Store API base URL* under Advanced in Configure; [uisettings.h](https://github.com/zortos293/Lichii/blob/build-457/src/qt_common/config/uisettings.h), [configure_dialog.cpp](https://github.com/zortos293/Lichii/blob/build-457/src/lichii/configuration/configure_dialog.cpp)). Only `https`, or `http` on loopback, is accepted.
- **API:** plain `GET`, no sign-in, no key ([API.md](https://github.com/zortos293/Lichii/blob/build-457/tools/modstore-server/API.md)): `/healthz`, `/api/v1/games`, `/api/v1/mods?title_id=…&type=…&q=…`, `/api/v1/mods/{id}`, and for hosted mods `/api/v1/mods/{id}/versions/{v}/download`. A mod has `id`, `title_ids`, `type` (`graphics`, `fps`, `cheats`, `translation`, `gameplay`), `source`, `versions[]` with `build_id`, `game_version`, `sha256`. **There is no public upload and no account system**: an operator approves entries.
- **On offer for the OoT Remake (`0400486024DEC000`):** 15 mods, 13 graphics and 2 gameplay, **all links to GameBanana** (`source: gamebanana`, `versions` empty, compatibility `unverified`). Lichii downloads the ZIP from GameBanana and installs it when it holds an `exefs`/`romfs`/`cheats`/`romfslite`/`romfs_ext` folder. Player-model swaps (Linka, Linkle, Gerudo warrior, Zelda, Malon, 1998 Link), two armor swaps (Iron Knuckle over the Zora and Goron sets), UI and voice mods. **No tunic color mod, no cheats, no code patches** for this game. The store also has a GitHub source for pinned `.pchtxt`, `.ips` and cheat files, but none is listed for it.
- **Store installs** write the mod under the game's load folder with a `.lichii-mod-store.json` ownership file ([mod_store_install.cpp](https://github.com/zortos293/Lichii/blob/build-457/src/lichii/mod_store/mod_store_install.cpp)). The same folder works by hand, without the store.

## What a mod can do

Lichii's mod loader is yuzu/Eden's: `load/<title id>/<mod>/…`, one folder per mod, switched on and off in *Configure Game → Add-Ons* ([Mods.md](https://github.com/zortos293/Lichii/blob/build-457/docs/user/Mods.md), [patch_manager.cpp](https://github.com/zortos293/Lichii/blob/build-457/src/core/file_sys/patch_manager.cpp)). There is **no plugin or script system** and no per-mod options screen.

| Format | Changes texture bytes? | Colors chosen without rebuilding? |
| --- | --- | --- |
| `romfs/` (also `romfslite`, `romfs_ext`) layered over the game's files, at boot | **Yes**: a file with the same path wins. The `.nup` holds loose romfs trees, so the textures are `Tex/<name>.bntx.zs` ([remake_pkg.py](../bridge/remake_pkg.py)) | No: fixed until the files are written again and the game restarts |
| `exefs/<build id>.ips` / `.pchtxt` | Only the game's code (NSO), at load. Textures are not in it | No |
| `cheats/<build id>.txt` (dmnt format), run 12 times a second | Can write memory, and the write reaches the GPU like a GDB write, but see below | No: values are in the file |
| `exefs` `subsdk*` (Skyline-style plugins) | Native code could do anything, but needs a build of the code per game build | — |

**Cheats cannot recolor well.** A cheat holds at most 256 32-bit words of opcodes, 16 registers and no search command. Heap addresses change on every launch, and the textures are up to 1 MB each. The most it can do is fill a texture with one flat color, which loses the weave and the per-part detail.

## Designs compared

| | a. romfs mod from a generator | b. cheat or code patch | c. store-hosted mod |
| --- | --- | --- | --- |
| User does | Picks colors, runs the generator on their own `.nup`, ticks the mod in Add-Ons, restarts the game | Copies a cheat file, restarts | Installs from the store |
| Works with the bridge off | **Yes** | Yes | Yes |
| Per-part colors | **Yes**: one file per texture, every part of the [outfit map](Lichii.md#outfit-parts) | No (flat fills at best) | Only preset colorways |
| Colors changed | Regenerate, restart the game | Rewrite the file, restart | Pick another preset |
| Game update | Generator checks the texture bytes in the user's `.nup` against what it knows and refuses if they changed; an old mod left in place would paste old textures | Addresses break | Same as a, and `build_id` on the listing |
| Work | About a week: `.bntx` writer, zstd, generator, a live test | Not worth it | A GameBanana page; **recolored game textures are derived from the game and must not be published** |

## Recommendation

Build **a**, in this order:

1. **One live test first** (the person, in Lichii): put one hand-made replacement of a single texture into `load/0400486024DEC000/<mod>/romfs/Tex/` and look. It settles the three open questions: the romfs layer applies to the `.nup` build, the game accepts a `.bntx.zs` compressed **without** its zstd dictionary, and the boot time stays acceptable (Lichii unpacks and repacks the romfs when a mod has one).
2. **The generator**: `python -m bridge.lichii_mod --nup game.nup --out <load folder> --colors …` that reuses [remake_recolor.py](../bridge/remake_recolor.py) and the per-part map, writes only the textures that changed and a small manifest (game version, colors). Keep it free of bridge-only code, so it can become the standalone Lichii mod later.
3. **Picker side**: an *Export Lichii mod* button that hands the colors to the generator. The bridge stays for live chat colors.

Not proven: no mod was installed or run; the romfs route is read from source and from the store's own GameBanana romfs mods for this game.
