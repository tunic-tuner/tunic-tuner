"""python3 -m unittest tools.test_lichii: the Lichii output against a fake stub holding a made-up memory map and
a made-up package (no game data, no emulator)."""
import json
import os
import struct
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

from bridge import Core, Lichii, NotSupported, RetroArch, State, make_handler
from bridge import gdb_remote as g
from bridge import lichii as li
from bridge import remake_parts
from bridge import remake_pkg as pkg
from bridge import remake_recolor as rr
from bridge.services import build_services
from tools import test_remake_locate as locate_test
from tools import test_remake_pkg as pkg_test

HEAP, ALIAS = locate_test.HEAP, locate_test.ALIAS
MODULE = 0x80000000
NOTE = li._NOTE + bytes.fromhex(li.BUILD_ID)


def green_bc1(seed):
    """A 64x64 BC1 texture in tunic greens, with varied picks between the two colors."""
    picks = locate_test.noise(2048, seed)
    out = bytearray()
    for at in range(0, 2048, 8):
        g1, g2 = 40 + picks[at] % 20, 20 + picks[at + 1] % 10
        out += struct.pack('<HH', (4 << 11) | (g1 << 5) | 4, (2 << 11) | (g2 << 5) | 2) + picks[at + 4:at + 8]
    return bytes(out)


def tinted_bc1(seed, tunic):
    """The same in Goron reds or Zora blues, so the recolor's test takes them."""
    picks = locate_test.noise(2048, seed)
    out = bytearray()
    for at in range(0, 2048, 8):
        hi, lo = 24 + picks[at] % 7, 14 + picks[at + 1] % 5
        a, b = ((hi << 11) | 4, (lo << 11) | 2) if tunic == 'goron' else ((4 << 5) | hi, (2 << 5) | lo)
        out += struct.pack('<HH', a, b) + picks[at + 4:at + 8]
    return bytes(out)


TUNIC_OF = li._TUNIC_OF
NAMES = sorted(TUNIC_OF)
TEXTURES = {name: green_bc1(i + 10) if TUNIC_OF[name] == 'kokiri' else tinted_bc1(i + 10, TUNIC_OF[name])
            for i, name in enumerate(NAMES)}
ADULT = [t.name for t in pkg.TUNIC_TEXTURES[('kokiri', 'adult')]]
CHILD = [t.name for t in pkg.TUNIC_TEXTURES[('kokiri', 'child')]]
GORON = [n for n in NAMES if TUNIC_OF[n] == 'goron' and n in li._COLORED]
ZORA = [n for n in NAMES if TUNIC_OF[n] == 'zora' and n in li._COLORED]
VEST, TRIM = 'Mt_Vest_Player_Adult_Alb', 'Mt_Angin_Acs_Player_Adult_Alb'
WEAVE = 'Angin_Tile_A_Alb'
INNER = 'Mt_Inner_Armor_Adult_Goron_Alb'
GORON_VEST = 'Mt_Vest_Armor_Adult_Goron_Alb'


def recolored(name, color):
    if name not in li._COLORED:
        return TEXTURES[name]
    return rr.prepare(TEXTURES[name], 'bc1', TUNIC_OF[name]).recolor(color)


class Stub(locate_test.MapStub):
    """MapStub that takes writes, serves the module's build id and accepts connections again."""

    def __init__(self, build=NOTE, program=li.TITLE_ID, module=True):
        super().__init__([(ALIAS, 0x8000, 'rw-', 'Normal'), (HEAP, 0x20000, 'rw-', 'Normal'),
                          (MODULE, 0x2000, 'r--', 'CodeData')])
        self.put(MODULE + 0x1000, build)
        self.program, self.module = program, module
        self.writes = 0
        self.connections = 0
        self.delay = 0

    def run(self):
        while True:
            self.no_ack, self.running = False, False
            try:
                super().run()
            except OSError:
                return
            if self.sock:
                self.sock.close()
            if self.srv.fileno() < 0:
                return

    def handle(self, body):
        p = g.unescape(body)
        if p.startswith(b'qSupported'):
            self.connections += 1
        if p[:1] == b'M':
            head, data = p[1:].split(b':')
            address, size = (int(x, 16) for x in head.split(b','))
            if self.region(address, size) is None:
                return self.reply(b'E01')
            time.sleep(self.delay)
            self.put(address, bytes.fromhex(data.decode()))
            self.writes += 1
            return self.reply(b'OK')
        if p.startswith(b'qRcmd,') and bytes.fromhex(p[6:].decode()) == b'get info':
            text = ('Process:     0x51 (Application)\nProgram Id:  0x%016x\nLayout:\n  Alias: 0x%x - 0x%x\n'
                    '  Heap:  0x%x - 0x%x\nModules:\n' % (self.program, ALIAS, ALIAS + 0xffffff, HEAP, HEAP + 0xffffff))
            if self.module:
                text += '  0x%010x - 0x%010x Owl.nss\n' % (MODULE, MODULE + 0x1fff)
            return self.reply(text.encode().hex().encode())
        super().handle(body)


