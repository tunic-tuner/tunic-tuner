# Lichii (OoT Remake): live tunic research

Can the bridge set the Remake's tunic color while the game runs in [Lichii](https://github.com/zortos293/Lichii)? This page records the research and the live check of 2027-01-01. **There is no Lichii output**: the Remake stays preview only (see [Live update](Live-update.md)).

## Verdict: NO-GO

Don't build the `lichii` output. Reading and writing the running game's memory works, but **writing Link's material values changed nothing on screen**, and no other value that holds the tunic color is known.

| Question | State |
| --- | --- |
| Can a program read and write guest memory? | **Yes**, proven live over the GDB stub, with the game running. |
| Is there a color value to write? | **None found.** No per-tunic RGB exists, and the material values found in memory have no visible effect. |
| Address or pointer chain | **None**: there is nothing to point at. |
| Survives scene loads, age change, restart | **Not tested** (nothing to keep). |
| Live write with a screenshot | **Done**: the tunic stayed green. |

## The live check (2027-01-01)

### The game boots with the monitor on

The earlier `Vulkan initialization failed with error: VK_ERROR_UNKNOWN` came from the monitor being off. With it on, Windows listed the Odyssey G91SD as present and OK, `vulkaninfo --summary` printed no `ERROR` line (AMD Radeon RX 9070 GRE, driver 26.10.44), and the game booted on the first launch (`lichii.exe -g <game>`, started through the Windows shell, GDB stub on). No renderer setting was changed.

### The stub and the client

- With the stub on, the game sat at "Launching... 100%" until a client connected and sent `c`. It kept running after the client disconnected, and later clients could connect again.
- `bridge/gdb_remote.py` worked against the real stub: no-ack mode, `c`, `get info`, reads and writes, all while the game ran.
- **The game's main module is not listed as `main`.** `get info` names it `Owl.nss` (with `nnrtld`, `movie` and `nnSdk`), so the client's `main_base()`, which looked for `main`, raised on the real game. It now looks for `Owl.nss`.
- The debug server's `search_memory` found the values below. It also has `input_sequence`, which presses controller buttons in the game; it still cannot write memory.

### The writes

Link's material parameters (952 bytes per material, 129 parameters) were read from the game package and searched for in memory, with child Link on screen in the Kokiri tunic.

| Write | Where | Result |
| --- | --- | --- |
| Red into the RGB of the ten white `vec4`s between offsets 432 and 703 | 262 copies of the `Mt_Vest` and `Mt_Cloth` blocks on the heap | The values stayed (read back), the tunic stayed green. |
| Same | All 4,715 matches of the white run, 3,314 of them outside the heap | Green. |
| Zeros over the first 840 bytes of the block | All 1,048 matches of the start of the `Mt_Vest` block | No visible change, in the world or on the Equipment screen opened afterwards. |
| Red again, with a fresh search on the Equipment screen | All 4,715 matches | Green. |

So none of the copies a search can find is what the game draws from at that moment. Either the game copies the values to the GPU only when it changes them itself, or the drawn copy has a layout the search doesn't match, or the shader ignores them. This check can't tell those apart.

The game stayed stable: tens of thousands of writes while running, no crash, no pause, about 60 FPS afterwards. A write is one round trip, about 2 ms.

### Not tested

- Whether materials built later (a scene load, an age change, a reloaded save) pick up edited values.
- Goron and Zora tunics, and adult Link.
- Rewriting the texture in memory.
- A restart: the load address moves on every launch, and there is no value to find again.

## Tested builds

