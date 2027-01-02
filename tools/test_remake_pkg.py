"""bridge/remake_pkg.py against a small made-up package (no game data), and, when the player's own package is
on this machine, against that (read only). Set REMAKE_NUP to point at another copy."""
import hashlib
import os
import struct
import tempfile
import unittest

from bridge import remake_pkg as pkg

try:
    zstd = pkg._zstd()
except pkg.RemakePackageError:
    zstd = None
needs_zstd = unittest.skipUnless(zstd, 'needs Python 3.14+ or backports.zstd')

REAL = os.environ.get('REMAKE_NUP') or (
    '/mnt/c/Users/taylo/Desktop/Emulation/Switch2/Games/The Legend of Zelda Ocarina of Time/'
    'The Legend of Zelda Ocarina of Time [0400486024DEC000][v131072].nup')


def slurp(path):
    with open(path, 'rb') as f:
        return f.read()


def make_bntx(data, fmt=0x3406, width=64, height=64, mips=1, log2=0, offsets=(0,), total=None):
    """A .bntx with just the fields the reader uses; `offsets` are relative to where the data starts."""
    brti, table, start = 0x20, 0x100, 0x200
    head = bytearray(start)
    head[:4] = b'BNTX'
    head[brti:brti + 4] = b'BRTI'
    struct.pack_into('<H', head, brti + 0x16, mips)
    struct.pack_into('<I', head, brti + 0x1c, fmt)
    struct.pack_into('<5I', head, brti + 0x24, width, height, 1, 1, log2)
    struct.pack_into('<I', head, brti + 0x50, len(data) if total is None else total)
    struct.pack_into('<Q', head, brti + 0x70, table)
    struct.pack_into('<%dQ' % len(offsets), head, table, *[start + o for o in offsets])
    return bytes(head) + data


def make_nup(files):
    """A .nup holding {path: (bytes as stored, codec)} in one root directory tree."""
    dirs, entries = [['', []]], []   # a directory: [name, [('d'|'f', index)]]
    for path, value in files.items():
        *folders, leaf = path.split('/')
        d = 0
        for folder in folders:
            found = next((i for kind, i in dirs[d][1] if kind == 'd' and dirs[i][0] == folder), None)
            if found is None:
                found = len(dirs)
                dirs.append([folder, []])
                dirs[d][1].append(('d', found))
            d = found
        dirs[d][1].append(('f', len(entries)))
        entries.append((leaf,) + value)

    pool = bytearray()

    def name(s):
        raw = s.encode()
        at = (len(pool), len(raw))
        pool.extend(raw)
        return at

    data = bytearray()
    root = struct.pack('<16xI44x', 0)
    children, dir_table = [], b''
    for folder, items in dirs:
        dir_table += struct.pack('<IIII8x', *name(folder), len(children), len(items))
        children += [i if kind == 'd' else len(dirs) + i for kind, i in items]
    file_table = b''
    for leaf, stored, codec in entries:
        entry = bytearray(0x50)
        struct.pack_into('<II', entry, 0, *name(leaf))
        struct.pack_into('<3Q', entry, 8, len(stored), 0x80 + len(data), len(stored))
        entry[64] = codec
        file_table += entry
        data.extend(stored)
    body = root + dir_table + file_table + struct.pack('<%dI' % len(children), *children)
    toc = struct.pack('<4sIQQQ16x', b'TOC\x01', 1, len(dirs), len(entries), 0x30 + len(body)) + body + pool
    head = bytearray(0x80)
    head[:4] = b'NUP\x01'
    struct.pack_into('<QQ', head, 8, 0x80 + len(data), len(toc))
    return bytes(head) + bytes(data) + toc


def make_dictionary():
    samples = [b'tunic %d green kokiri goron zora %d ' % (i, i * 7) * 20 for i in range(200)]
    return zstd.train_dict(samples, 4096)


def make_sarc(entries):
    nodes, blob = b'', b''
    for entry in entries:
        nodes += struct.pack('<4xIII', 0, len(blob), len(blob) + len(entry))
        blob += entry
    data = 0x14 + 12 + len(nodes)
    return (struct.pack('<4sHHIII', b'SARC', 0x14, 0xfeff, data + len(blob), data, 0x100)
            + struct.pack('<4sHHI', b'SFAT', 12, len(entries), 101) + nodes + blob)


class Fixture(unittest.TestCase):
    def package(self, files):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, 'made-up.nup')
        with open(path, 'wb') as f:
            f.write(make_nup(files))
        return path


