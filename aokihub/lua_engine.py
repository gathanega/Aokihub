"""
aokihub Lua sandbox engine.

A *safe, local* Lua runtime for aokihub. It exposes a small set of
side-effect-free or local-only globals (print/log/sleep/now/timers/file I/O
confined to the scripts folder). There is deliberately NO networking, NO game
bindings, and NO credential handling.

Runtime: Lua 5.4/5.5 via `lupa`.
"""

import os
import time

try:
    from lupa import LuaRuntime
    HAVE_LUA = True
    LUA_IMPL = LuaRuntime().lua_implementation
except Exception:  # pragma: no cover - lupa optional
    LuaRuntime = None
    HAVE_LUA = False
    LUA_IMPL = "unavailable"

APP_VERSION = "aokihub 1.0.0"

# Globals removed for sandboxing
_BLOCKED_GLOBALS = (
    "io", "os", "package", "require", "dofile", "load", "loadstring",
    "debug", "python", "lupa",
)


class LuaStop(Exception):
    """Raised into Lua when a worker is asked to stop."""


class Sandbox:
    """One isolated Lua state bound to one worker."""

    def __init__(self, worker, scripts_dir, log_fn):
        if not HAVE_LUA:
            raise RuntimeError("Lua runtime unavailable (pip install lupa)")
        self.worker = worker
        self.scripts_dir = os.path.abspath(scripts_dir)
        self.log_fn = log_fn
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self._timers = {}
        self._next_timer = 1
        self._t0 = time.monotonic()
        self._install()

    # ----------------------------- setup ---------------------------------
    def _install(self):
        g = self.lua.globals()
        g.print = self._print
        g.log = self._log
        g.sleep = self._sleep
        g.now = self.now
        g.after = self._after
        g.every = self._every
        g.stopTimer = self._stop_timer
        g.aokihubVersion = lambda: APP_VERSION
        g.worker = self._worker_table()
        g.file = self._file_table()

        for name in _BLOCKED_GLOBALS:
            try:
                g[name] = None
            except Exception:
                pass

    def _worker_table(self):
        t = self.lua.table()
        t["name"] = self.worker.name
        t["id"] = self.worker.worker_id
        t["log"] = self._log
        t["progress"] = self.worker.set_progress
        t["setStatus"] = self.worker.set_status
        return t

    def _file_table(self):
        t = self.lua.table()
        t["read"] = self._file_read
        t["write"] = self._file_write
        return t

    # ---------------------------- helpers --------------------------------
    def now(self):
        return int((time.monotonic() - self._t0) * 1000)

    def _print(self, *args):
        self.log_fn("info", "\t".join(str(a) for a in args))

    def _log(self, level, message):
        self.log_fn(str(level), str(message))

    def _sleep(self, ms):
        end = time.monotonic() + max(0.0, float(ms)) / 1000.0
        while time.monotonic() < end:
            if self.worker.stop_requested():
                raise LuaStop("worker stopped")
            time.sleep(min(0.05, max(0.0, end - time.monotonic())))

    # ----------------------------- timers --------------------------------
    def _after(self, ms, fn):
        hid = self._next_timer
        self._next_timer += 1
        self._timers[hid] = {"fn": fn, "interval": None, "next": self.now() + int(ms)}
        return hid

    def _every(self, ms, fn):
        hid = self._next_timer
        self._next_timer += 1
        self._timers[hid] = {"fn": fn, "interval": max(1, int(ms)), "next": self.now() + max(1, int(ms))}
        return hid

    def _stop_timer(self, hid):
        try:
            self._timers.pop(int(hid), None)
        except Exception:
            pass

    def tick_timers(self):
        """Fire due timers. Must run on the worker thread (never inside a Lua call)."""
        if not self._timers:
            return
        now = self.now()
        for hid in [h for h, t in self._timers.items() if t["next"] <= now]:
            timer = self._timers.get(hid)
            if timer is None:
                continue
            try:
                timer["fn"]()
            except Exception as exc:  # keep the worker alive on timer errors
                self.log_fn("error", "timer error: %s" % exc)
            if timer["interval"] is None:
                self._timers.pop(hid, None)
            else:
                timer["next"] = self.now() + timer["interval"]

    # ---------------------------- file I/O -------------------------------
    def _resolve(self, path):
        p = os.path.abspath(os.path.join(self.scripts_dir, str(path)))
        if p == self.scripts_dir or p.startswith(self.scripts_dir + os.sep):
            return p
        return None

    def _file_read(self, path):
        p = self._resolve(path)
        if p is None:
            return None, "path escapes the scripts folder"
        try:
            with open(p, "r", encoding="utf-8") as fh:
                return fh.read()
        except Exception as exc:
            return None, str(exc)

    def _file_write(self, path, content):
        p = self._resolve(path)
        if p is None:
            return False, "path escapes the scripts folder"
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("" if content is None else str(content))
            return True
        except Exception as exc:
            return False, str(exc)

    # ----------------------------- run -----------------------------------
    def run(self, code):
        """Compile and execute the script body on the calling thread."""
        chunk = self.lua.compile(code)
        chunk()