def wait_for(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


class Fixture(unittest.TestCase):
    def package(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, 'made-up.nup')
        with open(path, 'wb') as f:
            f.write(pkg_test.make_nup({pkg.texture_path(n): (pkg_test.make_bntx(d, fmt=0x1a06), 0)
                                       for n, d in TEXTURES.items()}))
        return path

    def stub(self, **kw):
        stub = Stub(**kw)
        stub.start()
        self.addCleanup(stub.close)
        return stub

    def output(self, stub, **kw):
        kw.setdefault('retry', 0.05)
        kw.setdefault('interval', 0.01)
        kw.setdefault('rescan', 60)
        kw.setdefault('recheck', 60)
        kw.setdefault('look', 0.05)
        kw.setdefault('settle', 0)
        out = Lichii('127.0.0.1', stub.port, self.package(), timeout=2, **kw)
        self.addCleanup(out.close)
        return out

    def load(self, stub, names=ADULT, at=HEAP):
        """Put the textures in memory; {name: address}."""
        places = {name: at + 0x2000 * i for i, name in enumerate(names)}
        for name, address in places.items():
            stub.put(address, TEXTURES[name])
        return places

    def move(self, stub, places, to, color):
        """The game moves the written copies and reuses the old memory."""
        moved = {name: to + 0x2000 * i for i, name in enumerate(places)}
        for name, address in places.items():
            stub.put(moved[name], recolored(name, color))
            stub.put(address, locate_test.noise(2048, 99))
        return moved

    def holds(self, stub, places, color):
        return all(stub.region(a, len(TEXTURES[n])) == (recolored(n, color) if color else TEXTURES[n])
                   for n, a in places.items())


class Detect(Fixture):
    def test_good_build_is_ready_and_nothing_is_written(self):
        stub = self.stub()
        self.load(stub)
        out = self.output(stub)
        self.assertTrue(wait_for(out.connected), out.status())
        self.assertTrue(stub.running, 'the client sent c')
        self.assertIn('no password', out.status()['message'])
        time.sleep(0.2)
        self.assertEqual(stub.writes, 0)

    def test_unknown_build_is_refused(self):
        for kw, why in (({'build': li._NOTE + b'\x11' * 20}, 'unsupported game build (1111'),
                        ({'build': b'no note'}, 'build id not found'),
                        ({'program': 0x01007ef00011e000}, 'another game')):
            stub = self.stub(**kw)
            places = self.load(stub)
            out = self.output(stub)
            self.assertTrue(wait_for(lambda: out.status()['state'] == 'unsupported'), out.status())
            self.assertIn(why, out.status()['message'])
            with self.assertRaisesRegex(NotSupported, 'Not writing'):
                out.apply({'kokiri': 'c81e1e'})
            self.assertEqual(stub.writes, 0)
            self.assertTrue(self.holds(stub, places, None))

    def test_waits_for_the_game_to_load(self):
        stub = self.stub(module=False)
        out = self.output(stub)
        self.assertTrue(wait_for(lambda: 'waiting for the game' in out.status()['message']), out.status())
        stub.module = True
        self.assertTrue(wait_for(out.connected), out.status())

    def test_nobody_listening(self):
        stub = self.stub()
        stub.close()
        out = self.output(stub)
        self.assertTrue(wait_for(lambda: 'Waiting for Lichii' in out.status()['message']))
        out.apply({'kokiri': 'c81e1e'})       # kept for when it appears
        self.assertEqual(out.status()['state'], 'waiting')

    def test_package_that_is_missing_or_cannot_be_read(self):
        stub = self.stub()
        missing = os.path.join(tempfile.gettempdir(), 'no-such.nup')
        out = Lichii('127.0.0.1', stub.port, missing, retry=0.05, timeout=2)
        self.addCleanup(out.close)
        self.assertTrue(wait_for(lambda: 'No game package' in out.status()['message']), out.status())
        self.assertEqual(stub.connections, 0)
        with self.assertRaisesRegex(NotSupported, 'No game package'):
            out.apply({'kokiri': 'c81e1e'})
        broken = self.output(stub)
        with open(broken.nup, 'wb') as f:
            f.write(b'not a package' * 20)
        self.assertTrue(wait_for(broken.connected), broken.status())
        broken.apply({'kokiri': 'c81e1e'})
        self.assertTrue(wait_for(lambda: stub.connections > 1))
        self.assertEqual(stub.writes, 0)


class Write(Fixture):
    def test_apply_writes_every_copy_and_restore_brings_the_originals_back(self):
        stub = self.stub()
        places = self.load(stub)
        second = self.load(stub, at=ALIAS)
        out = self.output(stub)
        self.assertTrue(wait_for(out.connected))
        self.assertEqual(out.apply({'kokiri': 'C81E1E', 'goron': '112233'}), {'kokiri': 'C81E1E', 'goron': '112233'})
        self.assertTrue(wait_for(lambda: self.holds(stub, places, 'c81e1e') and self.holds(stub, second, 'c81e1e')))
        self.assertNotEqual(recolored(ADULT[0], 'c81e1e'), TEXTURES[ADULT[0]])
        out.apply({'kokiri': '2860c8'})
        self.assertTrue(wait_for(lambda: self.holds(stub, places, '2860c8') and self.holds(stub, second, '2860c8')))
        out.restore()
        self.assertTrue(wait_for(lambda: self.holds(stub, places, None) and self.holds(stub, second, None)))

    def test_child_textures_including_the_narrow_one(self):
        stub = self.stub()
        places = self.load(stub, names=[t.name for t in pkg.TUNIC_TEXTURES[('kokiri', 'child')]])
        out = self.output(stub)
        self.assertTrue(wait_for(out.connected))
        out.apply({'kokiri': 'c81e1e'})
        self.assertTrue(wait_for(lambda: self.holds(stub, places, 'c81e1e')))

    def test_goron_and_zora_each_get_their_own_color(self):
        stub = self.stub()
        goron, zora = self.load(stub, GORON), self.load(stub, ZORA, at=HEAP + 0x8000)
        adult = self.load(stub, at=ALIAS)
        out = self.output(stub)
        self.assertNotEqual(recolored(GORON[0], '2860c8'), TEXTURES[GORON[0]])
        self.assertEqual(out.apply({'goron': '2860c8'}), {'goron': '2860c8'})
        self.assertTrue(wait_for(lambda: self.holds(stub, goron, '2860c8')))
        self.assertTrue(self.holds(stub, zora, None) and self.holds(stub, adult, None))
        out.apply({'zora': 'C81E1E'})          # the Goron color stays
        self.assertTrue(wait_for(lambda: self.holds(stub, zora, 'c81e1e')))
        self.assertTrue(self.holds(stub, goron, '2860c8') and self.holds(stub, adult, None))
        out.restore()
        self.assertTrue(wait_for(lambda: all(self.holds(stub, p, None) for p in (goron, zora, adult))))

    def test_tunic_not_worn_yet_is_colored_when_it_appears(self):
        stub = self.stub()
        adult = self.load(stub)
        out = self.output(stub, rescan=0.1)
        out.apply({'kokiri': 'c81e1e', 'goron': '2860c8'})
        self.assertTrue(wait_for(lambda: self.holds(stub, adult, 'c81e1e')))
        self.assertTrue(wait_for(lambda: 'Goron tunic' in out.status()['message']), out.status())
        goron = self.load(stub, GORON, at=ALIAS)            # the tunic is put on
        self.assertTrue(wait_for(lambda: self.holds(stub, goron, '2860c8')))
        self.assertTrue(wait_for(lambda: 'Goron' not in out.status()['message']))

    def test_child_and_adult_switch(self):
        stub = self.stub()
        adult = self.load(stub)
        out = self.output(stub, rescan=0.1)
        out.apply({'kokiri': 'c81e1e'})
        self.assertTrue(wait_for(lambda: self.holds(stub, adult, 'c81e1e')))
        child = self.load(stub, CHILD, at=HEAP + 0x8000)    # a child save is loaded
        self.assertTrue(wait_for(lambda: self.holds(stub, child, 'c81e1e')))
        out.apply({'kokiri': '2860c8'})
        self.assertTrue(wait_for(lambda: self.holds(stub, child, '2860c8')))
        out.restore()
        self.assertTrue(wait_for(lambda: self.holds(stub, child, None)))

    def test_late_copies_are_looked_for_until_the_set_settles(self):
        """The Goron case: the copy the game draws appears seconds after the first, as a buffer that fills."""
        stub = self.stub()
        early = self.load(stub, GORON)
        out = self.output(stub, settle=2.0, look=0.05)      # the periodic rescan (60 s) would be far too late
        out.apply({'goron': '2860c8'})
        self.assertTrue(wait_for(lambda: self.holds(stub, early, '2860c8')))
        stub.put(ALIAS, TEXTURES[GORON[0]][:64])            # only its first bytes are there
        time.sleep(0.3)
        self.assertEqual(stub.region(ALIAS, 2048)[64:], bytes(2048 - 64), 'not written while incomplete')
        late = self.load(stub, GORON, at=ALIAS)
        self.assertTrue(wait_for(lambda: self.holds(stub, late, '2860c8')))
        self.assertTrue(self.holds(stub, early, '2860c8'))

    def test_stale_copy_is_found_and_written_again_without_a_color_change(self):
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub, recheck=0.05)
        out.apply({'kokiri': 'c81e1e'})
        self.assertTrue(wait_for(lambda: self.holds(stub, places, 'c81e1e')))
        for address in places.values():          # the game reloaded the originals over them
            stub.put(address, TEXTURES[[n for n, a in places.items() if a == address][0]])
        self.assertTrue(wait_for(lambda: self.holds(stub, places, 'c81e1e')))

    def test_moved_copy_is_followed_by_what_was_written(self):
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub, recheck=60)
        out.apply({'kokiri': 'c81e1e'})
        self.assertTrue(wait_for(lambda: self.holds(stub, places, 'c81e1e')))
        moved = self.move(stub, places, HEAP + 0x10000, 'c81e1e')
        out.apply({'kokiri': '2860c8'})
        self.assertTrue(wait_for(lambda: self.holds(stub, moved, '2860c8')))
        for address in places.values():
            self.assertEqual(stub.region(address, 2048), locate_test.noise(2048, 99))

    def test_restore_reaches_copies_moved_since_the_last_write(self):
        stub = self.stub()
        places = self.load(stub)
        goron = self.load(stub, GORON, at=ALIAS)
        out = self.output(stub)
        out.apply({'kokiri': 'c81e1e', 'goron': '2860c8'})
        self.assertTrue(wait_for(lambda: self.holds(stub, places, 'c81e1e') and self.holds(stub, goron, '2860c8')))
        moved = self.move(stub, places, HEAP + 0x10000, 'c81e1e')
        out.restore()
        self.assertTrue(wait_for(lambda: self.holds(stub, moved, None) and self.holds(stub, goron, None)))
        for address in places.values():
            self.assertEqual(stub.region(address, 2048), locate_test.noise(2048, 99))

    def test_latest_color_wins_without_a_backlog(self):
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub)
        self.assertTrue(wait_for(out.connected))
        painted = []
        real = out._paint
        out._paint = lambda wanted: (painted.append(wanted.get('kokiri', (None,))[0]), real(wanted))
        stub.delay = 0.02                      # a slow write, as the real one is
        for i in range(40):
            out.apply({'kokiri': '%02x8020' % (i * 6)})
            time.sleep(0.005)
        last = '%02x8020' % (39 * 6)
        self.assertTrue(wait_for(lambda: self.holds(stub, places, last), 10))
        self.assertLess(len(painted), 20, painted)
        self.assertEqual(painted[-1], last)

    def test_rescan_when_a_copy_is_gone(self):
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub)
        out.apply({'kokiri': 'c81e1e'})
        self.assertTrue(wait_for(lambda: self.holds(stub, places, 'c81e1e')))
        # the scene changed: the old buffers hold something else and the originals are elsewhere
        for address in places.values():
            stub.put(address, locate_test.noise(2048, 99))
        moved = self.load(stub, at=HEAP + 0x10000)
        out.apply({'kokiri': '2860c8'})
        self.assertTrue(wait_for(lambda: self.holds(stub, moved, '2860c8')))
        for address in places.values():       # the reused memory was left alone
            self.assertEqual(stub.region(address, 2048), locate_test.noise(2048, 99))

    def test_periodic_rescan_paints_copies_loaded_later(self):
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub, rescan=0.1)
        out.apply({'kokiri': 'c81e1e'})
        self.assertTrue(wait_for(lambda: self.holds(stub, places, 'c81e1e')))
        later = self.load(stub, at=ALIAS)
        self.assertTrue(wait_for(lambda: self.holds(stub, later, 'c81e1e')))

    def test_close_restores(self):
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub)
        out.apply({'kokiri': 'c81e1e'})
        self.assertTrue(wait_for(lambda: self.holds(stub, places, 'c81e1e')))
        out.close()
        self.assertTrue(self.holds(stub, places, None))
        self.assertFalse(out.thread.is_alive())

    def test_restore_after_a_dropped_connection(self):
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub)
        out.apply({'kokiri': 'c81e1e'})
        self.assertTrue(wait_for(lambda: self.holds(stub, places, 'c81e1e')))
        stub.sock.shutdown(2)
        out.restore()
        self.assertTrue(wait_for(lambda: self.holds(stub, places, None)))


