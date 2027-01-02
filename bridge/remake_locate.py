"""Finds Link's tunic textures in a running OoT Remake, using only Lichii's GDB stub (see docs/Lichii.md).

The game keeps each texture in memory as the bytes of its .bntx (bridge/remake_pkg.py reads those from the
player's own package), at an address that moves on every launch. The stub has no search command, so this
reads the game's writable heap and alias mappings (`get mappings`) in large `m` packets, looks for a short
piece of each texture at the textures' alignment, and then compares the whole texture.

    python -m bridge.remake_locate <game.nup> kokiri adult       (connects to 127.0.0.1:6543, writes nothing)

bridge/lichii.py uses it.
"""
import argparse
import re
import time
from collections import namedtuple

from . import gdb_remote, remake_pkg

__all__ = ['ALIGNMENT', 'PIECE', 'FLAT_STRIDE', 'NEAR', 'CONFIRM_CHUNK', 'Region', 'ScanResult', 'Partial', 'parse_mappings',
           'scan_ranges', 'stride_for', 'locate', 'is_current']

CONFIRM_CHUNK = 1 << 16      # bytes per `m` packet for a whole-texture compare: the fastest measured live
ALIGNMENT = 0x200            # the .bntx data alignment of every tunic texture, and of every copy seen
PIECE = 64                   # bytes per sample
_MIN_VARIETY = 8             # distinct byte values a piece needs to be looked for: flat blocks match anywhere
_MAX_REPEATS = 4             # a piece found in more places than this within one set says nothing
_BATCH = 4096                # samples between progress reports
FLAT_STRIDE = 0x10000        # a texture needing a finer step than this is looked for near the others instead
NEAR = 32 << 20              # how far from another copy: the child's set was within 9 MB of each other

Region = namedtuple('Region', 'start end perm state')        # end is one past the last byte
# a sampled piece that matched but whose whole texture does not; `same` is the share of 16-byte blocks that match
Partial = namedtuple('Partial', 'name address same')
# copies: {name: [addresses]}; bytes_read counts the samples, confirm_bytes the whole-texture compares;
# unmapped is the number of samples that could not be read
ScanResult = namedtuple('ScanResult', 'copies partials seconds stride samples bytes_read confirm_bytes ranges unmapped')

_MAPPING = re.compile(r'^\s*(0x[0-9a-fA-F]+)\s*-\s*(0x[0-9a-fA-F]+)\s+([r-][w-][x-]|---| {3})\s+(\S+)')
_NOT_DATA = ('Free', 'Inaccessible', 'Io', 'Static', 'Code', 'CodeData', 'Stack', 'KernelStack')


def parse_mappings(text):
    """The lines of `qRcmd get mappings`: `0x<start> - 0x<last> <perm> <state> …`."""
    out = []
    for line in text.splitlines():
        m = _MAPPING.match(line)
        if m:
            out.append(Region(int(m.group(1), 16), int(m.group(2), 16) + 1, m.group(3), m.group(4)))
    return out


def scan_ranges(mappings, info):
    """[(start, end)] worth scanning: writable data mappings inside the heap or alias region, neighbours
    merged (a texture may cross a mapping boundary). The heap comes first: most copies are there."""
    out = []
    for name in ('Heap', 'Alias'):
        if name not in info['regions']:
            continue
        lo, hi = info['regions'][name][0], info['regions'][name][1] + 1
        merged = []
        for r in sorted(mappings):
            if r.perm != 'rw-' or r.state in _NOT_DATA:
                continue
            start, end = max(r.start, lo), min(r.end, hi)
            if start >= end:
                continue
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        out += [(s, e) for s, e in merged]
    return out


def _pieces(data):
    """The usable pieces of one texture: [(offset, bytes)] at every aligned offset that is not too flat."""
    out = []
    for at in range(0, len(data) - PIECE + 1, ALIGNMENT):
        piece = data[at:at + PIECE]
        if len(set(piece)) >= _MIN_VARIETY:
            out.append((at, piece))
    return out