| What | Version |
| --- | --- |
| Lichii (installed, Windows PGO) | `nx2-build-457`, [tag `build-457`](https://github.com/zortos293/Lichii/releases/tag/build-457) |
| Game | Title `0400486024DEC000`, shown as 1.1.1 |
| Game build id (`main`) | `E0F3CCFAF50065AE4EA01EB5AEB13B1A45DA3348` |
| `main` module size | `0x4ea0000` (`get info` shows a `0x4cd0000` range for `Owl.nss`) |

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
- **Reads and writes** are the standard `m addr,len` and `M addr,len:hex` packets. They work while the game runs (confirmed live).
- **Finding the module base:** `qRcmd` with `get info` lists the modules (the game's main one as `Owl.nss`) and the heap range; `get mappings` lists every mapped region.

### Other ways in

- **Lichii's debug server** (`EDEN_NX2_DEBUG_SERVER=127.0.0.1:6545`, [docs](https://github.com/zortos293/Lichii/blob/main/docs/nx2/debug-mcp.md)): JSON lines over loopback TCP, with `read_memory`, `search_memory`, `screenshot` and `input_sequence`, and no pause. It **cannot write memory**, so it can help find addresses but cannot set a color.
- **Atmosphère-style cheats** (the `dmnt` cheat VM) can write memory every frame, but a cheat file cannot take a color from another program while the game runs.

The community [Cheat GUI](https://github.com/invalid8080-dotcom/Zelda-OOT-Remake-Switch-2---Cheat-GUI) reports writing this game's memory (build `E0F3CCFA`) through the emulator's debugging functionality. It is closed source, its README lists no tunic color cheat, and it was not run here. A web search found no tunic color code for the Remake.

## How the Remake stores the colors

From the game package (read only; no game data is in this repo):

- The Kokiri tunic color is **painted into the albedo textures** (the picker's Remake tint recolors the green in those textures for the same reason, see `TINT_REMAKE` in [app3d.js](../app3d.js)).
- The Goron and Zora tunics are **separate armor models** (`Armor_Adult_Goron`, `Armor_Adult_Zora`) with their own textures, such as `Mt_Angin_Armor_Adult_Goron_Alb`. There is no child version.
- So there is no table of three RGB values like the one the [N64](RetroArch.md) and [3DS](Azahar.md) games have.
- Link's materials do carry float color parameters (names are hashed). One (`ad91cd2b`) is warm yellow on the child's cloth and black on the adult's vest, so it is not a plain albedo multiplier. Several others are white `vec4`s (`d8c1e846`, `6e1f54c6`, …); writing them had no visible effect.

Two candidates for a live write:

1. **A material color multiplier.** Tried in the live check: writing the white parameters changed nothing.
2. **Rewriting the texture in memory.** Untested, and the one lead left. The textures are ASTC compressed, so the output would need its own re-encoding, and whether Lichii picks up the change has to be checked.

## The client: `bridge/gdb_remote.py`

A small GDB remote-protocol client for the stub above. Nothing in the bridge, the CLI or the picker uses it; it was written as groundwork for a `lichii` output. It has no dependencies (standard library only).

- **Connect and resume:** `GdbRemote(host, port, timeout).connect()` asks `qSupported`, switches to no-ack mode when the stub offers `QStartNoAckMode` (build 457 does), then sends `c` at once, because connecting pauses the game. `resume=False` leaves it paused.
- **Memory:** `read_memory(addr, n)` and `write_memory(addr, data)` split into `m` / `M` packets (up to 2048 bytes each, within the stub's `PacketSize`; `chunk=` overrides). They do not stop the game. `stop_for_write=True` sends an interrupt (0x03) before a write and `c` after it, for a stub that needs the game stopped.
- **Monitor:** `monitor("get info")` sends `qRcmd` (hex on the wire) and returns the text. Lichii answers with one hex packet; streamed `O` packets ended by `OK` also work. `main_base()` returns the load address of the game's main module (`Owl.nss`; pass another name for a different build) from it, and `info()` returns all modules and the heap, Alias, Aslr and Stack ranges. Read the base again after every launch.
- **Framing:** checksums over the escaped bytes, `}` escapes for `}` `#` `$` `*`, `+` / `-` acks with a resend on `-`, and stop replies (`T05…`) that arrive while waiting for an answer are set aside in `stops`. Lichii's stub does not unescape what it receives, which is harmless because the client only sends hex.
- **Errors:** `GdbTimeout`, `GdbProtocolError` (garbage or a closed connection), `GdbRemoteError` (an `Exx` reply, such as an unmapped address); all are a `GdbError`. `close()` is safe to repeat.

It is tested against a fake stub in [tools/test_gdb_remote.py](../tools/test_gdb_remote.py) (`python3 -m unittest discover -p "test_*.py"`). The fake's `get info` text is the real output recorded in the live check. The client was run against the real Lichii there; the `Owl.nss` lookup added afterwards has only run against the fake.

## A mod instead?

A connection is not the missing piece: the stub already provides one, so no mod is needed to open a socket. The idea left from the research was a RomFS material or texture edit (in `load/0400486024DEC000/`) that makes the tunic albedo neutral and leaves its color to a material parameter the bridge writes over the stub.

**Not worth trying as it stands.** It depends on the game drawing from a parameter the bridge can write, and the live check found none: even blanking the whole `Mt_Vest` block had no visible effect. A mod would only help after such a value is found, or after a test shows that writing texture memory shows up on screen.

## What the research changed on the test PC

- `qt-config.ini`: `use_gdbstub` turned on and `check_for_updates` turned off during testing. **Restored** from the copy made first, `qt-config.ini.bak-2026-12-31-tp138`, which is still next to it.
- **Lichii was updated by accident** (build 457 to 2026.12.6): an automated Enter keypress most likely accepted an update prompt the screenshot did not show. It was **rolled back** from the updater's `.update-backup`, and the restored files match that backup byte for byte. The backup folder is still in the Lichii folder, and a copy of the updated build is in `%TEMP%\tp138\updated-2026.12.6`.
- The launch attempts also wrote Lichii's usual files (logs, caches, window state, the game's custom settings file, `sdl2-config.ini` for `eden-cli`). Saves, keys, NAND contents and the game package were not changed.
- Live check, 2027-01-01: `qt-config.ini` had `use_gdbstub` turned on and `check_for_updates` turned off, then was **restored** from `qt-config.ini.bak-2027-01-01-tp142` (left next to it). Lichii was closed afterwards. Nothing was saved by hand, and all memory writes were undone before it closed.