class Wiring(Fixture):
    def test_core_routes_to_lichii(self):
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub)
        core = Core(RetroArch('127.0.0.1', 1), lichii=out, state=State())
        self.assertTrue(core.has_target('lichii'))
        self.assertFalse(Core(RetroArch('127.0.0.1', 1)).has_target('lichii'))
        core.apply({'kokiri': 'c81e1e', 'zora': '000000'}, 'lichii')
        self.assertEqual(core.state.snapshot(), {'target': 'lichii', 'colors': {'kokiri': 'c81e1e', 'zora': '000000'}})
        self.assertTrue(wait_for(lambda: self.holds(stub, places, 'c81e1e')))
        core.restore('lichii')
        self.assertEqual(core.state.snapshot(), {'target': 'lichii', 'colors': {}})
        self.assertTrue(wait_for(lambda: self.holds(stub, places, None)))

    def test_services_need_a_package_and_a_port(self):
        made = []
        build = lambda **kw: build_services(sail_port=0, pj64_port=0, twitch_factory=mock.Mock(),
                                            lichii_factory=lambda *a: made.append(a) or 'out', **kw)
        self.assertIsNone(build().lichii)
        self.assertIsNone(build(remake_nup='/x.nup', lichii='127.0.0.1:0').lichii)
        s = build(remake_nup='/x.nup')
        self.assertEqual((s.lichii, s.core.lichii, made), ('out', 'out', [('127.0.0.1', 6543, '/x.nup')]))
        build(remake_nup='/x.nup', lichii='10.0.0.2:7000')
        self.assertEqual(made[-1], ('10.0.0.2', 7000, '/x.nup'))


