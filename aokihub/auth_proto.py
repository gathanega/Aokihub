"""
aokihub mock auth protocol — an ORIGINAL handshake, loopback only.

This is not any game's protocol. It is invented for the lab so you can practise
a realistic session handshake, end to end, against a server you own on
127.0.0.1. There are no real addresses, no real wire format, and no code path
that can reach anything but the local machine.

Framing
-------
Reuses the mock_proto framing exactly:

    u32 length (LE) | u16 opcode (LE) | payload

so the framer, the length cap, and the bounded Reader are all shared and
already fuzzed.

Handshake order (the part the spec calls out)
---------------------------------------------
    client                              server
      | ---- HELLO (proto version) -------> |
      | <--- HELLO_OK (version, caps) ----- |   version check
      | ---- AUTH_REQUEST ----------------> |   login / register / guest / token
      | <--- AUTH_RESULT (code, payload) -- |   auth result
      | ---- ENTER_WORLD ----------------> |
      | <--- WORLD_ENTERED (name, state) -- |   enter lobby/world

Every response carries a status byte (an accounts.E_* code) plus a message, so
the client can map failures without guessing.

Loopback only
-------------
The server binds 127.0.0.1 and the client refuses any other host. That refusal
is enforced in code, not just by convention, so a script cannot point it at a
real service even by accident.
"""

import socket
import struct
import threading
import time

import accounts
import mock_proto as mp

PROTO_VERSION = 1
HOST = "127.0.0.1"

# --------------------------------------------------------------------------- #
# opcodes (new range, so they never collide with mock_proto's simple set)
# --------------------------------------------------------------------------- #
OP_HELLO = 0x0100
OP_HELLO_OK = 0x0101
OP_AUTH_REQUEST = 0x0102
OP_AUTH_RESULT = 0x0103
OP_ENTER_WORLD = 0x0104
OP_WORLD_ENTERED = 0x0105
OP_EVENT = 0x0106
OP_LOGOUT = 0x0107
OP_LOGOUT_OK = 0x0108
OP_REFRESH = 0x0109
OP_REFRESH_OK = 0x010A
OP_PING = 0x0110
OP_PONG = 0x0111

OPCODE_NAMES = {
    OP_HELLO: "HELLO",
    OP_HELLO_OK: "HELLO_OK",
    OP_AUTH_REQUEST: "AUTH_REQUEST",
    OP_AUTH_RESULT: "AUTH_RESULT",
    OP_ENTER_WORLD: "ENTER_WORLD",
    OP_WORLD_ENTERED: "WORLD_ENTERED",
    OP_EVENT: "EVENT",
    OP_LOGOUT: "LOGOUT",
    OP_LOGOUT_OK: "LOGOUT_OK",
    OP_REFRESH: "REFRESH",
    OP_REFRESH_OK: "REFRESH_OK",
    OP_PING: "PING",
    OP_PONG: "PONG",
}

# auth request kinds
AUTH_LOGIN = "login"
AUTH_REGISTER = "register"
AUTH_GUEST = "guest"
AUTH_TOKEN = "token"

HEADER = mp.HEADER
MAX_PAYLOAD = mp.MAX_PAYLOAD


# --------------------------------------------------------------------------- #
# payload helpers
# --------------------------------------------------------------------------- #
def _pack_str(value):
    return mp.pack_string(value)


def _pack_auth_request(kind, username="", secret=""):
    return _pack_str(kind) + _pack_str(username) + _pack_str(secret)


def _unpack_auth_request(payload):
    r = mp.Reader(payload)
    return r.string(), r.string(), r.string()


def _pack_auth_result(code, username="", token="", expires_at=0, message=""):
    # code: u16, then username, token, expires_at (f64), message
    return (struct.pack("<H", code)
            + _pack_str(username) + _pack_str(token)
            + struct.pack("<d", float(expires_at)) + _pack_str(message))


def _unpack_auth_result(payload):
    r = mp.Reader(payload)
    code = r.u16()
    username = r.string()
    token = r.string()
    expires_at = struct.unpack_from("<d", payload, r.pos)[0]
    r.pos += 8
    message = r.string()
    return {"code": code, "username": username, "token": token,
            "expires_at": expires_at, "message": message}


