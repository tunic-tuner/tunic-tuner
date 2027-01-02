# Lichii (OoT Remake on PC)

The bridge recolors Link's tunics in the Switch 2 Ocarina of Time remake while it runs in [Lichii](https://github.com/zortos293/Lichii), a Switch 2 emulator for PC. It writes the recolored tunic textures into the running game through Lichii's debugger (the "GDB stub"), so nothing on disk is changed.

## What you need

| | |
| --- | --- |
| Emulator | Lichii **build 457** ([tag `build-457`](https://github.com/zortos293/Lichii/releases/tag/build-457)), tested on Windows |
| Game | Title `0400486024DEC000`, update **v131072** (shown as 1.1.1), build id **`E0F3CCFA…`**. Any other game or build is refused and nothing is written |
| Game package | Your own `.nup` of that version. The bridge only reads it, to know what the textures look like. No game data comes with this project |
| Bridge | The [Tunic Bridge app](../app/README.md), or `tools/live_bridge.py` (Python 3.14+, or an older Python with `backports.zstd` from [app/requirements.txt](../app/requirements.txt)) |

## Security: read this first

**Build 457's GDB stub has no password and listens on every network interface.** While it is on, anyone who can reach port `6543` on your PC can read and change the game's memory. Only use it on a network you trust, turn the stub off when you are done, and block the port from other machines. In an administrator PowerShell on the Lichii PC:

```powershell
New-NetFirewallRule -DisplayName "Block Lichii GDB stub" -Direction Inbound -Protocol TCP -LocalPort 6543 -Action Block
```

A bridge on the same PC still connects: Windows Firewall does not filter `127.0.0.1`. Don't add this rule if the bridge runs on another machine (or in WSL): it would block the bridge too. `Remove-NetFirewallRule -DisplayName "Block Lichii GDB stub"` removes it.

## Setup

1. **Turn on the stub, in the config file.** Build 457 does not show this option in its settings (the checkbox and the port box are hidden, Advanced view included), so don't look for it there.
   1. Close Lichii completely. It rewrites `qt-config.ini` when it exits, so edits made while it runs are lost.
   2. Back up `%APPDATA%\lichii\config\qt-config.ini`.
   3. Open it and set these lines (change the existing lines; if they are missing, add them):

      ```ini
      use_gdbstub\default=false
      use_gdbstub=true
      ```

      The port is `gdbstub_port` and defaults to `6543`. If yours differs, set `gdbstub_port\default=false` and `gdbstub_port=6543`.
   4. Start Lichii.

   To turn it off again, close Lichii and set `use_gdbstub=false`.

2. **Give the bridge your game package.** In the Tunic Bridge app's settings page set **OoT Remake package** to the full path of your `.nup`, leave **Lichii address** at `127.0.0.1:6543`, save, then quit the app and open it again. Command line: `python tools/live_bridge.py --remake-nup "C:\path\to\game.nup"` (`--lichii host:port` changes the address; port `0` turns it off).
3. **Start the bridge, then the game.** With the stub on, **the game waits at boot until the bridge connects**: a black screen means the bridge is not running or not set up.
4. In the [picker](Using-the-picker.md) choose **Remake** (the *Game* is **Lichii (PC)**) and tick **Live**. The status says *Lichii: connected*.

Colors from [Twitch chat](Twitch-chat.md), channel points, tips and the hype train reach it like the other games. By hand: `/colors?target=lichii` and `/restore?target=lichii` on the bridge.

## What works

| Tunic | Changes color | Stays as it is |
| --- | --- | --- |
| Kokiri, Young Link | Vest, sleeves, skirt, cap, trim | Belt, boots, hair, skin |
| Kokiri, adult Link | Vest, sleeves, skirt, cap, trim | Shirt, leggings, belt, boots, hair, skin |
| Goron (adult only) | Vest, over-tunic, sleeves, skirt, cap | Undershirt and leggings, belt and strap, stone plates, flame trim, earring |
| Zora (adult only) | Vest, sleeves, skirt, cap, trim | Shirt and leggings, belt and strap, hem ornaments |

- Young Link's shorts textures are recolored too; they sit under the skirt and show only when it lifts, as in a roll.
- A new color takes a few seconds (about 3 s for the Kokiri tunic, 5 to 9 s the first time), and the frame rate dips while it is written. A hype train rainbow writes all the time, so expect the dip for as long as the train.
- A tunic you have not worn yet is not in memory. It is colored once you put it on; the status says which one is waiting.
- The Goron and Zora recolors were checked in the game with a script, and the bridge's own output with the Kokiri tunic. Goron and Zora **through the bridge** have not been checked in the running game yet.

### Other models change too

The game shares some textures, so a color also shows on these (read from the game's model files, not checked in the game):

- **Sleeves, skirt and cap cloth** (`Angin_Tile_A_Alb`, both Kokiri tunics): Mido, the Kokiri bed, the fairy ocarina holder, the child and adult armor items and Link's other variants. Young and adult Link share it.
- **Young Link's vest and trim:** a child's hat, the child armor item and one of Link's other variants. His shorts cloth is also Saria's.
- **Adult Link's vest and trim:** the adult armor item and Dark Link.
- **Goron and Zora:** their armor items.

## Putting the game's colors back

- Press **Restore the game's colors** in the picker, untick **Live**, or quit the bridge: it writes the original textures back from your package.
- A copy of a texture the bridge cannot find any more keeps its color until the game loads it again.
- A bridge that is killed cannot restore. **Restart Lichii**: nothing on disk was changed, so the game has its own colors again. Also restart before starting a new bridge, which does not recognize textures an earlier one painted.
- Done for good? Turn the stub off again, so the game no longer waits at boot and the port is closed.

## Research notes

How this was worked out, what was checked live on 2027-01-01 and how the bridge code works.

### Verdict: GO by writing textures (GO-B)

**Writing Link's tunic textures in the running game recolors him at once.** No rebuild, pause or restart is needed, and it holds through tunic swaps. Writing his material values does not work.

| Question | State |
| --- | --- |
| Can a program read and write guest memory? | **Yes**, over the GDB stub, with the game running. |
| Recolor through material values | **No.** They are read when something is loaded, and they are not what colors Link's tunic. |
| Recolor through texture memory | **Yes**: child and adult Link; Kokiri, Goron and Zora tunics ([outfit parts](#outfit-parts)). |
| Survives a tunic swap, a loading zone or a save load | **Yes** on screen, but the game moves copies around: see [what invalidates a write](#what-invalidates-a-written-texture). |
| Can the textures be found over the stub alone? | **Yes**, in a few seconds for both ages ([bridge/remake_locate.py](#finding-the-textures-bridgeremake_locatepy)). |
| Which texture paints which part | [Outfit parts](#outfit-parts): everything Link wears is mapped, except a few textures that never showed. |
| Still open | [Write speed, and a live check of the output's rescan rule](#still-open). |

### Texture memory (second live check)

Adult Link, Lichii build 457, the GDB stub on.

- The game keeps its textures in guest memory on the heap, as the raw (block-linear) data of the `.bntx` file, mips included. Searching for the first 64 bytes of a texture from the package finds it, and comparing the whole of it against the file confirms it.
- Every block was overwritten with one solid-color block, so the layout does not matter. The block is a void-extent block for ASTC (`FC FD FF FF FF FF FF FF` then R, G, B, A as 16-bit values; [Khronos spec](https://registry.khronos.org/DataFormat/specs/1.3/dataformat.1.3.html#ASTC); [tools/astc.cjs](../tools/astc.cjs) decodes the red one to `255,0,0,255`), and two equal 565 endpoints for BC1/BC3.
- **The change showed on the next screenshot**, on the Equipment screen and in the world. No rebuild was needed.
- It stayed through a Kokiri → Goron → Kokiri swap.
- All writes were undone from saved copies before closing.

| Texture | Format | Size, bytes | Write time | Seen at | What turned |
| --- | --- | --- | --- | --- | --- |
| `Mt_Vest_Player_Adult_Alb` | ASTC 8x8, 1536² | 790,016 | 0.69 s | `0x21daa58e00` | The over-tunic (vest) |
| `Angin_Tile_A_Alb` | BC3, 512² | 351,744 | 0.32 s | `0x21d96cf200` | Sleeves, skirt, hat |
| `Mt_Angin_Acs_Player_Adult_Alb` | BC1, 768² | 396,288 | not written | `0x21d9725200` | (probably the green trim) |
| `Mt_Inner_…_Goron_Alb`, `Mt_Leater_Upper_…_Goron_Alb`, `Mt_HoodAcs_…_Goron_Alb` | ASTC | 125,952-264,704 | 0.1-0.3 s | 2-3 copies each | Goron shirt, legs, belt and strap |
| `Mt_Angin_Armor_Adult_Goron_Alb` | ASTC 8x6, 1024² | 486,400 | 0.4 s | `0x1333712000`, `0x21e596b800`, `0x21ed1fc600` | Nothing visible here; [turned in the third check](#the-goron-vest-and-over-tunic) |
| `Mt_Vest_Armor_Adult_Goron_Alb` | ASTC 8x6, 1536² | 1,051,136 | 0.9 s | `0x1333a92000`, `0x21ece26600` | Nothing visible here; [turned in the third check](#the-goron-vest-and-over-tunic) |

- The heap started at `0x2106400000` in this run. Addresses are from one launch; do not hard-code them.
- Child Link's textures and the Zora tunic's were not in memory (neither was being worn), so their addresses are unknown. Goron textures appeared when the tunic was equipped.

Lichii's source agrees with the result: the stub's `M` packet calls `Memory::WriteBlock`, which reports the write to the GPU (`HandleRasterizerWrite` → `OnCPUWrite`), so the texture cache uploads the texture again ([memory.cpp](https://github.com/zortos293/Lichii/blob/build-457/src/core/memory.cpp), [gdbstub.cpp](https://github.com/zortos293/Lichii/blob/build-457/src/core/debugger/gdbstub.cpp)).

#### The Goron vest and over-tunic

**They can be recolored.** In the third check, solid red written into both copies of `Mt_Angin_Armor_Adult_Goron_Alb` and `Mt_Vest_Armor_Adult_Goron_Alb` showed on the next screenshot of the Equipment screen: the vest, over-tunic, skirt and hood all turned red. It held through a Goron → Kokiri → Goron swap, and writing the package's bytes back restored the tunic. The two textures are the red ones (decoded from the package).

Why the second check saw nothing was found in the fourth: [the drawn copy loads late](#the-goron-nothing-visible-puzzle).

### Outfit parts

Fourth and fifth live checks, 2027-01-01, Lichii build 457: every texture of one outfit got a different solid color at the same time (an ASTC void-extent block, or two equal 565 endpoints for BC1 and BC3; BC3 kept its alpha), then Link was looked at on the Equipment screen (turned too) and, for the child, in the world. The fifth check added everything Link wears besides the tunic: boots, belts, undershirts, gauntlets and the Goron's Bracelet. `parts` in [`remake_pkg.TUNIC_TEXTURES` and `OUTFIT_TEXTURES`](#which-textures-are-the-tunic) records this. "Cap" is Link's hat; "vest" is the over-tunic.

| Outfit, age | Texture | Paints | Format, block | Pixels | Bytes | Other models that use it | Most copies seen at once |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Kokiri, child | `Angin_Tile_A_Alb` | sleeves, skirt, cap | BC3, 4x4 | 512² | 351,744 | adult Link, Mido, the Kokiri bed, the fairy ocarina holder, the child and adult armor items, Link's Op and Dark variants | 2 |
| Kokiri, child | `Angin_Tile_A_Dark_Alb` | shorts, under the skirt (seen mid-roll) | ASTC 5x4 | 512² | 288,256 | Saria, a child's hat, the Op Link | 2 |
| Kokiri, child | `Mt_Vest_Player_Child_Alb` | vest, the cap's front band | ASTC 10x8 | 1536² | 647,168 | a child's hat, the child armor item, the Op Link | 2 |
| Kokiri, child | `Mt_Cloth_Parts_Player_Child_Alb` | trim: sleeve cuffs, hem fringe, collar lacing, cap edge and pattern | ASTC 8x5 | 768² | 331,776 | as above | 2 |
| Kokiri, child | `Mt_PantsParts_Player_Child_Alb` | shorts trim (the hem of the legs) | BC1, 4x4 | 256² | 46,080 | the Op Link | 2 |
| Kokiri, adult | `Mt_Vest_Player_Adult_Alb` | vest, the cap's front band | ASTC 8x8 | 1536² | 790,016 | the adult armor item, the Dark Link | 2 (one at a time in a scan) |
| Kokiri, adult | `Angin_Tile_A_Alb` | sleeves, skirt, cap | BC3 | 512² | 351,744 | see above | 2 |
| Kokiri, adult | `Mt_Angin_Acs_Player_Adult_Alb` | trim: collar, cuffs, hem fringe, cap pattern | BC1 | 768² | 396,288 | the adult armor item, the Dark Link | 2 |
| Goron | `Mt_Angin_Armor_Adult_Goron_Alb` | sleeves, skirt panels, cap | ASTC 8x6 | 1024² | 486,400 | the Goron armor item | 2 |
| Goron | `Mt_Vest_Armor_Adult_Goron_Alb` | vest (with the stone plates), the cap's front band | ASTC 8x6 | 1536² | 1,051,136 | the Goron armor item | 2 |
| Goron | `Mt_Inner_Armor_Adult_Goron_Alb` | undershirt sleeves and collar, leggings | ASTC 10x10 | 768² | 142,336 | none | 2 |
| Goron | `Mt_Leater_Upper_Armor_Adult_Goron_Alb` | belt, shoulder strap, pouch | ASTC 8x6 | 768² | 264,704 | the Goron armor item | 2 |
| Goron | `Mt_HoodAcs_Armor_Adult_Goron_Alb` | earring, buckle ring, the beads on the cap's band | ASTC 8x6 | 512² | 125,952 | the Goron armor item | 2 |
| Zora | `Mt_Angin_Armor_Adult_Zora_Alb` | sleeves, skirt, cap | ASTC 8x6 | 1536² | 1,051,136 | the Zora armor item | 2 |
| Zora | `Mt_Vest_Armor_Adult_Zora_Alb` | vest, the cap's front band | ASTC 8x6 | 1024² | 486,400 | the Zora armor item | 2 |
| Zora | `Mt_Angin_Acs_Armor_Adult_Zora_Alb` | trim: collar lacing, cap pattern | ASTC 10x8 | 768² | 167,936 | the Zora armor item | 2 |
| Zora | `Mt_Inner_Armor_Adult_Zora_Alb` | undershirt sleeves and collar, leggings | ASTC 10x8 | 768² | 167,936 | none | 3 addresses in all |
| Zora | `Mt_Leater_Upper_Armor_Adult_Zora_Alb` | belt, shoulder strap, pouch | ASTC 8x8 | 768² | 200,192 | the Zora armor item | 2 |
| Zora | `Mt_Parts_Armor_Adult_Zora_Alb` | hem ornaments | ASTC 8x6 | 512² | 125,952 | the Zora armor item | 2 |
| Kokiri, child | `Mt_Leather_Player_Child_Alb` | belt, shoulder strap, pouch, boots | ASTC 8x5 | 1536² | 1,290,240 | the child armor item, the Op Link | 2 |
| Kokiri, child | `Mt_Feather_Player_Child_Alb` | not seen | BC1 | 384² | 101,376 | none | 2 |
| Kokiri, adult | `Mt_Inner_Player_Adult_Alb` | undershirt sleeves and collar, leggings | ASTC 8x8 | 1152² | 452,096 | the Dark Link | 2 |
| Kokiri, adult | `Mt_Leater_Upper_Player_Adult_Alb` | belt, shoulder strap, pouch | ASTC 8x5 | 1152² | 726,528 | the adult armor item, the Dark Link | 2 |
| Kokiri, adult | `Mt_Boots_Player_Adult_Alb` | boots | ASTC 8x5 | 768² | 331,776 | the Dark Link | 2 |
| Kokiri, adult | `Mt_Glove_Player_Adult_Alb` | not seen (the gauntlets cover the hands) | ASTC 8x6 | 768² | 264,704 | the Dark Link | 2 |
| Kokiri, adult | `Mt_Feather_Player_Adult_Alb` | the feather on the cap | BC1 | 384² | 101,376 | the Kokiri armor model, the Dark Link | 2 |
| Goron | `Mt_Beads_Armor_Adult_Goron_Alb` | embroidery on the vest and the cap | ASTC 8x8 | 512² | 90,112 | the Goron armor item | 2 |
| Goron | `Mt_Beads_B_Armor_Adult_Goron_Alb` | not seen | ASTC 8x6 | 768² | 264,704 | the Goron armor item | 2 |
| Zora | `Mt_Feather_Armor_Adult_Zora_Alb` | not seen | BC1 | 384² | 101,376 | none | 2 |
| Bracelet, child | `Mt_Item_Gauntlet_Goron_Alb` | the Goron's Bracelet | ASTC 8x6 | 576² | 152,576 | none (the item's own model) | 2 |
| Iron Boots | `Mt_Boots_Armor_Adult_HeavyBoot_Alb` | the Iron Boots | ASTC 8x6 | 768² | 264,704 | none | 2 |
| Hover Boots | `Mt_Boots_Armor_Adult_HoverBoot_Alb` | the Hover Boots | ASTC 8x6 | 960² | 415,232 | none | 2 |
| Hover Boots | `Mt_Boots_TransParent_Armor_Adult_HoverBoot_Alb` | the rims of the see-through toe domes | ASTC 8x6 | 384² | 68,096 | none | 2 |
| Gauntlets | `Mt_Glove_Armor_Adult_Gauntlet_Silver_Alb` | the gloves under the gauntlets | ASTC 8x6 | 768² | 264,704 | both gauntlet models | 2 |
| Gauntlets | `Mt_Silver_Armor_Adult_Gauntlet_Silver_Alb` | forearm plates | ASTC 8x8 | 576² | 120,320 | both gauntlet models | 2 |
| Golden Gauntlets | `Mt_Gold_Armor_Adult_Gauntlet_Gold_Alb` | the gold plates | ASTC 10x8 | 576² | 100,864 | none | 2 |

- **Where copies are:** one in the heap and one in the alias region, usually; every address seen was a multiple of 0x200. Addresses change on every launch and also while the game runs.
- **The child has no gloves and no separate undershirt:** the package's child materials have neither (the collar lacing is part of the trim). The child's boots are the same leather texture as the belt.
- **Gauntlets cannot be taken off** on this save (the strength upgrade), so the adult's own glove texture was never visible, and the Silver Gauntlets were not seen on their own; their two textures are also in the Golden model, which was seen.
- The masks (`Armor_Child_Mask_*`), the accessories (Bunny Hood, goggles), shields, swords and the quiver are not clothing and are not listed.
- The shared list is from the model files of the package (which names the texture), not from looking at those models in the game. The child and adult cloth weave being one texture was seen: a child recolor stayed on adult Link after loading the adult save.

#### The Zora undershirt

The fourth check wrote `Mt_Inner_Armor_Adult_Zora_Alb` and saw nothing change. In the fifth, the search was repeated until the set of copies held for 10 s, writing every copy: both copies turned the undershirt sleeves, collar and leggings. The miss was most likely the late copy below; that was not tested on its own.

#### The Goron "nothing visible" puzzle

Scanning over and over while the Goron tunic was put on:

| Time after the first copies | Copies of the vest and the skirt texture |
| --- | --- |
| 0 s | 1 each |
| about 4 s | 2 each, with 64-byte buffers (the first bytes of the texture, the rest not there yet: 0.1-0.2% the same) |
| about 5.5 s on | 2 each, complete |

The **later copy is the one drawn**: writing white and green into only the late copies changed Link while the early ones kept red and yellow. Zora did the same: writing every copy at first sight changed nothing on screen, and writing the copies that appeared 4 s to 20 s later turned him. So the second live check most likely wrote only copies that were not drawn. Goron's other three textures had one copy each.

#### What invalidates a written texture

Written copies were checked with `is_current` (what was written) and on screen.

| Event | Written copies | On screen |
| --- | --- | --- |
| Tunic swap (Kokiri, Goron, Zora and back) | Most stayed; some heap copies held something else, one because the game had **moved** it (found at a new address with the written bytes) | Color held |
| Opening and closing the menu, walking | Second (alias) copies freed and reused | Color held |
| Loading zone (Castle Town to the Temple of Time) | The heap copies of four child textures stayed; the cloth weave and all the alias copies had gone | Color held |
| Loading a save, child to adult | The five child heap copies stayed | Color held, on adult Link's shared weave too |
| Title screen, then loading a save | The copies still held what was written; moved copies too | Color held (the cap kept a test color) |
| Loading a save, adult to child | The child heap copies and the adult ones stayed; the alias copies had gone | Color held on the child (the Goron's Bracelet copy had moved, with its color) |
| Lichii restart | Everything new | The game's own colors |

A copy written with one solid color cannot be found again once moved: the locator skips flat pieces (every solid-color texture is all flat). The bridge writes recolored textures, which keep the weave, so its search for the last written bytes still works.

##### The rule for the output

1. **After a tunic appears, keep looking** until the set of copies stays the same for about 8 s, writing each new copy. The late one is the visible one.
2. **Before each write**, check the copy holds what it should (the output does).
3. **When a check fails, search for the last written bytes as well as the originals.** A moved copy carries them, and a search for the originals never finds it.
4. **Keep rescanning** while a color is on: loads bring new copies.
5. **After a restart**, forget every address and write again.
6. Restore only reaches copies it can find. A moved or freed one keeps its color until the game loads it again; restarting Lichii always clears it.

#### Checked live: Goron and Zora

[`remake_recolor`](#recoloring-the-textures-bridgeremake_recolorpy) on the `colored` textures, written to every copy once the set was steady: Goron in `2860c8` and `1e691b` (the red cloth turned blue and green; the tan flame trim and stone plates stayed), Zora in `c81e1e` and `8020c0` (cloth, vest and trim turned red and purple; belt, leggings and ornaments stayed). Both were restored.

### Material values (rebuild test)

Red was written into the white `vec4`s of every match of Link's `Mt_Vest` / `Mt_Cloth` (child) and `Mt_Vest` / `Mt_Angin` (adult) material data, about 48,000 values, and left there while the game was made to rebuild things.

| Rebuild | Link's tunic | Anything else |
| --- | --- | --- |
| Kokiri → Goron → Kokiri on the Equipment screen | Green | A few fresh, unchanged material copies appeared. |
| Walk into a loading zone (also with the fresh copies reddened) | Green | Nothing noticed. |
| Load a save (System → Load) | Green | **The road turned red.** |

After the values were restored the road stayed red, and loading the same save again turned it grey. So the game copies material values to the GPU **when it loads something**, from copies in memory that a write reaches. The road's material shares the white values searched for; which of the copies it came from was not bisected. Link's tunic stayed green in all three, so these parameters are not its color. This is no route to a tunic color.

Writing during the load itself was tried, but one search of memory takes too long to catch it, so that is untested.

### The bridge output: `bridge/lichii.py`

`--remake-nup <your game.nup>` on [tools/live_bridge.py](../tools/live_bridge.py) (the app: the same-named setting) turns it on; `--lichii host:port` (default `127.0.0.1:6543`, port 0 = off) says where the stub is. Send colors to `/colors?target=lichii`, put the game's own back with `/restore?target=lichii`. Chat, channel points, tips and the hype train reach it like the other games.

- **The Lichii stub has no password and listens on your whole network** (build 457): only use it on a network you trust. With the stub on, the game waits at boot until the bridge connects.
- **Only the supported game and build are written** (title `0400486024DEC000`, build id `E0F3CCFA…`, read from the module's note in memory). Anything else is refused, with the reason in `/status` (`lichii_game`).
- **All three tunics,** each with its own color: Kokiri (child and adult), Goron and Zora (adult; the game has no child version). A tunic color writes only the [`colored` textures](#which-textures-are-the-tunic); a [part color](#per-part-colors) can also write the others. A color for one tunic leaves the others as they are.
- **Latest color wins.** One thread does the writing; colors that arrive during a write are merged, never queued.
- **A tunic not worn yet** has no copies in memory. `/status` says so ("Not in memory yet, colored once worn: Goron tunic"), and the color is written when a later search finds it.
- **Restore** writes the package's bytes back, also when the bridge is stopped, searching first for copies the game has moved. A bridge that is killed cannot; restarting the game does. A copy the search cannot find keeps its color until the game loads it again.

It follows [the rule](#the-rule-for-the-output):

| When | What it does |
| --- | --- |
| A search finds a copy | The whole texture was compared (the [locator](#finding-the-textures-bridgeremake_locatepy)); only such copies are ever written, so a buffer still filling is not. |
| Just before each write | Compares 4 pieces of that copy, taken where the recolor differs from the original. |
| Every 2 s while a color is on | Compares all known copies the same way. |
| A check fails | Searches at once, for the originals **and** for what that copy had been written with (a moved copy carries it). |
| A search finds new copies | Searches again every 2 s until none appear for 8 s (the drawn copy can load seconds after the first). |
| Otherwise | Searches every 15 s (new areas, a tunic or age seen for the first time). |
| The connection drops or Lichii restarts | Searches again after reconnecting and writes the colors wanted now. |

A search takes a few seconds and colors wait for it, so just after a tunic appears a color change can be late.
- **Shared texture:** `Angin_Tile_A_Alb` is also Mido's, a Kokiri bed's and other Link variants', so they change color too.
- A texture already recolored by an earlier, killed bridge is not recognized; restart the game.

#### Checked live

Of the first version (Kokiri only; the rule above is newer).

2027-01-01, Lichii build 457, adult Link in the Kokiri tunic, the bridge run on Windows (Python 3.14):

- Connected and accepted the build. Red, blue, white and purple showed on Link with the weave kept; 100 colors sent in 8 s ended on the last one.
- `/restore`, and stopping the output, brought the green back.
- The first color took 5.4 s (reading the package, searching memory, writing); later changes about **3 s**, because each of the three textures had two copies (about 3 MB at 1 MB/s).
- The frame rate dipped while a color was being written (a frame of 48 ms was seen; about 50 FPS otherwise). A hype train rainbow writes all the time, so expect the dip to last as long as the train.
- Checked later (fourth check): **child Link** (2860c8, c81e1e, 8020c0 showed on him with the weave kept, restore brought the green back; first color 8.7 s, later changes 2.6-2.9 s, one copy of each of his five textures).

#### Per-part colors

Parts of a tunic can have their own colors. This is an HTTP API only: the picker has no controls for it yet, and chat, channel points, tips and the hype train send whole tunic colors. Add `parts` to the body of `/colors?target=lichii`, next to the tunic colors or instead of them:

```bash
curl -X POST "http://127.0.0.1:8814/colors?target=lichii" \
  -d '{"kokiri":"#2860c8","parts":{"kokiri":{"vest":"#c81e1e","trim":"#ffd700"}}}'
```

Every part of all three tunics that has a [region table](#coloring-parts-separately-bridgeremake_partspy) can be colored. Adult Link only for Goron and Zora (the game has no child version of them):

| Part | Kokiri, child | Kokiri, adult | Goron, adult | Zora, adult |
| --- | --- | --- | --- | --- |
| `vest` (over-tunic) | yes | yes | yes | yes |
| `cap band` | yes | yes | yes | yes |
| `sleeve trim`, `collar`, `cap trim`, `hem fringe` (`trim`: all four) | yes | yes | no | `collar`, `cap trim` (`trim`: both) |
| `sleeves`, `skirt`, `cap` | no: [one weave](#coloring-parts-separately-bridgeremake_partspy), use the tunic color | no: same | yes | yes |
| `undershirt`, `leggings` | no: no part table | no: no part table | yes | yes |
| `belt`, `strap`, `pouch`, `headband` | no: no part table | no: no part table | yes | yes |
| `earring`, `buckle` | no | no | yes | no |
| `hem ornaments` | no | no | no | yes: the whole of `Mt_Parts_Armor_Adult_Zora_Alb` |

"No part table" means the Kokiri undershirt, leggings and belt textures have no part names yet; the part names come from `remake_parts.tunic_parts`. The Zora parts take their color the same way as the Goron's: the blue cloth textures (`sleeves`, `skirt`, `cap`, `vest`, `cap band`, `collar`, `cap trim`) keep the [tunic's color test](#the-color-tests) inside the part, the rest (undershirt, leggings, belt, strap, pouch, headband, hem ornaments) are leather, linen and ornaments of other colors and turn entirely, as bright as the part's middle pixel. Every Zora part is accepted; `earring`, `buckle` and the Kokiri trim names are refused for Zora like any unknown part.

- **The Kokiri sleeves, skirt and cap are one color.** They [share one tiling weave](#coloring-parts-separately-bridgeremake_partspy), so asking for one of them is refused: use the `kokiri` color. The Kokiri undershirt and belt cannot be colored either (no part table for them).
- **A tunic color covers everything it always did.** Sending `"kokiri"` again, from anywhere, drops that tunic's parts unless the same request names them.
- **`parts` alone keeps the tunic color** and replaces that tunic's parts: send all the parts you want each time. `{"parts":{"kokiri":{}}}` clears them. Without a tunic color, everything not named keeps the game's own colors.
- **On the cloth textures the [tunic's color test](#the-color-tests) still applies inside a part:** leather, stone plates and tan flame trim stay. The Goron vest is mostly stone plates where it shows, so a color on it is hard or impossible to see.
- Colors are `#rrggbb`. An unknown part, a bad color or `parts` with another `target` is a 400 whose `error` says why (for an unknown part, it lists the tunic's parts); nothing is written then. The reply repeats the accepted `parts`. `/state` lists tunic colors only.
- `/restore` puts everything back, parts included. The hype train puts the parts from before it back.

The output writes a copy as above, and only the named parts' blocks differ from what the tunic color (or the game) put there. The undershirt, belt and other uncolored textures are searched for only while a part of theirs is wanted. A small part can sit between the pieces compared before a write, so pieces of the changed blocks are compared too.

Checked live, 2027-01-01, Lichii build 457, Equipment screen:

- **Child:** `vest` and `trim` in red and yellow over the game's green, then `vest`, `trim` and `cap band` over a blue tunic color.
- **Adult**, after loading that save with the colors on: the same colors showed; after a restore, `vest` and `trim` in purple and white over green.
- **Goron:** `undershirt` blue and `belt` yellow; `vest` white showed no visible change. Restore brought each back.
- **Zora** (TP-157, adult save in Hyrule Castle Town, Zora tunic equipped, all 14 parts at once, each a different color): the over-tunic turned purple, the sleeves red, the skirt yellow, the undershirt sleeves orange, the leggings black, the belt green, the shoulder strap pink, the pouch white and the hem ornaments red on the Equipment screen (turned too); in the world the hood turned green and the leggings black. The `cap band`, `collar`, `cap trim` and `headband` were hidden under the bunny hood or too small to pick out, so they were not seen on screen. The Kokiri `vest` and `trim` and the Goron `undershirt` and `belt` were checked again in the same session and worked, and neither tunic's colors touched the other. A restore brought every texture back.
- **Not checked live:** `cap band`, `collar`, `cap trim`, `headband`, the Goron `vest`, `earring` and `buckle`; the offline check of every Zora part is [below](#coloring-parts-separately-bridgeremake_partspy).

### Still open

1. **A live check of the [rescan rule](#the-bridge-output-bridgelichiipy) and of Goron and Zora.** The recolors were [checked in the game](#checked-live-goron-and-zora) with a script; the output's own searching and rewriting of those has only run against a fake stub.
2. **Speed.** The Kokiri set is about 1.5 MB per copy and writes run at about 1.1 MB/s; with two copies a change takes about 3 s. Goron and Zora add about 1.5 and 1.7 MB per copy when they are in memory. Larger or pipelined write packets are untried.

### Reading the textures: `bridge/remake_pkg.py`

Reads Link's tunic albedo textures from the player's own game package (`.nup`), as the bytes the game keeps in memory: block-linear, all mip levels. Those bytes are both what to search memory for and the source of a recolor. [The locator](#finding-the-textures-bridgeremake_locatepy) and [the output](#the-bridge-output-bridgelichiipy) use it.

```python
from bridge import remake_pkg
textures = remake_pkg.read_tunic_textures(path_to_nup, 'kokiri', 'adult')   # {name: Texture}
vest = textures['Mt_Vest_Player_Adult_Alb']
vest.data, vest.signature                      # 790,016 bytes, and the first 64 of them
vest.format, vest.block_width, vest.block_height, vest.width, vest.height, vest.srgb
vest.mips                                      # per level: offset, size, width, height, blocks_x, blocks_y, block_height_log2
```

- **Read only, no cache.** The package is opened for reading, and nothing is stored: reading all the textures below took under a second on the test PC (a 25 GB package), so they are read again when needed.
- **zstd** is `compression.zstd` on Python 3.14+. Earlier Python uses [`backports.zstd`](https://pypi.org/project/backports.zstd/) (in [app/requirements.txt](../app/requirements.txt), so the app build bundles it): the standard library's own module backported, so the code is the same for both, and under 0.5 MB as a wheel. It needs Python 3.10+.
- **Layout.** A GOB is 64 bytes by 8 rows; a level stacks `2**block_height_log2` of them, halved while the level's height in blocks is at most half a stack. The reader computes every level's offset and refuses a texture whose file offsets differ.
- **Errors** are all `RemakePackageError` (a missing or damaged package, an unknown format or layout).
- **Tests:** [tools/test_remake_pkg.py](../tools/test_remake_pkg.py) builds a made-up package (no game data), and checks the real one when it is on the PC (`REMAKE_NUP` sets its path; skipped otherwise). The compression tests are skipped on a Python with no zstd.

#### Which textures are the tunic

`TUNIC_TEXTURES` in the module. Sizes are the bytes in memory. "Tunic color" is the module's `colored` flag: whether the texture is painted in the tunic's own color, judged by decoding the ASTC ones and, for the BC1 and BC3 ones, from the materials the picker tints (`TUNIC_MATS_REMAKE` in [app3d.js](../app3d.js)).

| Tunic, age | Texture | Materials | Format | Pixels | Size, bytes | Tunic color |
| --- | --- | --- | --- | --- | --- | --- |
| Kokiri, child | `Angin_Tile_A_Alb` | `Mt_Cloth` | BC3 | 512² | 351,744 | yes |
| Kokiri, child | `Angin_Tile_A_Dark_Alb` | `Mt_Cloth_Pants` | ASTC 5x4 | 512² | 288,256 | yes |
| Kokiri, child | `Mt_Vest_Player_Child_Alb` | `Mt_Vest`, `Mt_Band` | ASTC 10x8 | 1536² | 647,168 | yes |
| Kokiri, child | `Mt_Cloth_Parts_Player_Child_Alb` | `Mt_Cloth_Parts`, `Mt_Cloth_Parts_AlphaMask` | ASTC 8x5 | 768² | 331,776 | yes |
| Kokiri, child | `Mt_PantsParts_Player_Child_Alb` | `Mt_PantsParts` | BC1 | 256² | 46,080 | yes |
| Kokiri, adult | `Mt_Vest_Player_Adult_Alb` | `Mt_Vest` | ASTC 8x8 | 1536² | 790,016 | yes |
| Kokiri, adult | `Angin_Tile_A_Alb` | `Mt_Angin` | BC3 | 512² | 351,744 | yes |
| Kokiri, adult | `Mt_Angin_Acs_Player_Adult_Alb` | `Mt_Angin_Acs`, `Mt_Angin_Acs_AlphaMask` | BC1 | 768² | 396,288 | yes |
| Goron, adult | `Mt_Angin_Armor_Adult_Goron_Alb` | `Mt_Leather` | ASTC 8x6 | 1024² | 486,400 | yes |
| Goron, adult | `Mt_Vest_Armor_Adult_Goron_Alb` | `Mt_Vest` | ASTC 8x6 | 1536² | 1,051,136 | yes |
| Goron, adult | `Mt_Inner_Armor_Adult_Goron_Alb` | `Mt_Inner` | ASTC 10x10 | 768² | 142,336 | no |
| Goron, adult | `Mt_Leater_Upper_Armor_Adult_Goron_Alb` | `Mt_Leater_Upper`, `Mt_Leather_Upper_Metal` | ASTC 8x6 | 768² | 264,704 | no |
| Goron, adult | `Mt_HoodAcs_Armor_Adult_Goron_Alb` | `Mt_HoodAcs` | ASTC 8x6 | 512² | 125,952 | no |
| Zora, adult | `Mt_Angin_Armor_Adult_Zora_Alb` | `Mt_Angin` | ASTC 8x6 | 1536² | 1,051,136 | yes |
| Zora, adult | `Mt_Vest_Armor_Adult_Zora_Alb` | `Mt_Vest` | ASTC 8x6 | 1024² | 486,400 | yes |
| Zora, adult | `Mt_Angin_Acs_Armor_Adult_Zora_Alb` | `Mt_Angin_Acs` | ASTC 10x8 | 768² | 167,936 | yes |
| Zora, adult | `Mt_Inner_Armor_Adult_Zora_Alb` | `Mt_Inner` | ASTC 10x8 | 768² | 167,936 | no |
| Zora, adult | `Mt_Leater_Upper_Armor_Adult_Zora_Alb` | `Mt_Leater_Upper`, `Mt_Leather_Upper_Metal` | ASTC 8x8 | 768² | 200,192 | no |
| Zora, adult | `Mt_Parts_Armor_Adult_Zora_Alb` | `Mt_Parts` | ASTC 8x6 | 512² | 125,952 | no |

- `Angin_Tile_A_Alb` is the cloth weave of both child and adult Link, so recoloring it changes both.
- Goron and Zora are adult armor models. A recolor rewrites only their "yes" textures: the Goron's red cloth (`Angin`, `Vest`) and the Zora's blue (`Angin`, `Vest`, `Angin_Acs`). The rest are the undershirt, leather, metal and ornaments, which keep their colors like Link's belts and white undershirt do.
- All of them have been seen in memory ([outfit parts](#outfit-parts)). `parts` in `TunicTexture` names what each paints.
- `OUTFIT_TEXTURES` is a sibling table, with the same row type, for everything else Link wears: leather, boots, linen, feathers, the beads, gauntlets and the bracelet. Its keys are a tunic and age as above, plus `('equipment', 'child'/'adult')`. Every row is `colored=False`, so the bridge's tunic color never writes it; a per-part recolor can. Its sizes are in the [outfit parts](#outfit-parts) table.

### Finding the textures: `bridge/remake_locate.py`

Finds every in-memory copy of the tunic textures using only the GDB stub. It writes nothing. [The output](#the-bridge-output-bridgelichiipy) uses it.

```python
from bridge import gdb_remote, remake_locate, remake_pkg
textures = remake_pkg.read_tunic_textures(path_to_nup, 'kokiri', 'adult')
with gdb_remote.GdbRemote(timeout=30) as gdb:
    found = remake_locate.locate(gdb, textures)
    found.copies                      # {'Mt_Vest_Player_Adult_Alb': [0x12108b2000, 0x21d0c72200], …}
    remake_locate.is_current(gdb, found.copies['Angin_Tile_A_Alb'][0], textures['Angin_Tile_A_Alb'])
```

From a command line: `python -m bridge.remake_locate <game.nup> kokiri adult`.

#### Why it samples instead of reading everything

The game had **9.2 GB** of writable memory mapped (7.2 GB heap, 2.0 GB alias), and the stub sends about 35 MB/s at best, so reading it all takes about five minutes. The limit is the stub, not the client. A single small read costs about 0.04 ms, so the locator:

1. Takes the `rw-` data mappings inside the heap and alias regions from `get mappings`, merging neighbours. Textures were in both regions.
2. Reads 64 bytes every `stride` bytes, many requests in flight at once (`GdbRemote.read_many`).
3. Looks each sample up among every 64-byte piece of the textures at a 0x200 offset (the `.bntx` data alignment, and the alignment of every copy seen). Flat pieces are left out.
4. Confirms a hit by reading and comparing the whole texture. A hit whose whole texture differs is reported in `partials`.

`stride_for` picks the widest step at which a copy starting anywhere still has a usable piece sampled, so an exact copy is not missed. A texture that is mostly flat forces a narrow step.

| Set | Stride | Samples | Time, measured |
| --- | --- | --- | --- |
| Kokiri, adult (3 textures) | 271 KB | about 35,000 | 0.4-1.4 s |
| Goron, adult (5) | 80 KB | about 120,000 | 1.2-2.5 s (4.1 s once, 25.7 s once while the tunic was loading) |
| Zora, adult (6) | 82 KB | about 118,000 | 1.2-1.4 s |
| Kokiri, child (5), one pass | 14 KB, because of `Mt_PantsParts_Player_Child_Alb` | about 660,000 | 6.4-50 s |
| Kokiri, child (5), now: 4 textures, then the flat one near them | 244 KB, then 14 KB over 32 MB around each copy | about 40,000 + 16,000 | 3.1 s + 0.15 s |

A texture that needs a step below `FLAT_STRIDE` (64 KB) is searched only within `NEAR` (32 MB) of copies of the others (the child's were within 9 MB), and everywhere only if that finds nothing. `locate(..., near=[addresses])` takes the anchors from the caller, which is how the output uses it.

Client on Windows (Python 3.14), Lichii build 457, the game running.

#### When to scan again

`is_current(gdb, address, expected)` re-reads 64 bytes (0.1-0.5 ms). Pass what the memory should hold now: the original texture, or what was last written over it. A scan for the originals does not find a copy that has been recolored. A solid-color block repeats, so after a solid write this check cannot tell one texture from another.

- **Rescan when a check fails**, and when a tunic not yet found is equipped.
- **After a load**, copies in the alias region read as stale and were gone from the next scan; the heap copies stayed at the same addresses. Each texture had two copies before (one alias, one heap) and one after.
- Textures stayed in memory after their tunic was taken off, and after loading another save.

#### Measured live

- Adult Link: every Kokiri texture found, then, after equipping the Goron tunic, every Goron texture.
- **Child Link** (fourth check, on a child save the player prepared): all five textures found, two copies each. A save that looked like child Link earlier (Hall of Fallen Foes) is in fact adult Link.
- `Angin_Tile_A_Alb` is shared, so it is found for the child set too.

Tests: [tools/test_remake_locate.py](../tools/test_remake_locate.py), against a fake stub with a made-up memory map.

### Recoloring the textures: `bridge/remake_recolor.py`

Nothing is decoded to pixels and encoded again. Each 16-byte block (8 for BC1) keeps its layout and its per-pixel weights, which hold the weave and stitching; only its **endpoint colors** are rewritten with the picker's Remake tint (`TINT_REMAKE`: its brightness curve and wool muting, and for the Kokiri tunic its green test). Output has the input's size, blocks are independent (the block-linear order in memory does not matter) and it needs only Python's standard library. [The output](#the-bridge-output-bridgelichiipy) calls it for all three tunics.

```python
from bridge import remake_recolor as rr
plan = rr.prepare(vest.data, vest.format, 'kokiri')   # or 'goron', 'zora'; 'ASTC', 'BC1', 'BC3' or a BNTX format code
new = plan.recolor('1e691b')      # once per color change; plan.stats counts the blocks
```

| Format | What is rewritten |
| --- | --- |
| BC1 | The two 565 colors. Their order chooses the palette, so if the tint reverses it they are swapped back and the 2-bit picks remapped. |
| BC3 | The same in the color half; the alpha half is untouched. |
| ASTC, any 2D block size | The endpoint colors, parsed per the [Khronos spec](https://registry.khronos.org/DataFormat/specs/1.3/dataformat.1.3.html#ASTC) and re-quantized to the block's own range (color modes 6, 8, 9, 10, 12 and 13, 1-4 partitions, dual plane). Void-extent blocks are recolored directly. Alpha is kept. |

- **Order of the two ends (ASTC).** Several color modes can only say "the second end is brighter" (the other order means something else). If the tint reverses that, every weight in the block is replaced by 64 minus itself and the ends are swapped, which decodes the same. With several partitions one may still not fit: its two ends are pulled together.
- **Fallbacks, counted in `stats`.** A block whose recolored ends still miss badly (for example green and brown at once in mode 6) becomes one color, the average (`flat`). Gray modes (0, 1, 4, 5) are never tunic colored and are left as they are. Reserved or HDR blocks are left as they are (`unreadable`); in the real textures every one of these is all zeros, the padding of the memory layout.
- **Which textures.** Only the rows of [`remake_pkg.TUNIC_TEXTURES`](#which-textures-are-the-tunic) marked "yes", each with its own tunic's test. Others hold look-alike colors: the adult's white undershirt (`Mt_Inner_Player_Adult_Alb`) is khaki that the green test takes, and the Goron leather has reddish browns.
- **Shared textures.** `Angin_Tile_A_Alb` (sleeves, skirt, hat) is a plain tiling weave, but the package's models also use it for **Mido** (`Npc_Kokiri_MC_Mido`), a Kokiri **bed** (`Obj_Kokiri_Bed_A_01`) and the Op/Dark variants of Link. Writing it recolors those too.
#### The color tests

Which pixels are the tunic's cloth depends on the tunic (`remake_recolor.TESTS`). Each test fades in at its edges.

| Tunic | Takes | Leaves | Brightness reference |
| --- | --- | --- | --- |
| Kokiri | The picker's green test | Skin, leather, metal | 125 (`TINT_REMAKE.ref`), on the green channel |
| Goron | Red: hue about -17..+11 degrees, saturation at least 0.4 | The tan flame-edged trim (hue 40), leather (hue 20-30), the gray-mauve stone plates (saturation 0.2) | 145, on the red channel |
| Zora | Blue: hue about 195..265 degrees, saturation at least 0.2 | Anything that is not blue | 220, on the blue channel |

The brightness of the Goron and Zora tunics is chosen here, and the picker's [Goron and Zora armor](Using-the-picker.md) uses the same tests and levels (`REMAKE_MASKS` in [app3d.js](../app3d.js)): the same curve (contrast 1.5, wool muting 0.3) with the reference scaled by how much brighter their main cloth is than the Kokiri's (median 82 green, 94 red, 146 blue on the textures). **A picked color comes out about as bright on all three tunics as on the Kokiri one in the picker.** So the Zora tunic, whose own blue is light, usually gets darker than it looks in the game. `GORON_REF` and `ZORA_REF` are the two numbers to change if it should not.

#### Checked on the real textures

##### Kokiri

Local only, 2027-01-01: the textures were read from the package, recolored (`c81e1e`, `2860c8`, `e8e8e8`, `399c21`), and decoded next to the originals with `tools/astc.cjs` and a BC decoder. Compared with the picker's tint applied to each pixel of the decoded original:

- Mean difference 0.6-2.4 of 255 per channel; at most 0.02% of the green pixels were off by more than 24.
- Light and dark keep their places (brightness correlation 0.94-0.998; one low-contrast BC1 trim texture in red: 0.86).
- Alpha changed by 5 of 255 at most, in a few dozen pixels (mirrored weights round differently).
- No block became flat; none failed to decode.

| Texture (Kokiri tunic) | Format | Size, bytes | Parse once | Each color change |
| --- | --- | --- | --- | --- |
| `Mt_Vest_Player_Adult_Alb` | ASTC 8x8 | 790,016 | 0.25 s | 0.3 s |
| `Angin_Tile_A_Alb` | BC3 | 351,744 | 0.01 s | 0.01 s |
| `Mt_Angin_Acs_Player_Adult_Alb` | BC1 | 396,288 | 0.02 s | 0.01 s |
| `Mt_Vest_Player_Child_Alb` | ASTC 10x8 | 647,168 | 0.2 s | 0.2 s |
| `Mt_Cloth_Parts_Player_Child_Alb` | ASTC 8x5 | 331,776 | 0.08 s | 0.14 s |
| `Angin_Tile_A_Dark_Alb`, `Mt_PantsParts_Player_Child_Alb` | ASTC 5x4, BC1 | 288,256, 46,080 | small | small |

About 0.3 s of computing per color change for the adult and 0.4 s for the child, before writing. Of the adult vest's 49,376 blocks, 49,156 were recolored and 220 were zero padding; 334 had their weights mirrored.

The recolored textures were later written into the running game by [the output](#checked-live).

##### Goron and Zora

Local only: every mip level of the `colored` textures, recolored (Goron in `2860c8`, Zora in `c81e1e`), decoded with `tools/astc.cjs` and compared pixel by pixel with the decoded original. The check is `RealArmorTests` in [tools/test_remake_recolor.py](../tools/test_remake_recolor.py) (about 30 s; skipped without the package). "Tunic pixels" pass the test fully; "others" fail it fully, and count as moved when a channel changed by more than 24 of 255.

| Texture | Tunic pixels off from the per-pixel tint | Other pixels moved | Size, bytes | Parse once | Each color change |
| --- | --- | --- | --- | --- | --- |
| `Mt_Angin_Armor_Adult_Goron_Alb` | 1.20 | 0.68% | 486,400 | 0.15 s | 0.21 s |
| `Mt_Vest_Armor_Adult_Goron_Alb` | 1.01 | 0.22% | 1,051,136 | 0.21 s | 0.20 s |
| `Mt_Angin_Armor_Adult_Zora_Alb` | 0.74 | 0% | 1,051,136 | 0.37 s | 0.30 s |
| `Mt_Vest_Armor_Adult_Zora_Alb` | 1.17 | 0.19% | 486,400 | 0.22 s | 0.22 s |
| `Mt_Angin_Acs_Armor_Adult_Zora_Alb` | 0.45 | 0% | 167,936 | 0.04 s | 0.03 s |

- The moved Goron pixels are where red cloth meets the tan trim or the stone: one block's two colors blend across the edge, so changing the red end shifts the pixels between.
- No block became flat.
- Both recolors were later [written into the running game](#checked-live-goron-and-zora).

### Coloring parts separately: `bridge/remake_parts.py`

Several textures paint more than one part of the outfit ([Outfit parts](#outfit-parts)). For those that are one picture per model, the parts sit in different places on the picture, so writing only a part's compressed blocks colors it alone:

```python
from bridge import remake_parts, remake_recolor as rr
parts = remake_parts.part_offsets(name, texture)       # {part: [byte offsets]}, all mip levels
plan = rr.prepare(texture.data, texture.format, 'kokiri', parts=parts, colored=True)
new = plan.recolor({'vest': 'c81e1e', 'trim': 'ffd700'})
```

Blocks of the parts you do not name keep their original bytes. A name a texture does not have is ignored (pass the same dictionary to every texture); a name no texture has is an error. `trim` stands for `sleeve trim`, `collar`, `cap trim` and `hem fringe`, and a part's own name wins over it. [The output](#per-part-colors) uses this for `parts` requests.

| Texture | Parts |
| --- | --- |
| `Mt_Vest_Player_Child_Alb`, `Mt_Vest_Player_Adult_Alb`, `Mt_Vest_Armor_Adult_Goron_Alb`, `Mt_Vest_Armor_Adult_Zora_Alb` | `vest`, `cap band` |
| `Mt_Cloth_Parts_Player_Child_Alb`, `Mt_Angin_Acs_Player_Adult_Alb` | `sleeve trim`, `collar`, `cap trim`, `hem fringe` |
| `Mt_Angin_Acs_Armor_Adult_Zora_Alb` | `collar`, `cap trim` |
| `Mt_Angin_Armor_Adult_Goron_Alb`, `Mt_Angin_Armor_Adult_Zora_Alb` | `sleeves`, `skirt` (with the shirt under the vest), `cap` |
| `Mt_Inner_Armor_Adult_Goron_Alb`, `Mt_Inner_Armor_Adult_Zora_Alb` | `undershirt`, `leggings` |
| `Mt_Leater_Upper_Armor_Adult_Goron_Alb`, `Mt_Leater_Upper_Armor_Adult_Zora_Alb` | `belt`, `strap`, `pouch`, `headband` |
| `Mt_HoodAcs_Armor_Adult_Goron_Alb` | `earring`, `buckle` |
| `Mt_Parts_Armor_Adult_Zora_Alb` | `hem ornaments` (the whole texture) |

- **What cannot be split.** `Angin_Tile_A_Alb` (the Kokiri sleeves, skirt and cap, child and adult) is a small weave that the meshes repeat many times: all three use the same blocks, so they can only be one color. Giving them their own colors would take the game's meshes or materials changed, which a texture write cannot do.
- **Which color a part takes.** On a texture painted in the tunic's color (`colored`), the [tunic's color test](#the-color-tests) still applies inside the part, so leather, stone plates and tan flame trim stay. On the others (undershirt, leather, hood ornaments, Zora hem) the whole part takes the color, as bright as the part's middle pixel is. ASTC blocks stored as gray only (much of the linen) are rewritten as RGB blocks with the same weights; the few whose weights leave no room for a color become a single color.
- **Where the tables come from.** [tools/make_remake_regions.py](../tools/make_remake_regions.py) groups the triangles of the picker's Remake models (`object_link_*_remake*.glb`, which keep the game's material names) into connected pieces, names each by material and place on the body, and rasterizes its UVs onto the texture. [bridge/remake_regions.py](../bridge/remake_regions.py) keeps only which level-0 block belongs to which part, as run lengths (about 60 KB, no pixel data). The package is read just for each texture's size and format: `python3 tools/make_remake_regions.py <game.nup>` (about 4 s).
- **Why a shipped table.** Working it out at run time would need the model files inside the bridge app (about 15 MB) or a mesh reader for the game's own model format.
- **Smaller mips** take the part that covers most of each block. At level 0 almost every block belongs to one part: at most 49 blocks of a texture (the adult's trim, of about 27,600) hold texels of two, and such a block takes the color of the part with the most in it. Only the Goron vest and hood textures have parts that overlap at all (19 texels each).
- **Tests:** [tools/test_remake_parts.py](../tools/test_remake_parts.py), on a made-up mesh and texture. With the package on the PC it also checks the shipped table against the generator and each texture's recolor, and `REMAKE_PARTS_OUT=<folder>` saves a picture of each mask (game data: keep it out of the repo). `RealZoraPartsTests` in [tools/test_remake_recolor.py](../tools/test_remake_recolor.py) (local only, skipped without the package, about 10 s) recolors every Zora part at once in a different color, decodes level 0 before and after, and counts the pixels that moved: none outside the parts, and every part moved.
- **Checked in the running game** only for the [parts listed there](#per-part-colors); the rest was checked offline, by drawing the recolored textures on the models.

### First live check: material values

#### The game boots with the monitor on

The earlier `Vulkan initialization failed with error: VK_ERROR_UNKNOWN` came from the monitor being off. With it on, Windows listed the Odyssey G91SD as present and OK, `vulkaninfo --summary` printed no `ERROR` line (AMD Radeon RX 9070 GRE, driver 26.10.44), and the game booted on the first launch (`lichii.exe -g <game>`, started through the Windows shell, GDB stub on). No renderer setting was changed.

#### The stub and the client

- With the stub on, the game sat at "Launching... 100%" until a client connected and sent `c`. It kept running after the client disconnected, and later clients could connect again.
- `bridge/gdb_remote.py` worked against the real stub: no-ack mode, `c`, `get info`, reads and writes, all while the game ran.
- **The game's main module is not listed as `main`.** `get info` names it `Owl.nss` (with `nnrtld`, `movie` and `nnSdk`), so the client's `main_base()`, which looked for `main`, raised on the real game. It now looks for `Owl.nss`.
- The debug server's `search_memory` found the values below. It also has `input_sequence`, which presses controller buttons in the game; it still cannot write memory.

#### The writes

Link's material parameters (952 bytes per material, 129 parameters) were read from the game package and searched for in memory, with child Link on screen in the Kokiri tunic.

| Write | Where | Result |
| --- | --- | --- |
| Red into the RGB of the ten white `vec4`s between offsets 432 and 703 | 262 copies of the `Mt_Vest` and `Mt_Cloth` blocks on the heap | The values stayed (read back), the tunic stayed green. |
| Same | All 4,715 matches of the white run, 3,314 of them outside the heap | Green. |
| Zeros over the first 840 bytes of the block | All 1,048 matches of the start of the `Mt_Vest` block | No visible change, in the world or on the Equipment screen opened afterwards. |
| Red again, with a fresh search on the Equipment screen | All 4,715 matches | Green. |

So none of the copies a search can find is what the game draws from at that moment. Either the game copies the values to the GPU only when it changes them itself, or the drawn copy has a layout the search doesn't match, or the shader ignores them. This check can't tell those apart.

The game stayed stable: tens of thousands of writes while running, no crash, no pause, about 60 FPS afterwards. A write is one round trip, about 2 ms.

#### Not tested then

- Whether materials built later (a scene load, an age change, a reloaded save) pick up edited values.
- Goron and Zora tunics, and adult Link.
- Rewriting the texture in memory.
- A restart: the load address moves on every launch, and there is no value to find again.

### Tested builds

| What | Version |
| --- | --- |
| Lichii (installed, Windows PGO) | `nx2-build-457`, [tag `build-457`](https://github.com/zortos293/Lichii/releases/tag/build-457) |
| Game | Title `0400486024DEC000`, shown as 1.1.1 |
| Game build id (`main`) | `E0F3CCFAF50065AE4EA01EB5AEB13B1A45DA3348` |
| `main` module size | `0x4ea0000` (`get info` shows a `0x4cd0000` range for `Owl.nss`) |

The load address of `main` changes on every launch (seen: `0x80404000`, `0x8077f000`, `0x80d2b000`), so any address must be stored as an offset or found through a pointer chain.

### Memory access: the GDB stub

Read from the source of `build-457` (`src/core/debugger/`):

- **Enable it** in `%APPDATA%\lichii\config\qt-config.ini` with Lichii closed (Lichii rewrites the file on exit). Build 457 hides the checkbox and the port box in its settings, so the file is the only way ([Setup](#setup) has the steps):

  ```ini
  use_gdbstub\default=false
  use_gdbstub=true
  ```

  The port is `gdbstub_port`, default `6543`.
- **It listens on every network interface in build 457, with no password.** Anyone who can reach the port can read and change the game's memory. Newer source binds to this PC only unless `gdbstub_allow_network` is on.
- **The game waits for a debugger.** With the stub on, the game is suspended at boot until a client connects and sends `c`. The bridge connects on its own as the game starts, and a player who leaves the stub on without the bridge gets a black screen.
- **Connecting pauses the game.** Send `c` right away. One client at a time.
- **Reads and writes** are the standard `m addr,len` and `M addr,len:hex` packets. They work while the game runs (confirmed live).
- **Finding the module base:** `qRcmd` with `get info` lists the modules (the game's main one as `Owl.nss`) and the heap range; `get mappings` lists every mapped region.

#### Other ways in

- **Lichii's debug server** (`EDEN_NX2_DEBUG_SERVER=127.0.0.1:6545`, [docs](https://github.com/zortos293/Lichii/blob/main/docs/nx2/debug-mcp.md)): JSON lines over loopback TCP, with `read_memory`, `search_memory`, `screenshot` and `input_sequence`, and no pause. It **cannot write memory**, so it can help find addresses but cannot set a color.
- **Atmosphère-style cheats** (the `dmnt` cheat VM) can write memory every frame, but a cheat file cannot take a color from another program while the game runs.

The community [Cheat GUI](https://github.com/invalid8080-dotcom/Zelda-OOT-Remake-Switch-2---Cheat-GUI) reports writing this game's memory (build `E0F3CCFA`) through the emulator's debugging functionality. It is closed source, its README lists no tunic color cheat, and it was not run here. A web search found no tunic color code for the Remake.

### How the Remake stores the colors

From the game package (read only; no game data is in this repo):

- The Kokiri tunic color is **painted into the albedo textures** (the picker's Remake tint recolors the green in those textures for the same reason, see `TINT_REMAKE` in [app3d.js](../app3d.js)).
- The Goron and Zora tunics are **separate armor models** (`Armor_Adult_Goron`, `Armor_Adult_Zora`) with their own textures, such as `Mt_Angin_Armor_Adult_Goron_Alb`. There is no child version.
- So there is no table of three RGB values like the one the [N64](RetroArch.md) and [3DS](Azahar.md) games have.
- Link's materials do carry float color parameters (names are hashed). One (`ad91cd2b`) is warm yellow on the child's cloth and black on the adult's vest, so it is not a plain albedo multiplier. Several others are white `vec4`s (`d8c1e846`, `6e1f54c6`, …); writing them had no visible effect.

Two candidates for a live write:

1. **A material color multiplier.** Tried in the live check: writing the white parameters changed nothing.
2. **Rewriting the texture in memory.** Works: see [Texture memory](#texture-memory-second-live-check).

### The client: `bridge/gdb_remote.py`

A small GDB remote-protocol client for the stub above. The locator and [the output](#the-bridge-output-bridgelichiipy) use it. It has no dependencies (standard library only).

- **Connect and resume:** `GdbRemote(host, port, timeout).connect()` asks `qSupported`, switches to no-ack mode when the stub offers `QStartNoAckMode` (build 457 does), then sends `c` at once, because connecting pauses the game. `resume=False` leaves it paused.
- **Memory:** `read_memory(addr, n)` and `write_memory(addr, data)` split into `m` / `M` packets (up to 2048 bytes each, within the stub's `PacketSize`; `chunk=` overrides). They do not stop the game. Lichii does not limit the size of a read reply; 64 KB per `m` was the fastest measured (29 MB/s, against 16 MB/s at 2 KB). `read_many(addresses, size)` pipelines many small reads and gives `None` for an unmapped one. `stop_for_write=True` sends an interrupt (0x03) before a write and `c` after it, for a stub that needs the game stopped.
- **Monitor:** `monitor("get info")` sends `qRcmd` (hex on the wire) and returns the text. Lichii answers with one hex packet; streamed `O` packets ended by `OK` also work. `main_base()` returns the load address of the game's main module (`Owl.nss`; pass another name for a different build) from it, and `info()` returns all modules and the heap, Alias, Aslr and Stack ranges. Read the base again after every launch.
- **Framing:** checksums over the escaped bytes, `}` escapes for `}` `#` `$` `*`, `+` / `-` acks with a resend on `-`, and stop replies (`T05…`) that arrive while waiting for an answer are set aside in `stops`. Lichii's stub does not unescape what it receives, which is harmless because the client only sends hex.
- **Errors:** `GdbTimeout`, `GdbProtocolError` (garbage or a closed connection), `GdbRemoteError` (an `Exx` reply, such as an unmapped address); all are a `GdbError`. `close()` is safe to repeat.

It is tested against a fake stub in [tools/test_gdb_remote.py](../tools/test_gdb_remote.py) (`python3 -m unittest discover -p "test_*.py"`). The fake's `get info` text is the real output recorded in the live check. The client was run against the real Lichii there; the `Owl.nss` lookup added afterwards has only run against the fake.

### A mod instead?

A connection is not the missing piece: the stub already provides one, so no mod is needed to open a socket. The idea left from the research was a RomFS material or texture edit (in `load/0400486024DEC000/`) that makes the tunic albedo neutral and leaves its color to a material parameter the bridge writes over the stub.

**Not needed.** Writing the textures works on the unmodified game, and material values do not color Link's tunic.

### What the research changed on the test PC

- Fifth live check, 2027-01-01 (the rest of the outfit): `qt-config.ini` had `use_gdbstub` turned on and `check_for_updates` turned off, then was **restored** from `qt-config.ini.bak-2027-01-01-tp154` (left next to it). The child and adult saves were loaded and boots and tunics equipped with controller input; **nothing was saved, and no autosave happened** (every file in the save folder matches the copy made first, `Backups/tp154-lichii-saves-2027-01-01`). Texture writes were undone where the copies were still there; Lichii was then closed by stopping its process, which discards the rest.
- Seventh live check, 2027-01-01 (Zora parts): `qt-config.ini` had `use_gdbstub` turned on and `check_for_updates` turned off, then was **restored** from `qt-config.ini.bak-2027-01-01-tp157` (left next to it). The adult autosave was loaded and the Kokiri, Zora and Goron tunics equipped on the Equipment screen with controller input; **nothing was saved**, and every file in the save folder matched the copy made first, `Backups/tp157-lichii-saves-2027-01-01`. Colors were restored, then the bridge and Lichii were closed. Lichii was restarted once, because the first save loaded was a child's.
- Sixth live check, 2027-01-01 (per-part colors): `qt-config.ini` had `use_gdbstub` turned on and `check_for_updates` turned off, then was **restored** from `qt-config.ini.bak-2027-01-01-tp156` (left next to it). The child and adult saves were loaded and the Goron tunic equipped with controller input; **nothing was saved**, and every file in the save folder matched the copy made first, `Backups/tp156-lichii-saves-2027-01-01`. Colors were restored, then the bridge and Lichii were closed.
- Fourth live check, 2027-01-01 (outfit parts): `qt-config.ini` had `use_gdbstub` turned on and `check_for_updates` turned off, then was **restored** from `qt-config.ini.bak-2027-01-01-tp151` (left next to it). Saves were loaded with controller input and tunics equipped; nothing was saved by hand. Walking into the Temple of Time made **the game autosave over the oldest autosave** (slot 2, from 8 November 2026) and rewrite `option.sav`; both were put back from a copy made first, and every file in the save folder matched it afterwards. The copy is `Backups/tp151-lichii-saves-2027-01-01`, with the session's own autosave beside it in `…-session-autosave`. Lichii was restarted once for the restart test and closed at the end; texture writes were undone where the copies were still there.
- Seen once and not explained: after texture writes, a reload to the title screen drew the Continue button's highlight as stripes. It was normal after the restart.
- The output's live check, 2027-01-01: `qt-config.ini` had `use_gdbstub` turned on and `check_for_updates` turned off, then was **restored** from `qt-config.ini.bak-2027-01-01-tp148` (left next to it). Nothing was saved by hand; Lichii was closed afterwards and all memory writes had been undone. The game's `account.sav` was rewritten while it ran.

- `qt-config.ini`: `use_gdbstub` turned on and `check_for_updates` turned off during testing. **Restored** from the copy made first, `qt-config.ini.bak-2026-12-31-tp138`, which is still next to it.
- **Lichii was updated by accident** (build 457 to 2026.12.6): an automated Enter keypress most likely accepted an update prompt the screenshot did not show. It was **rolled back** from the updater's `.update-backup`, and the restored files match that backup byte for byte. The backup folder is still in the Lichii folder, and a copy of the updated build is in `%TEMP%\tp138\updated-2026.12.6`.
- The launch attempts also wrote Lichii's usual files (logs, caches, window state, the game's custom settings file, `sdl2-config.ini` for `eden-cli`). Saves, keys, NAND contents and the game package were not changed.
- Live check, 2027-01-01: `qt-config.ini` had `use_gdbstub` turned on and `check_for_updates` turned off, then was **restored** from `qt-config.ini.bak-2027-01-01-tp142` (left next to it). Lichii was closed afterwards. Nothing was saved by hand, and all memory writes were undone before it closed.
- Third live check, 2027-01-01 (the locator): `qt-config.ini` was changed the same way and **restored** from `qt-config.ini.bak-2027-01-01-tp147` (left next to it). Controller input was sent through the debug server to load saves and equip tunics; nothing was saved. The one texture write was restored byte for byte, and Lichii was closed afterwards.
- Second live check, 2027-01-01: `qt-config.ini` was changed the same way and **restored** from `qt-config.ini.bak-2027-01-01-tp144` (left next to it). Lichii was closed afterwards and all memory writes still in the game's buffers were undone. Nothing was saved by hand, but **the game autosaved** when Link walked into Hyrule Castle Town for the loading-zone test, adding an autosave newer than the one the session started from.
