"""Tests for bridge/remake_recolor.py on made-up texture blocks (no game data).

Each recolored block is decoded (ASTC with tools/astc.cjs, BC here) and compared with the picker's
per-pixel tint of the decoded original. The ASTC tests need node and are skipped without it."""
import base64
import os
import random
import shutil
import subprocess
import unittest
from pathlib import Path

from bridge import remake_pkg, remake_recolor as rr

try:
    zstd = remake_pkg._zstd()
except remake_pkg.RemakePackageError:
    zstd = None

ROOT = Path(__file__).resolve().parent.parent
DECODE = """const astc = require(process.argv[1]); const chunks = [];
process.stdin.on('data', d => chunks.push(d));
process.stdin.on('end', () => { const s = Buffer.concat(chunks), n = s.length / 16;
  const bw = +process.argv[2], bh = +process.argv[3], px = astc.decode(s, bw * n, bh, bw, bh, true);
  process.stdout.write(astc.lastBad + ' ' + px.toString('base64')); });"""
RED, BLUE = 'c81e1e', '2860c8'
GREENS = ((50, 90, 35), (75, 120, 50), (60, 80, 40), (40, 70, 30), (90, 110, 60), (35, 60, 25))
BROWN = (130, 80, 45)
# made-up cloth colors of the other tunics, and colors on their textures that must not change
REDS = ((120, 20, 28), (145, 25, 35), (90, 25, 25), (105, 18, 22), (130, 35, 40), (75, 22, 20))
BLUES = tuple((int(70 * k), int(100 * k), int(165 * k)) for k in (1.0, 1.15, 0.65, 0.85, 1.05, 0.7))
TUNIC_COLORS = {'kokiri': GREENS, 'goron': REDS, 'zora': BLUES}
# tan trim, leather, gray-mauve stone plate, metal gray (none of the tunics' tests may take them)
OTHERS = ((160, 135, 85), (130, 80, 45), (75, 62, 68), (120, 118, 115))
MODES_BY_CEM = (6, 8, 9, 10, 12, 13)


def astc_decode(data, bw=8, bh=8):
    """[block][pixel] (r, g, b, a) of bw x bh blocks, and how many the decoder refused."""
    out = subprocess.run(['node', '-e', DECODE, str(ROOT / 'tools' / 'astc.cjs'), str(bw), str(bh)], input=data,
                         capture_output=True, check=True).stdout.split()
    px, n = base64.b64decode(out[1]), len(data) // 16
    blocks = [[tuple(px[(i := ((y * bw * n) + b * bw + x) * 4):i + 4]) for y in range(bh) for x in range(bw)]
              for b in range(n)]
    return blocks, int(out[0])


def expected(pixel, color, tunic='kokiri'):
    """The picker's shader (REMAKE_TINT_GLSL) on one stored pixel, with the tunic's own test."""
    mask, level = rr.TESTS[tunic](*pixel[:3])
    return rr.tinted(pixel[:3], rr.tint_color(color), mask, level)


