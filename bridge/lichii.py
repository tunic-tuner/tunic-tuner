"""The 'lichii' output: recolors Link's Kokiri, Goron and Zora tunics in the OoT Remake running in Lichii (see docs/Lichii.md).

The game's colors are painted into textures, so this finds the textures the game keeps in memory
(bridge/remake_locate.py), recolors the player's own copies (bridge/remake_pkg.py reads them from the game
package, bridge/remake_recolor.py recolors them) and writes them over the GDB stub (bridge/gdb_remote.py).
Parts of a tunic can have their own colors: only their blocks (bridge/remake_parts.py) take them.

One worker thread does all the talking: a color request only records the latest wanted color, so requests
that arrive while a write (a few seconds) runs are merged, never queued. Nothing is written unless the
running game is the supported build, and nothing before a color is asked for.

The game moves, drops and adds copies of its textures while it runs, so this follows the rule in docs/Lichii.md:
a copy is written only after its whole texture was compared (the locator) and a few pieces of it are compared
again just before writing; a failed check means searching again, for what was written as well as the originals;
new copies are searched for until the set holds still, then now and then.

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

from . import gdb_remote, remake_locate, remake_parts, remake_pkg, remake_recolor
from .colors import TUNICS, merge_parts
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
# The textures painted in the tunic's own color, and which tunic each belongs to. Child and adult Link share one.
_SETS = (('kokiri', 'adult'), ('kokiri', 'child'), ('goron', 'adult'), ('zora', 'adult'))
_TEXTURES = [(tunic, t) for tunic, age in _SETS for t in remake_pkg.TUNIC_TEXTURES[(tunic, age)]]
# The others (undershirt, belt, hood ornaments...) are written only for a part color
_COLORED = {t.name for _, t in _TEXTURES if t.colored}
_TUNIC_OF = {t.name: tunic for tunic, t in _TEXTURES if t.colored or remake_parts.texture_parts(t.name)}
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


def _local(name, parts):
    """The parts among `parts` that this texture paints."""
    own = remake_parts.texture_parts(name)
    return {part: color for part, color in parts.items() if part in own}


def _needed(wanted):
    """The textures that `wanted` ({tunic: (color or None, {part: color})}) changes."""
    return {name for name, tunic in _TUNIC_OF.items() if tunic in wanted
            and ((wanted[tunic][0] and name in _COLORED) or _local(name, wanted[tunic][1]))}


def _check_offsets(original, held):
    """Where a copy is compared before writing it: pieces spread over it that are not flat, and that differ from
    the original when it holds a recolor (so a reloaded original is not mistaken for it)."""
    usable = [at for at, _ in remake_locate._pieces(original)]
    if held is not original:
        usable = [at for at in usable
                  if held[at:at + remake_locate.PIECE] != original[at:at + remake_locate.PIECE]] or usable
    picked = _spread(usable or [0])
    if held is not original and all(held[at:at + remake_locate.PIECE] == original[at:at + remake_locate.PIECE]
                                    for at in picked):
        # a few part blocks can sit between every piece: compare some of them too
        changed = [min(at, len(original) - remake_locate.PIECE) for at in range(0, len(original), 16)
                   if held[at:at + 16] != original[at:at + 16]]
        picked += _spread(changed)
    return picked


def _spread(offsets):
    return offsets[::max(1, len(offsets) // _CHECKS)][:_CHECKS]


class Lichii:
    """apply({tunic: 'rrggbb'}, {tunic: {part: 'rrggbb'}}) and restore() return at once; the worker thread does
    the rest.

    nup: the player's own game package. interval: least seconds between writes. recheck: how often the known
    copies are compared. rescan: how often, while a color is on, memory is searched again for copies the game
    loaded since. After a search finds new copies it is repeated every `look` seconds until none appear for
    `settle` seconds (the copy the game draws can load seconds after the first). retry: seconds between
    connection attempts."""

    def __init__(self, host='127.0.0.1', port=LICHII_PORT, nup='', interval=0.25, rescan=15.0, retry=2.0,
                 timeout=30.0, find_build=find_build_id, recheck=2.0, look=2.0, settle=8.0):
        self.addr, self.nup = (host, port), nup
        self.interval, self.rescan, self.retry, self.timeout = interval, rescan, retry, timeout
        self.recheck, self.look, self.settle = recheck, look, settle
        self.find_build = find_build
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.wanted = {}              # {tunic: (color or None, {part: color})}; empty: the game's own colors
        self.done = {}                # what the last finished write showed
        self._state = ('waiting', 'Waiting for Lichii at %s:%d (turn on its GDB stub). %s' % (host, port, WARNING))
        self.gdb = None
        self.textures = None          # {name: remake_pkg.Texture}, the ones that can be written, read once
        self.plans = {}               # name -> remake_recolor.Plan
        self.painted = {}             # name -> ((color, parts), the recolored bytes)
        self.offsets = {}             # (name, held bytes) -> where to compare
        self.copies = {}              # name -> {address: the bytes it should hold now}
        self.lost = {}                # name -> what a copy that failed its check had been written with
        self.searched = set()         # textures searched for on this connection
        self.stale = False            # a copy failed its check: search again
        self.narrow_tried = False
        self.refused = False          # the last attempt found a game or build that is not supported
        self.scanned = self.checked = self.settled_at = 0.0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    # ---- what the Core calls --------------------------------------------------------------------

    def status(self):
        with self.lock:
            return {'state': self._state[0], 'message': self._state[1]}

    def connected(self):
        return self.status()['state'] == 'ready'

    def apply(self, colors, parts=None):
        """Queue the colors of any of the three tunics, and of parts of them; the tunic colors it took. Latest
        wins per tunic: a tunic color covers all its parts, parts alone keep the tunic color."""
        state = self.status()
        if state['state'] == 'unsupported':
            raise NotSupported(state['message'])
        taken = {t: c for t, c in colors.items() if t in TUNICS}
        parts = {t: {k: c.lower() for k, c in p.items()} for t, p in (parts or {}).items() if t in TUNICS}
        if not taken and not parts:
            raise NotSupported('no tunic color for the Remake in Lichii')
        with self.lock:
            wanted = dict(self.wanted)
            for t in set(taken) | set(parts):
                color = taken.get(t)
                new = merge_parts(*wanted.get(t, (None, {})), color and color.lower(), parts.get(t))
                if new[0] or new[1]:
                    wanted[t] = new
                else:
                    wanted.pop(t, None)
            self.wanted = wanted
        self.wake.set()
        return taken

    def restore(self):
        """The game's own textures again, written back from the package."""
        with self.lock:
            self.wanted = {}
        self.wake.set()

    def close(self, wait=60.0):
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
                # when stopping, reconnect only to take a color back off
                if self.gdb is None and (not stopping or self._recolored()):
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
                colored = bool(self.wanted)
            # a refused game is asked again rarely: every look connects, which pauses it for a moment
            wait = self.retry * (15 if self.refused else 1)
            if self.gdb:
                wait = self.interval if pending else min(wait, self.recheck, self.look) if colored else wait
            self.wake.wait(wait)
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
        self.done = None                  # a new connection: show the wanted colors again
        self.searched = set()             # and search again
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
        if not wanted:
            if self.done or self._recolored():
                self._restore()
            self.done = {}
            return
        self._load()
        needed = _needed(wanted)
        now = time.monotonic()
        if now - self.checked >= self.recheck:
            self._check()
        due = self.look if now < self.settled_at else self.rescan
        if self.stale or not needed <= self.searched or now - self.scanned >= due:
            self._scan(needed)
        self._paint(wanted)
        if self.stale:      # a copy failed its check while writing: find where it went
            self._scan(needed)
            self._paint(wanted)
        self.done = wanted
        self._report(wanted)

    def _recolored(self):
        return bool(self.lost) or any(data is not self.textures[name].data
                                      for name, copies in self.copies.items() for data in copies.values())

    def _load(self):
        if self.textures is None:
            with remake_pkg.NupPackage(self.nup) as package:
                self.textures = {name: package.texture(name) for name in _TUNIC_OF}

    def _current(self, name, address, held):
        """Whether the copy still holds what we expect (what we wrote, or the original)."""
        offsets = self.offsets.get((name, held))
        if offsets is None:
            offsets = self.offsets[(name, held)] = _check_offsets(self.textures[name].data, held)
        for at in offsets:
            want = held[at:at + remake_locate.PIECE]
            try:
                if self.gdb.read_memory(address + at, len(want)) != want:
                    return False
            except gdb_remote.GdbRemoteError:
                return False
        return True

    def _drop(self, name, address):
        """A copy no longer holds what it should: forget it, and remember what it may have taken with it."""
        held = self.copies[name].pop(address)
        if held is not self.textures[name].data:
            self.lost[name] = held
        self.stale = True

    def _check(self):
        for name, copies in list(self.copies.items()):
            for address, held in list(copies.items()):
                if not self._current(name, address, held):
                    self._drop(name, address)
        self.checked = time.monotonic()

    def _scan(self, names, written=None):
        """Search for the untouched textures `names` and for what lost copies were written with (`written`:
        {name: bytes}, searched instead). Copies the search confirms whole are added to the known ones."""
        self._load()
        if written is None:
            targets = [(n, self.textures[n].data) for n in _TUNIC_OF if n in names]
            targets += list(self.lost.items())
            self.searched |= names
        else:
            targets = list(written.items())
        if self.stale:
            self.narrow_tried = False
        new = self._locate([(n, d) for n, d in targets if n != _NARROW])
        narrow = [(n, d) for n, d in targets if n == _NARROW]
        near = [a for n in _CHILD_ONLY for a in self.copies.get(n, {})]
        if narrow and near and (new or not self.narrow_tried):
            self.narrow_tried = True      # can be slow: again only when copies appear or have gone
            new = self._locate(narrow, near) or new
        self.stale = False
        self.scanned = time.monotonic()
        if new:
            self.settled_at = self.scanned + self.settle

    def _locate(self, targets, near=None):
        """targets: [(name, bytes)], a name may come twice. True if a copy appeared or was reloaded."""
        if not targets:
            return False
        keys = {'%s#%d' % (name, i): (name, data) for i, (name, data) in enumerate(targets)}
        result = remake_locate.locate(self.gdb, {k: data for k, (_, data) in keys.items()}, near=near)
        new = False
        for key, addresses in result.copies.items():
            name, data = keys[key]
            held = self.copies.setdefault(name, {})
            for address in addresses:
                if held.get(address) is not data:
                    new = True
                    held[address] = data
            if addresses and self.lost.get(name) is data:
                del self.lost[name]
        return new

    def _bytes_for(self, name, want):
        texture = self.textures[name]
        color, parts = want or (None, {})
        if name not in _COLORED:
            color = None
        parts = _local(name, parts)
        if not color and not parts:
            return texture.data
        key = (color, tuple(sorted(parts.items())))
        if self.painted.get(name, (None,))[0] != key:
            plan = self.plans.get(name)
            if plan is None:
                plan = self.plans[name] = remake_recolor.prepare(texture.data, texture.format, _TUNIC_OF[name],
                                                                 colored=name in _COLORED)
            new = plan.recolor(color) if color else texture.data
            if parts:
                plan.parts = plan.parts or remake_parts.part_offsets(name, texture)
                new = plan.recolor(parts, onto=new)
            self.painted[name] = (key, new)
            self.offsets = {k: v for k, v in self.offsets.items() if k[0] != name}
        return self.painted[name][1]

    def _paint(self, wanted):
        """Write every known copy that does not show `wanted` yet, comparing each just before. A texture that
        `wanted` does not change gets its original."""
        for name, copies in list(self.copies.items()):
            if not copies:
                continue
            new = self._bytes_for(name, wanted.get(_TUNIC_OF[name]))
            for address, held in list(copies.items()):
                if held is new:
                    continue
                if not self._current(name, address, held):
                    self._drop(name, address)
                    continue
                copies[address] = new     # before the write: if it breaks half way, the next check sees it
                try:
                    self.gdb.write_memory(address, new)
                except gdb_remote.GdbRemoteError:
                    del copies[address]
                    self.stale = True

    def _restore(self):
        """The originals over every copy that holds a color, including ones the game has moved since."""
        self._load()
        self._check()
        written = dict(self.lost)
        for name, copies in self.copies.items():
            for held in copies.values():
                if held is not self.textures[name].data:
                    written[name] = held
        if written:
            self._scan(set(), written)
        self._paint({})
        # what could not be found keeps its color until the game loads it again
        self.lost, self.painted, self.stale = {}, {}, False
        self._set_state('ready', 'Lichii connected. %s' % WARNING)

    def _report(self, wanted):
        needed = _needed(wanted)
        shown = {_TUNIC_OF[n] for n in needed if self.copies.get(n)}
        found = sum(len(c) for n, c in self.copies.items() if n in needed)
        message = 'Lichii connected, %d texture copies colored. ' % found
        missing = [t.title() for t in TUNICS if t in wanted and t not in shown]
        if missing:
            message += 'Not in memory yet, colored once worn: %s tunic. ' % ', '.join(missing)
        self._set_state('ready', message + WARNING)
