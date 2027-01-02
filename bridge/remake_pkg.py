"""Reads Link's tunic textures out of the player's own OoT Remake package (.nup), as the game keeps them in memory.

The game holds each texture as the raw block-linear data of its .bntx, mips included, identical to the package
bytes (see docs/Lichii.md). So those bytes are what the bridge searches for in memory and recolors. Nothing is
ever written to the package (it is opened read-only) and nothing is cached: the bytes come from the player's file.

The container layout is the one tools/extract_remake_maps.cjs reads (NUP table of contents, zstd with the
dictionaries in Pack/ZsDic.pack.zs), which follows nx2kit's documentation (github.com/Santitub/nx2kit).
zstd is `compression.zstd` on Python 3.14+ and the `backports.zstd` package before that (app/requirements.txt).
"""
import struct
from collections import namedtuple

__all__ = ['RemakePackageError', 'NupPackage', 'Mip', 'Texture', 'TunicTexture', 'TUNIC_TEXTURES', 'OUTFIT_TEXTURES', 'PARTS', 'SIGNATURE_SIZE',
           'parse_bntx', 'read_tunic_textures', 'texture_path']

ZSTD_MAGIC = b'\x28\xb5\x2f\xfd'
SIGNATURE_SIZE = 64   # the bytes that found a texture in memory in the live check

# BNTX format id (high byte of the format word) -> (name, block width, block height, bytes per block)
_FORMATS = {0x1a: ('BC1', 4, 4, 8), 0x1c: ('BC3', 4, 4, 16), 0x20: ('BC7', 4, 4, 16)}
for _id, (_w, _h) in enumerate([(4, 4), (5, 4), (5, 5), (6, 5), (6, 6), (8, 5), (8, 6), (8, 8), (10, 5), (10, 6),
                                (10, 8), (10, 10), (12, 10), (12, 12)], 0x2d):
    _FORMATS[_id] = ('ASTC', _w, _h, 16)


class RemakePackageError(Exception):
    """The package or a texture in it is not what this reader understands."""


# offset and size are within Texture.data. blocks_x / blocks_y count compressed blocks; block_height_log2 is the
# block-linear block height (in GOBs, as a power of two) of this level, which shrinks for the small levels.
Mip = namedtuple('Mip', 'offset size width height blocks_x blocks_y block_height_log2')


class Texture(namedtuple('Texture', 'format block_width block_height block_bytes srgb width height mips data')):
    """One texture: `data` is all mip levels, block-linear, exactly as the game keeps it in memory."""
    __slots__ = ()

    @property
    def signature(self):
        """The first bytes of `data`, to search memory for."""
        return self.data[:SIGNATURE_SIZE]


# colored: the texture is painted in the tunic's own color (the rest of an armor's textures are leather, linen or
# ornaments of other colors, listed so a recolor can decide about them)
# parts: what the texture paints, as seen in the running game (docs/Lichii.md, "Outfit parts"); empty where it was
# not seen to change anything
TunicTexture = namedtuple('TunicTexture', 'name materials colored parts')

PARTS = ('vest', 'sleeves', 'skirt', 'cap', 'cap band', 'trim', 'belt', 'strap', 'pouch', 'undershirt', 'leggings',
         'buckle', 'earring', 'hem ornaments', 'shorts', 'shorts trim', 'boots', 'gauntlets', 'bracelet', 'feather',
         'embroidery', 'beads')


def _t(name, *materials, colored=True, parts=()):
    return TunicTexture(name, materials, colored, parts)