# --------------------------------------------------------------------------- #
# server
# --------------------------------------------------------------------------- #
class AuthServer:
    """Loopback auth server. One thread per connection, shared AccountStore."""

    def __init__(self, store=None, log=None):
        self.store = store or accounts.AccountStore()
        self._log = log or (lambda msg: None)
        self._sock = None
        self._running = False
        self._lock = threading.Lock()
        self._sessions = {}     # conn -> session dict
        self.stats = {"connections": 0, "logins": 0, "errors": 0}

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
        sock.bind((HOST, 0))          # 127.0.0.1 only, OS-assigned port
        sock.listen(8)
        sock.settimeout(0.5)
        self._sock = sock
        self._running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        self._log("auth server listening on %s:%d" % (HOST, self.port))
        return True, "listening on %s:%d" % (HOST, self.port)

    def stop(self):
        self._running = False
        with self._lock:
            conns = list(self._sessions)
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
            self._sessions.clear()
        self._log("auth server stopped")

    # ---- internals --------------------------------------------------------
    def _send(self, conn, opcode, payload=b""):
        try:
            conn.sendall(mp.pack_message(opcode, payload))
        except OSError:
            pass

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
                self._sessions[conn] = {"addr": addr, "version_ok": False,
                                        "username": None, "token": None,
                                        "state": "CONNECTED"}
            self._log("client connected %s:%d" % addr)
            threading.Thread(target=self._client_loop, args=(conn,),
                             daemon=True).start()

    def _client_loop(self, conn):
        try:
            while self._running:
                try:
                    opcode, payload = mp.read_message(conn)
                except mp.ProtocolError as exc:
                    self._log("bad frame: %s" % exc)
                    break
                if not self._dispatch(conn, opcode, payload):
                    break
        except (ConnectionError, OSError):
            pass
        finally:
            with self._lock:
                sess = self._sessions.pop(conn, None)
            if sess and sess.get("username"):
                self._log("%s disconnected" % sess["username"])
            try:
                conn.close()
            except OSError:
                pass

    def _dispatch(self, conn, opcode, payload):
        with self._lock:
            sess = self._sessions.get(conn)
        if sess is None:
            return False
        name = OPCODE_NAMES.get(opcode, "0x%04X" % opcode)
        self._log("recv %s (%d bytes)" % (name, len(payload)))

        if opcode == OP_HELLO:
            r = mp.Reader(payload)
            try:
                client_version = r.u16()
            except mp.ProtocolError:
                client_version = -1
            if client_version != PROTO_VERSION:
                self._log("version mismatch: client=%s" % client_version)
                self._send(conn, OP_HELLO_OK,
                           struct.pack("<H", 0) + _pack_str(
                               "protocol version %d required" % PROTO_VERSION))
                return False
            sess["version_ok"] = True
            self._send(conn, OP_HELLO_OK,
                       struct.pack("<H", PROTO_VERSION)
                       + _pack_str("register,login,guest,token"))
            return True

        if not sess["version_ok"]:
            self._send(conn, OP_AUTH_RESULT,
                       _pack_auth_result(accounts.E_BAD_TOKEN, message=
                                         "send HELLO first"))
            return False

        if opcode == OP_AUTH_REQUEST:
            return self._handle_auth(conn, sess, payload)

        if opcode == OP_ENTER_WORLD:
            if not sess["username"]:
                self._send(conn, OP_WORLD_ENTERED,
                           struct.pack("<H", accounts.E_NOT_LOGGED_IN)
                           + _pack_str("") + _pack_str(""))
                return True
            sess["state"] = "IN_WORLD"
            self._send(conn, OP_WORLD_ENTERED,
                       struct.pack("<H", accounts.E_OK)
                       + _pack_str(sess["username"]) + _pack_str("lobby"))
            return True

        if opcode == OP_LOGOUT:
            if sess["token"]:
                self.store.revoke(sess["token"])
            sess.update(username=None, token=None, state="CONNECTED")
            self._send(conn, OP_LOGOUT_OK,
                       struct.pack("<H", accounts.E_OK))
            return True

        if opcode == OP_REFRESH:
            if not sess["token"]:
                self._send(conn, OP_REFRESH_OK,
                           struct.pack("<H", accounts.E_NOT_LOGGED_IN))
                return True
            code, expires = self.store.refresh(sess["token"])
            self._send(conn, OP_REFRESH_OK,
                       struct.pack("<H", code)
                       + struct.pack("<d", float(expires or 0)))
            return True

        if opcode == OP_PING:
            self._send(conn, OP_PONG, struct.pack("<Q",
                                                  int(time.monotonic() * 1000)))
            return True

        self._send(conn, OP_AUTH_RESULT,
                   _pack_auth_result(accounts.E_BAD_TOKEN,
                                     message="unknown opcode %s" % name))
        return True

    def _handle_auth(self, conn, sess, payload):
        try:
            kind, username, secret = _unpack_auth_request(payload)
        except mp.ProtocolError as exc:
            self._send(conn, OP_AUTH_RESULT,
                       _pack_auth_result(accounts.E_BAD_TOKEN,
                                         message=str(exc)))
            return True

        if kind == AUTH_REGISTER:
            code, msg = self.store.register(username, secret)
            self._send(conn, OP_AUTH_RESULT,
                       _pack_auth_result(code, username=username, message=msg))
            return True

        if kind == AUTH_GUEST:
            code, info = self.store.guest()
            if code == accounts.E_OK:
                sess.update(username=info["username"], token=info["token"],
                            state="AUTHENTICATING")
                self._send(conn, OP_AUTH_RESULT,
                           _pack_auth_result(accounts.E_OK,
                                             username=info["username"],
                                             token=info["token"],
                                             message="guest session"))
            else:
                self._send(conn, OP_AUTH_RESULT,
                           _pack_auth_result(code, message=info))
            return True

        if kind == AUTH_LOGIN:
            code, info = self.store.login(username, secret)
            if code == accounts.E_OK:
                sess.update(username=info["username"],
                            token=info["token"], state="LOGGED_IN")
                with self._lock:
                    self.stats["logins"] += 1
                self._send(conn, OP_AUTH_RESULT,
                           _pack_auth_result(accounts.E_OK,
                                             username=info["username"],
                                             token=info["token"],
                                             expires_at=info["expires_at"],
                                             message="welcome"))
            else:
                with self._lock:
                    self.stats["errors"] += 1
                self._send(conn, OP_AUTH_RESULT,
                           _pack_auth_result(code, username=username,
                                             message=info))
            return True

        if kind == AUTH_TOKEN:
            code, name = self.store.verify_token(secret)
            if code == accounts.E_OK:
                sess.update(username=name, token=secret, state="LOGGED_IN")
                self._send(conn, OP_AUTH_RESULT,
                           _pack_auth_result(accounts.E_OK, username=name,
                                             token=secret,
                                             message="token accepted"))
            else:
                self._send(conn, OP_AUTH_RESULT,
                           _pack_auth_result(code, message=
                                             accounts.ERROR_NAMES.get(code, "?")))
            return True

        self._send(conn, OP_AUTH_RESULT,
                   _pack_auth_result(accounts.E_BAD_TOKEN,
                                     message="unknown auth kind %r" % kind))
        return True


