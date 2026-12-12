"""
aokihub mock protocol — a made-up wire protocol for local learning.

NOTHING here talks to Growtopia or any real service. The protocol is invented
for this app so you can practise the parts that actually matter when studying
how game clients are structured:

    transport  -> TCP socket on 127.0.0.1 (loopback only)
    framing    -> 6-byte header: u32 payload length + u16 opcode, little-endian
    auth       -> a per-session token issued by the server after login
    dispatch   -> one handler per opcode

Why loopback only: the point is to understand framing, session state and
dispatch. Connecting to a real game server is not something this project does,
and a client that does is a bot regardless of what it is called.

Layout
------
Header::

    offset  size  field
    ------  ----  -----
    0       4     length  (u32 LE) bytes of payload that follow the header
    4       2     opcode  (u16 LE)
    6       n     payload

Opcodes (requests from client -> server)::

    0x0001  LOGIN      payload: u16 len + utf-8 username, u16 len + password
    0x0002  PING       payload: none
    0x0003  SAY        payload: u16 len + utf-8 message
    0x0004  LIST_WHO   payload: none
    0x0005  BYE        payload: none

Responses (server -> client)::

    0x8001  LOGIN_OK   payload: u16 len + token, u32 world_id
    0x8002  LOGIN_DENY payload: u8 reason code
    0x8003  PONG       payload: u64 server tick (LE)
    0x8004  CHAT_ECHO  payload: u16 len + "<user>: <message>"
    0x8005  WHO        payload: u16 count, then count * (u16 len + name)
    0x8006  ERROR      payload: u8 code, u16 len + message
    0x8007  BYE_OK     payload: none

Max payload is capped so a malformed or hostile length prefix cannot make the
peer allocate arbitrary memory. That limit is the most important line in the
file: every real protocol needs one.
"""

import socket
import struct
import threading
import time

HOST = "127.0.0.1"
# Port 0 asks the OS for a free port; we read it back after bind().
DEFAULT_PORT = 0
MAX_PAYLOAD = 64 * 1024

# --------------------------------------------------------------------------- #
# opcodes
# --------------------------------------------------------------------------- #
OP_LOGIN = 0x0001
OP_PING = 0x0002
OP_SAY = 0x0003
OP_LIST_WHO = 0x0004
OP_BYE = 0x0005

OP_LOGIN_OK = 0x8001
OP_LOGIN_DENY = 0x8002
OP_PONG = 0x8003
OP_CHAT_ECHO = 0x8004
OP_WHO = 0x8005
OP_ERROR = 0x8006
OP_BYE_OK = 0x8007

OPCODE_NAMES = {
    OP_LOGIN: "LOGIN",
    OP_PING: "PING",
    OP_SAY: "SAY",
    OP_LIST_WHO: "LIST_WHO",
    OP_BYE: "BYE",
    OP_LOGIN_OK: "LOGIN_OK",
    OP_LOGIN_DENY: "LOGIN_DENY",
    OP_PONG: "PONG",
    OP_CHAT_ECHO: "CHAT_ECHO",
    OP_WHO: "WHO",
    OP_ERROR: "ERROR",
    OP_BYE_OK: "BYE_OK",
}

DENY_BAD_CREDENTIALS = 1
DENY_ALREADY_LOGGED_IN = 2
DENY_TOO_MANY = 3

ERR_BAD_FRAME = 1
ERR_NOT_LOGGED_IN = 2
ERR_UNKNOWN_OPCODE = 3

HEADER = struct.Struct("<IH")


class ProtocolError(Exception):
    """Raised when a peer sends something that does not fit the protocol."""


# --------------------------------------------------------------------------- #
# framing helpers — shared by client and server
# --------------------------------------------------------------------------- #
def pack_message(opcode, payload=b""):
    """Build one framed message."""
    if len(payload) > MAX_PAYLOAD:
        raise ProtocolError("payload of %d bytes exceeds the %d byte limit"
                            % (len(payload), MAX_PAYLOAD))
    return HEADER.pack(len(payload), opcode) + payload


def recv_exact(sock, count):
    """Read exactly `count` bytes or raise."""
    chunks = []
    remaining = count
    while remaining:
        chunk = sock.recv(min(remaining, 65536))
        if not chunk:
            raise ConnectionError("peer closed the connection")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_message(sock):
    """Read one framed message. Returns (opcode, payload)."""
    header = recv_exact(sock, HEADER.size)
    length, opcode = HEADER.unpack(header)
    if length > MAX_PAYLOAD:
        # Reject before reading: this is the guard against a malicious or
        # corrupt length prefix.
        raise ProtocolError("declared payload of %d bytes exceeds limit" % length)
    payload = recv_exact(sock, length) if length else b""
    return opcode, payload


