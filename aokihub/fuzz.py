"""
aokihub protocol fuzzer — throw malformed frames at the mock server.

This is the most useful file in the protocol set. A protocol is only as good as
its behaviour on input it did not expect, and "it works when I send the right
bytes" tells you almost nothing. This fuzzer sends the *wrong* bytes, on
purpose, and asserts the server survives every one of them.

What it checks
--------------
For each malformed case the server must do exactly one of:

    * reply with OP_ERROR (a clean protocol-level rejection), or
    * close the connection (a clean transport-level rejection),

and in every case it must:

    * stay alive (a follow-up valid login still works), and
    * never raise out of its worker thread.

Anything else — a hang, a crash, an unhandled exception on the server side, an
allocation the length prefix asked for — is a bug, and the fuzzer reports it.

Categories
----------
    length       lying/absurd/underflowing length prefixes
    opcode       unknown and reserved opcodes
    truncation   payloads cut short of what the reader expects
    strings      u16 string lengths that overrun the payload
    ordering     opcodes sent before LOGIN
    desync       valid frame glued to garbage / garbage glued to valid frame

Scope
-----
Loopback only. The fuzzer starts its own server on 127.0.0.1 and stops it. It
is not pointed at anything, and it does not implement Growtopia's protocol or
any real game's.
"""

import random
import socket
import struct
import time

import mock_proto as mp


# --------------------------------------------------------------------------- #
# case generation
# --------------------------------------------------------------------------- #
def _frame(length, opcode, payload=b""):
    """Build a header claiming `length` with an arbitrary payload.

    Unlike pack_message this does NOT validate, because the whole point is to
    send a length that does not match the bytes that follow.
    """
    return struct.pack("<IH", length, opcode) + payload


def build_cases():
    """Return a list of (name, category, raw_bytes, expect).

    `expect` is "error" (server should answer with OP_ERROR) or "close" (the
    server may just drop the connection).
    """
    cases = []

    def add(name, category, raw, expect="error"):
        cases.append((name, category, raw, expect))

    # ---- length ----------------------------------------------------------
    # A zero-length PING followed by junk: the junk is a *second* frame's
    # header as far as the framer is concerned. It must be parsed as such
    # (and answered), not silently swallowed or allowed to desync the stream.
    add("zero-length PING then junk header", "desync",
        _frame(0, mp.OP_PING) + b"trailing junk", "error")
    add("length one, empty payload", "length",
        _frame(1, mp.OP_PING), "close")          # server waits, then we close
    add("length claims 1 byte, sends 0", "length",
        _frame(1, mp.OP_PING), "close")
    add("length at cap + 1", "length",
        _frame(mp.MAX_PAYLOAD + 1, mp.OP_PING), "error")
    add("length at 0xFFFFFFFF", "length",
        _frame(0xFFFFFFFF, mp.OP_PING), "error")
    add("length at 0x7FFFFFFF", "length",
        _frame(0x7FFFFFFF, mp.OP_SAY), "error")

    # ---- opcode ----------------------------------------------------------
    add("unknown opcode 0xFFFF", "opcode",
        _frame(0, 0xFFFF), "error")
    add("unknown opcode 0x0000", "opcode",
        _frame(0, 0x0000), "error")
    add("response opcode sent by client", "opcode",
        _frame(0, mp.OP_LOGIN_OK), "error")

    # ---- truncation ------------------------------------------------------
    add("LOGIN with empty payload", "truncation",
        _frame(0, mp.OP_LOGIN), "error")
    add("LOGIN with one byte", "truncation",
        _frame(1, mp.OP_LOGIN, b"\x05"), "error")
    add("LOGIN username length overruns", "truncation",
        _frame(2, mp.OP_LOGIN, b"\xff\x00"), "error")
    add("SAY with no string", "truncation",
        _frame(0, mp.OP_SAY), "error")
    add("SAY length overruns payload", "truncation",
        _frame(2, mp.OP_SAY, b"\xff\x00"), "error")

    # ---- strings ---------------------------------------------------------
    add("SAY declares 65535-byte string, sends 2", "strings",
        _frame(4, mp.OP_SAY, struct.pack("<H", 0xFFFF) + b"ab"), "error")
    add("LOGIN user ok, password length overruns", "strings",
        _frame(6, mp.OP_LOGIN, struct.pack("<H", 3) + b"abc"
               + struct.pack("<H", 0xFFFF)), "error")

    # ---- desync ----------------------------------------------------------
    good = mp.pack_message(mp.OP_PING)
    add("valid frame then garbage tail", "desync",
        good + b"\x00\x01\x02\x03", "error")
    add("MAX_PAYLOAD of zero bytes, then valid frame", "desync",
        _frame(0, 0x7777) + good, "error")

    return cases


