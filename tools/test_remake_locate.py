"""python3 -m unittest tools.test_remake_locate: the memory locator against a fake stub with a made-up memory map."""
import hashlib
import unittest

from bridge import gdb_remote as g
from bridge import remake_locate as loc
from tools import test_gdb_remote as fake

HEAP, ALIAS = 0x2106000000, 0x1106000000
CHUNK = 0x4000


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
        return loc.locate(self.gdb, textures or {'tex': TEX}, chunk=CHUNK, **kw)

    def reads(self):
        return [tuple(int(x, 16) for x in p[1:].split(b',')) for p in self.stub.log if p[:1] == b'm']

    def test_ranges_are_writable_heap_then_alias_with_neighbours_merged(self):
        self.assertEqual(self.find().ranges, [(HEAP, HEAP + 0x20000), (HEAP + 0x40000, HEAP + 0x48000),
                                              (ALIAS, ALIAS + 0x8000)])

    def test_not_found(self):
        r = self.find()
        self.assertEqual((r.copies, r.partials), ({'tex': []}, []))
        self.assertEqual(r.bytes_read, 0x20000 + 0x8000 + 0x8000)
        self.assertEqual(r.skipped_bytes, 0)

    def test_every_copy_of_every_texture(self):
        at = [HEAP + 0x200, HEAP + 0x44e00, ALIAS + 0x1000]
        for a in at:
            self.stub.put(a, TEX)
        self.stub.put(HEAP + 0x8000, OTHER)
        r = self.find({'tex': TEX, 'other': OTHER, 'missing': noise(0x400, 3)})
        self.assertEqual(r.copies, {'tex': sorted(at), 'other': [HEAP + 0x8000], 'missing': []})
        self.assertEqual(r.confirm_bytes, 3 * len(TEX) + len(OTHER))

    def test_chunk_and_mapping_boundaries(self):
        data = bytes(0x1e0) + noise(0x400, 5)          # a flat start, so the signature is further in
        self.assertEqual(loc.signature(data)[0], 0x1c0)
        straddle = HEAP + 0x3e00                       # its signature is at 0x3fc0..0x4000
        tex = noise(0x300, 4)
        across = HEAP + 0x10000 - 0x200                # over two mappings (and a chunk boundary)
        self.stub.put(straddle, data)
        self.stub.put(across, tex)
        r = loc.locate(self.gdb, {'a': data, 'b': tex}, chunk=0x3fe0)   # a chunk ends inside the signature
        self.assertEqual(r.copies, {'a': [straddle], 'b': [across]})

    def test_a_copy_is_counted_once_whatever_the_chunk_size(self):
        for a in (HEAP + 0x3e00, HEAP + 0x4000, ALIAS):
            self.stub.put(a, TEX[:0x200])
        for chunk in (0x200, 0x230, 0x4000, 0x100000):
            r = loc.locate(self.gdb, {'t': TEX[:0x200]}, chunk=chunk)
            self.assertEqual(r.copies, {'t': [ALIAS, HEAP + 0x3e00, HEAP + 0x4000]}, hex(chunk))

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
        r = self.find({'t': TEX[:0x1200], 'o': OTHER})
        self.assertEqual(r.copies, {'t': [HEAP + 0x3e00], 'o': [HEAP + 0x6000]})
        self.assertEqual(r.skipped_bytes, 0x1000)

    def test_progress_and_explicit_ranges(self):
        seen = []
        self.stub.put(HEAP + 0x200, TEX)
        r = self.find(ranges=[(HEAP, HEAP + 0x8000)], progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(r.copies, {'tex': [HEAP + 0x200]})
        self.assertEqual(seen, [(0x4000, 0x8000), (0x8000, 0x8000)])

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