class Reader:
    """Small bounds-checked reader for payload fields."""

    __slots__ = ("data", "pos")

    def __init__(self, data):
        self.data = data
        self.pos = 0

    def u8(self):
        if self.pos + 1 > len(self.data):
            raise ProtocolError("payload truncated reading u8")
        value = self.data[self.pos]
        self.pos += 1
        return value

    def u16(self):
        if self.pos + 2 > len(self.data):
            raise ProtocolError("payload truncated reading u16")
        value = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return value

    def u32(self):
        if self.pos + 4 > len(self.data):
            raise ProtocolError("payload truncated reading u32")
        value = struct.unpack_from("<I", self.data, self.pos)[0]
        self.pos += 4
        return value

    def u64(self):
        if self.pos + 8 > len(self.data):
            raise ProtocolError("payload truncated reading u64")
        value = struct.unpack_from("<Q", self.data, self.pos)[0]
        self.pos += 8
        return value

    def string(self):
        length = self.u16()
        if self.pos + length > len(self.data):
            raise ProtocolError("payload truncated reading string")
        raw = self.data[self.pos:self.pos + length]
        self.pos += length
        return raw.decode("utf-8", "replace")


def pack_u16(value):
    return struct.pack("<H", len(value.encode("utf-8"))) if isinstance(value, str) \
        else struct.pack("<H", value)


def pack_string(value):
    raw = value.encode("utf-8")
    if len(raw) > 0xFFFF:
        raise ProtocolError("string too long")
    return struct.pack("<H", len(raw)) + raw


# --------------------------------------------------------------------------- #
# server
# --------------------------------------------------------------------------- #
class MockServer:
    """Loopback-only server. Started and stopped by the UI.

    Deliberately simple: one thread for accept, one thread per connection, a
    lock around shared state. Everything is in-memory and vanishes on stop.
    """

    def __init__(self, log=None, ticks_per_second=10):
        self._log = log or (lambda msg: None)
        self.ticks_per_second = ticks_per_second
        self._sock = None
        self._accept_thread = None
        self._running = False
        self._lock = threading.Lock()
        self._clients = {}          # conn -> session dict
        self._users = {"demo": "demo"}   # username -> password
        self._t0 = time.monotonic()
        self._token_counter = 0
        # A stat is a number a learner can watch while poking the server.
        self.stats = {"connections": 0, "logins": 0, "messages": 0,
                      "rejected": 0}

    # ------------------------------ api --------------------------------
    @property
    def running(self):
        return self._running

    @property
    def port(self):
        return self._sock.getsockname()[1] if self._sock else None

    def start(self):
        if self._running:
            return False, "already running"
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((HOST, DEFAULT_PORT))
        sock.listen(8)
        sock.settimeout(0.5)
        self._sock = sock
        self._running = True
        self._t0 = time.monotonic()
        self._accept_thread = threading.Thread(target=self._accept_loop,
                                               daemon=True)
        self._accept_thread.start()
        self._log("server listening on %s:%d" % (HOST, self.port))
        return True, "listening on %s:%d" % (HOST, self.port)

    def stop(self):
        self._running = False
        with self._lock:
            conns = list(self._clients)
        for conn in conns:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        with self._lock:
            self._clients.clear()
        self._log("server stopped")

    def who(self):
        with self._lock:
            return [s["name"] for s in self._clients.values() if s["logged_in"]]

    # ---------------------------- internals ----------------------------
    def _tick(self):
        return int((time.monotonic() - self._t0) * self.ticks_per_second)

    def _accept_loop(self):
        while self._running:
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lock:
                self.stats["connections"] += 1
                self._clients[conn] = {"addr": addr, "logged_in": False,
                                       "name": None, "token": None}
            self._log("client connected from %s:%d" % addr)
            threading.Thread(target=self._client_loop, args=(conn,),
                             daemon=True).start()

    def _send(self, conn, opcode, payload=b""):
        try:
            conn.sendall(pack_message(opcode, payload))
        except OSError:
            pass

    def _client_loop(self, conn):
        try:
            while self._running:
                try:
                    opcode, payload = read_message(conn)
                except ProtocolError as exc:
                    with self._lock:
                        self.stats["rejected"] += 1
                    self._log("rejected frame: %s" % exc)
                    self._send(conn, OP_ERROR,
                               struct.pack("<B", ERR_BAD_FRAME) + pack_string(str(exc)))
                    break
                with self._lock:
                    self.stats["messages"] += 1
                if not self._dispatch(conn, opcode, payload):
                    break
        except (ConnectionError, OSError):
            pass
        finally:
            with self._lock:
                session = self._clients.pop(conn, None)
            if session and session["logged_in"]:
                self._log("%s disconnected" % session["name"])
            try:
                conn.close()
            except OSError:
                pass

    def _dispatch(self, conn, opcode, payload):
        """Return False to close the connection."""
        name = OPCODE_NAMES.get(opcode, "0x%04X" % opcode)
        self._log("recv %s (%d bytes)" % (name, len(payload)))
        with self._lock:
            session = self._clients.get(conn)
        if session is None:
            return False

        if opcode == OP_LOGIN:
            return self._op_login(conn, session, payload)
        if opcode == OP_BYE:
            self._send(conn, OP_BYE_OK)
            return False

        # Every other opcode requires an authenticated session.
        if not session["logged_in"]:
            self._send(conn, OP_ERROR,
                       struct.pack("<B", ERR_NOT_LOGGED_IN)
                       + pack_string("log in first"))
            return True

        if opcode == OP_PING:
            self._send(conn, OP_PONG, struct.pack("<Q", self._tick()))
        elif opcode == OP_SAY:
            try:
                msg = Reader(payload).string()
            except ProtocolError as exc:
                self._send(conn, OP_ERROR,
                           struct.pack("<B", ERR_BAD_FRAME) + pack_string(str(exc)))
                return True
            self._log("%s says: %s" % (session["name"], msg))
            self._send(conn, OP_CHAT_ECHO,
                       pack_string("%s: %s" % (session["name"], msg)))
        elif opcode == OP_LIST_WHO:
            users = [s["name"] for s in self._clients.values() if s["logged_in"]]
            body = struct.pack("<H", len(users))
            for u in users:
                body += pack_string(u)
            self._send(conn, OP_WHO, body)
        else:
            self._send(conn, OP_ERROR,
                       struct.pack("<B", ERR_UNKNOWN_OPCODE)
                       + pack_string("unknown opcode 0x%04X" % opcode))
        return True

    def _op_login(self, conn, session, payload):
        if session["logged_in"]:
            self._send(conn, OP_LOGIN_DENY,
                       struct.pack("<B", DENY_ALREADY_LOGGED_IN))
            return True
        try:
            reader = Reader(payload)
            username = reader.string()
            password = reader.string()
        except ProtocolError as exc:
            self._send(conn, OP_ERROR,
                       struct.pack("<B", ERR_BAD_FRAME) + pack_string(str(exc)))
            return True

        if self._users.get(username) != password:
            with self._lock:
                self.stats["rejected"] += 1
            self._log("login denied for %r" % username)
            self._send(conn, OP_LOGIN_DENY,
                       struct.pack("<B", DENY_BAD_CREDENTIALS))
            return True

        with self._lock:
            self._token_counter += 1
            token = "tok-%04d" % self._token_counter
            session.update(logged_in=True, name=username, token=token)
            self.stats["logins"] += 1
        self._log("login OK: %s (%s)" % (username, token))
        self._send(conn, OP_LOGIN_OK,
                   pack_string(token) + struct.pack("<I", 1))
        return True


