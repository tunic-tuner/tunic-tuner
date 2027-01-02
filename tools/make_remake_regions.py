"""Writes bridge/remake_regions.py: which compressed blocks of the OoT Remake's shared textures paint which part.

    python3 tools/make_remake_regions.py <game.nup>

The parts come from Link's meshes in the picker's Remake models (object_link_*_remake*.glb, which keep the
game's material names): triangles are grouped into islands by connected vertices, each island is named by its
material and where it sits on the body, and its UVs are rasterized onto the texture. Only which block belongs to
which part is written (run lengths), no pixels. The package is read only for each texture's size and format.
"""
import json
import math
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bridge import remake_pkg  # noqa: E402

OUT = ROOT / 'bridge' / 'remake_regions.py'
CHILD, ADULT = 'object_link_child_remake.glb', 'object_link_boy_remake.glb'
GORON, ZORA = 'object_link_boy_remake_goron.glb', 'object_link_boy_remake_zora.glb'
HEIGHT = {CHILD: 3.0, ADULT: 3.56, GORON: 3.56, ZORA: 3.56}   # what convert_remake.cjs scales each model to


# ---- which part an island is: x (left/right), y (0 feet .. 1 top) and z (forward) of its middle, /height ----
def trim(mat, x, y, z):
    if y > 0.76 or z < 0:        # the hat, and its tail hanging behind the back
        return 'cap trim'
    if y < 0.5:
        return 'hem fringe'
    return 'sleeve trim' if abs(x) > 0.08 else 'collar'


def vest(mat, x, y, z):
    return 'cap band' if y > 0.8 else 'vest'


def child_vest(mat, x, y, z):
    return 'cap band' if mat == 'Mt_Band' else 'vest'


def cloth(mat, x, y, z):
    if y > 0.75 or z < 0:
        return 'cap'
    return 'sleeves' if abs(x) > 0.1 else 'skirt'   # the skirt's piece includes the shirt under the vest


def inner(mat, x, y, z):
    return 'leggings' if y < 0.5 else 'undershirt'


def leather(mat, x, y, z):
    if y > 0.8:
        return 'headband'
    if z < 0.06 and y < 0.58:    # behind the back at waist height
        return 'pouch'
    return 'belt' if y < 0.545 else 'strap'


def hood(mat, x, y, z):
    return 'buckle' if y < 0.7 else 'earring'


# texture -> [(model, materials that sample it, naming rule)]
SOURCES = {
    'Mt_Vest_Player_Child_Alb': [(CHILD, ('Mt_Vest', 'Mt_Band'), child_vest)],
    'Mt_Cloth_Parts_Player_Child_Alb': [(CHILD, ('Mt_Cloth_Parts', 'Mt_Cloth_Parts_AlphaMask'), trim)],
    'Mt_Vest_Player_Adult_Alb': [(ADULT, ('Mt_Vest',), vest)],
    'Mt_Angin_Acs_Player_Adult_Alb': [(ADULT, ('Mt_Angin_Acs', 'Mt_Angin_Acs_AlphaMask'), trim)],
    'Mt_Angin_Armor_Adult_Goron_Alb': [(GORON, ('Mt_Leather',), cloth)],
    'Mt_Vest_Armor_Adult_Goron_Alb': [(GORON, ('Mt_Vest',), vest)],
    'Mt_Inner_Armor_Adult_Goron_Alb': [(GORON, ('Mt_Inner',), inner)],
    'Mt_Leater_Upper_Armor_Adult_Goron_Alb': [(GORON, ('Mt_Leater_Upper', 'Mt_Leather_Upper_Metal'), leather)],
    'Mt_HoodAcs_Armor_Adult_Goron_Alb': [(GORON, ('Mt_HoodAcs',), hood)],
    'Mt_Angin_Armor_Adult_Zora_Alb': [(ZORA, ('Mt_Angin',), cloth)],
    'Mt_Vest_Armor_Adult_Zora_Alb': [(ZORA, ('Mt_Vest',), vest)],
    'Mt_Angin_Acs_Armor_Adult_Zora_Alb': [(ZORA, ('Mt_Angin_Acs',), trim)],
    'Mt_Inner_Armor_Adult_Zora_Alb': [(ZORA, ('Mt_Inner',), inner)],
    'Mt_Leater_Upper_Armor_Adult_Zora_Alb': [(ZORA, ('Mt_Leater_Upper', 'Mt_Leather_Upper_Metal'), leather)],
}


