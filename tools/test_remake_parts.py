"""Per-part recoloring (bridge/remake_parts.py, tools/make_remake_regions.py) on a made-up mesh and texture.

When the player's own package is on this machine it is also checked against that (read only; set REMAKE_NUP to
point at another copy), and REMAKE_PARTS_OUT=<folder> saves a PNG of each texture's part masks there. Those
come from the game's models: keep them out of the repo."""
import os
import struct
import unittest
import zlib
from unittest import mock

from bridge import remake_parts, remake_pkg, remake_recolor as rr
from tools import make_remake_regions as make
from tools.test_remake_pkg import REAL, zstd


def quad(x, y, u, v, size=0.25):
    """Two triangles at (x, y) in the model and at (u, v) .. (u+size, v+size) on the texture."""
    pos = [(x, y, 0), (x + 0.1, y, 0), (x + 0.1, y + 0.1, 0), (x, y + 0.1, 0)]
    uv = [(u, v), (u + size, v), (u + size, v + size), (u, v + size)]
    return pos, uv, [0, 1, 2, 0, 2, 3]


def merged(*quads):
    pos, uv, indices = [], [], []
    for p, t, i in quads:
        indices += [n + len(pos) for n in i]
        pos += p
        uv += t
    return pos, uv, indices


def texture(fmt, width, height, block_w, block_h, block_bytes, blocks, mips=2):
    """A Texture whose every block is `blocks`, mips included."""
    layout = remake_pkg._mips(width, height, block_w, block_h, block_bytes, 1, mips)
    data = blocks * ((layout[-1].offset + layout[-1].size) // block_bytes)
    return remake_pkg.Texture(fmt, block_w, block_h, block_bytes, True, width, height, layout, data)


# BC1: both endpoints a cloth green (75, 120, 50), and one a leather brown
GREEN = struct.pack('<HHI', 0x4bc6, 0x4bc6, 0)
BROWN = struct.pack('<HHI', 0x8285, 0x8285, 0)


class MeshTests(unittest.TestCase):
    def test_islands_join_uv_seams_but_not_separate_pieces(self):
        pos, _, indices = merged(quad(0, 0, 0, 0), quad(0.1, 0, 0.5, 0), quad(2, 0, 0.5, 0.5))
        self.assertEqual(sorted(len(i) for i in make.islands(pos, indices)), [2, 4])

    def test_part_triangles_names_each_island_by_where_it_is(self):
        meshes = {'M': [merged(quad(0, 0.2, 0, 0), quad(0, 2.5, 0.5, 0.5))]}
        parts = make.part_triangles(meshes, ('M',), make.inner, 3.0)
        self.assertEqual({k: len(v) for k, v in parts.items()}, {'leggings': 2, 'undershirt': 2})
        with self.assertRaises(SystemExit):
            make.part_triangles(meshes, ('Gone',), make.inner, 3.0)

    def test_naming_rules(self):
        self.assertEqual(make.trim('', 0, 0.9, 0.1), 'cap trim')
        self.assertEqual(make.trim('', 0, 0.6, -0.1), 'cap trim')
        self.assertEqual(make.trim('', 0.1, 0.6, 0.1), 'sleeve trim')
        self.assertEqual(make.trim('', 0, 0.65, 0.18), 'collar')
        self.assertEqual(make.trim('', 0.1, 0.3, 0.1), 'hem fringe')
        self.assertEqual(make.leather('', 0, 0.54, 0.0), 'pouch')
        self.assertEqual(make.leather('', 0, 0.52, 0.1), 'belt')
        self.assertEqual(make.leather('', 0, 0.65, 0.1), 'strap')

    def test_owners_cover_a_parts_uvs_and_wrap(self):
        # 64 x 64 texels in 4 x 4 blocks; the second part sits one tile over, which wraps onto the texture
        parts = {'a': [[(0, 0), (.25, 0), (.25, .25)], [(0, 0), (.25, .25), (0, .25)]],
                 'b': [[(1.5, .5), (1.75, .5), (1.75, .75)], [(1.5, .5), (1.75, .75), (1.5, .75)]]}
        owners = make.block_owners(parts, 64, 64, 4, 4)
        at = lambda x, y: owners[y * 16 + x]
        self.assertEqual((at(1, 1), at(9, 9), at(13, 2)), ('a', 'b', None))
        self.assertEqual(at(4, 1), 'a')     # the ring of padding around it
        self.assertIsNone(at(3, 10))

    def test_runs_rebuild_the_owners(self):
        owners = [None, 'a', 'a', 'b', None, 'a']
        self.assertEqual(make.runs(owners, 'a'), (1, 2, 2, 1))
        made = {'T': (4 * len(owners), 4, 4, 4, {p: make.runs(owners, p) for p in 'ab'})}
        source = make.render(made)
        scope = {}
        exec(source, scope)
        self.assertEqual(scope['REGIONS'], made)


class LayoutTests(unittest.TestCase):
    def test_every_block_has_its_own_offset(self):
        for fmt, args in (('BC1', (256, 256, 4, 4, 8)), ('ASTC', (384, 160, 10, 8, 16))):
            t = texture(fmt, *args, blocks=bytes(args[-1]), mips=5)
            for mip in t.mips:
                offsets = [remake_parts.block_offset(t, mip, x, y)
                           for y in range(mip.blocks_y) for x in range(mip.blocks_x)]
                self.assertEqual(len(set(offsets)), len(offsets))
                self.assertTrue(all(mip.offset <= o <= mip.offset + mip.size - t.block_bytes and
                                    (o - mip.offset) % t.block_bytes == 0 for o in offsets))

    def test_offsets_follow_the_gob_layout(self):
        t = texture('BC1', 256, 256, 4, 4, 8, bytes(8), mips=1)   # 64 x 64 blocks, 2 GOBs high blocks
        mip = t.mips[0]
        offset = lambda x, y: remake_parts.block_offset(t, mip, x, y)
        self.assertEqual([offset(0, 0), offset(1, 0), offset(2, 0), offset(0, 1)], [0, 8, 64, 16])
        self.assertEqual((offset(8, 0), offset(0, 8), offset(0, 16)), (1024, 512, 8 * 1024))


TABLE = {'Made': (64, 64, 4, 4, {'belt': (0, 4, 12, 4), 'strap': (132, 4)})}


class PartTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(remake_parts.REGIONS, TABLE)
        patch.start()
        self.addCleanup(patch.stop)
        self.texture = texture('BC1', 64, 64, 4, 4, 8, GREEN)
        self.offsets = remake_parts.part_offsets('Made', self.texture)

    def test_parts_have_blocks_on_every_level_and_never_share_one(self):
        self.assertEqual(sorted(self.offsets), ['belt', 'strap'])
        self.assertEqual(len(self.offsets['strap']), 4 + 2)     # its row covers half of the two level 1 blocks under it
        self.assertGreater(len(self.offsets['belt']), 8)
        self.assertFalse(set(self.offsets['belt']) & set(self.offsets['strap']))

    def test_a_texture_of_another_size_is_refused(self):
        with self.assertRaises(remake_pkg.RemakePackageError):
            remake_parts.part_offsets('Made', texture('BC1', 128, 64, 4, 4, 8, GREEN))

    def test_tiling_and_single_part_textures(self):
        self.assertEqual(remake_parts.part_offsets('Angin_Tile_A_Alb', self.texture), {})
        whole = remake_parts.part_offsets('Mt_Parts_Armor_Adult_Zora_Alb', self.texture)
        self.assertEqual(len(whole['hem ornaments']) * 8, len(self.texture.data))

    def changed(self, new):
        return {at for at in range(0, len(new), 8) if new[at:at + 8] != self.texture.data[at:at + 8]}

    def test_only_the_named_parts_blocks_change(self):
        plan = rr.prepare(self.texture.data, 'bc1', parts=self.offsets)
        self.assertEqual(self.changed(plan.recolor({'belt': 'c81e1e'})), set(self.offsets['belt']))
        both = plan.recolor({'belt': 'c81e1e', 'strap': '2860c8', 'vest': 'ffffff'})   # no vest here: ignored
        self.assertEqual(self.changed(both), set(self.offsets['belt']) | set(self.offsets['strap']))
        self.assertNotEqual(both[self.offsets['belt'][0]:][:8], both[self.offsets['strap'][0]:][:8])
        self.assertEqual(plan.recolor({}), self.texture.data)

    def test_the_part_color_is_the_whole_textures(self):
        plan = rr.prepare(self.texture.data, 'bc1', parts=self.offsets)
        at = self.offsets['belt'][0]
        self.assertEqual(plan.recolor({'belt': 'c81e1e'})[at:at + 8], plan.recolor('c81e1e')[at:at + 8])

    def test_a_group_name_stands_for_its_parts_and_a_parts_own_name_wins(self):
        offsets = {'collar': [0], 'cap trim': [8]}
        plan = rr.prepare(self.texture.data, 'bc1', parts=offsets)
        out = plan.recolor({'trim': 'c81e1e', 'collar': '2860c8'})
        self.assertEqual(out[:8], plan.recolor({'collar': '2860c8'})[:8])
        self.assertEqual(out[8:16], plan.recolor({'cap trim': 'c81e1e'})[8:16])

    def test_unknown_part(self):
        with self.assertRaises(ValueError):
            rr.prepare(self.texture.data, 'bc1', parts=self.offsets).recolor({'vset': 'c81e1e'})

    def test_other_colors_are_repainted_only_when_the_texture_is_not_the_tunics_color(self):
        brown = self.texture._replace(data=BROWN * (len(self.texture.data) // 8))
        tunic = rr.prepare(brown.data, 'bc1', parts=self.offsets)
        self.assertEqual(tunic.recolor({'belt': '2860c8'}), brown.data)
        leather = rr.prepare(brown.data, 'bc1', parts=self.offsets, colored=False)
        out = leather.recolor({'belt': '2860c8'})
        at = self.offsets['belt'][0]
        r, g, b = rr._rgb565(out[at] | out[at + 1] << 8)
        self.assertGreater(b, r)

    def test_gray_astc_blocks_take_a_color(self):
        mode = next(m for m in range(2048) if rr._block_mode(m) and rr._block_mode(m)[:3] == (4, 4, 0)
                    and rr._block_mode(m)[3] == 3)
        gray = mode | 0 << 13 | (90 | 160 << 8) << 17 | rr._reverse128(0x5a5a5a5a)    # CEM 0, 32 weight bits
        block = gray.to_bytes(16, 'little')
        plan = rr.prepare(block, 'astc', parts={'leggings': [0]}, colored=False)
        out = int.from_bytes(plan.recolor({'leggings': 'c81e1e'}), 'little')
        info = rr.parse(out)
        self.assertEqual(info[0], (8,))
        value = rr._range(info[1]).value
        low, high = rr.endpoints(8, [value[c] for c in info[3][0]])
        self.assertTrue(all(c[0] > c[1] and c[0] > c[2] for c in (low, high)), (low, high))
        self.assertEqual(out >> 96, gray >> 96)            # the weights (the detail) stay

    def test_a_gray_block_with_no_room_for_color_becomes_one_color(self):
        mode = 72                                            # 96 weight bits: no room for six color values
        block = (mode | (90 | 160 << 8) << 17).to_bytes(16, 'little')
        out = rr.prepare(block, 'astc', parts={'leggings': [0]}, colored=False).recolor({'leggings': 'c81e1e'})
        self.assertEqual(int.from_bytes(out, 'little') & 0x1ff, rr.VOID)
        self.assertGreater(out[9], out[11])


def write_png(path, width, height, rgb):
    def chunk(tag, body):
        return struct.pack('>I', len(body)) + tag + body + struct.pack('>I', zlib.crc32(tag + body))
    rows = b''.join(b'\0' + rgb[y * width * 3:(y + 1) * width * 3] for y in range(height))
    with open(path, 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)) +
                chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


PALETTE = ((230, 25, 75), (60, 180, 75), (255, 225, 25), (0, 130, 200), (245, 130, 48), (145, 30, 180))


def mask_png(path, name, t):
    """One pixel per texel: each part's blocks in its own color, the rest dark."""
    owners = remake_parts.block_owners(name, t)[0]
    parts = sorted(remake_parts.REGIONS[name][4])
    rgb = bytearray(b'\x28' * (t.width * t.height * 3))
    for i, part in enumerate(owners):
        if part is None:
            continue
        bx, by = i % t.mips[0].blocks_x, i // t.mips[0].blocks_x
        x0, x1 = bx * t.block_width, min(t.width, (bx + 1) * t.block_width)
        for y in range(by * t.block_height, min(t.height, (by + 1) * t.block_height)):
            rgb[(y * t.width + x0) * 3:(y * t.width + x1) * 3] = bytes(PALETTE[parts.index(part)]) * (x1 - x0)
    write_png(path, t.width, t.height, bytes(rgb))


@unittest.skipUnless(os.path.isfile(REAL) and zstd, 'no game package here (or no zstd)')
class RealPackageTests(unittest.TestCase):
    def test_the_tables_are_what_the_generator_makes(self):
        self.assertEqual(make.table(REAL), dict(remake_parts.REGIONS))

    def test_each_part_recolors_only_its_own_blocks(self):
        colored = {t.name: (t.colored, tunic) for (tunic, _), found in remake_pkg.TUNIC_TEXTURES.items()
                   for t in found}
        folder = os.environ.get('REMAKE_PARTS_OUT')
        with remake_pkg.NupPackage(REAL) as package:
            for name in remake_parts.REGIONS:
                with self.subTest(name):
                    t = package.texture(name)
                    offsets = remake_parts.part_offsets(name, t)
                    every = [at for found in offsets.values() for at in found]
                    self.assertEqual(len(every), len(set(every)))
                    if folder:
                        os.makedirs(folder, exist_ok=True)
                        mask_png(os.path.join(folder, name + '.png'), name, t)
                    part = sorted(offsets)[0]
                    plan = rr.prepare(t.data, t.format, colored[name][1], parts=offsets, colored=colored[name][0])
                    new = plan.recolor({part: '8000ff'})
                    changed = {at for at in range(0, len(new), t.block_bytes)
                               if new[at:at + t.block_bytes] != t.data[at:at + t.block_bytes]}
                    self.assertTrue(changed)
                    self.assertLessEqual(changed, set(offsets[part]))


if __name__ == '__main__':
    unittest.main()
