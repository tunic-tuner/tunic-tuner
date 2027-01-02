"""python3 -m unittest tools.test_remake_locate: the memory locator against a fake stub with a made-up memory map."""
import contextlib
import hashlib
import io
import unittest
from unittest import mock

from bridge import gdb_remote as g
from bridge import remake_locate as loc
from tools import test_gdb_remote as fake

HEAP, ALIAS = 0x2106000000, 0x1106000000


def noise(n, seed):
    """n varied bytes, the same every run."""
    out, i = bytearray(), 0
    while len(out) < n:
        out += hashlib.sha256(b'%d/%d' % (seed, i)).digest(); i += 1
    return bytes(out[:n])


TEX = noise(0x2a00, 1)
OTHER = noise(0x1200, 2)


class MapStub(fake.FakeStub):
    """Memory as separate mappings, described by `get mappings` the way Lichii prints them; holes answer E01."""
    def __init__(self, maps):
        super().__init__()
        self.maps = [[start, bytearray(size), perm, state] for start, size, perm, state in maps]
        self.mappings = None        # override of the reported list

    def region(self, addr, n):
        """The bytes of [addr, addr + n), which may span neighbouring mappings; None if any is missing."""
        out, at = bytearray(), addr
        while len(out) < n:
            for start, mem, perm, _ in self.maps:
                if start <= at < start + len(mem) and perm.strip('- '):
                    out += mem[at - start:at - start + n - len(out)]
                    at = addr + len(out)
                    break
            else:
                return None
        return bytes(out)

    def put(self, addr, data):
        for start, mem, _, _ in self.maps:
            for i in range(max(start, addr), min(start + len(mem), addr + len(data))):
                mem[i - start] = data[i - addr]

    def handle(self, body):
        p = g.unescape(body)
        if p[:1] == b'm':
            a, n = (int(x, 16) for x in p[1:].split(b','))
            data = self.region(a, n)
            self.reply(b'E01' if data is None else data.hex().encode())
        elif p.startswith(b'qRcmd,'):
            cmd = bytes.fromhex(p[6:].decode())
            if cmd == b'get mappings':
                out = 'Mappings:\n' + ''.join(
                    '  0x%010x - 0x%010x %s %s ----- [0, 0]\n' % (s, s + size - 1, perm, state)
                    for s, size, perm, state in (self.mappings or [(s, len(m), pm, st) for s, m, pm, st in self.maps]))
            else:
                out = ('Layout:\n  Alias: 0x%x - 0x%x\n  Heap:  0x%x - 0x%x\n'
                       % (ALIAS, ALIAS + 0xffffff, HEAP, HEAP + 0xffffff))
            self.reply(out.encode().hex().encode())
        else:
            super().handle(body)


MAPS = [
    (ALIAS, 0x8000, 'rw-', 'Normal'),
    (ALIAS + 0x8000, 0x8000, 'r--', 'Normal'),          # not writable: not scanned
    (HEAP, 0x10000, 'rw-', 'Normal'),
    (HEAP + 0x10000, 0x10000, 'rw-', 'Normal'),         # neighbour: merged
    (HEAP + 0x40000, 0x8000, 'rw-', 'Normal'),
    (0x80000000, 0x8000, 'rw-', 'CodeData'),            # the module's data, outside heap and alias
]


