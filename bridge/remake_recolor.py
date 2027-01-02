"""Recolor the OoT Remake's tunic textures (ASTC, BC1, BC3) in place, keeping their detail.

The textures are never decoded to pixels and encoded again: only the two endpoint colors of each
block are rewritten, in the picker's Remake tint (TINT_REMAKE in app3d.js), and the weights that
paint the weave and stitching between them stay. Output has the input's size and format, and blocks
are independent, so the block-linear layout in memory does not matter.

    plan = prepare(data, 'astc', 'goron')    # parse once per texture; the tunic defaults to 'kokiri'
    new = plan.recolor('1e691b')             # then once per color change

Each tunic has its own "is this the tunic's cloth" test: green (kokiri), red (goron), blue (zora).
The textures come from remake_pkg (its Texture.data and .format). Give it only the ones remake_pkg
marks `colored` for that tunic: Link's other textures hold look-alike colors (the adult's white
undershirt is greenish khaki, leather straps are reddish brown).

Endpoints that fail the test (skin, leather, metal, trim, the reserved zero padding) keep their bytes.

Textures that paint several parts of the outfit can be colored part by part (blocks from remake_parts):

    plan = prepare(data, 'astc', parts=remake_parts.part_offsets(name, texture), colored=True)
    new = plan.recolor({'vest': 'c81e1e', 'cap band': 'ffd700'}, onto=plan.recolor('1e691b'))

Only the blocks of a named part change; every other byte keeps its original value. On a texture painted in the
tunic's color (`colored`) a part's tunic colored pixels are recolored, as above; on the others (leather, linen,
metal) the whole part is, as bright as its middle pixel is.
"""

from .remake_parts import GROUPS, PART_NAMES

ASTC, BC1, BC3 = 'astc', 'bc1', 'bc3'
# the picker's TINT_REMAKE: how bright a texture pixel shows the picked color, and the wool muting
REF, CONTRAST, WOOL = 125.0, 1.5, 0.3
# The Goron and Zora reference levels (app3d.js REMAKE_MASKS uses the same ones): scaled from REF
# by how much brighter their main cloth is than the Kokiri's (median dominant channel 82 green, 94 red,
# 146 blue), so a picked color comes out about as bright on all three tunics. Contrast and wool are shared.
GORON_REF, ZORA_REF = 145.0, 220.0
# a partition whose two recolored endpoints are further than this from their targets (squared, summed
# over RGB: about 40 per channel) would look wrong: the block becomes one color instead
TOO_FAR = 6 * 40 ** 2

# largest value of each ASTC weight range, by [high-precision bit][R], and of each color range
WEIGHT_RANGE = ((0, 0, 1, 2, 3, 4, 5, 7), (0, 0, 9, 11, 15, 19, 23, 31))
COLOR_RANGE = (5, 7, 9, 11, 15, 19, 23, 31, 39, 47, 63, 79, 95, 127, 159, 191, 255)
VOID = 0x1fc


def format_name(fmt):
    """'astc', 'bc1' or 'bc3' from such a name or a BNTX format code (0x1a06, 0x1c06, 0x3406, ...)."""
    if isinstance(fmt, str) and fmt.lower() in (ASTC, BC1, BC3):
        return fmt.lower()
    if isinstance(fmt, int):
        kind = fmt >> 8
        if kind in (0x1a, 0x1c):
            return BC1 if kind == 0x1a else BC3
        if 0x2d <= kind <= 0x3a:
            return ASTC
    raise ValueError('unsupported texture format: %r' % (fmt,))


def tint_color(hex_color):
    """The picked color as the picker's tintRemake uses it: muted like dyed wool and warmed."""
    r, g, b = (int(hex_color.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4))
    light, keep = 0.2126 * r + 0.7152 * g + 0.0722 * b, 1 - WOOL
    return (light + (r - light) * keep, light + (g - light) * keep, (light + (b - light) * keep) * 0.92)


def green(r, g, b):
    """(mask, level) of a texture color: how tunic green it is (0..1), and how bright it shows."""
    gm = g if g > 1 else 1
    mask = min(((g - r) / gm + 0.14) / 0.07, ((g - b) / gm - 0.04) / 0.1)
    if mask <= 0:
        return 0.0, 0.0
    return (mask if mask < 1 else 1.0), (max(g, 0.001) / REF) ** CONTRAST


