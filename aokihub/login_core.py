"""
aokihub login core — the single client state machine.

Both the GUI and the Lua sandbox drive *this* object, so there is exactly one
source of truth for the session. If a script logs in, the GUI sees it; if the
GUI logs out, the script sees it.

State machine
-------------
    DISCONNECTED -> CONNECTED -> AUTHENTICATING -> LOGGED_IN -> IN_WORLD
                       ^                                              |
                       +---------------- (disconnect/reconnect) ------+

Transitions are performed under a lock and every change is emitted as an event
to registered listeners. Lists of listeners are copied before iteration so a
listener that unsubscribes itself mid-dispatch cannot corrupt the loop.

Threading model
---------------
    * Network calls run on a short-lived worker thread per operation, so the
      Tk main loop never blocks.
    * Lua needs a *synchronous* result, so `login(..., wait=True)` blocks the
      caller on a threading.Event with a timeout. That is safe because each
      Lua worker already runs on its own thread.
    * All state reads/writes go through `self._lock`.

Credential storage
------------------
Only a *token* is ever persisted, never a password. The config file lives beside
the app state and is written with 0o600 where the platform honours it.
"""

import json
import os
import threading
import time

import accounts
import auth_proto

# states
DISCONNECTED = "DISCONNECTED"
CONNECTED = "CONNECTED"
AUTHENTICATING = "AUTHENTICATING"
LOGGED_IN = "LOGGED_IN"
IN_WORLD = "IN_WORLD"

ALL_STATES = (DISCONNECTED, CONNECTED, AUTHENTICATING, LOGGED_IN, IN_WORLD)


def default_config_path():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "aokihub", "login_config.json")