def stride_for(datas):
    """The widest sampling step (a multiple of the alignment) at which every copy of every texture, wherever
    it starts, has one of its usable pieces sampled."""
    best = None
    for data in datas:
        good = [False] * max(1, (len(data) - PIECE) // ALIGNMENT + 1)
        for at, _ in _pieces(data):
            good[at // ALIGNMENT] = True
        # a copy is sampled at offsets phase, phase + step, ...: each phase needs a usable piece
        step = min(len(good), best or len(good))
        while step > 1 and not all(any(good[phase::step]) for phase in range(step)):
            step -= 1
        best = step
    return (best or 1) * ALIGNMENT


def _same(a, b):
    blocks = range(0, len(b), 16)
    return sum(a[i:i + 16] == b[i:i + 16] for i in blocks) / len(blocks)


def _read(gdb, address, size, chunk=None):
    """The bytes, or None if any of them is not mapped."""
    try:
        return gdb.read_memory(address, size, chunk=chunk)
    except gdb_remote.GdbRemoteError:
        return None


def _windows(ranges, near):
    """The parts of `ranges` within NEAR of one of the addresses, overlaps merged."""
    out = []
    for at in sorted(near):
        for start, end in ranges:
            lo, hi = max(start, at - NEAR), min(end, at + NEAR)
            if lo >= hi:
                continue
            lo -= lo % ALIGNMENT
            for w in out:
                if lo <= w[1] and hi >= w[0]:
                    w[0], w[1] = min(w[0], lo), max(w[1], hi)
                    break
            else:
                out.append([lo, hi])
    return [(s, e) for s, e in out]


def _merged(a, b, ranges):
    copies = dict(a.copies)
    for name, addresses in b.copies.items():
        copies[name] = sorted(set(copies.get(name, []) + addresses))
    return ScanResult(copies, a.partials + b.partials, a.seconds + b.seconds, a.stride, a.samples + b.samples,
                      a.bytes_read + b.bytes_read, a.confirm_bytes + b.confirm_bytes, ranges, a.unmapped + b.unmapped)


def _locate_flat_last(gdb, datas, flat, ranges, progress, near):
    """The textures that sample widely first, then the flat ones only near a copy (`near`, or those just
    found), which is hundreds of times less memory. A flat one not found there is searched for everywhere."""
    rest = {n: d for n, d in datas.items() if n not in flat}
    result = ScanResult({}, [], 0.0, 0, 0, 0, 0, ranges, 0)
    if rest:
        result = locate(gdb, rest, ranges=ranges, progress=progress)
    near = list(near or ()) or [a for addresses in result.copies.values() for a in addresses]
    missing = {n: datas[n] for n in flat}
    if near:
        found = locate(gdb, missing, ranges=_windows(ranges, near), progress=progress)
        result = _merged(result, found, ranges) if rest else found._replace(ranges=ranges)
        missing = {n: d for n, d in missing.items() if not found.copies[n]}
    if missing:
        full = locate(gdb, missing, ranges=ranges, progress=progress)
        result = _merged(result, full, ranges) if result.samples else full
    return result


def locate(gdb, textures, ranges=None, stride=None, progress=None, near=None):
    """Every in-memory copy of each texture. Nothing is written.

    textures: {name: Texture or its bytes}. ranges: [(start, end)], default what `get mappings` suggests.
    stride: bytes between samples, default `stride_for` the textures. progress(done, total) counts samples.
    With neither given, textures too flat to sample widely (FLAT_STRIDE) are looked for near copies of the
    others (or near the `near` addresses) first, and everywhere only if that finds nothing.
    """
    began = time.monotonic()
    datas = {name: getattr(t, 'data', t) for name, t in textures.items()}
    if ranges is None:
        ranges = scan_ranges(parse_mappings(gdb.monitor('get mappings')), gdb.info())
        if stride is None:
            flat = {n for n, d in datas.items() if stride_for([d]) < FLAT_STRIDE}
            if flat and (near or len(flat) < len(datas)):
                result = _locate_flat_last(gdb, datas, flat, ranges, progress, near)
                return result._replace(seconds=time.monotonic() - began)
    stride = stride or stride_for(datas.values())
    index = {}
    for name, data in datas.items():
        for offset, piece in _pieces(data):
            index.setdefault(piece, []).append((name, offset))
    index = {piece: where for piece, where in index.items() if len(where) <= _MAX_REPEATS * len(datas)}

    # samples at multiples of the stride, which is aligned, so each falls on an aligned offset of any copy
    spans = [range((start + stride - 1) // stride * stride, end - PIECE + 1, stride) for start, end in ranges]
    addresses = [a for span in spans for a in span]
    candidates, unmapped = [], 0
    for at in range(0, len(addresses), _BATCH):
        batch = addresses[at:at + _BATCH]
        for address, piece in zip(batch, gdb.read_many(batch, PIECE)):
            if piece is None:
                unmapped += 1
            elif piece in index:
                candidates += [(name, address - offset) for name, offset in index[piece]]
        if progress:
            progress(at + len(batch), len(addresses))

    copies, partials, confirm_bytes = {n: [] for n in datas}, [], 0
    for name, address in sorted(set(candidates), key=lambda c: (c[1], c[0])):
        data = datas[name]
        if not any(start <= address and address + len(data) <= end for start, end in ranges):
            continue
        found = _read(gdb, address, len(data), CONFIRM_CHUNK)
        if found is None:
            continue
        confirm_bytes += len(found)
        if found == data:
            copies[name].append(address)
        else:
            partials.append(Partial(name, address, _same(found, data)))
    return ScanResult(copies, partials, time.monotonic() - began, stride, len(addresses),
                      (len(addresses) - unmapped) * PIECE, confirm_bytes, ranges, unmapped)


def is_current(gdb, address, expected):
    """Whether a copy found earlier is still there: one read of its first 64 bytes.

    expected: the texture's bytes as they should be now (the original, or what was last written over it).
    False means scan again: the scene, the age or the tunic changed and the memory holds something else.
    """
    want = getattr(expected, 'data', expected)[:PIECE]
    return _read(gdb, address, len(want), len(want)) == want


def main(argv=None):
    p = argparse.ArgumentParser(description='Find the tunic textures in a running OoT Remake (read only).')
    p.add_argument('nup', help="the player's own game package")
    p.add_argument('tunic', choices=('kokiri', 'goron', 'zora'))
    p.add_argument('age', choices=('child', 'adult'))
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--port', type=int, default=6543)
    p.add_argument('--stride', type=lambda v: int(v, 0), help='bytes between samples (default: as wide as is safe)')
    a = p.parse_args(argv)
    textures = remake_pkg.read_tunic_textures(a.nup, a.tunic, a.age)
    with gdb_remote.GdbRemote(a.host, a.port, timeout=30) as gdb:
        r = locate(gdb, textures, stride=a.stride)
    for name, addresses in r.copies.items():
        print('%-42s %d %s' % (name, len(addresses), ' '.join('0x%x' % x for x in addresses)))
    for x in r.partials:
        print('partial %-34s 0x%x %.1f%% the same' % (x.name, x.address, x.same * 100))
    print('%d ranges, a sample every %d KB: %d samples, %.1f MB read in %.1f s (%d samples unmapped)'
          % (len(r.ranges), r.stride // 1024, r.samples, (r.bytes_read + r.confirm_bytes) / 1e6, r.seconds, r.unmapped))


if __name__ == '__main__':
    main()