# The albedo textures of the materials that carry each tunic, from the materials of Player_Child, Player_Adult,
# Armor_Adult_Goron and Armor_Adult_Zora in the package. Goron and Zora tunics are armor models and adult only.
TUNIC_TEXTURES = {
    ('kokiri', 'child'): (
        _t('Angin_Tile_A_Alb', 'Mt_Cloth', parts=('sleeves', 'skirt', 'cap')),
        _t('Angin_Tile_A_Dark_Alb', 'Mt_Cloth_Pants', parts=('shorts',)),
        _t('Mt_Vest_Player_Child_Alb', 'Mt_Vest', 'Mt_Band', parts=('vest', 'cap band')),
        _t('Mt_Cloth_Parts_Player_Child_Alb', 'Mt_Cloth_Parts', 'Mt_Cloth_Parts_AlphaMask', parts=('trim',)),
        _t('Mt_PantsParts_Player_Child_Alb', 'Mt_PantsParts', parts=('shorts trim',)),
    ),
    ('kokiri', 'adult'): (
        _t('Mt_Vest_Player_Adult_Alb', 'Mt_Vest', parts=('vest', 'cap band')),
        _t('Angin_Tile_A_Alb', 'Mt_Angin', parts=('sleeves', 'skirt', 'cap')),
        _t('Mt_Angin_Acs_Player_Adult_Alb', 'Mt_Angin_Acs', 'Mt_Angin_Acs_AlphaMask', parts=('trim',)),
    ),
    # The armor textures. `colored` ones are what a recolor rewrites (red for Goron, blue for Zora); the rest
    # are undershirt, leather, metal and ornaments, which keep their colors like Link's belts and undershirt do.
    ('goron', 'adult'): (
        # red cloth panels with a tan flame-edged trim (the trim stays); then the over-tunic, whose gray
        # stone plates stay. Written together, these turned the vest, over-tunic, skirt and hood.
        _t('Mt_Angin_Armor_Adult_Goron_Alb', 'Mt_Leather', parts=('sleeves', 'skirt', 'cap')),
        _t('Mt_Vest_Armor_Adult_Goron_Alb', 'Mt_Vest', parts=('vest', 'cap band')),
        _t('Mt_Inner_Armor_Adult_Goron_Alb', 'Mt_Inner', colored=False, parts=('undershirt', 'leggings')),
        _t('Mt_Leater_Upper_Armor_Adult_Goron_Alb', 'Mt_Leater_Upper', 'Mt_Leather_Upper_Metal', colored=False,
           parts=('belt', 'strap', 'pouch')),
        _t('Mt_HoodAcs_Armor_Adult_Goron_Alb', 'Mt_HoodAcs', colored=False, parts=('earring', 'buckle', 'beads')),
    ),
    ('zora', 'adult'): (
        # blue scaled cloth, the carved over-tunic and its trim
        _t('Mt_Angin_Armor_Adult_Zora_Alb', 'Mt_Angin', parts=('sleeves', 'skirt', 'cap')),
        _t('Mt_Vest_Armor_Adult_Zora_Alb', 'Mt_Vest', parts=('vest', 'cap band')),
        _t('Mt_Angin_Acs_Armor_Adult_Zora_Alb', 'Mt_Angin_Acs', parts=('trim',)),
        _t('Mt_Inner_Armor_Adult_Zora_Alb', 'Mt_Inner', colored=False, parts=('undershirt', 'leggings')),
        _t('Mt_Leater_Upper_Armor_Adult_Zora_Alb', 'Mt_Leater_Upper', 'Mt_Leather_Upper_Metal', colored=False,
           parts=('belt', 'strap', 'pouch')),
        _t('Mt_Parts_Armor_Adult_Zora_Alb', 'Mt_Parts', colored=False, parts=('hem ornaments',)),
    ),
}


def _o(name, *materials, parts=()):
    return TunicTexture(name, materials, False, parts)


# The rest of what Link wears, which the tunic color must not touch (every row is colored=False). Same keys as
# TUNIC_TEXTURES, worn with that tunic, plus 'equipment' for what is worn over any tunic: boots, gauntlets and
# the bracelet. Materials of the equipment models were not read, so they are empty. `parts` as above; empty
# where nothing was seen to change (docs/Lichii.md, "Outfit parts").
OUTFIT_TEXTURES = {
    ('kokiri', 'child'): (
        _o('Mt_Leather_Player_Child_Alb', 'Mt_Leather', 'Mt_Fur_Boots', 'Mt_Fur_Boots_AlphaMask', 'Mt_Metal',
           'Mt_ShoulderBelt', parts=('belt', 'strap', 'pouch', 'boots')),
        _o('Mt_Feather_Player_Child_Alb', 'Mt_Feather'),
    ),
    ('kokiri', 'adult'): (
        _o('Mt_Inner_Player_Adult_Alb', 'Mt_Inner', parts=('undershirt', 'leggings')),
        _o('Mt_Leater_Upper_Player_Adult_Alb', 'Mt_Leater_Upper', 'Mt_Leather_Upper_Metal',
           parts=('belt', 'strap', 'pouch')),
        _o('Mt_Boots_Player_Adult_Alb', 'Mt_Boots', 'Mt_Boots_Far', 'Mt_Boots_Far_AlphaMask', 'Mt_Boots_Metal',
           parts=('boots',)),
        _o('Mt_Glove_Player_Adult_Alb', 'Mt_Glove', 'Mt_Glove_Metal'),
        _o('Mt_Feather_Player_Adult_Alb', 'Mt_Feather', parts=('feather',)),
    ),
    ('goron', 'adult'): (
        _o('Mt_Beads_Armor_Adult_Goron_Alb', parts=('embroidery',)),
        _o('Mt_Beads_B_Armor_Adult_Goron_Alb'),
    ),
    ('zora', 'adult'): (
        _o('Mt_Feather_Armor_Adult_Zora_Alb'),
    ),
    ('equipment', 'child'): (
        _o('Mt_Item_Gauntlet_Goron_Alb', parts=('bracelet',)),
    ),
    ('equipment', 'adult'): (
        _o('Mt_Boots_Armor_Adult_HeavyBoot_Alb', parts=('boots',)),                  # Iron Boots
        _o('Mt_Boots_Armor_Adult_HoverBoot_Alb', parts=('boots',)),                  # Hover Boots
        _o('Mt_Boots_TransParent_Armor_Adult_HoverBoot_Alb', parts=('boots',)),      # their see-through rims
        _o('Mt_Glove_Armor_Adult_Gauntlet_Silver_Alb', parts=('gauntlets',)),        # the gloves, Silver and Golden
        _o('Mt_Silver_Armor_Adult_Gauntlet_Silver_Alb', parts=('gauntlets',)),
        _o('Mt_Gold_Armor_Adult_Gauntlet_Gold_Alb', parts=('gauntlets',)),           # Golden only
    ),
}