# --------------------------------------------------------------------------- #
# client
# --------------------------------------------------------------------------- #
class MockClient:
    """Blocking client with per-call timeouts.

    The UI calls these from a worker thread and posts results back to Tk, so
    nothing here touches Tk directly.
    """

    def __init__(self, timeout=3.0):
        self.timeout = timeout
        self._sock = None
        self.logged_in = False
        self.name = None
        self.token = None

    @property
    def connected(self):
        return self._sock is not None

    def connect(self, host=HOST, port=DEFAULT_PORT):
        if self._sock is not None:
            return False, "already connected"
        sock = socket.create_connection((host, port), timeout=self.timeout)
        sock.settimeout(self.timeout)
        self._sock = sock
        return True, "connected to %s:%d" % (host, port)

    def close(self):
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self.logged_in = False

    def _request(self, opcode, payload=b""):
        self._sock.sendall(pack_message(opcode, payload))
        return read_message(self._sock)

    def login(self, username, password):
        opcode, payload = self._request(
            OP_LOGIN, pack_string(username) + pack_string(password))
        if opcode == OP_LOGIN_OK:
            reader = Reader(payload)
            self.token = reader.string()
            reader.u32()  # world id
            self.logged_in = True
            self.name = username
            return True, "logged in as %s (%s)" % (username, self.token)
        if opcode == OP_LOGIN_DENY:
            reason = {"%d" % DENY_BAD_CREDENTIALS: "bad credentials",
                      "%d" % DENY_ALREADY_LOGGED_IN: "already logged in"}
            code = Reader(payload).u8() if payload else 0
            return False, "denied: %s" % reason.get(str(code), "code %d" % code)
        return False, "unexpected response 0x%04X" % opcode

    def ping(self):
        opcode, payload = self._request(OP_PING)
        if opcode == OP_ERROR:
            return False, decode_error(payload)
        if opcode != OP_PONG:
            return False, "unexpected response 0x%04X" % opcode
        return True, Reader(payload).u64()

    def say(self, message):
        opcode, payload = self._request(OP_SAY, pack_string(message))
        if opcode == OP_CHAT_ECHO:
            return True, Reader(payload).string()
        if opcode == OP_ERROR:
            return False, decode_error(payload)
        return False, "unexpected response 0x%04X" % opcode

    def who(self):
        opcode, payload = self._request(OP_LIST_WHO)
        if opcode == OP_ERROR:
            return False, decode_error(payload)
        if opcode != OP_WHO:
            return False, "unexpected response 0x%04X" % opcode
        reader = Reader(payload)
        count = reader.u16()
        return True, [reader.string() for _ in range(count)]

    def bye(self):
        try:
            self._sock.sendall(pack_message(OP_BYE))
        except OSError:
            pass
        self.logged_in = False


def decode_error(payload):
    """Turn an ERROR payload into a short human-readable string."""
    try:
        reader = Reader(payload)
        code = reader.u8()
        return "error %d: %s" % (code, reader.string())
    except ProtocolError:
        return "malformed error response"
