"""The 'lichii' output: recolors Link's Kokiri tunic in the OoT Remake running in Lichii (see docs/Lichii.md).

The game's colors are painted into textures, so this finds the textures the game keeps in memory
(bridge/remake_locate.py), recolors the player's own copies (bridge/remake_pkg.py reads them from the game
package, bridge/remake_recolor.py recolors them) and writes them over the GDB stub (bridge/gdb_remote.py).

One worker thread does all the talking: a color request only records the latest wanted color, so requests
that arrive while a write (about 1.4 s) runs are merged, never queued. Nothing is written unless the
running game is the supported build, and nothing before a color is asked for.

Lichii build 457's stub listens on every network interface with no password: anyone who can reach its
port can read and change the game's memory.
"""
import os
import re
import struct
import sys
import threading
import time
import traceback

from . import gdb_remote, remake_locate, remake_pkg, remake_recolor
from .oot3d import NotSupported

LICHII_PORT = 6543
TITLE_ID = 0x0400486024DEC000
BUILD_ID = 'e0f3ccfaf50065ae4ea01eb5aeb13b1a45da3348'      # the game's `main` module, 1.1.1
WARNING = ("Lichii's GDB stub listens on your whole network with no password: "
           'only use it on a network you trust.')

# The ELF note a module carries in its read-only data: name size 4, build id size 20, type 3, "GNU", the id
_NOTE = struct.pack('<III', 4, 20, 3) + b'GNU\0'
_PROGRAM_ID = re.compile(r'Program Id:\s*0x([0-9a-fA-F]+)')
_SCAN_CHUNK = 1 << 16
_CHECKS = 4          # pieces of a texture compared before each write
# The child's cloth trim is mostly flat, which forces a scan step 17 times finer than the others: looked for
# only once other textures of the child set show up.
_NARROW = 'Mt_PantsParts_Player_Child_Alb'
_CHILD_ONLY = tuple(t.name for t in remake_pkg.TUNIC_TEXTURES[('kokiri', 'child')]
                    if t.name not in {a.name for a in remake_pkg.TUNIC_TEXTURES[('kokiri', 'adult')]})


def find_build_id(gdb, module, mappings):
    """The build id (hex) of the module spanning `module` = (start, last), from its ELF note, or None."""
    start, end = module[0], module[1] + 1
    for region in sorted(mappings):
        lo, hi = max(region.start, start), min(region.end, end)
        if lo >= hi or region.perm != 'r--':
            continue
        tail = b''
        for at in range(lo, hi, _SCAN_CHUNK):
            try:
                data = tail + gdb.read_memory(at, min(_SCAN_CHUNK, hi - at), chunk=_SCAN_CHUNK)
            except gdb_remote.GdbRemoteError:
                tail = b''
                continue
            found = data.find(_NOTE)
            if found >= 0 and len(data) >= found + len(_NOTE) + 20:
                return data[found + len(_NOTE):found + len(_NOTE) + 20].hex()
            tail = data[-(len(_NOTE) + 20):]
    return None