class Locate(unittest.TestCase):
    def setUp(self):
        self.stub = MapStub(MAPS); self.stub.start()
        self.addCleanup(self.stub.close)
        self.gdb = g.GdbRemote('127.0.0.1', self.stub.port, timeout=2).connect()
        self.addCleanup(self.gdb.close)

    def find(self, textures=None, **kw):
        return loc.locate(self.gdb, textures or {'tex': TEX}, **kw)

    def reads(self):
        return [tuple(int(x, 16) for x in p[1:].split(b',')) for p in self.stub.log if p[:1] == b'm']

    def test_ranges_are_writable_heap_then_alias_with_neighbours_merged(self):
        self.assertEqual(self.find().ranges, [(HEAP, HEAP + 0x20000), (HEAP + 0x40000, HEAP + 0x48000),
                                              (ALIAS, ALIAS + 0x8000)])

    def test_not_found_reads_only_samples(self):
        r = self.find()
        self.assertEqual((r.copies, r.partials), ({'tex': []}, []))
        self.assertEqual(r.stride, loc.stride_for([TEX]))
        self.assertEqual(r.samples, len(self.reads()))
        self.assertEqual({n for _, n in self.reads()}, {64})
        self.assertLess(r.bytes_read, 0x30000 // 50)
        self.assertEqual((r.confirm_bytes, r.unmapped), (0, 0))

    def test_every_copy_of_every_texture(self):
        at = [HEAP + 0x200, HEAP + 0x44e00, ALIAS + 0x1000]
        for a in at:
            self.stub.put(a, TEX)
        self.stub.put(HEAP + 0x8000, OTHER)
        r = self.find({'tex': TEX, 'other': OTHER, 'missing': noise(0x2000, 3)})
        self.assertEqual(r.copies, {'tex': sorted(at), 'other': [HEAP + 0x8000], 'missing': []})
        self.assertEqual(r.confirm_bytes, 3 * len(TEX) + len(OTHER))
        self.assertEqual(r.partials, [])

    def test_found_wherever_it_starts(self):
        # flat stretches make the stride narrower, never a copy missed
        data = noise(0x400, 5) + bytes(0x1200) + noise(0x600, 6) + bytes(0x800)
        step = loc.stride_for([data])
        self.assertLess(step, len(data))
        for a in range(HEAP + 0x2000, HEAP + 0x2000 + step + 0x400, 0x200):
            self.stub.put(a, data)
            self.assertEqual(loc.locate(self.gdb, {'d': data}).copies, {'d': [a]}, hex(a))
            self.stub.put(a, bytes(len(data)))

    def test_copy_across_mappings_and_at_the_end_of_a_range(self):
        across = HEAP + 0x10000 - 0x200
        last = HEAP + 0x48000 - len(OTHER)
        self.stub.put(across, TEX)
        self.stub.put(last, OTHER)
        self.assertEqual(self.find({'a': TEX, 'b': OTHER}).copies, {'a': [across], 'b': [last]})

    def test_only_aligned_copies(self):
        self.stub.put(HEAP + 0x1010, TEX)
        self.assertEqual(self.find().copies, {'tex': []})

    def test_partial_match_is_reported_apart(self):
        broken = bytearray(TEX); broken[-16:] = bytes(16)
        self.stub.put(HEAP + 0x2000, bytes(broken))
        r = self.find()
        self.assertEqual(r.copies, {'tex': []})
        self.assertEqual([(p.name, p.address) for p in r.partials], [('tex', HEAP + 0x2000)])
        self.assertAlmostEqual(r.partials[0].same, 1 - 16 / len(TEX))

    def test_memory_gone_since_the_mappings_were_listed(self):
        self.stub.mappings = [(HEAP, 0x10000, 'rw-', 'Normal')]
        self.stub.maps = [[HEAP, bytearray(0x5000), 'rw-', 'Normal'], [HEAP + 0x6000, bytearray(0xa000), 'rw-', 'Normal']]
        self.stub.put(HEAP + 0x3e00, TEX[:0x1200])         # ends where the hole begins
        self.stub.put(HEAP + 0x6000, OTHER)
        r = self.find({'t': TEX[:0x1200], 'o': OTHER}, stride=0x400)
        self.assertEqual(r.copies, {'t': [HEAP + 0x3e00], 'o': [HEAP + 0x6000]})
        self.assertGreater(r.unmapped, 0)

    def test_progress_and_explicit_ranges(self):
        seen = []
        self.stub.put(HEAP + 0x200, TEX)
        r = self.find(ranges=[(HEAP, HEAP + 0x8000)], stride=0x400, progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(r.copies, {'tex': [HEAP + 0x200]})
        self.assertEqual(seen, [(32, 32)])

    def test_a_flat_texture_is_looked_for_near_the_others(self):
        flat = noise(0x400, 7) + bytes(0x1c00)                      # samples only every 0x2000
        with mock.patch.object(loc, 'FLAT_STRIDE', 0x2400), mock.patch.object(loc, 'NEAR', 0x8000):
            self.stub.put(HEAP + 0x200, TEX)
            self.stub.put(HEAP + 0x4000, flat)
            r = self.find({'tex': TEX, 'flat': flat})
            self.assertEqual(r.copies, {'tex': [HEAP + 0x200], 'flat': [HEAP + 0x4000]})
            self.assertEqual(r.stride, loc.stride_for([TEX]))
            self.stub.put(HEAP + 0x4000, bytes(len(flat)))
            self.stub.put(HEAP + 0x44000, flat)                     # not near: searched everywhere
            self.assertEqual(self.find({'tex': TEX, 'flat': flat}).copies['flat'], [HEAP + 0x44000])
            self.stub.log.clear()                                   # given an address: only there
            r = self.find({'flat': flat}, near=[HEAP + 0x42000])
            self.assertEqual(r.copies, {'flat': [HEAP + 0x44000]})
            self.assertTrue(all(a >= HEAP + 0x3a000 for a, _ in self.reads()))

    def test_writes_nothing(self):
        self.stub.put(HEAP, TEX); self.find()
        self.assertFalse([p for p in self.stub.log if p[:1] == b'M'])

    def test_stale_copy(self):
        self.stub.put(HEAP + 0x200, TEX)
        self.assertTrue(loc.is_current(self.gdb, HEAP + 0x200, TEX))
        self.assertEqual(self.reads(), [(HEAP + 0x200, 64)])         # one small read
        self.stub.put(HEAP + 0x200, OTHER)                           # the scene changed
        self.assertFalse(loc.is_current(self.gdb, HEAP + 0x200, TEX))
        self.assertTrue(loc.is_current(self.gdb, HEAP + 0x200, OTHER))
        self.assertFalse(loc.is_current(self.gdb, HEAP + 0x900000, TEX))   # unmapped


class CommandLine(unittest.TestCase):
    def test_prints_the_copies_and_writes_nothing(self):
        stub = MapStub(MAPS); stub.start(); self.addCleanup(stub.close)
        stub.put(HEAP + 0x200, TEX)
        out = io.StringIO()
        with mock.patch.object(loc.remake_pkg, 'read_tunic_textures', return_value={'tex': TEX}) as read:
            with contextlib.redirect_stdout(out):
                loc.main(['game.nup', 'kokiri', 'adult', '--port', str(stub.port)])
        read.assert_called_once_with('game.nup', 'kokiri', 'adult')
        self.assertIn('0x%x' % (HEAP + 0x200), out.getvalue())
        self.assertFalse([p for p in stub.log if p[:1] == b'M'])


class Stride(unittest.TestCase):
    def test_widest_step_that_samples_every_start(self):
        self.assertEqual(loc.stride_for([noise(0x2000, 1)]), 0x2000)
        self.assertEqual(loc.stride_for([noise(0x2000, 1), noise(0x800, 2)]), 0x800)
        half_flat = noise(0x1000, 3) + bytes(0x1000)
        self.assertEqual(loc.stride_for([half_flat]), 0x1000)
        self.assertEqual(loc.stride_for([bytes(0x1000)]), 0x200)       # nothing to tell apart: every aligned spot


class ReadMany(unittest.TestCase):
    def test_pipelined_and_one_at_a_time(self):
        for no_ack in (True, False):
            stub = MapStub([(HEAP, 0x1000, 'rw-', 'Normal')]); stub.offer_no_ack = no_ack
            stub.start(); self.addCleanup(stub.close)
            stub.put(HEAP, noise(0x1000, 4))
            with g.GdbRemote('127.0.0.1', stub.port, timeout=2) as gdb:
                want = [noise(0x1000, 4)[i:i + 64] for i in range(0, 0x1000, 0x100)] + [None, noise(0x1000, 4)[:64]]
                at = [HEAP + i for i in range(0, 0x1000, 0x100)] + [HEAP + 0x5000, HEAP]
                self.assertEqual(list(gdb.read_many(at, 64, window=5)), want)
                self.assertEqual(gdb.read_memory(HEAP, 4), noise(0x1000, 4)[:4])   # nothing left on the wire


class LongReplies(unittest.TestCase):
    def test_one_packet_of_megabytes(self):
        stub = MapStub([(HEAP, 0x300000, 'rw-', 'Normal')]); stub.start(); self.addCleanup(stub.close)
        data = noise(0x300000, 9); stub.put(HEAP, data)
        with g.GdbRemote('127.0.0.1', stub.port, timeout=10) as gdb:
            self.assertEqual(gdb.read_memory(HEAP, len(data), chunk=len(data)), data)
        self.assertEqual(len([p for p in stub.log if p[:1] == b'm']), 1)


class Mappings(unittest.TestCase):
    def test_parse(self):
        text = ('Mappings:\n'
                '  0x0008000000 - 0x0080b5dfff     Free ----- [0, 0]\n'
                '  0x0080b7e000 - 0x008584dfff r-x Code ----- [0, 0]\n'
                '  0x2106c00000 - 0x2106ffffff rw- Normal -I--- [1, 0]\n')
        self.assertEqual(loc.parse_mappings(text), [
            loc.Region(0x8000000, 0x80b5e000, '   ', 'Free'),
            loc.Region(0x80b7e000, 0x8584e000, 'r-x', 'Code'),
            loc.Region(0x2106c00000, 0x2107000000, 'rw-', 'Normal')])


if __name__ == '__main__':
    unittest.main()
