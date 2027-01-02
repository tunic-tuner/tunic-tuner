"""Finds Link's tunic textures in a running OoT Remake, using only Lichii's GDB stub (see docs/Lichii.md).

The game keeps each texture in memory as the bytes of its .bntx (bridge/remake_pkg.py reads those from the
player's own package), at an address that moves on every launch. The stub has no search command, so this
reads the game's writable heap and alias mappings (`get mappings`) in large `m` packets, looks for a short
piece of each texture at the textures' alignment, and then compares the whole texture.

    python -m bridge.remake_locate <game.nup> kokiri adult       (connects to 127.0.0.1:6543, writes nothing)

Nothing in the bridge uses it yet.
"""
import argparse
import re
import time
from collections import namedtuple

from . import gdb_remote, remake_pkg

__all__ = ['ALIGNMENT', 'CHUNK', 'Region', 'ScanResult', 'Partial', 'parse_mappings', 'scan_ranges',
           'signature', 'locate', 'is_current']

ALIGNMENT = 0x200            # the .bntx data alignment of every tunic texture, and of every copy seen
CHUNK = 1 << 20              # bytes per `m` packet while scanning: the stub sends any size in one reply
SIGNATURE_SIZE = remake_pkg.SIGNATURE_SIZE
_MIN_VARIETY = 16            # distinct byte values a signature needs: flat blocks match all over memory

Region = namedtuple('Region', 'start end perm state')        # end is one past the last byte
# a signature hit whose bytes are not the whole texture; `same` is the share of 16-byte blocks that match
Partial = namedtuple('Partial', 'name address same')
# copies: {name: [addresses]}; bytes_read counts the scan, confirm_bytes the whole-texture compares
ScanResult = namedtuple('ScanResult', 'copies partials seconds bytes_read confirm_bytes ranges skipped_bytes')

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


def signature(data):
    """(offset, bytes): the first 64-byte piece of `data` varied enough to search for (the start, if none is)."""
    for at in range(0, len(data) - SIGNATURE_SIZE + 1, SIGNATURE_SIZE):
        if len(set(data[at:at + SIGNATURE_SIZE])) >= _MIN_VARIETY:
            return at, data[at:at + SIGNATURE_SIZE]
    return 0, data[:SIGNATURE_SIZE]


def _same(a, b):
    blocks = range(0, len(b), 16)
    return sum(a[i:i + 16] == b[i:i + 16] for i in blocks) / len(blocks)


def _read(gdb, address, size, chunk):
    """The bytes, or None if any of them is not mapped."""
    try:
        return gdb.read_memory(address, size, chunk=chunk)
    except gdb_remote.GdbRemoteError:
        return None


def locate(gdb, textures, ranges=None, chunk=CHUNK, progress=None):
    """Every in-memory copy of each texture.

    textures: {name: Texture or its bytes}. ranges: [(start, end)], default what `get mappings` suggests.
    progress(done_bytes, total_bytes) is called after each chunk. Nothing is written.
    """
    began = time.monotonic()
    if ranges is None:
        ranges = scan_ranges(parse_mappings(gdb.monitor('get mappings')), gdb.info())
    wanted = {}
    for name, t in textures.items():
        data = getattr(t, 'data', t)
        wanted[name] = (data,) + signature(data)
    copies, partials = {n: [] for n in wanted}, []
    bytes_read = confirm_bytes = skipped = done = 0
    total = sum(e - s for s, e in ranges)
    overlap = SIGNATURE_SIZE - 1

    for start, end in ranges:
        tail, at = b'', start
        while at < end:
            size = min(chunk, end - at)
            block = _read(gdb, at, size, chunk)
            if block is not None:
                bytes_read += size
                pieces = [(at - len(tail), tail + block)]
            else:       # unmapped since the mappings were listed: keep what can still be read, page by page
                pieces, run = [], bytearray(tail)
                run_at = at - len(tail)
                for page in range(at, at + size, 0x1000):
                    piece = _read(gdb, page, min(0x1000, at + size - page), chunk)
                    if piece is None:
                        skipped += min(0x1000, at + size - page)
                        pieces.append((run_at, bytes(run)))
                        run, run_at = bytearray(), page + 0x1000
                    else:
                        run += piece
                        bytes_read += len(piece)
                pieces.append((run_at, bytes(run)))
            # carried into the next chunk, unless a hole ends this one
            base, last = pieces[-1]
            tail = last[-overlap:] if base + len(last) == at + size else b''
            for base, buf in pieces:
                for name, (data, offset, sig) in wanted.items():
                    i = buf.find(sig)
                    while i >= 0:
                        address = base + i - offset
                        # a signature lies whole in one buffer at most once: the overlap is one byte short of it
                        if address % ALIGNMENT == 0 and address >= start and address + len(data) <= end:
                            found = _read(gdb, address, len(data), chunk)
                            if found is not None:
                                confirm_bytes += len(found)
                                if found == data:
                                    copies[name].append(address)
                                else:
                                    partials.append(Partial(name, address, _same(found, data)))
                        i = buf.find(sig, i + 1)
            at += size
            done += size
            if progress:
                progress(done, total)
    return ScanResult({n: sorted(a) for n, a in copies.items()}, partials, time.monotonic() - began,
                      bytes_read, confirm_bytes, ranges, skipped)


def is_current(gdb, address, expected):
    """Whether a copy found earlier is still there: one read of its first 64 bytes.

    expected: the texture's bytes as they should be now (the original, or what was last written over it).
    False means scan again: the scene, the age or the tunic changed and the memory holds something else.
    """
    want = getattr(expected, 'data', expected)[:SIGNATURE_SIZE]
    return _read(gdb, address, len(want), len(want)) == want


def main(argv=None):
    p = argparse.ArgumentParser(description='Find the tunic textures in a running OoT Remake (read only).')
    p.add_argument('nup', help="the player's own game package")
    p.add_argument('tunic', choices=('kokiri', 'goron', 'zora'))
    p.add_argument('age', choices=('child', 'adult'))
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--port', type=int, default=6543)
    p.add_argument('--chunk', type=int, default=CHUNK)
    a = p.parse_args(argv)
    textures = remake_pkg.read_tunic_textures(a.nup, a.tunic, a.age)
    with gdb_remote.GdbRemote(a.host, a.port, timeout=30) as gdb:
        r = locate(gdb, textures, chunk=a.chunk)
    for name, addresses in r.copies.items():
        print('%-42s %d %s' % (name, len(addresses), ' '.join('0x%x' % x for x in addresses)))
    for x in r.partials:
        print('partial %-34s 0x%x %.1f%% the same' % (x.name, x.address, x.same * 100))
    print('%d ranges, %.0f MB scanned + %.1f MB compared in %.1f s (%.0f MB not readable)'
          % (len(r.ranges), r.bytes_read / 1e6, r.confirm_bytes / 1e6, r.seconds, r.skipped_bytes / 1e6))


if __name__ == '__main__':
    main()