def texture_path(name):
    return 'Tex/%s.bntx.zs' % name


def _zstd():
    try:
        from compression import zstd
    except ImportError:
        try:
            from backports import zstd
        except ImportError:
            raise RemakePackageError('reading the package needs zstd: Python 3.14+ or `pip install backports.zstd`')
    return zstd


def _mips(width, height, block_w, block_h, block_bytes, log2, count):
    """The level layout: rows of 64-byte wide, 8-row GOBs, stacked into blocks of 2**log2 GOBs (halved while the
    level is too short to fill half of one)."""
    out, offset = [], 0
    for level in range(count):
        w, h = max(1, width >> level), max(1, height >> level)
        bx, by = (w + block_w - 1) // block_w, (h + block_h - 1) // block_h
        gobs_log2 = log2
        while gobs_log2 and by <= (1 << gobs_log2) * 4:
            gobs_log2 -= 1
        rows = 8 << gobs_log2
        size = ((bx * block_bytes + 63) // 64) * 64 * ((by + rows - 1) // rows) * rows
        out.append(Mip(offset, size, w, h, bx, by, gobs_log2))
        offset += size
    return tuple(out)


def parse_bntx(buf):
    """The single 2D texture in a .bntx."""
    if buf[:4] != b'BNTX':
        raise RemakePackageError('not a .bntx texture')
    at = buf.find(b'BRTI')
    if at < 0:
        raise RemakePackageError('no BRTI block in the texture')
    try:
        levels = struct.unpack_from('<H', buf, at + 0x16)[0]
        fmt, = struct.unpack_from('<I', buf, at + 0x1c)
        width, height, depth, layers, log2 = struct.unpack_from('<5I', buf, at + 0x24)
        total, = struct.unpack_from('<I', buf, at + 0x50)
        table, = struct.unpack_from('<Q', buf, at + 0x70)
        offsets = struct.unpack_from('<%dQ' % levels, buf, table)
    except struct.error:
        raise RemakePackageError('the texture header is cut short')
    if fmt >> 8 not in _FORMATS or fmt & 0xff not in (1, 6):
        raise RemakePackageError('unsupported texture format 0x%04x' % fmt)
    name, block_w, block_h, block_bytes = _FORMATS[fmt >> 8]
    if depth != 1 or layers != 1 or not 0 < width <= 16384 or not 0 < height <= 16384 or not 0 < levels <= 15 or log2 > 5:
        raise RemakePackageError('only plain 2D textures are supported')
    mips = _mips(width, height, block_w, block_h, block_bytes, log2, levels)
    start = offsets[0]
    # the computed layout must be the file's own, or the recolor would write over the wrong blocks
    if [o - start for o in offsets] != [m.offset for m in mips] or mips[-1].offset + mips[-1].size != total:
        raise RemakePackageError('the mip layout is not the expected block-linear one')
    if start + total > len(buf):
        raise RemakePackageError('the texture data is cut short')
    return Texture(name, block_w, block_h, block_bytes, fmt & 0xff == 6, width, height, mips,
                   bytes(buf[start:start + total]))


class NupPackage:
    """A .nup package, opened read-only. `names()` lists the files; `load(name)` returns one, decompressed."""

    def __init__(self, path):
        self._f = open(path, 'rb')
        self._dicts = None
        try:
            self._files = self._read_toc()
        except (struct.error, IndexError, UnicodeDecodeError, RecursionError):
            self.close()
            raise RemakePackageError('the package table of contents is damaged')
        except BaseException:
            self.close()
            raise

    def close(self):
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _read(self, offset, size):
        self._f.seek(0, 2)
        if offset + size > self._f.tell():
            raise RemakePackageError('the package is cut short')
        self._f.seek(offset)
        return self._f.read(size)

    def _read_toc(self):
        head = self._read(0, 0x80)
        if head[:3] != b'NUP':
            raise RemakePackageError('not a .nup package')
        toc = self._read(*struct.unpack_from('<QQ', head, 8))
        n_roots, = struct.unpack_from('<I', toc, 4)
        n_dirs, n_files, pool = struct.unpack_from('<3Q', toc, 8)

        def name(at):
            start, length = struct.unpack_from('<II', toc, at)
            return toc[pool + start:pool + start + length].decode('utf-8')

        p = 0x30
        roots = [struct.unpack_from('<I', toc, p + i * 0x40 + 16)[0] for i in range(n_roots)]
        p += n_roots * 0x40
        dirs = [(name(p + i * 0x18),) + struct.unpack_from('<II', toc, p + i * 0x18 + 8) for i in range(n_dirs)]
        p += n_dirs * 0x18
        files = []
        for i in range(n_files):
            at = p + i * 0x50
            size, offset, stored = struct.unpack_from('<3Q', toc, at + 8)
            files.append((name(at), offset, stored or size, toc[at + 64]))
        p += n_files * 0x50
        children = struct.unpack_from('<%dI' % max(0, (pool - p) // 4), toc, p)

        out, seen = {}, set()

        def walk(d, prefix):
            if d in seen:   # a loop in the tree
                raise IndexError
            seen.add(d)
            _, first, count = dirs[d]
            for c in children[first:first + count]:
                if c >= n_dirs:
                    out[prefix + files[c - n_dirs][0]] = files[c - n_dirs][1:]
                else:
                    walk(c, prefix + dirs[c][0] + '/')

        for r in roots:
            if r != 0xffffffff:
                walk(r, '')
        return out

    def names(self):
        return self._files.keys()

    def __contains__(self, name):
        return name in self._files

    def _stored(self, name):
        """A file as the table of contents has it: the package's own compression (codec 1) undone."""
        if name not in self._files:
            raise RemakePackageError('not in the package: ' + name)
        offset, size, codec = self._files[name]
        if codec not in (0, 1):
            raise RemakePackageError('unknown compression %d on %s' % (codec, name))
        raw = self._read(offset, size)
        return self._decompress(raw, name) if codec == 1 else raw

    def _decompress(self, data, name, dictionaries=False):
        zstd = _zstd()
        try:
            kwargs = {}
            if dictionaries:
                wanted = zstd.get_frame_info(data).dictionary_id
                if wanted:
                    kwargs['zstd_dict'] = self._dictionaries()[wanted]
            return zstd.decompress(data, **kwargs)
        except KeyError:
            raise RemakePackageError('the zstd dictionary for %s is not in the package' % name)
        except zstd.ZstdError as e:
            raise RemakePackageError('cannot decompress %s: %s' % (name, e))

    def _dictionaries(self):
        """The game's zstd dictionaries, by id: the files of a SARC archive."""
        if self._dicts is None:
            sarc = self._stored('Pack/ZsDic.pack.zs')
            if sarc[:4] == ZSTD_MAGIC:
                sarc = self._decompress(sarc, 'Pack/ZsDic.pack.zs')
            zstd, out = _zstd(), {}
            try:
                if sarc[:4] != b'SARC':
                    raise RemakePackageError('the dictionary archive is not a SARC')
                head, = struct.unpack_from('<H', sarc, 4)
                data, = struct.unpack_from('<I', sarc, 12)
                count, = struct.unpack_from('<H', sarc, head + 6)
                for i in range(count):
                    start, end = struct.unpack_from('<II', sarc, head + 12 + i * 16 + 8)
                    entry = sarc[data + start:data + end]
                    out[struct.unpack_from('<I', entry, 4)[0]] = zstd.ZstdDict(entry)
            except (struct.error, ValueError):
                raise RemakePackageError('the dictionary archive is damaged')
            self._dicts = out
        return self._dicts

    def load(self, name):
        """A file of the package, fully decompressed (a .zs file may also use one of the game's dictionaries)."""
        data = self._stored(name)
        return self._decompress(data, name, dictionaries=True) if data[:4] == ZSTD_MAGIC else data

    def texture(self, name):
        return parse_bntx(self.load(texture_path(name)))


def read_tunic_textures(path, tunic, age):
    """{texture name: Texture} for one tunic ('kokiri', 'goron', 'zora') and age ('child', 'adult')."""
    if (tunic, age) not in TUNIC_TEXTURES:
        raise RemakePackageError('Link has no %s tunic as %s' % (tunic, age))
    with NupPackage(path) as package:
        return {t.name: package.texture(t.name) for t in TUNIC_TEXTURES[(tunic, age)]}
