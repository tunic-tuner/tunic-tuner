"""python3 -m unittest tools.test_gdb_remote: the GDB client against a fake Lichii stub (no emulator needed)."""
import socket
import threading
import unittest

from bridge import gdb_remote as g

# Real `get info` output from Lichii build-457 running the Remake (TP-142 live check).
INFO = (
    'Process:     0x51 (Application)\n'
    'Program Id:  0x0400486024dec000\n'
    'Layout:\n'
    '  Alias: 0x1106c00000 - 0x2106bfffff\n'
    '  Heap:  0x2106c00000 - 0x2506bfffff\n'
    '  Aslr:  0x0008000000 - 0x7fffffffff\n'
    '  Stack: 0x1086c00000 - 0x1106bfffff\n'
    'Modules:\n'
    '  0x0080b5e000 - 0x0080b6dfff nnrtld\n'
    '  0x0080b7e000 - 0x008584dfff Owl.nss\n'
    '  0x0085a1e000 - 0x0085aedfff movie\n'
    '  0x0085afe000 - 0x00869adfff nnSdk\n')


class FakeStub(threading.Thread):
    """Speaks Lichii's stub: memory from a bytearray, paused until `c`, no unescaping of what it receives."""
    def __init__(self, base=0x1000, size=0x4000, offer_no_ack=True, ack_nack_first=False):
        super().__init__(daemon=True)
        self.srv = socket.socket(); self.srv.bind(('127.0.0.1', 0)); self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.base, self.mem = base, bytearray(size)
        self.offer_no_ack, self.no_ack = offer_no_ack, False
        self.nack_first, self.nacked = ack_nack_first, False
        self.log = []          # every packet payload received (raw, escaped form as sent)
        self.running = False   # False until the client sends `c`
        self.interrupts = 0
        self.bad_checksums = 0
        self.send_stop_before_reply = False
        self.sock = None

    def reply(self, payload):
        body = g.escape(payload)
        self.sock.sendall(b'$' + body + b'#%02x' % g.checksum(body))

    def run(self):
        self.sock, _ = self.srv.accept(); buf = b''
        try:
            while True:
                d = self.sock.recv(65536)
                if not d: return
                buf += d
                while buf:
                    c = buf[:1]
                    if c in b'+-': buf = buf[1:]; continue
                    if c == b'\x03':
                        buf = buf[1:]; self.interrupts += 1; self.running = False
                        if not self.no_ack: self.sock.sendall(b'+')
                        self.reply(b'T05thread:1;'); continue
                    end = buf.find(b'#')
                    if end < 0 or len(buf) < end + 3: break
                    body, cs = buf[1:end], buf[end + 1:end + 3]; buf = buf[end + 3:]
                    if int(cs, 16) != g.checksum(body):
                        self.bad_checksums += 1
                        if not self.no_ack: self.sock.sendall(b'-')
                        continue
                    if self.nack_first and not self.nacked and not self.no_ack:
                        self.nacked = True; self.sock.sendall(b'-'); continue
                    if not self.no_ack: self.sock.sendall(b'+')
                    self.log.append(body); self.handle(body)
        except OSError:
            pass

    def handle(self, body):
        if self.send_stop_before_reply and body[:1] == b'm':
            self.reply(b'T05thread:1;')
        p = g.unescape(body)   # the real stub doesn't; the tests only send hex so it makes no difference
        if p.startswith(b'qSupported'):
            self.reply(b'PacketSize=4000;vContSupported+' + (b';QStartNoAckMode+' if self.offer_no_ack else b''))
        elif p == b'QStartNoAckMode':
            self.no_ack = True; self.reply(b'OK')
        elif p == b'c':
            self.running = True
        elif p[:1] == b'm':
            a, n = (int(x, 16) for x in p[1:].split(b','))
            o = a - self.base
            self.reply(bytes(self.mem[o:o + n]).hex().encode() if 0 <= o and o + n <= len(self.mem) else b'E14')
        elif p[:1] == b'M':
            head, data = p[1:].split(b':')
            a, n = (int(x, 16) for x in head.split(b','))
            o, raw = a - self.base, bytes.fromhex(data.decode())
            if len(raw) == n and 0 <= o and o + n <= len(self.mem):
                self.mem[o:o + n] = raw; self.reply(b'OK')
            else:
                self.reply(b'E14')
        elif p.startswith(b'qRcmd,'):
            cmd = bytes.fromhex(p[6:].decode())
            out = INFO if cmd in (b'info', b'get info') else 'Commands: fastmem, info, mappings, handles\n'
            self.reply(out.encode().hex().encode())
        else:
            self.reply(b'')

    def close(self):
        for s in (self.sock, self.srv):
            if s:
                try: s.close()
                except OSError: pass