class LoginCore:
    """The one client. Owns the transport, the state, and the persisted token."""

    def __init__(self, config_path=None, log=None):
        self.config_path = config_path or default_config_path()
        self._log = log or (lambda level, msg: None)
        self._lock = threading.RLock()
        self._listeners = []
        self._transport = auth_proto.AuthTransport()
        self._host = auth_proto.HOST
        self._port = None
        self._state = DISCONNECTED
        self._username = None
        self._token = None
        self._last_error = None
        self._busy = False
        self._last_op_event = threading.Event()

    # ------------------------------ state --------------------------------
    @property
    def state(self):
        with self._lock:
            return self._state

    @property
    def username(self):
        with self._lock:
            return self._username

    @property
    def token(self):
        with self._lock:
            return self._token

    @property
    def last_error(self):
        with self._lock:
            return self._last_error

    def snapshot(self):
        with self._lock:
            return {"state": self._state, "username": self._username,
                    "last_error": self._last_error,
                    "connected": self._transport.connected}

    # ---------------------------- listeners ------------------------------
    def add_listener(self, fn):
        with self._lock:
            self._listeners.append(fn)

    def remove_listener(self, fn):
        with self._lock:
            if fn in self._listeners:
                self._listeners.remove(fn)

    def _emit(self, event, payload=None):
        with self._lock:
            listeners = list(self._listeners)
        for fn in listeners:
            try:
                fn(event, payload or {})
            except Exception as exc:   # never let a listener kill the core
                self._log("error", "listener error on %s: %s" % (event, exc))

    def _set_state(self, state, **extra):
        with self._lock:
            if state == self._state and not extra:
                return
            self._state = state
            snapshot = {"state": state, "username": self._username}
            snapshot.update(extra)
        self._emit("state", snapshot)
        self._log("info", "state -> %s" % state)

    # ------------------------- config persistence ------------------------
    def load_config(self):
        try:
            with open(self.config_path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def save_config(self, data):
        try:
            os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
            with open(self.config_path, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
            try:
                os.chmod(self.config_path, 0o600)
            except OSError:
                pass
            return True
        except OSError as exc:
            self._log("error", "could not save config: %s" % exc)
            return False

    def remember(self, username, token):
        """Persist a token (never a password) for auto-login."""
        data = self.load_config()
        data["remember"] = True
        data["username"] = username
        data["token"] = token
        return self.save_config(data)

    def forget(self):
        data = self.load_config()
        data.pop("token", None)
        data["remember"] = False
        return self.save_config(data)

    def saved_token(self):
        cfg = self.load_config()
        if cfg.get("remember"):
            return cfg.get("username"), cfg.get("token")
        return None, None

    # ---------------------------- operations -----------------------------
    def _begin(self):
        with self._lock:
            if self._busy:
                return False
            self._busy = True
            self._last_op_event.clear()
            return True

    def _end(self, code, message, **extra):
        with self._lock:
            self._busy = False
            self._last_error = None if code == accounts.E_OK else message
            self._last_op_event.set()
        return code, message
    def _run_async(self, fn, callback=None):
        """Run `fn` on a worker thread; post its result to callback.

        Any exception is converted to a result *and* forces the busy flag clear,
        so a bug in an operation can never leave the core permanently busy.
        """
        def runner():
            try:
                result = fn()
            except Exception as exc:
                self._end(accounts.E_BAD_TOKEN, str(exc))
                result = (accounts.E_BAD_TOKEN, str(exc))
            if callback is not None:
                try:
                    callback(result)
                except Exception as exc:
                    self._log("error", "callback error: %s" % exc)
        threading.Thread(target=runner, daemon=True).start()

    def _wait_for(self, work, timeout, label):
        """Run `work` on a thread and block for its (code, message) result."""
        box = {}
        done = threading.Event()

        def wrapped():
            try:
                box["r"] = work()
            except Exception as exc:
                self._end(accounts.E_BAD_TOKEN, str(exc))
                box["r"] = (accounts.E_BAD_TOKEN, str(exc))
            finally:
                done.set()

        threading.Thread(target=wrapped, daemon=True).start()
        if not done.wait(timeout):
            self._end(accounts.E_BAD_TOKEN, "%s timed out" % label)
            return accounts.E_BAD_TOKEN, "%s timed out" % label
        return box.get("r", (accounts.E_BAD_TOKEN, "%s failed" % label))

    # ---- connect ---------------------------------------------------------
    def connect(self, port, host=None, wait=True, timeout=5.0):
        host = host or self._host
        if not self._begin():
            return accounts.E_BAD_TOKEN, "busy"

        def work():
            try:
                ok, msg = self._transport.connect(host, port)
            except (OSError, ValueError) as exc:
                return self._end(accounts.E_BAD_TOKEN, "connect failed: %s" % exc)
            if not ok:
                return self._end(accounts.E_BAD_TOKEN, msg)
            self._port = port
            self._set_state(CONNECTED)
            hok, caps = self._transport.hello()
            if not hok:
                return self._end(accounts.E_BAD_TOKEN, "handshake failed: %s" % caps)
            self._emit("connected", {"host": host, "port": port, "caps": caps})
            return self._end(accounts.E_OK, "connected")

        if wait:
            return self._wait_for(work, timeout + 1.0, "connect")
        self._run_async(work)
        return None

    # ---- login / register / guest / token --------------------------------
    def login(self, username, password, wait=False, timeout=10.0):
        return self._auth_op(auth_proto.AUTH_LOGIN, username, password,
                             "login", wait, timeout)

    def register(self, username, password, wait=False, timeout=10.0):
        return self._auth_op(auth_proto.AUTH_REGISTER, username, password,
                             "register", wait, timeout)

    def guest(self, name=None, wait=False, timeout=10.0):
        # name is accepted for API symmetry; the server generates the real one.
        return self._auth_op(auth_proto.AUTH_GUEST, "", "", "guest",
                             wait, timeout)

    def login_with_token(self, token, wait=False, timeout=10.0):
        return self._auth_op(auth_proto.AUTH_TOKEN, "", token, "token",
                             wait, timeout)

    def _auth_op(self, kind, username, secret, label, wait, timeout):
        if not self._begin():
            return accounts.E_BAD_TOKEN, "busy"
        if not self._transport.connected:
            self._end(accounts.E_BAD_TOKEN, "not connected")
            return accounts.E_BAD_TOKEN, "not connected"
        self._set_state(AUTHENTICATING, username=username or None)

        def work():
            try:
                res = self._transport.auth(kind, username, secret)
            except (OSError, ConnectionError) as exc:
                self._set_state(DISCONNECTED)
                return self._end(accounts.E_BAD_TOKEN, "%s failed: %s"
                                 % (label, exc))
            code = res["code"]
            if code != accounts.E_OK:
                self._set_state(CONNECTED)
                self._emit("login_failed", {"reason": res["message"],
                                            "code": code})
                return self._end(code, res["message"])
            with self._lock:
                self._username = res["username"]
                self._token = res["token"]
            self._set_state(LOGGED_IN, username=res["username"])
            self._emit("login_success", {"username": res["username"],
                                         "token": res["token"]})
            return self._end(accounts.E_OK, res.get("message", "ok"))

        if wait:
            return self._wait_for(work, timeout, label)
        self._run_async(work)
        return None

    # ---- world / logout / refresh ----------------------------------------
    def enter_world(self, wait=False, timeout=10.0):
        if not self._begin():
            return accounts.E_BAD_TOKEN, "busy"

        def work():
            try:
                code, info = self._transport.enter_world()
            except (OSError, ConnectionError) as exc:
                return self._end(accounts.E_BAD_TOKEN, "enter_world failed: %s"
                                 % exc)
            if code != accounts.E_OK:
                return self._end(code, "could not enter world")
            self._set_state(IN_WORLD, username=info["username"])
            self._emit("world", info)
            return self._end(accounts.E_OK, info["world"])

        if wait:
            return self._wait_for(work, timeout, "enter_world")
        self._run_async(work)
        return None

    def logout(self, wait=False, timeout=5.0):
        def work():
            try:
                if self._transport.connected:
                    self._transport.logout()
            except (OSError, ConnectionError):
                pass
            with self._lock:
                self._username = None
                self._token = None
            if self._transport.connected:
                self._set_state(CONNECTED)
            else:
                self._set_state(DISCONNECTED)
            self._emit("logout", {})
            return accounts.E_OK, "logged out"

        if wait:
            return self._wait_for(work, timeout, "logout")
        self._run_async(work)
        return None

    def disconnect(self):
        self._transport.close()
        with self._lock:
            self._username = None
            self._token = None
        self._set_state(DISCONNECTED)
        self._emit("disconnect", {})

    def auto_login(self, wait=False, timeout=10.0):
        """Reconnect using a saved token, then enter the world."""
        username, token = self.saved_token()
        if not token:
            return None
        code, msg = self.login_with_token(token, wait=wait, timeout=timeout)
        if wait and code == accounts.E_OK:
            self.enter_world(wait=True, timeout=timeout)
        return code, msg

    def status_line(self):
        snap = self.snapshot()
        who = snap["username"] or "-"
        err = snap["last_error"]
        line = "%s  ·  %s" % (snap["state"], who)
        if err:
            line += "  ·  %s" % err
        return line