def red(r, g, b):
    """Like green(), for the Goron tunic: hue within about -17..+11 degrees and a saturation of at least
    0.4. That leaves its tan trim (hue 40), leather (hue 20-30) and gray-mauve stone plates (saturation 0.2)."""
    low = g if g < b else b
    if r < g or r < b or r == low:
        return 0.0, 0.0
    chroma = r - low
    hue = (g - b) / chroma  # in sixths of a turn from pure red
    mask = min((chroma / r - 0.36) / 0.1, (0.22 - hue) / 0.1, (hue + 0.35) / 0.1)
    if mask <= 0:
        return 0.0, 0.0
    return (mask if mask < 1 else 1.0), (r / GORON_REF) ** CONTRAST


def blue(r, g, b):
    """Like green(), for the Zora tunic: hue about 195..265 degrees and a saturation of at least 0.2
    (its carved vest is grayish in places)."""
    low = r if r < g else g
    if b < r or b < g or b == low:
        return 0.0, 0.0
    chroma = b - low
    hue = (r - g) / chroma  # in sixths of a turn from pure blue
    mask = min((chroma / b - 0.15) / 0.1, (hue + 0.85) / 0.2, (0.5 - hue) / 0.2)
    if mask <= 0:
        return 0.0, 0.0
    return (mask if mask < 1 else 1.0), (b / ZORA_REF) ** CONTRAST


# which pixels are a tunic's own color
TESTS = {'kokiri': green, 'goron': red, 'zora': blue}


def tinted(color, tint, mask, level):
    out = []
    for c, t in zip(color, tint):
        v = c + (t * level - c) * mask
        out.append(0 if v <= 0 else 255 if v >= 255 else int(v + 0.5))
    return tuple(out)


# ---- ASTC integer sequence encoding -------------------------------------------------------------