class Base(unittest.TestCase):
    def start(self, **kw):
        self.stub = FakeStub(**kw); self.stub.start()
        self.addCleanup(self.stub.close)
        return self.stub

    def client(self, **kw):
        c = g.GdbRemote('127.0.0.1', self.stub.port, timeout=2, **kw)
        self.addCleanup(c.close)
        return c


class Framing(unittest.TestCase):
    def test_checksum_and_frame(self):
        self.assertEqual(g.frame(b'OK'), b'$OK#9a')
        self.assertEqual(g.frame(b'm0,4'), b'$m0,4#%02x' % (sum(b'm0,4') & 255))

    def test_escapes_round_trip(self):
        raw = b'a}b#c$d*e'
        esc = g.escape(raw)
        self.assertEqual(esc, b'a}]b}\x03c}\x04d}\x0ae')
        self.assertEqual(g.unescape(esc), raw)
        # the checksum is over the escaped bytes
        self.assertEqual(g.frame(raw), b'$' + esc + b'#%02x' % (sum(esc) & 255))

    def test_run_length(self):
        self.assertEqual(g.unescape(b'0* '), b'0000')    # ' ' = 32 -> 3 repeats

    def test_dangling_escape(self):
        with self.assertRaises(g.GdbProtocolError): g.unescape(b'ab}')


class InfoParse(unittest.TestCase):
    def test_main_base(self):
        self.assertEqual(g.module_base(INFO), 0x80b7e000)
        self.assertEqual(g.module_base(INFO, 'nnSdk'), 0x85afe000)

    def test_regions_and_modules(self):
        i = g.parse_info(INFO)
        self.assertEqual(i['regions']['Heap'], (0x2106c00000, 0x2506bfffff))
        self.assertEqual(list(i['modules']), ['nnrtld', 'Owl.nss', 'movie', 'nnSdk'])
        start, end = i['modules']['Owl.nss']
        self.assertEqual((start, end - start + 1), (0x80b7e000, 0x4cd0000))

    def test_missing_main(self):
        with self.assertRaises(g.GdbError): g.module_base('Modules:\n')

    def test_no_guess_when_the_game_module_is_absent(self):
        with self.assertRaisesRegex(g.GdbError, 'nnrtld, movie, nnSdk'):
            g.module_base(''.join(l for l in INFO.splitlines(True) if 'Owl.nss' not in l))