def read_glb(path):
    """{material name: [(positions, uvs, triangle indices)]} of a Remake model, positions in model units."""
    blob = Path(path).read_bytes()
    size, = struct.unpack_from('<I', blob, 12)
    doc, data = json.loads(blob[20:20 + size]), blob[28 + size:]

    def read(i):
        a = doc['accessors'][i]
        view = doc['bufferViews'][a['bufferView']]
        code = {5120: 'b', 5121: 'B', 5122: 'h', 5123: 'H', 5125: 'I', 5126: 'f'}[a['componentType']]
        fmt = '<%d%s' % ({'SCALAR': 1, 'VEC2': 2, 'VEC3': 3}[a['type']], code)
        stride = view.get('byteStride') or struct.calcsize(fmt)
        base = view.get('byteOffset', 0) + a.get('byteOffset', 0)
        out = [struct.unpack_from(fmt, data, base + k * stride) for k in range(a['count'])]
        if a.get('normalized'):
            top = {5120: 127, 5121: 255, 5123: 65535}[a['componentType']]
            out = [tuple(v / top for v in t) for t in out]
        return out

    scale = doc['nodes'][0].get('scale', [1])[0]
    meshes = {}
    for p in doc['meshes'][0]['primitives']:
        if 'TEXCOORD_0' not in p['attributes']:
            continue
        pos = [tuple(v * scale for v in t) for t in read(p['attributes']['POSITION'])]
        name = doc['materials'][p['material']]['name']
        meshes.setdefault(name, []).append((pos, read(p['attributes']['TEXCOORD_0']), [t[0] for t in read(p['indices'])]))
    return meshes


def islands(pos, indices):
    """The triangles in groups that share vertex positions (UV seams split vertices, not positions)."""
    parent = {}

    def find(v):
        while parent.setdefault(v, v) != v:
            parent[v] = parent[parent[v]]
            v = parent[v]
        return v

    key = [tuple(round(c * 500) for c in p) for p in pos]
    triangles = [indices[i:i + 3] for i in range(0, len(indices), 3)]
    for t in triangles:
        a, b, c = (find(key[v]) for v in t)
        parent[b] = a
        parent[find(c)] = find(a)
    groups = {}
    for t in triangles:
        groups.setdefault(find(key[t[0]]), []).append(t)
    return list(groups.values())


def part_triangles(meshes, materials, rule, height):
    """{part: [UV triangle]} for the islands of these materials."""
    out = {}
    for name in materials:
        if name not in meshes:
            raise SystemExit('the model has no material %s' % name)
        for pos, uv, indices in meshes[name]:
            for island in islands(pos, indices):
                used = {v for t in island for v in t}
                mid = [(min(pos[v][k] for v in used) + max(pos[v][k] for v in used)) / 2 / height for k in range(3)]
                out.setdefault(rule(name, *mid), []).extend([uv[v] for v in t] for t in island)
    return out


def raster(triangles, width, height, margin=1.0):
    """A width x height bytearray, 1 where a UV triangle (grown by about `margin` texels) lies. UVs wrap."""
    grid = bytearray(width * height)
    for triangle in triangles:
        du, dv = (math.floor(min(t[k] for t in triangle)) for k in (0, 1))
        pts = [((u - du) * width, (v - dv) * height) for u, v in triangle]
        top, bottom = min(p[1] for p in pts), max(p[1] for p in pts)
        for y in range(math.floor(top - margin), math.floor(bottom + margin) + 1):
            lo, hi = y - margin, y + 1 + margin   # the row's band
            xs = []
            for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
                if y0 != y1:
                    for at in (lo, hi):
                        t = (at - y0) / (y1 - y0)
                        if 0 <= t <= 1:
                            xs.append(x0 + (x1 - x0) * t)
                if lo <= y0 <= hi:
                    xs.append(x0)
            if not xs:
                continue
            first, last = math.floor(min(xs) - margin), math.floor(max(xs) + margin)
            row = (y % height) * width
            if last - first + 1 >= width:
                grid[row:row + width] = b'\1' * width
                continue
            first, last = first % width, last % width
            spans = ((first, last),) if first <= last else ((first, width - 1), (0, last))
            for a, b in spans:
                grid[row + a:row + b + 1] = b'\1' * (b - a + 1)
    return grid


