# Lichii (OoT Remake): live tunic research (draft)

Can the bridge set the Remake's tunic color while the game runs in [Lichii](https://github.com/zortos293/Lichii)? This page records the research. **There is no Lichii output yet**: the Remake stays preview only (see [Live update](Live-update.md)).

## Verdict: NO-GO for now

Don't build the `lichii` output yet. Reading and writing the game's memory looks easy from Lichii's source, but **nothing here was proven on a running game**, and no memory location that changes the tunic color is known.

| Question | State |
| --- | --- |
| Can a program read and write guest memory? | Yes in the source (GDB stub). **Not proven live.** |
| Is there a color value to write? | **Unknown.** No per-tunic RGB was found; the colors appear to be in textures. |
| Address or pointer chain | **None found.** |
| Survives scene loads, age change, restart | **Not tested.** |
| Live write with a screenshot | **Not done.** |

The live part stopped because the game did not boot on the test PC: every launch (`-g`, `eden-cli`, the Play button) ended in `Vulkan initialization failed with error: VK_ERROR_UNKNOWN`. It failed the same way with the GDB stub off, so the stub is not the cause.

**Likely cause: the monitor was off**, so Windows had no display. Checked on 2026-12-31 (the last check at 20:38):

- Windows listed the monitor as not present, removed at 09:10 that day. The failed launches were that evening.
- `vulkaninfo --summary`, which has nothing to do with Lichii, failed the same way: `vkGetPhysicalDeviceSurfaceCapabilitiesKHR failed with ERROR_UNKNOWN`.
- It still failed with every Vulkan layer disabled (`VK_LOADER_LAYERS_DISABLE=~all~`), so the Overwolf and Steam overlays are not the cause.

Not yet confirmed: that both work with the monitor on. No launch or setting change was made during this check.

A rerun waited for the display from 2026-12-31 20:45 to 2027-01-01 08:48, checking every 5 minutes. All 145 checks found no monitor present and a `vulkaninfo --summary` with `ERROR` lines, so the theory is still unconfirmed and the live check below was not run. Lichii was not launched and no setting was changed. The verdict stays NO-GO.

### Confirmed with the monitor on (2027-01-01 17:39)

- Windows listed the Odyssey G91SD as present and OK, `vulkaninfo --summary` printed no `ERROR` line (AMD Radeon RX 9070 GRE, driver 26.10.44), and the game booted to its title screen on the first launch (`lichii.exe -g`, started through the Windows shell, GDB stub on). So the monitor was the cause; no renderer setting was changed.
- `bridge/gdb_remote.py` ran against the real stub: no-ack mode, `c`, `get info` and reads all worked while the game ran.
- **The game's main module is not listed as `main`.** `get info` names it `Owl.nss` (`nnrtld`, `Owl.nss`, `movie`, `nnSdk`), so the client's `main_base()` raises on the real game; use `info()['modules']['Owl.nss']`.

## Tested builds