class ContainerTests(Fixture):
    def test_nested_paths_and_read_only(self):
        path = self.package({'Tex/a.bin': (b'alpha', 0), 'Tex/b.bin': (b'beta', 0), 'Model/c.bin': (b'gamma', 0)})
        before = slurp(path)
        with pkg.NupPackage(path) as p:
            self.assertEqual(sorted(p.names()), ['Model/c.bin', 'Tex/a.bin', 'Tex/b.bin'])
            self.assertEqual(p.load('Tex/b.bin'), b'beta')
            self.assertEqual(p._f.mode, 'rb')
        self.assertEqual(slurp(path), before)

    def test_errors(self):
        with pkg.NupPackage(self.package({'x': (b'1', 7)})) as p:
            with self.assertRaisesRegex(pkg.RemakePackageError, 'unknown compression'):
                p.load('x')
            with self.assertRaisesRegex(pkg.RemakePackageError, 'not in the package'):
                p.load('Tex/missing')
        path = self.package({'x': (b'1', 0)})
        whole = slurp(path)
        for bad in (b'no package' * 20, whole[:-10], whole[:0x20]):
            with open(path, 'wb') as f:
                f.write(bad)
            with self.assertRaises(pkg.RemakePackageError):
                pkg.NupPackage(path)

    @needs_zstd
    def test_codec_and_zstd_file(self):
        body = b'block data ' * 100
        path = self.package({'Tex/coded': (zstd.compress(body), 1), 'Tex/plain.zs': (zstd.compress(body), 0),
                             'Tex/both.zs': (zstd.compress(zstd.compress(body)), 1)})
        with pkg.NupPackage(path) as p:
            for name in p.names():
                self.assertEqual(p.load(name), body, name)

    @needs_zstd
    def test_game_dictionary(self):
        dictionary = make_dictionary()
        body = b'tunic 5 green kokiri goron zora 35 ' * 40
        stored = zstd.compress(body, zstd_dict=dictionary)
        self.assertEqual(zstd.get_frame_info(stored).dictionary_id, dictionary.dict_id)
        sarc = zstd.compress(make_sarc([dictionary.dict_content]))
        with pkg.NupPackage(self.package({'Pack/ZsDic.pack.zs': (sarc, 0), 'Tex/t.zs': (stored, 0)})) as p:
            self.assertEqual(p.load('Tex/t.zs'), body)
        with pkg.NupPackage(self.package({'Pack/ZsDic.pack.zs': (make_sarc([]), 0), 'Tex/t.zs': (stored, 0)})) as p:
            with self.assertRaisesRegex(pkg.RemakePackageError, 'dictionary'):
                p.load('Tex/t.zs')


class BntxTests(Fixture):
    def test_astc_and_layout(self):
        # 64x64 in 8x8 blocks: 8x8 blocks of 16 bytes = 2 GOBs wide, 1 high; then 4x4 blocks = 1 GOB
        data = bytes(range(256)) * 6
        t = pkg.parse_bntx(make_bntx(data, mips=2, offsets=(0, 1024)))
        self.assertEqual((t.format, t.block_width, t.block_height, t.block_bytes, t.srgb), ('ASTC', 8, 8, 16, True))
        self.assertEqual((t.width, t.height), (64, 64))
        self.assertEqual(t.mips, (pkg.Mip(0, 1024, 64, 64, 8, 8, 0), pkg.Mip(1024, 512, 32, 32, 4, 4, 0)))
        self.assertEqual(t.data, data)
        self.assertEqual(t.signature, data[:64])

    def test_formats(self):
        for fmt, want in ((0x1a06, ('BC1', 4, 4, 8)), (0x1c01, ('BC3', 4, 4, 16)), (0x3306, ('ASTC', 8, 6, 16))):
            name, bw, bh, size = want
            length = pkg._mips(64, 64, bw, bh, size, 0, 1)[0].size
            t = pkg.parse_bntx(make_bntx(b'\x11' * length, fmt=fmt))
            self.assertEqual((t.format, t.block_width, t.block_height, t.block_bytes), want)
            self.assertEqual(t.srgb, fmt & 255 == 6)

    def test_block_height_shrinks_with_the_level(self):
        # 512x512 BC3 with 16-GOB blocks, as Angin_Tile_A_Alb: every level's offset in the real file
        mips = pkg._mips(512, 512, 4, 4, 16, 4, 10)
        self.assertEqual([m.offset for m in mips[:4]], [0, 262144, 327680, 344064])
        self.assertEqual([m.block_height_log2 for m in mips[:5]], [4, 3, 2, 1, 0])
        self.assertEqual(mips[-1].offset + mips[-1].size, 351744)

    def test_refuses(self):
        good = b'\0' * 1024
        for message, buf in (('not a .bntx', b'PNG' + bytes(60)),
                             ('unsupported', make_bntx(good, fmt=0x0b06)),
                             ('mip layout', make_bntx(good, mips=2, offsets=(0, 512))),
                             ('mip layout', make_bntx(good + b'\0' * 512)),
                             ('cut short', make_bntx(good[:100], total=1024))):
            with self.assertRaisesRegex(pkg.RemakePackageError, message):
                pkg.parse_bntx(buf)