def luma(c):
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def correlation(a, b):
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    top = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    return top / (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5


def usable_modes():
    """Block modes with a weight grid that fits an 8x8 block, one per weight range."""
    found = {}
    for mode in range(2048):
        info = rr._block_mode(mode) if mode & 0x1ff != rr.VOID else None
        if not info:
            continue
        w, h, dual, top = info
        count = w * h * (dual + 1)
        if 4 <= w <= 8 and 4 <= h <= 8 and count <= 64 and 24 <= rr._ise_bits(rr._coding(top), count) <= 96:
            found.setdefault((dual, top), mode)
    return sorted(found.values())


def make_block(rnd, mode, cem, ends):
    """A block with `len(ends)` partitions (all CEM `cem`), each with the two given colors, and
    random weights. None if the mode leaves no room for the colors."""
    w, h, dual, top = rr._block_mode(mode)
    wbits = rr._ise_bits(rr._coding(top), w * h * (dual + 1))
    parts = len(ends)
    block = mode | (parts - 1) << 11
    below = 128 - wbits
    if parts == 1:
        block, start = block | cem << 13, 17
    else:
        block, start = block | rnd.randrange(1024) << 13 | (cem << 2) << 23, 29
    if dual:
        below -= 2
        block |= rnd.randrange(3) << below
    count = ((cem >> 2) + 1) * 2 * parts
    rng = None
    for best in reversed(rr.COLOR_RANGE):
        if rr._ise_bits(rr._coding(best), count) <= below - start:
            rng = rr._range(best)
            break
    if rng is None or rng.coding[0] + (rng.coding[1] > 1) * 2 < 4:  # too coarse to look like cloth
        return None
    codes = []
    for first, second in ends:
        if sum(first) > sum(second):
            first, second = second, first
        near = rng.near
        if cem in (6, 10):
            codes += [near[c] for c in second] + [near[min(255, int(256 * sum(first) / sum(second)))]]
            codes += [near[200], near[120]] if cem == 10 else []
        elif cem in (8, 12):
            for c in range(3):
                codes += [near[first[c]], near[second[c]]]
            codes += [near[200], near[120]] if cem == 12 else []
        else:
            for c in range(3):
                codes += rng.pair(first[c], second[c])
            codes += rng.pair(200, 180) if cem == 13 else []
    block |= rr.ise_encode(codes, rng.coding) << start
    block |= rr._reverse128(rnd.getrandbits(wbits))
    return block.to_bytes(16, 'little')


def green_blocks(parts=1, seed=1, colors=GREENS):
    rnd = random.Random(seed)
    blocks = []
    for mode in usable_modes():
        for cem in MODES_BY_CEM:
            for _ in range(4):
                ends = [rnd.sample(colors, 2) for _ in range(parts)]
                block = make_block(rnd, mode, cem, ends)
                if block:
                    blocks.append((cem, block))
    return blocks


@unittest.skipUnless(shutil.which('node'), 'node is needed to decode ASTC')
class AstcTests(unittest.TestCase):
    def check(self, data, color, worst=12.0, mean=4.0, corr=0.96, tunic='kokiri'):
        # Not zero: the tint curves (contrast 1.5), so mixing two tinted ends differs a little from
        # tinting each mixed pixel, most in these high-contrast made-up blocks.
        plan = rr.prepare(data, 'astc', tunic)
        new = plan.recolor(color)
        self.assertEqual(len(new), len(data))
        before, bad_before = astc_decode(data)
        after, bad_after = astc_decode(new)
        self.assertEqual((bad_before, bad_after), (0, 0))
        want, got, errors = [], [], []
        for i, (old, now) in enumerate(zip(before, after)):
            error = 0
            for a, b in zip(old, now):
                target = expected(a, color, tunic)
                error += sum(abs(x - y) for x, y in zip(target, b[:3])) / 3
                self.assertLessEqual(abs(a[3] - b[3]), 6, 'alpha moved in block %d' % i)
                want.append(luma(target))
                got.append(luma(b))
            errors.append(error / len(old))
        self.assertLess(sum(errors) / len(errors), mean)
        self.assertLess(sorted(errors)[int(len(errors) * 0.98)], worst)
        # the weave and stitching (the light and dark inside the texture) stay where they were
        if max(want) - min(want) > 1:  # a black pick has no light and dark to keep
            self.assertGreater(correlation(want, got), corr)
        return plan, before, after

    def test_every_color_mode_takes_the_hue_and_keeps_detail(self):
        blocks = green_blocks()
        self.assertEqual({c for c, _ in blocks}, set(MODES_BY_CEM))
        data = b''.join(b for _, b in blocks)
        for color, channel in ((RED, 0), (BLUE, 2)):
            plan, _, after = self.check(data, color)
            self.assertEqual(plan.stats['green'], len(blocks))
            self.assertEqual(plan.stats['flat'], 0)
            totals = [sum(p[c] for block in after for p in block) for c in range(3)]
            self.assertEqual(totals.index(max(totals)), channel)

    def test_partitions(self):
        for parts in (2, 3):
            blocks = green_blocks(parts, seed=parts)
            self.assertGreater(len(blocks), 10)
            # partitions share their weights: one whose ends the tint swaps is pulled together
            self.check(b''.join(b for _, b in blocks), RED, worst=16.0, mean=5.0, corr=0.91)

    def test_goron_and_zora_cloth(self):
        for tunic, channel_color in (('goron', RED), ('zora', BLUE)):
            for parts in (1, 2):
                blocks = green_blocks(parts, seed=10 + parts, colors=TUNIC_COLORS[tunic])
                data = b''.join(b for _, b in blocks)
                for color in (RED, BLUE):
                    plan, _, after = self.check(data, color, worst=20.0, mean=7.0, corr=0.9, tunic=tunic)
                    self.assertGreater(plan.stats['green'], 0.9 * len(blocks), (tunic, color))
                    self.assertEqual(plan.stats['flat'] if parts == 1 else 0, 0)

    def test_goron_and_zora_leave_other_colors(self):
        rnd = random.Random(13)
        mode = usable_modes()[0]
        made = [make_block(rnd, mode, cem, [(c, c)]) for c in OTHERS + GREENS[:2] for cem in (6, 8, 9)]
        data = b''.join(b for b in made if b) + bytes(16)
        for tunic in ('goron', 'zora'):
            other = data + b''.join(b for _, b in green_blocks(colors=BLUES if tunic == 'goron' else REDS))
            plan = rr.prepare(other, 'astc', tunic)
            self.assertEqual(plan.recolor('1e691b'), other, tunic)
            self.assertEqual(plan.stats['green'], 0, tunic)

    def test_goron_void_extent(self):
        data = rr.void_extent(REDS[0]).to_bytes(16, 'little') + rr.void_extent(OTHERS[0]).to_bytes(16, 'little')
        new = rr.recolor(data, 'astc', BLUE, 'goron')
        after, bad = astc_decode(new)
        self.assertEqual(bad, 0)
        self.assertEqual(after[0][0][:3], expected(REDS[0], BLUE, 'goron'))
        self.assertEqual(new[16:], data[16:])

    def test_swapped_and_blue_contracted_endpoints(self):
        # random weights and codes, so the stored order is sometimes the contracted one
        rnd = random.Random(7)
        mode = usable_modes()[0]
        made = []
        while len(made) < 60:
            block = make_block(rnd, mode, rnd.choice((8, 12, 9, 13)), [rnd.sample(GREENS, 2)])
            if block:
                made.append(block)
        data = b''.join(made)
        # pure green target: brighter ends can come out darker, which mirrors the weights
        self.check(data, '00ff00', worst=16.0, mean=7.0)
        self.check(data, '000000', worst=16.0, mean=7.0)
        self.check(data, 'ffffff', worst=16.0, mean=7.0)

    def test_blocks_that_are_not_tunic_green_are_untouched(self):
        rnd = random.Random(3)
        mode = usable_modes()[0]
        brown = [make_block(rnd, mode, cem, [(BROWN, (170, 120, 80))]) for cem in (6, 8, 9)]
        gray = [make_block(rnd, mode, 8, [((90, 90, 90), (160, 160, 160))])]
        data = b''.join(b for b in brown + gray if b) + bytes(16)  # and zero padding
        plan = rr.prepare(data, 'astc')
        self.assertEqual(plan.recolor(RED), data)
        self.assertEqual(plan.stats['green'], 0)
        self.assertEqual(plan.stats['unreadable'], 1)

    def test_a_brown_partition_keeps_its_color(self):
        rnd = random.Random(11)
        modes = [m for m in usable_modes()]
        made = []
        for mode in modes:
            block = make_block(rnd, mode, 8, [(GREENS[0], GREENS[1]), (BROWN, (170, 120, 80))])
            if block:
                made.append(block)
        data = b''.join(made)
        _, before, after = self.check(data, RED, worst=20.0, mean=6.0)
        for old, new in zip(before, after):
            for a, b in zip(old, new):
                if rr.green(*a[:3])[0] == 0 and a[0] > a[1] + 30:
                    self.assertLessEqual(max(abs(x - y) for x, y in zip(a, b)), 4)

    def test_void_extent(self):
        data = rr.void_extent((60, 100, 40), 128).to_bytes(16, 'little') + \
            rr.void_extent(BROWN).to_bytes(16, 'little')
        new = rr.recolor(data, 'astc', RED)
        after, bad = astc_decode(new)
        self.assertEqual(bad, 0)
        self.assertEqual(after[0][0], expected((60, 100, 40), RED) + (128,))
        self.assertEqual(new[16:], data[16:])

    def test_one_plan_serves_many_colors(self):
        data = b''.join(b for _, b in green_blocks(seed=5))
        plan = rr.prepare(data, 0x3406)
        first = plan.recolor(RED)
        plan.recolor(BLUE)
        self.assertEqual(plan.recolor(RED), first)
        self.assertEqual(first, rr.recolor(data, 'astc', '#' + RED))


def bc_block(a, b, picks):
    return (a | b << 16 | picks << 32).to_bytes(8, 'little')


def bc_decode(block, always_four):
    """16 (r, g, b, opaque) of a BC1 color block."""
    a, b = int.from_bytes(block[0:2], 'little'), int.from_bytes(block[2:4], 'little')
    one, two = rr._rgb565(a), rr._rgb565(b)
    if a > b or always_four:
        palette = [one, two, tuple((2 * x + y) // 3 for x, y in zip(one, two)),
                   tuple((x + 2 * y) // 3 for x, y in zip(one, two))]
        solid = [1, 1, 1, 1]
    else:
        palette = [one, two, tuple((x + y) // 2 for x, y in zip(one, two)), (0, 0, 0)]
        solid = [1, 1, 1, 0]
    picks = int.from_bytes(block[4:8], 'little')
    return [palette[picks >> 2 * i & 3] + (solid[picks >> 2 * i & 3],) for i in range(16)]


def green565(rnd):
    return rr._pack565(rnd.choice(GREENS))


class BcTests(unittest.TestCase):
    def blocks(self):
        rnd = random.Random(2)
        made = [bc_block(green565(rnd), green565(rnd), rnd.getrandbits(32)) for _ in range(200)]
        # equal ends (3-color mode), and ends that the tint pushes together
        made += [bc_block(green565(rnd), 0, 0), bc_block(0x2be5, 0x2be5, rnd.getrandbits(32)),
                 bc_block(rr._pack565((75, 120, 50)), rr._pack565((76, 121, 50)), rnd.getrandbits(32))]
        return made

    def check(self, new, old, color, always_four):
        errors = []
        for a, b in zip(bc_decode(old, always_four), bc_decode(new, always_four)):
            self.assertEqual(a[3], b[3], 'transparency changed')
            if a[3]:
                errors.append(sum(abs(x - y) for x, y in zip(expected(a, color), b[:3])) / 3)
        return sum(errors) / len(errors) if errors else 0

    def test_bc1(self):
        made = self.blocks()
        data = b''.join(made)
        for color in (RED, BLUE, '000000', 'ffffff'):
            new = rr.recolor(data, 'bc1', color)
            self.assertEqual(len(new), len(data))
            errors = [self.check(new[8 * i:8 * i + 8], b, color, False) for i, b in enumerate(made)]
            self.assertLess(sum(errors) / len(errors), 4.0)
            self.assertLess(max(errors), 24.0)

    def test_bc3_keeps_its_alpha_block(self):
        made = self.blocks()
        rnd = random.Random(4)
        data = b''.join(bytes(rnd.getrandbits(8) for _ in range(8)) + b for b in made)
        new = rr.recolor(data, 0x1c06, RED)
        self.assertEqual(len(new), len(data))
        errors = []
        for i, block in enumerate(made):
            self.assertEqual(new[16 * i:16 * i + 8], data[16 * i:16 * i + 8])
            errors.append(self.check(new[16 * i + 8:16 * i + 16], block, RED, True))
        self.assertLess(sum(errors) / len(errors), 4.0)

    def test_not_green_is_untouched(self):
        brown = bc_block(rr._pack565(BROWN), rr._pack565((200, 150, 110)), 0x12345678)
        data = brown + bytes(8)
        plan = rr.prepare(data, 'bc1')
        self.assertEqual(plan.recolor(RED), data)
        self.assertEqual((plan.stats['green'], plan.stats['other']), (0, 2))


class TunicBcTests(unittest.TestCase):
    def test_bc1_and_bc3_for_goron_and_zora(self):
        for tunic, colors in (('goron', REDS), ('zora', BLUES)):
            rnd = random.Random(5)
            made = [bc_block(rr._pack565(rnd.choice(colors)), rr._pack565(rnd.choice(colors)), rnd.getrandbits(32))
                    for _ in range(150)]
            trim = bc_block(rr._pack565(OTHERS[0]), rr._pack565(OTHERS[1]), 0x1b1b1b1b)
            for fmt, head in (('bc1', b''), ('bc3', bytes(range(8)))):
                data = b''.join(head + b for b in made + [trim])
                for color in ('1e691b', BLUE, 'ffffff'):
                    plan = rr.prepare(data, fmt, tunic)
                    new = plan.recolor(color)
                    size = len(head) + 8
                    self.assertEqual(new[-size:], data[-size:])
                    errors = []
                    for at in range(len(head), len(data) - size, size):
                        for a, b in zip(bc_decode(data[at:at + 8], fmt == 'bc3'), bc_decode(new[at:at + 8], fmt == 'bc3')):
                            if a[3]:
                                want = expected(a, color, tunic)
                                errors.append(sum(abs(x - y) for x, y in zip(want, b[:3])) / 3)
                        self.assertEqual(new[at - len(head):at], head)
                    self.assertEqual(plan.stats['green'], 150)
                    self.assertLess(sum(errors) / len(errors), 5.0, (tunic, fmt, color))

    def test_each_tunic_takes_only_its_own_color(self):
        for tunic, colors in TUNIC_COLORS.items():
            for name, test in rr.TESTS.items():
                for color in colors:
                    self.assertEqual(test(*color)[0] > 0, name == tunic, (name, color))
            for color in OTHERS:
                self.assertEqual(rr.TESTS[tunic](*color)[0], 0, (tunic, color))


# the player's own package, read only (as in test_remake_pkg.py)
REAL = os.environ.get('REMAKE_NUP') or (
    '/mnt/c/Users/taylo/Desktop/Emulation/Switch2/Games/The Legend of Zelda Ocarina of Time/'
    'The Legend of Zelda Ocarina of Time [0400486024DEC000][v131072].nup')


@unittest.skipUnless(os.path.isfile(REAL) and zstd and shutil.which('node'), 'no game package here (or no zstd/node)')
class RealArmorTests(unittest.TestCase):
    """The real Goron and Zora textures, every mip level, decoded before and after (a few minutes).
    Blocks decode on their own, so the block-linear order does not matter."""

    def test_armor_textures(self):
        for tunic, color in (('goron', BLUE), ('zora', RED)):
            textures = remake_pkg.read_tunic_textures(REAL, tunic, 'adult')
            for row in remake_pkg.TUNIC_TEXTURES[(tunic, 'adult')]:
                if not row.colored:
                    continue
                t = textures[row.name]
                plan = rr.prepare(t.data, t.format, tunic)
                new = plan.recolor(color)
                blocks = [i for i in range(0, len(t.data), 16) if new[i:i + 16] != t.data[i:i + 16]]
                old, bad_old = astc_decode(t.data, t.block_width, t.block_height)
                now, bad_now = astc_decode(new, t.block_width, t.block_height)
                self.assertEqual(bad_old, bad_now, row.name)
                inside = outside = moved = 0
                error = 0.0
                for a_block, b_block in zip(old, now):
                    for a, b in zip(a_block, b_block):
                        mask = rr.TESTS[tunic](*a[:3])[0]
                        if mask == 0:
                            outside += 1
                            moved += max(abs(x - y) for x, y in zip(a[:3], b[:3])) > 24
                        elif mask == 1:
                            inside += 1
                            error += sum(abs(x - y) for x, y in zip(expected(a, color, tunic), b)) / 3
                print('  %-40s %d/%d blocks changed, %d flat; tunic pixels off by %.2f, '
                      'other pixels moved %d of %d (%.3f%%)' % (
                          row.name, len(blocks), len(t.data) // 16, plan.stats['flat'], error / inside,
                          moved, outside, 100 * moved / max(outside, 1)))
                self.assertLess(error / inside, 4.0, row.name)
                self.assertLess(moved, 0.01 * (inside + outside), row.name)


@unittest.skipUnless(os.path.isfile(REAL) and zstd and shutil.which('node'), 'no game package here (or no zstd/node)')
class RealZoraPartsTests(unittest.TestCase):
    """Every part of the Zora tunic, each in its own color at once, on the real textures (level 0, decoded before
    and after): no pixel outside the parts moves, and each part's pixels do."""

    COLORS = ('c81e1e', 'ffd700', '20c040', '8020c0', 'ffffff', 'ff8000')

    def test_each_part_turns_and_nothing_else_does(self):
        from bridge import remake_parts
        textures = remake_pkg.read_tunic_textures(REAL, 'zora', 'adult')
        seen = set()
        for row in remake_pkg.TUNIC_TEXTURES[('zora', 'adult')]:
            t = textures[row.name]
            offsets = remake_parts.part_offsets(row.name, t)
            self.assertTrue(offsets, row.name)
            plan = rr.prepare(t.data, t.format, 'zora', parts=offsets, colored=row.colored)
            colors = {part: self.COLORS[i % len(self.COLORS)] for i, part in enumerate(sorted(offsets))}
            new = plan.recolor(colors)
            size = t.mips[0].size                    # level 0 comes first in the data
            owner = {at: part for part, found in offsets.items() for at in found}
            old, bad_old = astc_decode(t.data[:size], t.block_width, t.block_height)
            now, bad_now = astc_decode(new[:size], t.block_width, t.block_height)
            self.assertEqual(bad_old, bad_now, row.name)
            outside = {}
            moved = {part: 0 for part in offsets}
            for i, (a_block, b_block) in enumerate(zip(old, now)):
                part = owner.get(i * 16)
                count = sum(max(abs(x - y) for x, y in zip(a[:3], b[:3])) > 24 for a, b in zip(a_block, b_block))
                if part is None:
                    outside[i] = count
                else:
                    moved[part] += count
            print('  %-40s moved %s; outside %d' % (row.name, moved, sum(outside.values())))
            self.assertEqual(sum(outside.values()), 0, row.name)
            for part, count in moved.items():
                self.assertGreater(count, 0, '%s of %s did not change' % (part, row.name))
                seen.add(part)
        self.assertEqual(seen, {'sleeves', 'skirt', 'cap', 'vest', 'cap band', 'collar', 'cap trim', 'undershirt',
                                'leggings', 'belt', 'headband', 'pouch', 'strap', 'hem ornaments'})


class InputTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual([rr.format_name(f) for f in (0x1a06, 0x1c06, 0x2e06, 0x3a01, 'bc3')],
                         ['bc1', 'bc3', 'astc', 'astc', 'bc3'])
        for bad in (0x1d01, 'png'):
            with self.assertRaises(ValueError):
                rr.format_name(bad)
        with self.assertRaises(ValueError):
            rr.prepare(bytes(9), 'bc1')
        with self.assertRaises(ValueError):
            rr.prepare(bytes(8), 'bc1', 'gerudo')

    def test_takes_the_package_readers_format_names(self):
        for tunic, age in remake_pkg.TUNIC_TEXTURES:
            self.assertIn(tunic, rr.TESTS)
        names = {f[0] for f in remake_pkg._FORMATS.values()} - {'BC7'}  # no tunic texture is BC7
        self.assertEqual({rr.format_name(n) for n in names}, {'astc', 'bc1', 'bc3'})

    def test_tint_matches_the_picker(self):
        # TINT_REMAKE and tintRemake in app3d.js
        source = (ROOT / 'app3d.js').read_text(encoding='utf-8')
        self.assertIn('const TINT_REMAKE = { ref: %d, contrast: %s, wool: %s };' % (rr.REF, rr.CONTRAST, rr.WOOL), source)
        self.assertIn('((c.g - c.r) / gm + 0.14) / 0.07, ((c.g - c.b) / gm - 0.04) / 0.1', source)
        self.assertIn('(l + (B - l) * k) * 0.92', source)
        # the Goron and Zora armor: same levels and tests in the picker
        self.assertIn("red: { channel: 'r', ref: %d," % rr.GORON_REF, source)
        self.assertIn("blue: { channel: 'b', ref: %d," % rr.ZORA_REF, source)
        self.assertIn('(chroma / max(c.r, 1.0) - 0.36) / 0.1, (0.22 - hue) / 0.1), (hue + 0.35) / 0.1', source)
        self.assertIn('(chroma / max(c.b, 1.0) - 0.15) / 0.1, (hue + 0.85) / 0.2), (0.5 - hue) / 0.2', source)


if __name__ == '__main__':
    unittest.main()