def table(*parts):
    """A made-up part table for a 64x64 BC1 texture (256 blocks): {part: (first block, blocks)}."""
    return (64, 64, 4, 4, {name: run for name, run in parts})


TABLES = {
    VEST: table(('vest', (0, 64)), ('cap band', (64, 32))),
    TRIM: table(('sleeve trim', (8, 24)), ('collar', (4, 1)), ('cap trim', (40, 8)), ('hem fringe', (48, 8))),
    GORON_VEST: table(('vest', (0, 64)), ('cap band', (64, 32))),
    INNER: table(('undershirt', (0, 96)), ('leggings', (96, 96))),
    # the Zora textures, with the real part names ('Mt_Parts_Armor_Adult_Zora_Alb' is one part and needs no table)
    'Mt_Angin_Armor_Adult_Zora_Alb': table(('sleeves', (0, 64)), ('skirt', (64, 64)), ('cap', (128, 64))),
    'Mt_Vest_Armor_Adult_Zora_Alb': table(('vest', (0, 64)), ('cap band', (64, 32))),
    'Mt_Angin_Acs_Armor_Adult_Zora_Alb': table(('cap trim', (8, 24)), ('collar', (4, 1))),
    'Mt_Inner_Armor_Adult_Zora_Alb': table(('undershirt', (0, 96)), ('leggings', (96, 96))),
    'Mt_Leater_Upper_Armor_Adult_Zora_Alb': table(('belt', (0, 32)), ('strap', (32, 32)), ('pouch', (64, 32)),
                                                  ('headband', (96, 16))),
}
ZORA_ALL = sorted(n for n in NAMES if TUNIC_OF[n] == 'zora')
ZORA_PARTS = {part: name for name in ZORA_ALL for part in sorted(remake_parts.texture_parts(name))
              if part not in remake_parts.GROUPS}