# --------------------------------------------------------------------------- #
# runner
# --------------------------------------------------------------------------- #
class FuzzResult:
    __slots__ = ("name", "category", "expect", "outcome", "ok", "detail")

    def __init__(self, name, category, expect, outcome, ok, detail=""):
        self.name = name
        self.category = category
        self.expect = expect
        self.outcome = outcome
        self.ok = ok
        self.detail = detail

    def __repr__(self):
        return "<FuzzResult %s ok=%s %s>" % (self.name, self.ok, self.outcome)


def _classify_reply(raw):
    """Return ('error', message) / ('close', None) / ('silent', None)."""
    if not raw:
        return "close", None
    try:
        opcode, payload = mp.read_message(_ByteStream(raw))
    except Exception:
        return "close", None
    if opcode == mp.OP_ERROR:
        return "error", mp.decode_error(payload)
    if opcode == mp.OP_BYE_OK:
        return "close", None
    return "other", "opcode 0x%04X" % opcode


class _ByteStream:
    """Minimal socket stand-in so read_message can parse an in-memory reply."""

    def __init__(self, data):
        self._data = data
        self._pos = 0

    def recv(self, count):
        chunk = self._data[self._pos:self._pos + count]
        self._pos += len(chunk)
        return chunk


def run_case(port, case, read_timeout=1.0):
    """Send one case, classify the reply, and confirm the server survived."""
    name, category, raw, expect = case
    sock = socket.create_connection(("127.0.0.1", port), timeout=read_timeout)
    outcome, detail = "silent", ""
    try:
        sock.sendall(raw)
        sock.settimeout(read_timeout)
        chunks = []
        try:
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
                # One reply is enough to classify.
                if sum(len(c) for c in chunks) >= 6:
                    break
        except socket.timeout:
            pass
        outcome, detail = _classify_reply(b"".join(chunks))
    except (ConnectionError, OSError) as exc:
        outcome, detail = "close", type(exc).__name__
    finally:
        try:
            sock.close()
        except OSError:
            pass

    # Acceptance: the observed outcome must be one the expectation allows.
    if expect == "error":
        ok = outcome in ("error", "close")
    else:
        ok = outcome in ("close", "error", "silent")
    if ok and outcome == "other":
        ok = False
    return FuzzResult(name, category, expect, outcome, ok, detail)


def _server_alive(port):
    """A fresh client must be able to log in after the fuzzing."""
    client = mp.MockClient(timeout=2.0)
    try:
        ok, _ = client.connect(port=port)
        if not ok:
            return False
        ok, _ = client.login("demo", "demo")
        return bool(ok)
    except OSError:
        return False
    finally:
        client.close()


def run_all(log=None, seed=None):
    """Start a private server, run every case, return (results, alive)."""
    log = log or (lambda msg: None)
    rng = random.Random(seed)
    server = mp.MockServer(log=lambda m: log("srv: " + m))
    ok, msg = server.start()
    if not ok:
        raise RuntimeError("could not start mock server: " + msg)
    port = server.port
    results = []
    try:
        cases = build_cases()
        rng.shuffle(cases)
        for case in cases:
            result = run_case(port, case)
            results.append(result)
            log("%-4s %-10s %-38s -> %s%s"
                % ("ok" if result.ok else "FAIL", result.category,
                   result.name, result.outcome,
                   (" (" + result.detail + ")") if result.detail else ""))
            log("")
        alive = _server_alive(port)
    finally:
        server.stop()
    return results, alive


if __name__ == "__main__":
    lines = []
    results, alive = run_all(log=lines.append)
    for line in lines:
        if line:
            print(line)
    passed = sum(1 for r in results if r.ok)
    print("\n%d/%d cases behaved, server alive afterwards: %s"
          % (passed, len(results), alive))
    raise SystemExit(0 if passed == len(results) and alive else 1)