def _check_offsets(original):
    """Where a texture is compared before writing it: pieces spread over it that are not flat."""
    usable = [at for at, _ in remake_locate._pieces(original)] or [0]
    step = max(1, len(usable) // _CHECKS)
    return usable[::step][:_CHECKS]


class Lichii:
    """apply({tunic: 'rrggbb'}) and restore() return at once; the worker thread does the rest.

    nup: the player's own game package. interval: least seconds between writes. rescan: how often, while a
    color is on, memory is searched again for copies the game loaded since. retry: seconds between
    connection attempts."""

    def __init__(self, host='127.0.0.1', port=LICHII_PORT, nup='', interval=0.25, rescan=15.0, retry=2.0,
                 timeout=30.0, find_build=find_build_id):
        self.addr, self.nup = (host, port), nup
        self.interval, self.rescan, self.retry, self.timeout = interval, rescan, retry, timeout
        self.find_build = find_build
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.wanted = None            # 'rrggbb' to show, or None: the game's own colors
        self.done = None              # what the last finished write showed
        self._state = ('waiting', 'Waiting for Lichii at %s:%d (turn on its GDB stub). %s' % (host, port, WARNING))
        self.gdb = None
        self.textures = None          # {name: remake_pkg.Texture}, read once
        self.plans = {}               # name -> remake_recolor.Plan
        self.copies = {}              # name -> {address: the bytes it should hold now}
        self.stale = False
        self.narrow_tried = False
        self.refused = False          # the last attempt found a game or build that is not supported
        self.scanned = 0.0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    # ---- what the Core calls --------------------------------------------------------------------

    def status(self):
        with self.lock:
            return {'state': self._state[0], 'message': self._state[1]}

    def connected(self):
        return self.status()['state'] == 'ready'

    def apply(self, colors):
        """Queue the Kokiri color (the only tunic the recolor covers); the colors it took. Latest wins."""
        state = self.status()
        if state['state'] == 'unsupported':
            raise NotSupported(state['message'])
        if 'kokiri' not in colors:
            raise NotSupported('the Remake in Lichii can only recolor the Kokiri tunic for now')
        with self.lock:
            self.wanted = colors['kokiri'].lower()
        self.wake.set()
        return {'kokiri': colors['kokiri']}

    def restore(self):
        """The game's own textures again, written back from the package."""
        with self.lock:
            self.wanted = None
        self.wake.set()

    def close(self, wait=15.0):
        """Restore, disconnect and stop. Waits for the write-back."""
        self.restore()
        self.stopping.set()
        self.wake.set()
        self.thread.join(wait)

    # ---- the worker -----------------------------------------------------------------------------

    def _set_state(self, state, message):
        with self.lock:
            self._state = (state, message)

    def _run(self):
        while True:
            stopping = self.stopping.is_set()
            try:
                if self.gdb is None and not stopping:
                    self._connect()
                if self.gdb is not None:
                    self._work()
            except (gdb_remote.GdbError, OSError) as e:
                self._disconnect()
                self._set_state('waiting', 'Lost Lichii (%s); trying again' % e)
            except remake_pkg.RemakePackageError as e:
                self._disconnect()
                self._set_state('unsupported', 'Cannot read the game package: %s' % e)
            except Exception as e:      # a bug must not silently kill the output
                traceback.print_exc(file=sys.stderr)
                self._disconnect()
                self._set_state('waiting', 'Lichii output failed (%s); trying again' % type(e).__name__)
            if stopping:
                break
            with self.lock:
                pending = self.wanted != self.done
            # a refused game is asked again rarely: every look connects, which pauses it for a moment
            self.wake.wait(self.interval if pending and self.gdb else self.retry * (15 if self.refused else 1))
            self.wake.clear()
        self._disconnect()

    def _disconnect(self):
        gdb, self.gdb = self.gdb, None
        if gdb:
            gdb.close()

    def _connect(self):
        self.refused = False
        if not os.path.isfile(self.nup):      # before connecting: looking must not pause the game for nothing
            self.refused = True
            return self._set_state('unsupported', 'No game package (.nup) at %s' % self.nup)
        gdb = gdb_remote.GdbRemote(self.addr[0], self.addr[1], timeout=self.timeout)
        try:
            gdb.connect()                # sends `c` at once: with the stub on, the game waits for it
        except gdb_remote.GdbError as e:
            self._set_state('waiting', 'Waiting for Lichii at %s:%d (%s). %s' % (*self.addr, e, WARNING))
            return
        try:
            text = gdb.monitor('get info')
            modules = gdb_remote.parse_info(text)['modules']
            title = _PROGRAM_ID.search(text)
            if not title or gdb_remote.GAME_MODULE not in modules:
                self._set_state('waiting', 'Lichii connected, waiting for the game to load')
                gdb.close()
                return
            if int(title.group(1), 16) != TITLE_ID:
                return self._refuse(gdb, 'another game is running (title %016x)' % int(title.group(1), 16))
            build = self.find_build(gdb, modules[gdb_remote.GAME_MODULE],
                                    remake_locate.parse_mappings(gdb.monitor('get mappings')))
            if build != BUILD_ID:
                return self._refuse(gdb, 'unsupported game build (%s)' % (build or 'build id not found'))
        except BaseException:
            gdb.close()
            raise
        self.gdb = gdb
        self.done = None                  # a new connection: show the wanted color again
        self.scanned = 0.0
        self._set_state('ready', 'Lichii connected. %s' % WARNING)

    def _refuse(self, gdb, why):
        gdb.close()
        self.refused = True
        self._set_state('unsupported', 'Not writing to the game: %s. Only the Remake 1.1.1 (build %s) is supported.'
                        % (why, BUILD_ID[:8]))

    def _work(self):
        with self.lock:
            wanted = self.wanted
        # also how a closed Lichii is noticed while nothing is being written
        self.gdb.info()
        if wanted is None:
            if self.done is not None or any(self._recolored()):
                self._write(None)
            self.done = None
        elif wanted != self.done:
            self._write(wanted)
            self.done = wanted
        elif time.monotonic() - self.scanned >= self.rescan:
            if self._scan():
                self._write(wanted)

    def _recolored(self):
        return [a for name, copies in self.copies.items() for a, data in copies.items()
                if data is not self.textures[name].data]

    def _load(self):
        if self.textures is None:
            textures = {}
            for age in ('adult', 'child'):
                textures.update(remake_pkg.read_tunic_textures(self.nup, 'kokiri', age))
            self.textures = textures

    def _current(self, name, address, held):
        """Whether the copy still holds what we expect (what we wrote, or the original)."""
        for at in _check_offsets(self.textures[name].data):
            want = held[at:at + remake_locate.PIECE]
            try:
                if self.gdb.read_memory(address + at, len(want)) != want:
                    return False
            except gdb_remote.GdbRemoteError:
                return False
        return True

    def _scan(self):
        """Look for untouched copies and add them to the known ones; True if there are new ones."""
        self._load()
        new = self._locate({n: t for n, t in self.textures.items() if n != _NARROW})
        if self.stale:
            self.narrow_tried = False
        if any(self.copies.get(n) for n in _CHILD_ONLY) and not self.copies.get(_NARROW) and not self.narrow_tried:
            self.narrow_tried = True      # a slow search: again only after a copy has gone
            near = [a for n in _CHILD_ONLY for a in self.copies.get(n, {})]
            new = self._locate({_NARROW: self.textures[_NARROW]}, near) or new
        self.scanned = time.monotonic()
        self.stale = False
        return new

    def _locate(self, textures, near=None):
        result = remake_locate.locate(self.gdb, textures, near=near)
        new = False
        for name, addresses in result.copies.items():
            held = self.copies.setdefault(name, {})
            for address in addresses:
                if address not in held or held[address] is not self.textures[name].data:
                    new = True
                held[address] = self.textures[name].data
        return new

    def _write(self, color):
        """Writes `color` (None: the originals) over every known copy that still holds what it should; scans
        first when nothing is known or a copy has gone."""
        self._load()
        if color is not None and (self.stale or not any(self.copies.values())):
            self._scan()
        data = {}

        def paint(name):
            if name not in data:
                texture = self.textures[name]
                if color is None:
                    data[name] = texture.data
                else:
                    plan = self.plans.get(name)
                    if plan is None:
                        plan = self.plans[name] = remake_recolor.prepare(texture.data, texture.format)
                    data[name] = plan.recolor(color)
            return data[name]

        gone = False
        for name, copies in list(self.copies.items()):
            for address, held in list(copies.items()):
                if color is None and held is self.textures[name].data:
                    continue
                if not self._current(name, address, held):
                    del copies[address]
                    gone = True
                    continue
                new = paint(name)
                copies[address] = new     # before the write: if it breaks half way, the next check sees it
                try:
                    self.gdb.write_memory(address, new)
                except gdb_remote.GdbRemoteError:
                    del copies[address]
                    gone = True
        if gone:
            self.stale = True
            if color is not None and self._scan():
                for name, copies in self.copies.items():      # the fresh copies still hold the originals
                    for address, held in copies.items():
                        if held is self.textures[name].data:
                            copies[address] = paint(name)
                            self.gdb.write_memory(address, copies[address])
        if color is not None:
            found = sum(map(len, self.copies.values()))
            self._set_state('ready', ('Lichii connected, %d texture copies colored. ' % found if found else
                                      "Lichii connected, but Link's tunic textures are not in memory yet. ") + WARNING)
        else:
            self._set_state('ready', 'Lichii connected. %s' % WARNING)