def blocks(name, data, part):
    """The blocks of one part of a texture, in the made-up table."""
    return b''.join(data[at:at + 8] for at in remake_parts.part_offsets(name, TEXTURE_OF[name])[part])


TEXTURE_OF = {name: pkg.parse_bntx(pkg_test.make_bntx(data, fmt=0x1a06)) for name, data in TEXTURES.items()}


def outside(name, data, part):
    """The blocks of a texture that the made-up table does not give to `part`."""
    own = set(remake_parts.part_offsets(name, TEXTURE_OF[name])[part])
    return b''.join(data[at:at + 8] for at in range(0, len(data), 8) if at not in own)


def painted(name, parts, base=None):
    """What the output should write: `base` (a tunic color or None) with `parts` painted on it."""
    plan = rr.prepare(TEXTURES[name], 'bc1', TUNIC_OF[name], parts=remake_parts.part_offsets(name, TEXTURE_OF[name]),
                      colored=name in li._COLORED)
    return plan.recolor(parts, onto=plan.recolor(base) if base and name in li._COLORED else None)


class Parts(Fixture):
    def setUp(self):
        tables = mock.patch.dict(remake_parts.REGIONS, TABLES)
        tables.start()
        self.addCleanup(tables.stop)       # runs after the output's own close(), which restores

    def shows(self, stub, places, wanted):
        """Every texture in `places` holds wanted[name], its original where it is not named."""
        return all(stub.region(a, 2048) == wanted.get(n, TEXTURES[n]) for n, a in places.items())

    def test_only_the_parts_blocks_change(self):
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub)
        out.apply({}, {'kokiri': {'vest': 'c81e1e'}})
        want = {VEST: painted(VEST, {'vest': 'c81e1e'})}
        self.assertTrue(wait_for(lambda: self.shows(stub, places, want)), out.status())
        got = stub.region(places[VEST], 2048)
        self.assertNotEqual(blocks(VEST, got, 'vest'), blocks(VEST, TEXTURES[VEST], 'vest'))
        self.assertEqual(outside(VEST, got, 'vest'), outside(VEST, TEXTURES[VEST], 'vest'))
        time.sleep(0.2)
        self.assertEqual(stub.writes, 1, 'only the vest texture is written')
        out.restore()
        self.assertTrue(wait_for(lambda: self.shows(stub, places, {})))

    def test_tunic_color_with_parts_on_top(self):
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub)
        out.apply({'kokiri': '2860c8'}, {'kokiri': {'vest': 'c81e1e', 'trim': 'ffd700'}})
        want = {VEST: painted(VEST, {'vest': 'c81e1e'}, '2860c8'), TRIM: painted(TRIM, {'trim': 'ffd700'}, '2860c8'),
                WEAVE: recolored(WEAVE, '2860c8')}
        self.assertTrue(wait_for(lambda: self.shows(stub, places, want)), out.status())
        self.assertEqual(blocks(VEST, want[VEST], 'cap band'), blocks(VEST, recolored(VEST, '2860c8'), 'cap band'))
        self.assertNotEqual(blocks(VEST, want[VEST], 'vest'), blocks(VEST, recolored(VEST, '2860c8'), 'vest'))
        # parts alone keep the tunic color and replace the parts
        out.apply({}, {'kokiri': {'cap band': 'ffffff'}})
        want = {VEST: painted(VEST, {'cap band': 'ffffff'}, '2860c8'), TRIM: recolored(TRIM, '2860c8'),
                WEAVE: recolored(WEAVE, '2860c8')}
        self.assertTrue(wait_for(lambda: self.shows(stub, places, want)), out.status())
        # a plain tunic color covers every part again
        out.apply({'kokiri': '8020c0'})
        want = {n: recolored(n, '8020c0') for n in ADULT}
        self.assertTrue(wait_for(lambda: self.shows(stub, places, want)), out.status())
        out.restore()
        self.assertTrue(wait_for(lambda: self.shows(stub, places, {})))

    def test_clearing_the_parts_gives_the_game_its_own_colors_back(self):
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub)
        out.apply({}, {'kokiri': {'vest': 'c81e1e'}})
        self.assertTrue(wait_for(lambda: self.shows(stub, places, {VEST: painted(VEST, {'vest': 'c81e1e'})})))
        out.apply({}, {'kokiri': {}})
        self.assertTrue(wait_for(lambda: self.shows(stub, places, {})))

    def test_uncolored_textures_are_written_only_for_a_part(self):
        stub = self.stub()
        places = self.load(stub, [GORON_VEST, INNER])
        out = self.output(stub)
        out.apply({'goron': '2860c8'})
        self.assertTrue(wait_for(lambda: self.shows(stub, places, {GORON_VEST: recolored(GORON_VEST, '2860c8')})))
        time.sleep(0.2)
        self.assertEqual(stub.writes, 1)
        out.apply({}, {'goron': {'undershirt': 'c81e1e'}})
        want = {GORON_VEST: recolored(GORON_VEST, '2860c8'), INNER: painted(INNER, {'undershirt': 'c81e1e'})}
        self.assertTrue(wait_for(lambda: self.shows(stub, places, want)), out.status())
        self.assertEqual(outside(INNER, want[INNER], 'undershirt'), outside(INNER, TEXTURES[INNER], 'undershirt'))
        out.apply({'goron': '2860c8'})          # the undershirt goes back to its own linen
        self.assertTrue(wait_for(lambda: self.shows(stub, places, {GORON_VEST: recolored(GORON_VEST, '2860c8')})))

    def test_every_zora_part_has_its_own_color(self):
        stub = self.stub()
        places = self.load(stub, ZORA_ALL)
        out = self.output(stub)
        self.assertEqual(len(ZORA_PARTS), 14)
        colors = dict(zip(sorted(ZORA_PARTS), ('c81e1e', 'ffd700', '20c040', '8020c0', 'ffffff', 'ff8000', '00c0c0',
                                               '000000', 'ff00ff', '808080', '204080', 'c0c040', '40c0c0', 'c04080')))
        out.apply({}, {'zora': colors})
        want = {n: painted(n, {p: c for p, c in colors.items() if ZORA_PARTS[p] == n}) for n in ZORA_ALL}
        self.assertTrue(wait_for(lambda: self.shows(stub, places, want)), out.status())
        for name in ZORA_ALL:
            own = {p for p in colors if ZORA_PARTS[p] == name}
            self.assertNotEqual(want[name], TEXTURES[name], name)
            if name in TABLES:       # the blocks no part owns are as the game had them
                owned = {at for p in own for at in remake_parts.part_offsets(name, TEXTURE_OF[name])[p]}
                rest = [at for at in range(0, len(want[name]), 8) if at not in owned]
                self.assertTrue(all(want[name][at:at + 8] == TEXTURES[name][at:at + 8] for at in rest), name)
        # one part alone leaves the rest of its texture, and the other textures, as they were
        out.apply({}, {'zora': {'belt': 'c81e1e'}})
        belt = 'Mt_Leater_Upper_Armor_Adult_Zora_Alb'
        self.assertTrue(wait_for(lambda: self.shows(stub, places, {belt: painted(belt, {'belt': 'c81e1e'})})),
                        out.status())
        self.assertEqual(blocks(belt, stub.region(places[belt], 2048), 'strap'), blocks(belt, TEXTURES[belt], 'strap'))
        # the group name takes the collar and the cap's trim; a part's own name wins over it
        trim = 'Mt_Angin_Acs_Armor_Adult_Zora_Alb'
        out.apply({}, {'zora': {'trim': 'c81e1e', 'collar': 'ffd700'}})
        want = {trim: painted(trim, {'trim': 'c81e1e', 'collar': 'ffd700'})}
        self.assertTrue(wait_for(lambda: self.shows(stub, places, want)), out.status())
        self.assertNotEqual(blocks(trim, want[trim], 'cap trim'), blocks(trim, TEXTURES[trim], 'cap trim'))
        self.assertNotEqual(blocks(trim, want[trim], 'collar'), blocks(trim, painted(trim, {'trim': 'c81e1e'}), 'collar'))
        out.restore()
        self.assertTrue(wait_for(lambda: self.shows(stub, places, {})))

    def test_zora_parts_over_a_zora_color_keep_the_color_elsewhere(self):
        stub = self.stub()
        places = self.load(stub, ZORA_ALL)
        out = self.output(stub)
        out.apply({'zora': 'c81e1e'}, {'zora': {'vest': 'ffd700', 'hem ornaments': '20c040', 'undershirt': 'ffffff'}})
        vest, hem, inner = 'Mt_Vest_Armor_Adult_Zora_Alb', 'Mt_Parts_Armor_Adult_Zora_Alb', 'Mt_Inner_Armor_Adult_Zora_Alb'
        want = {n: recolored(n, 'c81e1e') for n in ZORA_ALL if n in li._COLORED}
        want[vest] = painted(vest, {'vest': 'ffd700'}, 'c81e1e')
        want[hem] = painted(hem, {'hem ornaments': '20c040'})
        want[inner] = painted(inner, {'undershirt': 'ffffff'})
        self.assertTrue(wait_for(lambda: self.shows(stub, places, want)), out.status())
        self.assertEqual(blocks(inner, want[inner], 'leggings'), blocks(inner, TEXTURES[inner], 'leggings'))
        out.apply({'zora': 'c81e1e'})         # the parts go, the tunic color stays
        want = {n: recolored(n, 'c81e1e') for n in ZORA_ALL if n in li._COLORED}
        self.assertTrue(wait_for(lambda: self.shows(stub, places, want)), out.status())
        out.restore()
        self.assertTrue(wait_for(lambda: self.shows(stub, places, {})))

    def test_a_small_part_reloaded_or_moved_is_painted_again(self):
        """The collar is one block, between the pieces usually compared."""
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub, recheck=0.05)
        want = painted(TRIM, {'collar': 'c81e1e'})
        changed = [at for at in range(len(want)) if want[at] != TEXTURES[TRIM][at]]
        self.assertTrue(changed and all(at % li.remake_locate.ALIGNMENT >= li.remake_locate.PIECE for at in changed))
        out.apply({}, {'kokiri': {'collar': 'c81e1e'}})
        self.assertTrue(wait_for(lambda: self.shows(stub, places, {TRIM: want})), out.status())
        stub.put(places[TRIM], TEXTURES[TRIM])          # the game loaded its own again
        self.assertTrue(wait_for(lambda: self.shows(stub, places, {TRIM: want})), out.status())
        stub.put(HEAP + 0x10000, want)                  # the game moved it and reused the memory
        stub.put(places[TRIM], locate_test.noise(2048, 99))
        self.assertTrue(wait_for(lambda: stub.region(HEAP + 0x10000, 2048) == want))
        out.restore()
        self.assertTrue(wait_for(lambda: stub.region(HEAP + 0x10000, 2048) == TEXTURES[TRIM]))
        self.assertEqual(stub.region(places[TRIM], 2048), locate_test.noise(2048, 99))

    def test_http_api_takes_parts_and_refuses_unknown_ones(self):
        stub = self.stub()
        places = self.load(stub)
        out = self.output(stub)
        core = Core(RetroArch('127.0.0.1', 1), lichii=out, state=State())
        srv = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(core.ra, core=core))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def post(body, target='lichii'):
            url = 'http://127.0.0.1:%d/colors?target=%s' % (srv.server_address[1], target)
            try:
                with urllib.request.urlopen(url, json.dumps(body).encode(), timeout=5) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as e:
                return e.code, json.load(e)

        code, reply = post({'kokiri': '#2860c8', 'parts': {'kokiri': {'vest': '#C81E1E'}}})
        self.assertEqual(code, 200, reply)
        self.assertEqual(reply, {'ok': True, 'written': {'kokiri': '#2860c8'}, 'parts': {'kokiri': {'vest': '#C81E1E'}}})
        self.assertEqual(core.state.snapshot(), {'target': 'lichii', 'colors': {'kokiri': '2860c8'},
                                                 'parts': {'kokiri': {'vest': 'c81e1e'}}})
        want = {VEST: painted(VEST, {'vest': 'c81e1e'}, '2860c8'), TRIM: recolored(TRIM, '2860c8'),
                WEAVE: recolored(WEAVE, '2860c8')}
        self.assertTrue(wait_for(lambda: self.shows(stub, places, want)), out.status())
        self.assertEqual(post({'parts': {'goron': {'undershirt': '#ffffff'}}})[0], 200)
        every = {p: '#c81e1e' for p in ZORA_PARTS} | {'trim': '#ffd700'}
        code, reply = post({'parts': {'zora': every}})
        self.assertEqual(code, 200, reply)
        self.assertEqual(set(core.state.snapshot()['parts']['zora']), set(every))
        for bad in ('sleeve trim', 'earring', 'hem fringe'):
            code, reply = post({'parts': {'zora': {bad: '#ffffff'}}})
            self.assertEqual(code, 400, bad)
            self.assertIn('unknown part of the zora tunic', reply['error'])
        self.assertEqual(post({'parts': {'zora': {}}})[0], 200)
        for body, text in (({'parts': {'kokiri': {'cape': '#ffffff'}}}, "unknown part of the kokiri tunic: 'cape'"),
                           ({'parts': {'kokiri': {'sleeves': '#ffffff'}}}, 'share one weave'),
                           ({'parts': {'kokiri': {'undershirt': '#ffffff'}}}, 'its parts: cap band'),
                           ({'parts': {'kokiri': {'vest': 'red'}}}, 'bad color'),
                           ({'parts': {'gerudo': {}}}, 'tunics:'), ({'parts': []}, 'must be an object')):
            code, reply = post(body)
            self.assertEqual(code, 400, body)
            self.assertIn(text, reply['error'])
        code, reply = post({'parts': {'kokiri': {'vest': '#ffffff'}}}, 'retroarch')
        self.assertEqual(code, 400)
        self.assertIn('lichii', reply['error'])
        self.assertEqual(post({'kokiri': '#8020c0'})[1], {'ok': True, 'written': {'kokiri': '#8020c0'}})
        self.assertNotIn('kokiri', core.state.snapshot().get('parts', {}))
        core.restore('lichii')
        self.assertEqual(core.state.snapshot(), {'target': 'lichii', 'colors': {}})
        self.assertTrue(wait_for(lambda: self.shows(stub, places, {})))


class Settings(unittest.TestCase):
    def test_values(self):
        from app import settings
        nup = os.path.abspath('not-there.nup')       # whether it exists is not a setting's business
        for key, value in (('lichii', '127.0.0.1:0'), ('lichii', 'host:6543'), ('remake_nup', ''), ('remake_nup', nup)):
            self.assertIsNone(settings.problem(key, value), value)
        for key, value in (('lichii', '127.0.0.1'), ('lichii', 'a:70000'), ('lichii', 5), ('remake_nup', 'rel.nup'),
                           ('remake_nup', '/x.zip'), ('remake_nup', 3)):
            self.assertIsNotNone(settings.problem(key, value), value)


if __name__ == '__main__':
    unittest.main()