class Client(Base):
    def test_resumes_on_connect_and_negotiates_no_ack(self):
        s = self.start(); c = self.client().connect()
        c.read_memory(0x1000, 1)   # a round trip, so `c` was processed first
        self.assertTrue(s.running)
        self.assertTrue(c.no_ack and s.no_ack)
        self.assertEqual(s.log[:3], [b'qSupported:multiprocess+;swbreak+;hwbreak+;vContSupported+', b'QStartNoAckMode', b'c'])

    def test_no_resume_option(self):
        s = self.start(); c = self.client(resume=False).connect(); c.read_memory(0x1000, 1)
        self.assertFalse(s.running)

    def test_acks_when_stub_has_no_no_ack(self):
        s = self.start(offer_no_ack=False); c = self.client().connect()
        s.mem[0:3] = b'abc'
        self.assertFalse(c.no_ack)
        self.assertEqual(c.read_memory(0x1000, 3), b'abc')

    def test_resend_after_nack(self):
        s = self.start(offer_no_ack=False, ack_nack_first=True); c = self.client().connect()
        s.mem[0:2] = b'hi'
        self.assertEqual(c.read_memory(0x1000, 2), b'hi')
        self.assertEqual(s.log.count(b'm1000,2'), 1)   # the nacked copy is never handled, the resend is

    def test_read_write(self):
        s = self.start(); c = self.client().connect()
        c.write_memory(0x1010, b'\x01\x02\x03\x04')
        self.assertEqual(bytes(s.mem[0x10:0x14]), b'\x01\x02\x03\x04')
        self.assertEqual(c.read_memory(0x1010, 4), b'\x01\x02\x03\x04')
        self.assertEqual(s.bad_checksums, 0)

    def test_chunked_write_and_read(self):
        s = self.start(); c = self.client(chunk=16).connect()
        data = bytes(range(256)) * 2 + b'xyz'    # 515 bytes
        c.write_memory(0x1100, data)
        self.assertEqual(bytes(s.mem[0x100:0x100 + len(data)]), data)
        writes = [p for p in s.log if p[:1] == b'M']
        self.assertEqual(len(writes), -(-len(data) // 16))
        self.assertTrue(all(len(p.split(b':')[1]) <= 32 for p in writes))
        self.assertEqual(c.read_memory(0x1100, len(data)), data)
        self.assertEqual(len([p for p in s.log if p[:1] == b'm']), -(-len(data) // 16))

    def test_default_chunk_follows_packet_size(self):
        s = self.start(); c = self.client().connect()
        self.assertEqual(c.packet_size, 0x4000)
        c.write_memory(0x1000, bytes(5000))
        self.assertEqual(len([p for p in s.log if p[:1] == b'M']), 3)   # 2048-byte chunks

    def test_special_bytes_in_memory_survive(self):
        s = self.start(); c = self.client().connect()
        data = b'}#$*' * 4 + b'$#00#'
        c.write_memory(0x1000, data)
        self.assertEqual(bytes(s.mem[:len(data)]), data)
        self.assertEqual(c.read_memory(0x1000, len(data)), data)

    def test_error_packet(self):
        self.start(); c = self.client().connect()
        with self.assertRaises(g.GdbRemoteError) as e: c.read_memory(0xdead0000, 4)
        self.assertEqual(e.exception.code, '14')
        with self.assertRaises(g.GdbRemoteError): c.write_memory(0xdead0000, b'x')

    def test_monitor_and_main_base(self):
        self.start(); c = self.client().connect()
        self.assertEqual(c.monitor('get info'), INFO)
        self.assertEqual(c.main_base(), 0x80b7e000)
        self.assertEqual(c.main_base('movie'), 0x85a1e000)
        self.assertIn('Commands', c.monitor('nonsense'))

    def test_monitor_streamed_o_packets(self):
        s = self.start()
        def handle(body, orig=s.handle):
            if body.startswith(b'qRcmd,'):
                s.reply(b'O' + b'hello '.hex().encode()); s.reply(b'O' + b'world'.hex().encode()); s.reply(b'OK')
            else: orig(body)
        s.handle = handle
        self.assertEqual(self.client().connect().monitor('x'), 'hello world')

    def test_stop_reply_before_answer_is_skipped(self):
        s = self.start(); c = self.client().connect()
        s.mem[0:2] = b'ok'; s.send_stop_before_reply = True
        self.assertEqual(c.read_memory(0x1000, 2), b'ok')
        self.assertEqual(c.stops, [b'T05thread:1;'])

    def test_stop_for_write_interrupts_and_continues(self):
        s = self.start(); c = self.client(stop_for_write=True).connect()
        c.write_memory(0x1000, b'\xff')
        self.assertEqual(s.interrupts, 1)
        self.assertEqual(s.mem[0], 0xff)
        c.read_memory(0x1000, 1)
        self.assertTrue(s.running)                       # continued afterwards
        self.assertEqual([p for p in s.log if p == b'c'], [b'c', b'c'])

    def test_default_write_does_not_interrupt(self):
        s = self.start(); c = self.client().connect(); c.write_memory(0x1000, b'\x01'); c.read_memory(0x1000, 1)
        self.assertEqual(s.interrupts, 0)

    def test_timeout(self):
        srv = socket.socket(); srv.bind(('127.0.0.1', 0)); srv.listen(1); self.addCleanup(srv.close)
        c = g.GdbRemote('127.0.0.1', srv.getsockname()[1], timeout=0.2)
        with self.assertRaises(g.GdbTimeout): c.connect()
        self.assertIsNone(c.sock)

    def test_refused(self):
        srv = socket.socket(); srv.bind(('127.0.0.1', 0)); port = srv.getsockname()[1]; srv.close()
        with self.assertRaises(g.GdbError): g.GdbRemote('127.0.0.1', port, timeout=0.5).connect()

    def test_closed_by_stub(self):
        s = self.start(); c = self.client().connect(); s.close()
        with self.assertRaises(g.GdbError): c.read_memory(0x1000, 1)

    def test_close_is_clean_and_repeatable(self):
        self.start(); c = self.client().connect(); c.close(); c.close()
        with self.assertRaises(g.GdbError): c.read_memory(0x1000, 1)

    def test_context_manager(self):
        self.start()
        with g.GdbRemote('127.0.0.1', self.stub.port, timeout=2) as c:
            self.assertTrue(c.no_ack)
        self.assertIsNone(c.sock)


if __name__ == '__main__':
    unittest.main()