def block_owners(parts, width, height, block_w, block_h):
    """Per level-0 block, row by row: the part with the most texels in it, or None. A block nothing touches but
    next to exactly one part's blocks is that part's too (the game's filtering reads across an island's edge)."""
    names = sorted(parts)
    grids = [raster(parts[n], width, height) for n in names]
    cols, rows = -(-width // block_w), -(-height // block_h)
    owners = [None] * (cols * rows)
    for by in range(rows):
        lines = [y * width for y in range(by * block_h, min(height, (by + 1) * block_h))]
        for bx in range(cols):
            x0, x1 = bx * block_w, min(width, (bx + 1) * block_w)
            best = 0
            for name, grid in zip(names, grids):
                n = sum(grid.count(1, line + x0, line + x1) for line in lines)
                if n > best:
                    best, owners[by * cols + bx] = n, name
    grown = list(owners)
    for i, owner in enumerate(owners):
        if owner is None:
            bx, by = i % cols, i // cols
            near = {owners[y * cols + x] for y in range(max(0, by - 1), min(rows, by + 2))
                    for x in range(max(0, bx - 1), min(cols, bx + 2))} - {None}
            if len(near) == 1:
                grown[i] = near.pop()
    return grown


def runs(owners, part):
    """(gap, length, gap, length, ...) of the blocks a part owns."""
    out, end, i = [], 0, 0
    while i < len(owners):
        if owners[i] != part:
            i += 1
            continue
        start = i
        while i < len(owners) and owners[i] == part:
            i += 1
        out += [start - end, i - start]
        end = i
    return tuple(out)


def table(nup):
    """{texture: (width, height, block width, block height, {part: runs})}."""
    models, out = {}, {}
    with remake_pkg.NupPackage(nup) as package:
        for name, sources in SOURCES.items():
            t = package.texture(name)
            parts = {}
            for model, materials, rule in sources:
                if model not in models:
                    models[model] = read_glb(ROOT / model)
                for part, tris in part_triangles(models[model], materials, rule, HEIGHT[model]).items():
                    parts.setdefault(part, []).extend(tris)
            owners = block_owners(parts, t.width, t.height, t.block_width, t.block_height)
            out[name] = (t.width, t.height, t.block_width, t.block_height,
                         {p: runs(owners, p) for p in sorted(parts)})
    return out


def render(made):
    lines = ['"""Generated by tools/make_remake_regions.py: which blocks of a shared Remake texture paint which part.',
             '',
             'REGIONS[texture] = (width, height, block width, block height, {part: (gap, length, ...)}): runs of',
             'level-0 blocks in row order. No pixel data. Do not edit by hand; run the generator again."""',
             '', 'REGIONS = {']
    for name, (width, height, block_w, block_h, parts) in made.items():
        lines.append("    %r: (%d, %d, %d, %d, {" % (name, width, height, block_w, block_h))
        for part, part_runs in parts.items():
            lines.append('        %r: (' % part)
            text = ''
            for n in part_runs:
                piece = '%d,' % n
                if len(text) + len(piece) > 106:
                    lines.append('            ' + text)
                    text = ''
                text += piece
            lines.append('            %s),' % text)
        lines.append('    }),')
    return '\n'.join(lines + ['}', ''])


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: python3 tools/make_remake_regions.py <game.nup>')
    OUT.write_text(render(table(sys.argv[1])), encoding='utf-8', newline='\n')
    print('wrote %s, %d bytes' % (OUT, OUT.stat().st_size))