class TunicTests(Fixture):
    def test_read_tunic_textures(self):
        data = b'\x22' * 1024
        files = {pkg.texture_path(t.name): (make_bntx(data), 0) for t in pkg.TUNIC_TEXTURES[('kokiri', 'adult')]}
        path = self.package(files)
        got = pkg.read_tunic_textures(path, 'kokiri', 'adult')
        self.assertEqual(sorted(got), sorted(t.name for t in pkg.TUNIC_TEXTURES[('kokiri', 'adult')]))
        self.assertTrue(all(t.data == data for t in got.values()))
        with self.assertRaisesRegex(pkg.RemakePackageError, 'no goron tunic as child'):
            pkg.read_tunic_textures(path, 'goron', 'child')

    def test_table(self):
        self.assertEqual(sorted(pkg.TUNIC_TEXTURES), [('goron', 'adult'), ('kokiri', 'adult'), ('kokiri', 'child'),
                                                      ('zora', 'adult')])
        for textures in pkg.TUNIC_TEXTURES.values():
            self.assertTrue(all(t.name.endswith('_Alb') and t.materials for t in textures))


@unittest.skipUnless(os.path.isfile(REAL) and zstd, 'no game package here (or no zstd)')
class RealPackageTests(unittest.TestCase):
    # name -> (format, block width, block height, width, data size), as read from the package; the sizes of the
    # textures docs/Lichii.md wrote in the running game match its table
    EXPECT = {
        'Mt_Vest_Player_Adult_Alb': ('ASTC', 8, 8, 1536, 790016),
        'Angin_Tile_A_Alb': ('BC3', 4, 4, 512, 351744),
        'Mt_Angin_Acs_Player_Adult_Alb': ('BC1', 4, 4, 768, 396288),
        'Mt_Angin_Armor_Adult_Goron_Alb': ('ASTC', 8, 6, 1024, 486400),
        'Mt_Vest_Armor_Adult_Goron_Alb': ('ASTC', 8, 6, 1536, 1051136),
    }

    def test_every_tunic(self):
        found = {}
        for tunic, age in pkg.TUNIC_TEXTURES:
            found.update(pkg.read_tunic_textures(REAL, tunic, age))
        for name, (fmt, bw, bh, width, size) in self.EXPECT.items():
            t = found[name]
            self.assertEqual((t.format, t.block_width, t.block_height, t.width, len(t.data)), (fmt, bw, bh, width, size),
                             name)
        # a signature finds only its own texture
        self.assertEqual(len({t.signature for t in found.values()}), len(found))
        for name, t in sorted(found.items()):
            print('  %-40s %s %dx%d %4dpx %2d mips %8d bytes sha256 %s' % (
                name, t.format, t.block_width, t.block_height, t.width, len(t.mips), len(t.data),
                hashlib.sha256(t.data).hexdigest()[:12]))


class OutfitParts(unittest.TestCase):
    # not seen to change anything in the running game (docs/Lichii.md): tunic tables, then OUTFIT_TEXTURES
    UNSEEN = set()
    OUTFIT_UNSEEN = {'Mt_Feather_Player_Child_Alb', 'Mt_Glove_Player_Adult_Alb', 'Mt_Beads_B_Armor_Adult_Goron_Alb',
                     'Mt_Feather_Armor_Adult_Zora_Alb'}

    def _check(self, table, unseen):
        for key, rows in table.items():
            for row in rows:
                self.assertEqual(set(row.parts) - set(pkg.PARTS), set(), row.name)
                self.assertEqual(len(row.parts), len(set(row.parts)), row.name)
                self.assertTrue(row.name.endswith('_Alb'), row.name)
                self.assertEqual(not row.parts, row.name in unseen, '%s %s' % (key, row.name))

    def test_parts_are_known_names_and_only_the_unseen_have_none(self):
        self._check(pkg.TUNIC_TEXTURES, self.UNSEEN)
        self._check(pkg.OUTFIT_TEXTURES, self.OUTFIT_UNSEEN)

    def test_every_tunic_has_a_vest_and_sleeves(self):
        for key, rows in pkg.TUNIC_TEXTURES.items():
            parts = {p for row in rows for p in row.parts}
            self.assertTrue({'vest', 'sleeves', 'skirt', 'cap'} <= parts, key)

    def test_outfit_is_never_tunic_colored_and_never_repeats_a_tunic_texture(self):
        tunic = {row.name for rows in pkg.TUNIC_TEXTURES.values() for row in rows}
        seen = set()
        for key, rows in pkg.OUTFIT_TEXTURES.items():
            self.assertIn(key[1], ('child', 'adult'))
            self.assertTrue(key in pkg.TUNIC_TEXTURES or key[0] == 'equipment', key)
            for row in rows:
                self.assertFalse(row.colored, row.name)
                self.assertNotIn(row.name, tunic | seen)
                seen.add(row.name)


if __name__ == '__main__':
    unittest.main()