# --------------------------------------------------------------------------- #
# client transport (used by login_core; not the GUI)
# --------------------------------------------------------------------------- #
class AuthTransport:
    """Blocking transport for the auth protocol. Refuses non-loopback hosts."""

    def __init__(self, timeout=5.0):
        self.timeout = timeout
        self._sock = None

    @property
    def connected(self):
        return self._sock is not None

    def connect(self, host=HOST, port=0):
        if host not in ("127.0.0.1", "localhost"):
            # Hard refusal: this client is *only* ever for the local lab.
            raise ValueError("refusing non-loopback host %r" % host)
        if self._sock is not None:
            return False, "already connected"
        self._sock = socket.create_connection((host, port),
                                              timeout=self.timeout)
        self._sock.settimeout(self.timeout)
        return True, "connected to %s:%d" % (host, port)

    def close(self):
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None

    def _request(self, opcode, payload=b""):
        if self._sock is None:
            raise ConnectionError("not connected")
        self._sock.sendall(mp.pack_message(opcode, payload))
        return mp.read_message(self._sock)

    def hello(self):
        opcode, payload = self._request(OP_HELLO,
                                        struct.pack("<H", PROTO_VERSION))
        if opcode != OP_HELLO_OK:
            return False, "unexpected %s" % OPCODE_NAMES.get(opcode, opcode)
        r = mp.Reader(payload)
        version = r.u16()
        caps = r.string()
        if version != PROTO_VERSION:
            return False, caps
        return True, caps

    def auth(self, kind, username="", secret=""):
        opcode, payload = self._request(
            OP_AUTH_REQUEST, _pack_auth_request(kind, username, secret))
        if opcode != OP_AUTH_RESULT:
            return {"code": accounts.E_BAD_TOKEN, "message": "bad response"}
        return _unpack_auth_result(payload)

    def enter_world(self):
        opcode, payload = self._request(OP_ENTER_WORLD)
        if opcode != OP_WORLD_ENTERED:
            return accounts.E_BAD_TOKEN, "bad response"
        r = mp.Reader(payload)
        code = r.u16()
        name = r.string()
        world = r.string()
        return code, {"username": name, "world": world}

    def logout(self):
        opcode, payload = self._request(OP_LOGOUT)
        if opcode != OP_LOGOUT_OK:
            return False
        return mp.Reader(payload).u16() == accounts.E_OK

    def refresh(self):
        opcode, payload = self._request(OP_REFRESH)
        if opcode != OP_REFRESH_OK:
            return accounts.E_BAD_TOKEN, None
        r = mp.Reader(payload)
        code = r.u16()
        expires = struct.unpack_from("<d", payload, r.pos)[0]
        return code, expires

    def ping(self):
        opcode, payload = self._request(OP_PING)
        if opcode != OP_PONG:
            return False, None
        return True, struct.unpack_from("<Q", payload)[0]