def _coding(top):
    """(bits, 3 for trits | 5 for quints | 1) of the range 0..top."""
    levels = top + 1
    for base in (3, 5):
        if levels % base == 0:
            return (levels // base).bit_length() - 1, base
    return levels.bit_length() - 1, 1


def _ise_bits(coding, n):
    bits, base = coding
    return bits * n + (-(-8 * n // 5) if base == 3 else -(-7 * n // 3) if base == 5 else 0)


def _trits(t):
    if (t >> 2) & 7 == 7:
        c, t4, t3 = ((t >> 5) & 7) << 2 | (t & 3), 2, 2
    else:
        c = t & 31
        t4, t3 = (2, t >> 7 & 1) if (t >> 5) & 3 == 3 else (t >> 7 & 1, (t >> 5) & 3)
    if c & 3 == 3:
        t2, t1 = 2, c >> 4 & 1
        t0 = (c >> 3 & 1) << 1 | (c >> 2 & 1 & ~(c >> 3) & 1)
    elif (c >> 2) & 3 == 3:
        t2, t1, t0 = 2, 2, c & 3
    else:
        t2, t1 = c >> 4 & 1, (c >> 2) & 3
        t0 = (c >> 1 & 1) << 1 | (c & 1 & ~(c >> 1) & 1)
    return t0, t1, t2, t3, t4


def _quints(q):
    if (q >> 1) & 3 == 3 and (q >> 5) & 3 == 0:
        low = ~q & 1
        return 4, 4, (q & 1) << 2 | (q >> 4 & 1 & low) << 1 | (q >> 3 & 1 & low)
    if (q >> 1) & 3 == 3:
        q2, c = 4, ((q >> 3) & 3) << 3 | (~(q >> 5) & 3) << 1 | (q & 1)
    else:
        q2, c = (q >> 5) & 3, q & 31
    return ((c >> 3) & 3, 4, q2) if c & 7 == 5 else (c & 7, (c >> 3) & 3, q2)


# digits -> packed byte, and the reverse. Filled from the top down so the smallest code wins: the
# bits a short last group cuts off are then zero.
_GROUPS = {3: (2, 2, 1, 2, 1), 5: (3, 2, 2)}
_PACK = {3: {_trits(t): t for t in range(255, -1, -1)}, 5: {_quints(q): q for q in range(127, -1, -1)}}
_UNPACK = {3: [_trits(t) for t in range(256)], 5: [_quints(q) for q in range(128)]}


def ise_decode(value, coding, n):
    """`n` numbers (digit << bits | low bits) from the start of the bit string `value`."""
    bits, base = coding
    value &= (1 << _ise_bits(coding, n)) - 1
    low = (1 << bits) - 1
    if base == 1:
        return [value >> (i * bits) & low for i in range(n)]
    out, pos = [], 0
    while len(out) < n:
        ms, packed, shift = [], 0, 0
        for k in _GROUPS[base]:
            ms.append(value >> pos & low)
            pos += bits
            packed |= (value >> pos & ((1 << k) - 1)) << shift
            pos += k
            shift += k
        out.extend(d << bits | m for m, d in zip(ms, _UNPACK[base][packed]))
    del out[n:]
    return out


def ise_encode(numbers, coding):
    bits, base = coding
    value = pos = 0
    if base == 1:
        for v in numbers:
            value |= v << pos
            pos += bits
        return value
    group, table, low = _GROUPS[base], _PACK[base], (1 << bits) - 1
    size = len(group)
    for at in range(0, len(numbers), size):
        part = numbers[at:at + size]
        packed = table[tuple(v >> bits for v in part) + (0,) * (size - len(part))]
        for i, k in enumerate(group):
            value |= ((part[i] & low) if i < len(part) else 0) << pos
            pos += bits
            value |= (packed & ((1 << k) - 1)) << pos
            packed >>= k
            pos += k
    return value & ((1 << _ise_bits(coding, len(numbers))) - 1)


# ---- ASTC color and weight unquantization -------------------------------------------------------

# bit patterns of the B term, most significant first ('0' or a letter: b = bit 1 of m, c = bit 2, ...)
_COLOR_T = {1: ('000000000', 204), 2: ('b000b0bb0', 93), 3: ('cb000cbcb', 44), 4: ('dcb000dcb', 22),
            5: ('edcb000ed', 11), 6: ('fedcb000f', 5)}
_COLOR_Q = {1: ('000000000', 113), 2: ('b0000bb00', 54), 3: ('cb0000cbc', 26), 4: ('dcb0000dc', 13),
            5: ('edcb0000e', 6)}
_WEIGHT_T = {1: ('0000000', 50), 2: ('b000b0b', 23), 3: ('cb000cb', 11)}
_WEIGHT_Q = {1: ('0000000', 28), 2: ('b0000b0', 13)}


def _pattern(pat, m):
    v = 0
    for ch in pat:
        v = v << 1 | (0 if ch == '0' else m >> (ord(ch) - 97) & 1)
    return v


def _replicate(v, have, want):
    r, s = 0, want - have
    while s > -have:
        r |= v << s if s >= 0 else v >> -s
        s -= have
    return r


def _unquant_color(x, coding):
    bits, base = coding
    m, d = x & ((1 << bits) - 1), x >> bits
    if base == 1:
        return _replicate(m, bits, 8)
    pat, c = (_COLOR_T if base == 3 else _COLOR_Q)[bits]
    a = 0x1ff if m & 1 else 0
    return (a & 0x80) | (((d * c + _pattern(pat, m)) ^ a) >> 2)


def _unquant_weight(x, coding):
    bits, base = coding
    m, d = x & ((1 << bits) - 1), x >> bits
    if base == 1:
        w = _replicate(m, bits, 6)
    elif not bits:
        w = (0, 32, 63)[d] if base == 3 else (0, 16, 32, 47, 63)[d]
    else:
        pat, c = (_WEIGHT_T if base == 3 else _WEIGHT_Q)[bits]
        a = 0x7f if m & 1 else 0
        w = (a & 0x20) | (((d * c + _pattern(pat, m)) ^ a) >> 2)
    return w + 1 if w > 32 else w


class _Range:
    """One color range: the value each code stands for, and the nearest code for a byte."""

    def __init__(self, top):
        self.coding = _coding(top)
        self.value = [_unquant_color(x, self.coding) for x in range(top + 1)]
        ordered = sorted(range(top + 1), key=self.value.__getitem__)
        self.near = []
        at = 0
        for v in range(256):
            while at < top and abs(self.value[ordered[at + 1]] - v) <= abs(self.value[ordered[at]] - v):
                at += 1
            self.near.append(ordered[at])
        self.ordered = ordered
        self.rank = {code: i for i, code in enumerate(ordered)}
        self.pairs = {}

    def around(self, v, n=3):
        i = self.rank[self.near[v]]
        return self.ordered[max(0, i - n):i + n + 1]

    def pair(self, first, second):
        """Codes for the base+offset modes (CEM 9, 13): the base near `first`, base+offset near `second`."""
        found = self.pairs.get((first, second))
        if found is None:
            off = max(-32, min(31, second - first))
            # too far apart for an offset: move the base too, so both ends miss by half as much
            start = _clamp(first + (second - first - off) // 2)
            v0, v1 = (start << 1) & 0xff, (start & 0x80) | (off & 0x3f) << 1
            best = None
            for a in set(self.around(v0) + self.around(v0 | 1)):
                for b in set(self.around(v1) + self.around(v1 | 1) + self.around(v1 ^ 0x80)):
                    base, step = _transfer(self.value[b], self.value[a])
                    err = abs(base - first) + abs(max(0, min(255, base + step)) - second)
                    if best is None or err < best[0]:
                        best = err, a, b
            found = self.pairs[(first, second)] = best[1], best[2]
        return found


_ranges = {}


def _range(top):
    if top not in _ranges:
        _ranges[top] = _Range(top)
    return _ranges[top]


def _transfer(a, b):
    """bit_transfer_signed: (base, signed offset) from the values `a` (odd) and `b` (even)."""
    base = (b >> 1) | (a & 0x80)
    off = (a >> 1) & 0x3f
    return base, off - 0x40 if off & 0x20 else off


def _contract(r, g, b):
    return (r + b) >> 1, (g + b) >> 1, b


def _clamp(v):
    return 0 if v < 0 else 255 if v > 255 else v


def endpoints(cem, v):
    """The two RGB endpoints of a color endpoint mode, from its unquantized values. None: HDR."""
    if cem in (0, 1):
        lo = v[0] if cem == 0 else (v[0] >> 2) | (v[1] & 0xc0)
        hi = v[1] if cem == 0 else min(255, lo + (v[1] & 0x3f))
        return (lo, lo, lo), (hi, hi, hi)
    if cem == 4:
        return (v[0],) * 3, (v[1],) * 3
    if cem == 5:
        base, off = _transfer(v[1], v[0])
        hi = _clamp(base + off)
        return (base,) * 3, (hi,) * 3
    if cem in (6, 10):
        return ((v[0] * v[3]) >> 8, (v[1] * v[3]) >> 8, (v[2] * v[3]) >> 8), (v[0], v[1], v[2])
    if cem in (8, 12):
        if v[1] + v[3] + v[5] >= v[0] + v[2] + v[4]:
            return (v[0], v[2], v[4]), (v[1], v[3], v[5])
        return _contract(v[1], v[3], v[5]), _contract(v[0], v[2], v[4])
    if cem in (9, 13):
        pairs = [_transfer(v[i + 1], v[i]) for i in (0, 2, 4)]
        base = [p[0] for p in pairs]
        other = [p[0] + p[1] for p in pairs]
        if sum(p[1] for p in pairs) >= 0:
            return tuple(base), tuple(map(_clamp, other))
        return tuple(map(_clamp, _contract(*other))), tuple(_contract(*base))
    return None


def _contracted(cem, v):
    """Whether these values of CEM 8, 9, 12 or 13 are read blue-contracted, which also swaps alpha."""
    if cem in (8, 12):
        return v[1] + v[3] + v[5] < v[0] + v[2] + v[4]
    return cem in (9, 13) and sum(_transfer(v[i + 1], v[i])[1] for i in (0, 2, 4)) < 0


def alphas(cem, v):
    """The alpha of the two endpoints (255 for the modes without one)."""
    if cem == 4:
        return v[2], v[3]
    if cem == 5:
        base, off = _transfer(v[3], v[2])
        return base, _clamp(base + off)
    if cem == 10:
        return v[4], v[5]
    if cem == 12:
        pair = v[6], v[7]
    elif cem == 13:
        base, off = _transfer(v[7], v[6])
        pair = base, _clamp(base + off)
    else:
        return 255, 255
    return pair[::-1] if _contracted(cem, v) else pair


def _distance(got, want):
    return sum((g - w) ** 2 for a, b in zip(got, want) for g, w in zip(a, b))


def _encode(cem, rng, old, e0, e1, flip):
    """New codes for one partition so it decodes near (e0, e1), with its ends swapped if `flip`
    (the block's weights are mirrored then). `old` are its codes. Returns (codes, error)."""
    if flip:
        e0, e1 = e1, e0
    value, near = rng.value, rng.near
    codes = list(old)
    if cem in (6, 10):
        dot = sum(b * b for b in e1)
        scale = min(255, int(256 * sum(a * b for a, b in zip(e0, e1)) / dot + 0.5)) if dot else 0
        s = value[near[scale]] / 256
        codes[0:3] = [near[min(255, int((b + s * a) / (1 + s * s) + 0.5))] for a, b in zip(e0, e1)]
        codes[3] = near[scale]
        if flip and cem == 10:
            codes[4], codes[5] = old[5], old[4]
    else:  # 8, 9, 12, 13: stored as is when the second end is the brighter one (or equal)
        # The other order reads as blue contraction, which cannot say "first end brighter" either, so
        # ends that the tint (or a partition's neighbours) put the wrong way round are pulled together.
        lo, hi, step = e0, e1, 0
        while True:
            if cem in (8, 12):
                for c in range(3):
                    codes[2 * c], codes[2 * c + 1] = near[lo[c]], near[hi[c]]
            else:
                for c in range(3):
                    codes[2 * c], codes[2 * c + 1] = rng.pair(lo[c], hi[c])
            if step > 255 or not _contracted(cem, [value[c] for c in codes[:6]]):
                break
            step += max(0, sum(lo) - sum(hi)) // 6 + 2
            lo = [_clamp(c - step) for c in e0]
            hi = [_clamp(c + step) for c in e1]
    got = endpoints(cem, [value[c] for c in codes])
    # alpha must stay on its end: swap it when the new values are read the other way round
    if cem in (12, 13) and (_contracted(cem, [value[c] for c in old]) ^ flip
                            ^ _contracted(cem, [value[c] for c in codes])):
        if cem == 12:
            codes[6], codes[7] = old[7], old[6]
        else:
            base, off = _transfer(value[old[7]], value[old[6]])
            codes[6], codes[7] = rng.pair(_clamp(base + off), base)
    return codes, _distance(got, (e0, e1))


# ---- ASTC blocks ----------------------------------------------------------------------------------

def _block_mode(mode):
    """(width, height, dual plane, largest weight) of the weight grid, or None if reserved."""
    a, d, p = (mode >> 5) & 3, mode >> 10 & 1, mode >> 9 & 1
    if mode & 3:
        r = (mode >> 4 & 1) | (mode & 3) << 1
        b, k = (mode >> 7) & 3, (mode >> 2) & 3
        if k == 0:
            w, h = b + 4, a + 2
        elif k == 1:
            w, h = b + 8, a + 2
        elif k == 2:
            w, h = a + 2, b + 8
        elif not mode >> 8 & 1:
            w, h = a + 2, (mode >> 7 & 1) + 6
        else:
            w, h = (mode >> 7 & 1) + 2, a + 2
    else:
        r = (mode >> 4 & 1) | (mode >> 2 & 3) << 1
        k = (mode >> 7) & 3
        if k == 0:
            w, h = 12, a + 2
        elif k == 1:
            w, h = a + 2, 12
        elif k == 2:
            w, h, d, p = a + 6, ((mode >> 9) & 3) + 6, 0, 0
        elif a == 0:
            w, h = 6, 10
        elif a == 1:
            w, h = 10, 6
        else:
            return None
    if r < 2:
        return None
    return w, h, d, WEIGHT_RANGE[p][r]


_modes = {}


def _as_rgb(block, info):
    """A one-partition gray block (CEM 0 or 1) as the same colors in RGB (CEM 8), weights untouched.
    None if the weights leave too few bits for six color values."""
    cems, top, start, codes, (count, weight_top, wbits) = info
    value = _range(top).value
    low, high = endpoints(cems[0], [value[c] for c in codes[0]])
    below = 128 - wbits - 2 * _modes[block & 0x7ff][2]  # the dual plane's component sits under the weights
    for best in reversed(COLOR_RANGE):
        if _ise_bits(_coding(best), 6) <= below - start:
            break
    else:
        return None
    rng = _range(best)
    numbers = [rng.near[end[0]] for _ in range(3) for end in (low, high)]
    room = ((1 << below) - 1) & ~((1 << start) - 1)
    return (block & ~room & ~(15 << 13)) | 8 << 13 | ise_encode(numbers, rng.coding) << start


def parse(block):
    """A 128-bit block (little-endian integer) as (cems, color range, first color bit, codes per
    partition, weights (count, largest value, bit count)). None for a reserved or HDR block."""
    mode = block & 0x7ff
    info = _modes.get(mode, False)
    if info is False:
        info = _modes[mode] = _block_mode(mode)
    if not info:
        return None
    width, height, dual, top = info
    parts = (block >> 11 & 3) + 1
    count = width * height * (dual + 1)
    wbits = _ise_bits(_coding(top), count)
    if count > 64 or not 24 <= wbits <= 96 or (parts == 4 and dual):
        return None
    below = 128 - wbits  # fields that sit under the weight data, top down
    if parts == 1:
        cems, start = (block >> 13 & 15,), 17
    else:
        start = 29
        field = block >> 23 & 63
        if not field & 3:
            cems = (field >> 2,) * parts
        else:
            extra = 3 * parts - 4
            below -= extra
            v = field >> 2 | (block >> below & ((1 << extra) - 1)) << 4
            cems = tuple(((field & 3) - 1 + (v >> i & 1)) << 2 | (v >> (parts + 2 * i) & 3) for i in range(parts))
    if dual:
        below -= 2
    sizes = [((c >> 2) + 1) * 2 for c in cems]
    total, room = sum(sizes), below - start
    if total > 18 or any(c in (2, 3, 7, 11, 14, 15) for c in cems):
        return None
    for best in reversed(COLOR_RANGE):
        if _ise_bits(_coding(best), total) <= room:
            break
    else:
        return None
    numbers = ise_decode(block >> start, _coding(best), total)
    codes, at = [], 0
    for n in sizes:
        codes.append(numbers[at:at + n])
        at += n
    return cems, best, start, codes, (count, top, wbits)


def _reverse128(v):
    return int(format(v, '0128b')[::-1], 2)


_mirrors = {}


def mirror_weights(block, count, top, wbits):
    """The block with every weight w replaced by 64 - w (each ASTC weight range is symmetric)."""
    coding = _coding(top)
    swap = _mirrors.get(top)
    if swap is None:
        values = [_unquant_weight(x, coding) for x in range(top + 1)]
        swap = _mirrors[top] = [values.index(64 - v) for v in values]
    field = _reverse128(block) & ((1 << wbits) - 1)
    new = ise_encode([swap[x] for x in ise_decode(field, coding, count)], coding)
    keep = block & ((1 << (128 - wbits)) - 1)
    return keep | _reverse128(new)


def void_extent(color, alpha=255):
    """A block of one color."""
    block = 0xfffffffffffffdfc
    for i, c in enumerate(tuple(color) + (alpha,)):
        block |= c * 257 << (64 + 16 * i)
    return block


class Plan:
    """One texture, parsed once. `recolor(hex)` returns its new bytes; `stats` counts its blocks:
    green (rewritten: tunic colored, whichever the tunic), other (not tunic colored, kept),
    unreadable (reserved, e.g. padding, kept).
    After a recolor, `flat` counts the rewritten blocks that had to become a single color and
    `mirrored` those whose weights were mirrored to keep an endpoint mode's order."""

    def __init__(self, data, fmt, tunic='kokiri', parts=None, colored=True, test=None, regray=False):
        if tunic not in TESTS:
            raise ValueError('unknown tunic: %r' % (tunic,))
        self.tunic, self.test = tunic, test or TESTS[tunic]
        self.format = format_name(fmt)
        self.data = bytes(data)
        size = 8 if self.format == BC1 else 16
        if len(self.data) % size:
            raise ValueError('%s data must be a multiple of %d bytes' % (self.format, size))
        self.stats = {'blocks': len(self.data) // size, 'green': 0, 'other': 0, 'unreadable': 0,
                      'flat': 0, 'mirrored': 0}
        self.colors = {}  # source color -> (mask, level); mask > 0 only for the tunic's own
        self.parts, self.colored, self._sub = parts or {}, colored, {}
        self.regray = regray  # rewrite gray-only ASTC blocks so they can take a color
        if self.format == ASTC:
            self._plan_astc()
        else:
            self._plan_bc()

    def _is_tunic(self, color):
        found = self.colors.get(color)
        if found is None:
            found = self.colors[color] = self.test(*color)
        return found[0] > 0

    def _tint_all(self, hex_color):
        tint = tint_color(hex_color)
        return {c: tinted(c, tint, *m) if m[0] else c for c, m in self.colors.items()}

    # ---- BC1 and BC3: two 565 endpoints per block, 2-bit picks between them

    def _plan_bc(self):
        data, step = self.data, 8 if self.format == BC1 else 16
        skip = step - 8  # BC3: the color block follows the 8-byte alpha block, which is kept
        self.blocks = []
        for at in range(skip, len(data), step):
            a, b = data[at] | data[at + 1] << 8, data[at + 2] | data[at + 3] << 8
            one, two = _rgb565(a), _rgb565(b)
            g1, g2 = self._is_tunic(one), self._is_tunic(two)
            if g1 or g2:
                self.blocks.append((at, a, b, one, two))
        self.stats['green'] = len(self.blocks)
        self.stats['other'] = self.stats['blocks'] - len(self.blocks)

    def _recolor_bc(self, hex_color):
        new = self._tint_all(hex_color)
        packed = {c: _pack565(v) for c, v in new.items()}
        out = bytearray(self.data)
        for at, a, b, one, two in self.blocks:
            c0, c1 = packed[one], packed[two]
            picks = int.from_bytes(out[at + 4:at + 8], 'little')
            # which endpoint is larger chooses the block's palette, so keep that order
            if a > b:
                if c0 < c1:
                    c0, c1, picks = c1, c0, picks ^ 0x55555555  # 0<->1, 2<->3
                elif c0 == c1:
                    picks = 0  # equal ends would turn pick 3 transparent in BC1
            elif c0 > c1:
                c0, c1 = c1, c0
                picks ^= ~(picks >> 1) & 0x55555555  # 0<->1; the midpoint and transparent stay
            out[at:at + 8] = (c0 | c1 << 16 | picks << 32).to_bytes(8, 'little')
        return bytes(out)

    # ---- ASTC

    def _plan_astc(self):
        data = self.data
        self.voids, self.blocks = [], []
        parsed = {}  # identical blocks are common (flat areas)
        stats = self.stats
        for at in range(0, len(data), 16):
            block = int.from_bytes(data[at:at + 16], 'little')
            if block & 0x1ff == VOID:
                color = (data[at + 9], data[at + 11], data[at + 13])
                if not block >> 9 & 1 and self._is_tunic(color):
                    self.voids.append((at, color, data[at + 15]))
                    stats['green'] += 1
                else:
                    stats['other'] += 1
                continue
            if self.regray:
                info = parse(block)
                if info and info[0] in ((0,), (1,)):
                    converted = _as_rgb(block, info)
                    if converted is None:  # the weights leave no room for a color: one color for the block
                        value = _range(info[1]).value
                        low, high = endpoints(info[0][0], [value[c] for c in info[3][0]])
                        color = ((low[0] + high[0]) // 2,) * 3
                        self._is_tunic(color)
                        self.voids.append((at, color, 255))
                        stats['green'] += 1
                        continue
                    block = converted
            found = parsed.get(block, False)
            if found is False:
                found = parsed[block] = self._tunic_block(block)
            if found is None:
                stats['unreadable'] += 1
            elif found:
                self.blocks.append((at,) + found)
                stats['green'] += 1
            else:
                stats['other'] += 1

    def _tunic_block(self, block):
        info = parse(block)
        if info is None:
            return None
        cems, top, start, codes, weights = info
        value = _range(top).value
        ends, any_tunic = [], False
        for cem, part in zip(cems, codes):
            pair = endpoints(cem, [value[c] for c in part])
            for color in pair:
                if self._is_tunic(color):
                    any_tunic = True
            ends.append(pair)
        if not any_tunic:
            return ()
        return block, cems, top, start, codes, ends, weights

    def _recolor_astc(self, hex_color):
        new = self._tint_all(hex_color)
        out = bytearray(self.data)
        for at, color, alpha in self.voids:
            out[at:at + 16] = void_extent(new[color], alpha).to_bytes(16, 'little')
        flat = mirrored = 0
        encoded = {}
        made = {}
        for at, block, cems, top, start, codes, ends, weights in self.blocks:
            result = made.get(block)
            if result is None:
                rng = _range(top)
                targets = [(new.get(a, a), new.get(b, b)) for a, b in ends]
                plain = self._encode_block(rng, cems, codes, targets, False, encoded)
                best, flip = plain, False
                if plain[1] > 48:
                    other = self._encode_block(rng, cems, codes, targets, True, encoded)
                    if other[1] < plain[1]:
                        best, flip = other, True
                numbers, error = best
                if error > TOO_FAR:
                    middle = [sum(e[i][c] for e in targets for i in (0, 1)) // (2 * len(targets))
                              for c in range(3)]
                    alpha = [a for cem, part in zip(cems, codes) for a in alphas(cem, [rng.value[c] for c in part])]
                    result = void_extent(middle, sum(alpha) // len(alpha)), 1, 0
                else:
                    total = len(numbers)
                    field = ise_encode(numbers, rng.coding)
                    width = _ise_bits(rng.coding, total)
                    changed = (block & ~(((1 << width) - 1) << start)) | field << start
                    if flip:
                        changed = mirror_weights(changed, *weights)
                    result = changed, 0, int(flip)
                made[block] = result
            out[at:at + 16] = result[0].to_bytes(16, 'little')
            flat += result[1]
            mirrored += result[2]
        self.stats['flat'], self.stats['mirrored'] = flat, mirrored
        return bytes(out)

    @staticmethod
    def _encode_block(rng, cems, codes, targets, flip, cache):
        numbers, worst = [], 0
        for cem, old, (e0, e1) in zip(cems, codes, targets):
            if cem in (0, 1, 4, 5):  # gray, never tunic colored: kept, but mirroring swaps its ends
                if flip:
                    return None, 1 << 30
                numbers += old
                continue
            # everything _encode reads: the targets, and from the old values the alpha and its order
            key = (cem, len(rng.value), e0, e1, flip, tuple(old[6 if cem > 11 else 4:]),
                   cem > 11 and _contracted(cem, [rng.value[c] for c in old]))
            found = cache.get(key)
            if found is None:
                found = cache[key] = _encode(cem, rng, old, e0, e1, flip)
            numbers += found[0]
            if found[1] > worst:
                worst = found[1]
        return numbers, worst

    def recolor(self, color, onto=None):
        """The new bytes, in 'rrggbb' for the whole texture, or {part: 'rrggbb'} part by part. Parts are
        painted over `onto` (default: the original), always colored from the original's pixels."""
        if isinstance(color, dict):
            return self._recolor_parts(color, onto)
        return self._recolor_astc(color) if self.format == ASTC else self._recolor_bc(color)

    def _recolor_parts(self, colors, onto=None):
        unknown = sorted(set(colors) - PART_NAMES)
        if unknown:
            raise ValueError('unknown part: %s' % ', '.join(unknown))
        wanted = {}
        for group, names in GROUPS.items():
            if group in colors:
                wanted.update({name: colors[group] for name in names})
        wanted.update({k: v for k, v in colors.items() if k not in GROUPS})  # a part's own name wins over its group
        out = bytearray(self.data if onto is None else onto)
        size = 8 if self.format == BC1 else 16
        for part, offsets in self.parts.items():
            if part not in wanted or not offsets:
                continue
            new = self._part_plan(part).recolor(wanted[part])
            for i, at in enumerate(offsets):
                out[at:at + size] = new[i * size:(i + 1) * size]
        return bytes(out)

    def _part_plan(self, part):
        """A plan over just one part's blocks (blocks are independent, so they can be lined up and put back)."""
        plan = self._sub.get(part)
        if plan is None:
            size = 8 if self.format == BC1 else 16
            blocks = b''.join(self.data[at:at + size] for at in self.parts[part])
            make = Plan if self.colored else _repaint_all
            plan = make(blocks, self.format, self.tunic)
            self._sub[part] = plan
        return plan


def _luma(c):
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _repaint_all(blocks, fmt, tunic):
    """A plan that recolors every endpoint, its brightness measured against the blocks' middle (median) one."""
    seen = []

    def note(r, g, b):
        seen.append(_luma((r, g, b)))
        return 1.0, 1.0

    Plan(blocks, fmt, tunic, test=note)
    ref = max(1.0, sorted(seen)[len(seen) // 2]) if seen else REF
    return Plan(blocks, fmt, tunic, regray=True,
                test=lambda r, g, b: (1.0, (max(_luma((r, g, b)), 0.001) / ref) ** CONTRAST))


def _rgb565(v):
    r, g, b = v >> 11, v >> 5 & 63, v & 31
    return r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2


def _pack565(c):
    r, g, b = c
    return (r * 31 + 127) // 255 << 11 | (g * 63 + 127) // 255 << 5 | (b * 31 + 127) // 255


def prepare(data, fmt, tunic='kokiri', parts=None, colored=True):
    return Plan(data, fmt, tunic, parts, colored)


def recolor(data, fmt, hex_color, tunic='kokiri'):
    return Plan(data, fmt, tunic).recolor(hex_color)
