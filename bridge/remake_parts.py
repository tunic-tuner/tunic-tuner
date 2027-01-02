"""Which blocks of one OoT Remake texture paint which part of Link's outfit, as byte offsets in the texture.

    regions = part_offsets(name, texture)      # {'vest': [offset, ...], 'cap band': [...]}, all mip levels
    plan = remake_recolor.prepare(texture.data, texture.format, 'kokiri', parts=regions)
    new = plan.recolor({'vest': 'c81e1e', 'cap band': 'ffd700'})

The level-0 tables are in remake_regions.py (made by tools/make_remake_regions.py from Link's meshes). Smaller
levels are worked out here, and offsets follow the game's block-linear layout (remake_pkg.Mip).

A texture that tiles (Angin_Tile_A_Alb: the Kokiri sleeves, skirt and cap share one weave) has no table: its parts
cannot be told apart by blocks. See docs/Lichii.md.
"""
from collections import Counter

from .remake_pkg import TUNIC_TEXTURES, RemakePackageError
from .remake_regions import REGIONS

__all__ = ['GROUPS', 'PART_NAMES', 'SINGLE', 'block_offset', 'block_owners', 'part_offsets', 'texture_parts',
           'tunic_parts']

# textures that paint one part: the whole texture is that part
SINGLE = {'Mt_Parts_Armor_Adult_Zora_Alb': 'hem ornaments'}
# a name that stands for several parts
GROUPS = {'trim': ('sleeve trim', 'collar', 'cap trim', 'hem fringe')}
PART_NAMES = frozenset({p for entry in REGIONS.values() for p in entry[4]} | set(SINGLE.values()) | set(GROUPS))


def texture_parts(name):
    """The part and group names that color something on this texture."""
    parts = set(REGIONS[name][4]) if name in REGIONS else set()
    if name in SINGLE:
        parts.add(SINGLE[name])
    return parts | {group for group, members in GROUPS.items() if parts & set(members)}


def tunic_parts(tunic):
    """The names that color something on 'kokiri', 'goron' or 'zora' (either age)."""
    return {part for (owner, _), textures in TUNIC_TEXTURES.items() if owner == tunic
            for t in textures for part in texture_parts(t.name)}


def block_offset(texture, mip, bx, by):
    """Where block (bx, by) of a mip level starts in texture.data (block-linear: 64-byte by 8-row GOBs stacked
    into blocks, as tools/extract_remake_maps.cjs deswizzles them)."""
    size, gobs = texture.block_bytes, 1 << mip.block_height_log2
    x, slab = bx * size, 512 * gobs * -(-mip.blocks_x * size // 64)
    m, v = x % 64, by % 8
    inner = ((m >> 5 & 1) << 8 | (v >> 2 & 1) << 7 | (m >> 4 & 1) << 6 | (v >> 1 & 1) << 5 | (v & 1) << 4 | m & 15)
    return mip.offset + by // (8 * gobs) * slab + by % (8 * gobs) // 8 * 512 + x // 64 * 512 * gobs + inner


def _level0(name, texture):
    mip = texture.mips[0]
    width, height, block_w, block_h, parts = REGIONS[name]
    if (width, height, block_w, block_h) != (texture.width, texture.height, texture.block_width, texture.block_height):
        raise RemakePackageError('%s is not the size the part table was made for' % name)
    owners = [None] * (mip.blocks_x * mip.blocks_y)
    for part, runs in parts.items():
        at = 0
        for gap, length in zip(runs[::2], runs[1::2]):
            at += gap
            owners[at:at + length] = [part] * length
            at += length
    return owners


def block_owners(name, texture):
    """For each mip level, the part (or None) of every block in row order. A block of a smaller level takes the
    part that covers most of it at level 0, if the parts together cover at least a quarter."""
    first = _level0(name, texture)
    base = texture.mips[0]
    levels = [first]
    for level, mip in enumerate(texture.mips[1:], 1):
        owners = []
        for by in range(mip.blocks_y):
            y0 = min(base.blocks_y - 1, by << level)
            y1 = min(base.blocks_y, (by + 1) << level)
            for bx in range(mip.blocks_x):
                x0 = min(base.blocks_x - 1, bx << level)
                x1 = min(base.blocks_x, (bx + 1) << level)
                found = Counter(first[y * base.blocks_x + x] for y in range(y0, y1) for x in range(x0, x1))
                total = sum(found.values())
                del found[None]
                covered = total and sum(found.values()) * 4 >= total
                owners.append(found.most_common(1)[0][0] if covered else None)
        levels.append(owners)
    return levels


def part_offsets(name, texture):
    """{part: [byte offset of each of its blocks]} for a texture, all mip levels; {} if it cannot be split."""
    if name in SINGLE:
        return {SINGLE[name]: list(range(0, len(texture.data), texture.block_bytes))}
    if name not in REGIONS:
        return {}
    out = {part: [] for part in REGIONS[name][4]}
    for mip, owners in zip(texture.mips, block_owners(name, texture)):
        for i, part in enumerate(owners):
            if part is not None:
                out[part].append(block_offset(texture, mip, i % mip.blocks_x, i // mip.blocks_x))
    return out
