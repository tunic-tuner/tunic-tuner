"""A small GDB remote-protocol client for Lichii's GDB stub (see docs/Lichii.md).

Used by bridge/lichii.py and bridge/remake_locate.py. It connects, negotiates no-ack mode when the stub
offers it, resumes the game (connecting pauses it), and reads/writes guest memory with `m` / `M`.
"""
import re
import socket

__all__ = ['GdbError', 'GdbTimeout', 'GdbProtocolError', 'GdbRemoteError', 'GdbRemote',
           'GAME_MODULE', 'parse_info', 'module_base', 'escape', 'unescape', 'checksum', 'frame']


class GdbError(Exception):
    """Anything that went wrong talking to the stub."""


class GdbTimeout(GdbError):
    """The stub did not answer in time."""


class GdbProtocolError(GdbError):
    """The stub sent something that is not valid GDB remote protocol, or closed the connection."""


class GdbRemoteError(GdbError):
    """The stub answered with an error packet (`Exx`), e.g. an unmapped address."""
    def __init__(self, code, what=''):
        super().__init__('stub error E%s%s' % (code, ' on ' + what if what else ''))
        self.code = code


_ESCAPED = b'}#$*'


def checksum(data):
    return sum(data) & 0xFF


def escape(payload):
    out = bytearray()
    for b in payload:
        if b in _ESCAPED:
            out += b'}' + bytes([b ^ 0x20])
        else:
            out.append(b)
    return bytes(out)


def unescape(data):
    """Undo `}` escapes and `*` run-length encoding."""
    if b'}' not in data and b'*' not in data: return bytes(data)   # hex replies: megabytes with nothing to undo
    out = bytearray(); i = 0
    while i < len(data):
        b = data[i]
        if b == 0x7D:  # }
            if i + 1 >= len(data): raise GdbProtocolError('dangling escape in packet')
            out.append(data[i + 1] ^ 0x20); i += 2
        elif b == 0x2A:  # *
            if i + 1 >= len(data) or not out: raise GdbProtocolError('bad run-length in packet')
            out += bytes([out[-1]]) * (data[i + 1] - 29); i += 2
        else:
            out.append(b); i += 1
    return bytes(out)


def frame(payload):
    """`$escaped#cc`; the checksum covers the escaped bytes."""
    body = escape(payload)
    return b'$' + body + b'#%02x' % checksum(body)


_STOP = re.compile(rb'^[TSWX][0-9a-fA-F]{2}')
_MODULE = re.compile(r'^\s*(0x[0-9a-fA-F]+)\s*-\s*(0x[0-9a-fA-F]+)\s+(\S.*?)\s*$')
_RANGE = re.compile(r'^\s*(Alias|Heap|Aslr|Stack):\s*(0x[0-9a-fA-F]+)\s*-\s*(0x[0-9a-fA-F]+)')


# The Remake's own code module. The real game does not call it `main`: `get info` lists nnrtld, Owl.nss,
# movie and nnSdk. Named explicitly rather than guessed as "the one that isn't an SDK module", so an
# unknown module can never be picked by mistake: if the name is missing, the lookup fails and says what is there.
GAME_MODULE = 'Owl.nss'


def parse_info(text):
    """Parse `qRcmd get info`: {'modules': {name: (start, end)}, 'regions': {'Heap': (start, end), ...}}."""
    modules, regions, in_modules = {}, {}, False
    for line in text.splitlines():
        if line.strip() == 'Modules:':
            in_modules = True; continue
        m = _RANGE.match(line)
        if m:
            regions[m.group(1)] = (int(m.group(2), 16), int(m.group(3), 16)); continue
        m = _MODULE.match(line) if in_modules else None
        if m:
            modules[m.group(3)] = (int(m.group(1), 16), int(m.group(2), 16))
    return {'modules': modules, 'regions': regions}


def module_base(text, name=GAME_MODULE):
    """Load address of a module in `get info` output; GdbError if it isn't listed (game not loaded yet)."""
    mods = parse_info(text)['modules']
    if name not in mods:
        raise GdbError('module %r not in get info output (have: %s)' % (name, ', '.join(mods) or 'none'))
    return mods[name][0]