| What | Version |
| --- | --- |
| Lichii (installed, Windows PGO) | `nx2-build-457`, [tag `build-457`](https://github.com/zortos293/Lichii/releases/tag/build-457) |
| Game | Title `0400486024DEC000`, shown as 1.1.1 |
| Game build id (`main`) | `E0F3CCFAF50065AE4EA01EB5AEB13B1A45DA3348` |
| `main` module size | `0x4ea0000` |

The load address of `main` changes on every launch (seen: `0x80404000`, `0x8077f000`, `0x80d2b000`), so any address must be stored as an offset or found through a pointer chain.

## Memory access: the GDB stub

Read from the source of `build-457` (`src/core/debugger/`):

- **Enable it** in *Emulation → Configure → Debugging*, or in `%APPDATA%\lichii\config\qt-config.ini` with Lichii closed (Lichii rewrites the file on exit):

  ```ini
  use_gdbstub\default=false
  use_gdbstub=true
  ```

  The port is `gdbstub_port`, default `6543`.
- **It listens on every network interface in build 457, with no password.** Anyone who can reach the port can read and change the game's memory. Newer source binds to this PC only unless `gdbstub_allow_network` is on.
- **The game waits for a debugger.** With the stub on, the game is suspended at boot until a client connects and sends `c`. A bridge output would have to connect on its own as the game starts, and a player who leaves the stub on without the bridge gets a black screen.
- **Connecting pauses the game.** Send `c` right away. One client at a time.
- **Reads and writes** are the standard `m addr,len` and `M addr,len:hex` packets. Their handlers don't require the game to be stopped, so after `c` they should work while it runs.
- **Finding the module base:** `qRcmd` with `get info` lists the modules (`main` among them) and the heap range; `get mappings` lists every mapped region.

### Other ways in

- **Lichii's debug server** (`EDEN_NX2_DEBUG_SERVER=127.0.0.1:6545`, [docs](https://github.com/zortos293/Lichii/blob/main/docs/nx2/debug-mcp.md)): JSON lines over loopback TCP, with `read_memory`, `search_memory` and `screenshot`, and no pause. It is **read only**, so it can help find addresses but cannot set a color.
- **Atmosphère-style cheats** (the `dmnt` cheat VM) can write memory every frame, but a cheat file cannot take a color from another program while the game runs.

The community [Cheat GUI](https://github.com/invalid8080-dotcom/Zelda-OOT-Remake-Switch-2---Cheat-GUI) reports writing this game's memory (build `E0F3CCFA`) through the emulator's debugging functionality. It is closed source, its README lists no tunic color cheat, and it was not run here. A web search found no tunic color code for the Remake.

## How the Remake stores the colors

From the game package (read only; no game data is in this repo):

- The Kokiri tunic color is **painted into the albedo textures** (the picker's Remake tint recolors the green in those textures for the same reason, see `TINT_REMAKE` in [app3d.js](../app3d.js)).
- The Goron and Zora tunics are **separate armor models** (`Armor_Adult_Goron`, `Armor_Adult_Zora`) with their own textures, such as `Mt_Angin_Armor_Adult_Goron_Alb`. There is no child version.
- So there is no table of three RGB values like the one the [N64](RetroArch.md) and [3DS](Azahar.md) games have.
- Link's materials do carry float color parameters (names are hashed). One (`ad91cd2b`) is warm yellow on the child's cloth and black on the adult's vest, so it is not a plain albedo multiplier. Several others are white `vec4`s (`d8c1e846`, `6e1f54c6`, …) whose effect is unknown.

Two candidates for a live write, both untested:

1. **A material color multiplier.** If one of the white parameters multiplies the albedo and the game copies changes to the GPU every frame, writing three floats recolors the material. Floats above 1 could reach hues the green texture doesn't have, but the whole material changes, trim included.
2. **Rewriting the texture in memory.** The textures are ASTC compressed, so the output would need its own re-encoding, and whether Lichii picks up the change has to be checked.

## The client: `bridge/gdb_remote.py`

A small GDB remote-protocol client for the stub above. Nothing in the bridge, the CLI or the picker uses it yet; it is the groundwork for a `lichii` output, whichever way the tunic write ends up working. It has no dependencies (standard library only).

- **Connect and resume:** `GdbRemote(host, port, timeout).connect()` asks `qSupported`, switches to no-ack mode when the stub offers `QStartNoAckMode` (build 457 does), then sends `c` at once, because connecting pauses the game. `resume=False` leaves it paused.
- **Memory:** `read_memory(addr, n)` and `write_memory(addr, data)` split into `m` / `M` packets (up to 2048 bytes each, within the stub's `PacketSize`; `chunk=` overrides). They do not stop the game. `stop_for_write=True` sends an interrupt (0x03) before a write and `c` after it, for a stub that needs the game stopped.
- **Monitor:** `monitor("get info")` sends `qRcmd` (hex on the wire) and returns the text. Lichii answers with one hex packet; streamed `O` packets ended by `OK` also work. `main_base()` returns the load address of `main` from it, and `info()` returns all modules and the heap, Alias, Aslr and Stack ranges. Read the base again after every launch.
- **Framing:** checksums over the escaped bytes, `}` escapes for `}` `#` `$` `*`, `+` / `-` acks with a resend on `-`, and stop replies (`T05…`) that arrive while waiting for an answer are set aside in `stops`. Lichii's stub does not unescape what it receives, which is harmless because the client only sends hex.
- **Errors:** `GdbTimeout`, `GdbProtocolError` (garbage or a closed connection), `GdbRemoteError` (an `Exx` reply, such as an unmapped address); all are a `GdbError`. `close()` is safe to repeat.

It is tested against a fake stub in [tools/test_gdb_remote.py](../tools/test_gdb_remote.py) (`python3 -m unittest discover -p "test_*.py"`). **Not yet run against a real Lichii**; the live check below does that.

## The live check that is left

Still open. To resume:

1. Turn the monitor on. In PowerShell, `vulkaninfo --summary` must print no `ERROR` line. If it still does, the monitor was not the cause: stop and diagnose that first.
2. With Lichii closed, copy `%APPDATA%\lichii\config\qt-config.ini` to a dated backup, then set `use_gdbstub\default=false` and `use_gdbstub=true`.
3. Launch `lichii.exe` through the Windows shell, as a double-click would, with `EDEN_NX2_DEBUG_SERVER=127.0.0.1:6545` set for the debug server. Press Play and answer No to any update prompt (take a screenshot before every keypress).
4. The screen stays black until a client connects to port 6543: connect, send `c`, and check that `get info` answers and a read of `main` works while the game runs.
5. Load a save without saving over it, and stand Link in the Kokiri tunic in the open.
6. Search the heap for the material parameter blocks (for `Mt_Vest`, the values above in order).
7. Write one white `vec4` at a time to a strong color and take a screenshot, until the tunic changes or all are ruled out. Note any crash or pause.
8. If one works: find a pointer chain from `main`, then check a scene load, an age change, Goron/Zora and a restart.
9. Close Lichii, restore `qt-config.ini` from the backup and check that the stub is off.

GO if step 7 changes the tunic and step 8 finds the value again after a restart.

## If there is no value to write

A connection is not the missing piece: the stub already provides one, so no mod is needed to open a socket. The smallest mod would change **what can be tinted**: a RomFS material or texture edit (in `load/0400486024DEC000/`) that makes the tunic albedo neutral and leaves its color to a material parameter the bridge writes over the stub. It depends on finding such a parameter, and it has not been tried.

## What the research changed on the test PC

- `qt-config.ini`: `use_gdbstub` turned on and `check_for_updates` turned off during testing. **Restored** from the copy made first, `qt-config.ini.bak-2026-12-31-tp138`, which is still next to it.
- **Lichii was updated by accident** (build 457 to 2026.12.6): an automated Enter keypress most likely accepted an update prompt the screenshot did not show. It was **rolled back** from the updater's `.update-backup`, and the restored files match that backup byte for byte. The backup folder is still in the Lichii folder, and a copy of the updated build is in `%TEMP%\tp138\updated-2026.12.6`.
- The launch attempts also wrote Lichii's usual files (logs, caches, window state, the game's custom settings file, `sdl2-config.ini` for `eden-cli`). Saves, keys, NAND contents and the game package were not changed.