class GdbRemote:
    """Client for one stub connection.

    stop_for_write: interrupt (0x03) before each write and continue after it, for a stub that needs the
    game stopped. Off by default: Lichii's `m`/`M` handlers work while the game runs.
    """
    def __init__(self, host='127.0.0.1', port=6543, timeout=5.0, no_ack=True, stop_for_write=False,
                 resume=True, chunk=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.want_no_ack, self.stop_for_write, self.resume_on_connect = no_ack, stop_for_write, resume
        self.chunk = chunk          # bytes per m/M packet; None: derived from the stub's PacketSize
        self.packet_size = 0x4000
        self.no_ack = False
        self.running = False
        self.stops = []             # stop replies seen while waiting for something else
        self.sock = None
        self.buf = bytearray()

    # connection -------------------------------------------------------------------------------
    def connect(self):
        if self.sock: return self
        try:
            self.sock = socket.create_connection((self.host, self.port), self.timeout)
        except socket.timeout as e:
            raise GdbTimeout('connecting to %s:%s timed out' % (self.host, self.port)) from e
        except OSError as e:
            raise GdbError('cannot connect to %s:%s: %s' % (self.host, self.port, e)) from e
        self.sock.settimeout(self.timeout)
        self.buf = bytearray(); self.no_ack = False; self.running = False
        try:
            features = self._request(b'qSupported:multiprocess+;swbreak+;hwbreak+;vContSupported+')
            m = re.search(rb'PacketSize=([0-9a-fA-F]+)', features)
            if m: self.packet_size = int(m.group(1), 16)
            if self.want_no_ack and b'QStartNoAckMode+' in features:
                if self._request(b'QStartNoAckMode') == b'OK': self.no_ack = True
            if self.resume_on_connect: self.resume()
        except Exception:
            self.close(); raise
        return self

    def close(self):
        s, self.sock = self.sock, None
        if s:
            try: s.close()
            except OSError: pass

    def __enter__(self): return self.connect()
    def __exit__(self, *exc): self.close()

    # low level --------------------------------------------------------------------------------
    def _send_raw(self, data):
        if not self.sock: raise GdbError('not connected')
        try: self.sock.sendall(data)
        except socket.timeout as e: raise GdbTimeout('send timed out') from e
        except OSError as e: raise GdbProtocolError('connection lost: %s' % e) from e

    def _fill(self):
        try: d = self.sock.recv(65536)
        except socket.timeout as e: raise GdbTimeout('no answer from the stub in %gs' % self.timeout) from e
        except OSError as e: raise GdbProtocolError('connection lost: %s' % e) from e
        if not d: raise GdbProtocolError('the stub closed the connection')
        self.buf += d      # a bytearray: long replies arrive in many pieces

    def _item(self):
        """Next thing from the wire: ('ack', True/False) or ('pkt', payload). Bad checksums are nacked."""
        while True:
            while not self.buf: self._fill()
            c = bytes(self.buf[:1])
            if c in (b'+', b'-'):
                self.buf = self.buf[1:]; return ('ack', c == b'+')
            if c != b'$':               # stray byte (e.g. a 0x03 echo): drop it
                self.buf = self.buf[1:]; continue
            seen = 1
            while True:
                end = self.buf.find(b'#', seen)
                if end >= 0 and len(self.buf) >= end + 3: break
                seen = len(self.buf) if end < 0 else end    # don't rescan a long reply on every recv
                self._fill()
            body, cs = bytes(self.buf[1:end]), bytes(self.buf[end + 1:end + 3])
            del self.buf[:end + 3]
            try: ok = int(cs, 16) == checksum(body)
            except ValueError: ok = False
            if not ok:
                if not self.no_ack: self._send_raw(b'-')
                continue
            if not self.no_ack: self._send_raw(b'+')
            return ('pkt', unescape(body))

    def _next_packet(self):
        while True:
            kind, v = self._item()
            if kind == 'pkt': return v     # stray acks are ignored

    def _send(self, payload, tries=3):
        data = frame(payload)
        for _ in range(tries):
            self._send_raw(data)
            if self.no_ack: return
            while True:
                kind, v = self._item_or_queue()
                if kind == 'ack': break
            if v: return
        raise GdbProtocolError('the stub kept rejecting %r' % payload[:20])

    def _item_or_queue(self):
        kind, v = self._item()
        if kind == 'pkt':
            if _STOP.match(v): self.stops.append(v)
            return self._item_or_queue()
        return kind, v

    def _reply(self):
        """Next reply packet, skipping stop notifications (kept in self.stops)."""
        while True:
            p = self._next_packet()
            if _STOP.match(p):
                self.stops.append(p); self.running = False
                continue
            return p

    def _request(self, payload):
        self._send(payload)
        return self._reply()

    # run control ------------------------------------------------------------------------------
    def resume(self):
        """`c`: the stub sends nothing back until the game stops again."""
        self._send(b'c'); self.running = True

    def interrupt(self):
        """Send 0x03 and wait for the stop reply."""
        self.stops.clear()
        self._send_raw(b'\x03')
        while not self.stops:
            p = self._next_packet()
            if _STOP.match(p): self.stops.append(p)
        self.running = False
        return self.stops[-1]

    # memory -----------------------------------------------------------------------------------
    def _chunk(self):
        return self.chunk or max(16, min(2048, (self.packet_size - 64) // 2))

    def read_memory(self, addr, n, chunk=None):
        """`chunk` overrides the bytes per `m` packet: Lichii does not limit them (see remake_locate.py)."""
        out = bytearray()
        while len(out) < n:
            size = min(chunk or self._chunk(), n - len(out))
            a = addr + len(out)
            r = self._request(b'm%x,%x' % (a, size))
            if r[:1] == b'E' and len(r) == 3: raise GdbRemoteError(r[1:].decode(), 'read 0x%x' % a)
            try: part = bytes.fromhex(r.decode('ascii'))
            except (ValueError, UnicodeDecodeError) as e: raise GdbProtocolError('bad read reply %r' % r[:20]) from e
            if len(part) != size: raise GdbProtocolError('asked for %d bytes at 0x%x, got %d' % (size, a, len(part)))
            out += part
        return bytes(out)

    def read_many(self, addresses, size, window=256):
        """Many small reads of `size` bytes, `window` requests in flight at once: yields the bytes of each
        address in turn, or None where it is not mapped. Without no-ack mode they go one at a time."""
        addresses = list(addresses)
        if not self.no_ack: window = 1
        for i in range(0, len(addresses), window):
            batch = addresses[i:i + window]
            if self.no_ack:
                self._send_raw(b''.join(frame(b'm%x,%x' % (a, size)) for a in batch))
            else:
                self._send(b'm%x,%x' % (batch[0], size))
            out = []    # all replies are taken off the wire before the caller may send anything else
            for a in batch:
                r = self._reply()
                if r[:1] == b'E' and len(r) == 3: out.append(None); continue
                try: part = bytes.fromhex(r.decode('ascii'))
                except (ValueError, UnicodeDecodeError) as e: raise GdbProtocolError('bad read reply %r' % r[:20]) from e
                if len(part) != size: raise GdbProtocolError('asked for %d bytes at 0x%x, got %d' % (size, a, len(part)))
                out.append(part)
            yield from out

    def write_memory(self, addr, data):
        data = bytes(data)
        stopped = self.stop_for_write and self.running
        if stopped: self.interrupt()
        try:
            for i in range(0, len(data), self._chunk()):
                part = data[i:i + self._chunk()]; a = addr + i
                r = self._request(b'M%x,%x:%s' % (a, len(part), part.hex().encode()))
                if r != b'OK': raise GdbRemoteError(r[1:].decode(errors='replace') if r[:1] == b'E' else '??', 'write 0x%x' % a)
        finally:
            if stopped: self.resume()

    # monitor ----------------------------------------------------------------------------------
    def monitor(self, cmd):
        """`qRcmd`: run a monitor command (hex-encoded on the wire) and return its output as text.

        Lichii answers with one hex packet; stubs that stream `O<hex>` packets ended by `OK` work too.
        """
        self._send(b'qRcmd,' + cmd.encode().hex().encode())
        out = b''
        while True:
            p = self._reply()
            if p == b'OK': break
            if p[:1] == b'E' and len(p) == 3: raise GdbRemoteError(p[1:].decode(), 'monitor %r' % cmd)
            streamed = p[:1] == b'O'
            try: out += bytes.fromhex((p[1:] if streamed else p).decode('ascii'))
            except (ValueError, UnicodeDecodeError) as e: raise GdbProtocolError('bad monitor reply %r' % p[:20]) from e
            if not streamed: break
        return out.decode('utf-8', 'replace')

    def info(self):
        return parse_info(self.monitor('get info'))

    def main_base(self, name=GAME_MODULE):
        """Load address of the game's main module; pass `name` for another build or game."""
        return module_base(self.monitor('get info'), name)
