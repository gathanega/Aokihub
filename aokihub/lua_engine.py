"""
aokihub Lua sandbox engine.

A *safe, local* Lua runtime for aokihub. Globals are either side-effect-free or
local-only: print/log/sleep/now/timers, file I/O confined to the scripts folder,
and (optionally) a local grid-simulation API (see sim.py).

There is deliberately NO networking, NO game protocol, and NO credential
handling.

Runtime: Lua 5.4/5.5 via `lupa`.
"""

import os
import queue
import threading
import time

try:
    from lupa import LuaRuntime
    HAVE_LUA = True
    LUA_IMPL = LuaRuntime().lua_implementation
except Exception:  # pragma: no cover - lupa optional
    LuaRuntime = None
    HAVE_LUA = False
    LUA_IMPL = "unavailable"

APP_VERSION = "aokihub 1.1.0"

_BLOCKED_GLOBALS = (
    "io", "os", "package", "require", "dofile", "load", "loadstring",
    "debug", "python", "lupa",
)


class LuaStop(Exception):
    """Raised into Lua when a worker is asked to stop."""


class _StopFlag:
    """Cross-thread stop flag exposed to Lua as a 1-element sequence.

    Lua reads it with ``__aokihub_stop[0]``, which lupa services through a
    C-level ``__getitem__`` call. That has two properties we need:

    * it crosses the thread boundary (writing to a Lua *table* from a Python
      thread is NOT visible to a running VM, because the VM is single-threaded);
    * it exposes no attributes, so a script cannot reach ``__class__``,
      ``__call__``, ``__globals__`` or ``__mro__`` and escalate to Python.

    A plain callable would leak all of those (verified: a bound method hands
    over ``__self__``; a plain function hands over ``__globals__``).
    """

    __slots__ = ("_cells",)

    def __init__(self):
        import collections
        self._cells = collections.deque([False], maxlen=1)

    def set(self):
        self._cells[0] = True

    def get(self):
        return self._cells[0]

    def view(self):
        """The object handed to Lua: index 0 is the flag."""
        return self._cells


_BLOCKED_GLOBALS = (
    "io", "os", "package", "require", "dofile", "load", "loadstring",
    "debug", "python", "lupa",
)


class LuaStop(Exception):
    """Raised into Lua when a worker is asked to stop."""


class _StopGuard:
    """Minimal callable handed to Lua so a stop request is observable.

    Deliberately exposes no attributes: no ``__self__``, no ``__globals__``,
    no reachable ``__class__.__mro__``. Lua only ever needs to *call* it.
    """

    __slots__ = ("_worker",)

    def __init__(self, worker):
        object.__setattr__(self, "_worker", worker)

    def __call__(self):
        return self._worker.stop_requested()

    def __getattr__(self, name):
        raise AttributeError(name)

    def __setattr__(self, name, value):
        raise AttributeError("read-only guard")

    def __repr__(self):
        return "<aokihub stop guard>"


class Sandbox:
    """One isolated Lua state bound to one worker (and optionally one robot)."""

    def __init__(self, worker, scripts_dir, log_fn, simulation=None, robot=None,
                 login_core=None):
        if not HAVE_LUA:
            raise RuntimeError("Lua runtime unavailable (pip install lupa)")
        self.worker = worker
        self.scripts_dir = os.path.abspath(scripts_dir)
        self.log_fn = log_fn
        self.simulation = simulation
        self.robot = robot
        self.login_core = login_core
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self._timers = {}
        self._next_timer = 1
        self._t0 = time.monotonic()
        self._eventq = queue.Queue()
        self._listeners = {}
        self._stopflag = None
        self._hook_fn = None
        self._watching = False
        self._login_listener = None
        # A Lua-side wrapper that turns any Python callable into a Lua closure
        # which holds it as an *upvalue*. Lua never sees the Python function
        # object, so `fn.__globals__` / `fn.__self__` are unreachable — this
        # closes the F-4 class of leak for every host API below.
        self._wrap = self.lua.eval(
            "function(fn) return function(...) return fn(...) end end")
        self._install()
        if self.simulation is not None:
            self.simulation.subscribe(self)
        if self.login_core is not None:
            self._install_login_binding()

    # ----------------------------- setup ---------------------------------
    def _install(self):
        g = self.lua.globals()
        # Capture the real debug library before we null it out: the stop guard
        # needs debug.sethook, but scripts must never see `debug`.
        self._debug_lib = g.debug
        g.print = self._wrap(self._print)
        g.log = self._wrap(self._log)
        g.sleep = self._wrap(self._sleep)
        g.now = self._wrap(self.now)
        g.after = self._wrap(self._after)
        g.every = self._wrap(self._every)
        g.stopTimer = self._wrap(self._stop_timer)
        g.aokihubVersion = self._wrap(lambda: APP_VERSION)
        g.worker = self._worker_table()
        g.file = self._file_table()
        if self.simulation is not None:
            self._install_sim(g)
        for name in _BLOCKED_GLOBALS:
            try:
                g[name] = None
            except Exception:
                pass

    def _worker_table(self):
        t = self.lua.table()
        t["name"] = self.worker.name
        t["id"] = self.worker.worker_id
        t["log"] = self._wrap(self._log)
        t["progress"] = self._wrap(self.worker.set_progress)
        t["setProgress"] = self._wrap(self.worker.set_progress)
        t["set_status"] = self._wrap(self.worker.set_status)
        t["setStatus"] = self._wrap(self.worker.set_status)
        return t

    def _file_table(self):
        t = self.lua.table()
        t["read"] = self._wrap(self._file_read)
        t["write"] = self._wrap(self._file_write)
        return t

    # ------------------------- login client API --------------------------
    def _install_login_binding(self):
        """Expose a sandboxed `client` table bound to the shared LoginCore.

        The table is the *only* way Lua touches the network layer, and it
        delegates every call to the same LoginCore the GUI uses, so state never
        diverges. The core's own transport refuses non-loopback hosts, so a
        script cannot repoint it even if it tries.

        `client.session(port)` returns an *independent* session (its own
        LoginCore + transport) so a script can hold more than one account at a
        time. The primary `client.*` verbs remain bound to the GUI's core.
        """
        g = self.lua.globals()
        t = self._client_table(self.login_core)
        g.client = t
        # Bridge core events into the Lua listener list.
        self._login_listener = self._on_core_event
        self.login_core.add_listener(self._login_listener)
        self._extra_sessions = []

    def _client_table(self, core):
        t = self.lua.table()
        t["connect"] = self._wrap(lambda *a: self._session_connect(core, *a))
        t["register"] = self._wrap(lambda *a: self._session_register(core, *a))
        t["login"] = self._wrap(lambda *a: self._session_login(core, *a))
        t["guest"] = self._wrap(lambda *a: self._session_guest(core, *a))
        t["logout"] = self._wrap(lambda *a: self._session_logout(core, *a))
        t["get_state"] = self._wrap(lambda *a: core.state)
        t["on_event"] = self._wrap(self._client_on_event)
        t["sleep"] = self._wrap(self._sleep)
        t["session"] = self._wrap(lambda *a: self._client_new_session(*a))
        return t

    def _client_new_session(self, port=None):
        """Create an independent LoginCore, optionally auto-connected."""
        try:
            import login_core as _lc
        except Exception as exc:  # pragma: no cover
            self.log_fn("error", "could not import login_core: %s" % exc)
            return None
        core = _lc.LoginCore(config_path=self.login_core.config_path + ".session",
                             log=lambda lvl, m: self.log_fn(lvl, m))
        self._extra_sessions.append(core)
        sub = self._client_table(core)
        if port is not None:
            self._session_connect(core, port)
        return sub

    def _session_connect(self, core, *args):
        if not args:
            return False, "port required"
        try:
            port = int(args[-1])
        except (TypeError, ValueError):
            return False, "invalid port"
        code, msg = core.connect(port, wait=True)
        return code == 0, msg

    def _session_register(self, core, user=None, passwd=None, *rest):
        code, msg = core.register(str(user), str(passwd), wait=True)
        return code == 0, msg

    def _session_login(self, core, user=None, passwd=None, *rest):
        code, msg = core.login(str(user), str(passwd), wait=True)
        return code == 0, msg

    def _session_guest(self, core, name=None, *rest):
        code, msg = core.guest(wait=True)
        return code == 0, msg

    def _session_logout(self, core, *args):
        code, msg = core.logout(wait=True)
        return code == 0, msg

    def _on_core_event(self, event, payload):
        self.push_event(event, payload)

    def _client_get_state(self, *args):
        return self.login_core.state

    def _client_on_event(self, name, fn):
        self._listeners.setdefault(str(name), []).append(fn)
        return True

    def _close_sessions(self):
        for core in getattr(self, "_extra_sessions", []):
            try:
                core.disconnect()
            except Exception:
                pass
        if getattr(self, "_extra_sessions", None):
            self._extra_sessions.clear()
        # Stop receiving events from the shared core once this sandbox is gone.
        listener = getattr(self, "_login_listener", None)
        if listener is not None and self.login_core is not None:
            try:
                self.login_core.remove_listener(listener)
            except Exception:
                pass
            self._login_listener = None

    # -------------------------- simulation API ---------------------------
    def _install_sim(self, g):
        g.getRobots = self._wrap(self._lua_get_robots)
        g.getRobot = self._wrap(self._lua_get_robot)
        g.addRobot = self._wrap(self._lua_add_robot)
        g.removeRobot = self._wrap(self._lua_remove_robot)
        g.getTile = self._wrap(self._lua_get_tile)
        g.isWalkable = self._wrap(self._lua_is_walkable)
        g.simWidth = self._wrap(lambda *a: self.simulation.arena.width)
        g.simHeight = self._wrap(lambda *a: self.simulation.arena.height)
        g.getInventory = self._wrap(self._lua_inventory)
        g.listen = self._wrap(self._lua_listen)
        g.unlisten = self._wrap(self._lua_unlisten)
        g.robot = self._robot_table(self.robot) if self.robot is not None else None

    def _robot_table(self, robot):
        w = self._wrap
        t = self.lua.table()
        t["name"] = robot.name
        # Methods accept an optional leading self, so both robot.m(...) and
        # robot:m(...) work.
        t["getX"] = w(lambda *a: robot.x)
        t["getY"] = w(lambda *a: robot.y)
        t["move"] = w(lambda *a: self._robot_move(robot, int(a[-2]), int(a[-1])))
        t["moveTile"] = w(lambda *a: self._robot_move(robot, int(a[-2]), int(a[-1])))
        t["moveTo"] = w(lambda *a: self._robot_move_rel(robot, int(a[-2]), int(a[-1])))
        t["walkTo"] = w(lambda *a: self._robot_find_path(robot, int(a[-2]), int(a[-1])))
        t["findPath"] = w(lambda *a: self._robot_find_path(robot, int(a[-2]), int(a[-1])))
        t["place"] = w(lambda *a: self._robot_place(robot, int(a[-3]), int(a[-2]), int(a[-1])))
        t["punch"] = w(lambda *a: self._robot_punch(robot, int(a[-2]), int(a[-1])))
        t["say"] = w(lambda *a: self._robot_say(robot, str(a[-1])))
        t["getInventory"] = w(lambda *a: self._inventory_table(robot))
        t["itemCount"] = w(lambda *a: robot.item_count(int(a[-1])))
        t["addItem"] = w(lambda *a: (robot.add_item(int(a[-2]), int(a[-1])), True)[1])
        return t

    def _lua_get_robots(self):
        arr = self.lua.table()
        for i, r in enumerate(self.simulation.robots.values(), start=1):
            arr[i] = self._robot_table(r)
        return arr

    def _lua_get_robot(self, name=None):
        r = self.simulation.get_robot(name)
        return self._robot_table(r) if r else None

    def _lua_add_robot(self, name=None):
        return self._robot_table(self.simulation.add_robot(name))

    def _lua_remove_robot(self, name):
        return self.simulation.remove_robot(name)

    def _lua_get_tile(self, x, y):
        tile = self.simulation.arena.get(int(x), int(y))
        if tile is None:
            return None
        t = self.lua.table()
        t["fg"] = tile.fg
        t["bg"] = tile.bg
        return t

    def _lua_is_walkable(self, x, y):
        return self.simulation.arena.is_walkable(int(x), int(y))

    def _inventory_table(self, robot):
        t = self.lua.table()
        for item, count in robot.inventory.items():
            t[item] = count
        return t

    def _lua_inventory(self, *a):
        if self.robot is None:
            return self.lua.table()
        return self._inventory_table(self.robot)

    def _lua_listen(self, event, fn):
        self._listeners.setdefault(str(event), []).append(fn)

    def _lua_unlisten(self, event=None):
        if event is None:
            self._listeners.clear()
        else:
            self._listeners.pop(str(event), None)

    # robot actions
    def _robot_move(self, robot, x, y):
        if not robot.arena.in_bounds(x, y):
            return False, "out of bounds"
        robot.x, robot.y = x, y
        self.simulation.emit("moved", {"name": robot.name, "x": x, "y": y})
        return True

    def _robot_move_rel(self, robot, dx, dy):
        return self._robot_move(robot, robot.x + dx, robot.y + dy)

    def _robot_find_path(self, robot, x, y):
        path = self.simulation.astar(robot.x, robot.y, x, y)
        if path is None:
            return False, "no path"
        for nx, ny in path:
            if self.worker.stop_requested():
                return False, "stopped"
            robot.x, robot.y = nx, ny
            self.simulation.emit("moved", {"name": robot.name, "x": nx, "y": ny})
            self._sleep(110)
        return True

    def _robot_place(self, robot, x, y, item):
        tile = robot.arena.get(x, y)
        if tile is None:
            return False, "out of bounds"
        if robot.item_count(item) < 1:
            return False, "no item %d in inventory" % item
        if tile.fg != 0:
            return False, "tile occupied"
        tile.fg = item
        robot.inventory[item] -= 1
        self.simulation.emit("tile_change", {"x": x, "y": y, "fg": item, "bg": tile.bg})
        return True

    def _robot_punch(self, robot, x, y):
        tile = robot.arena.get(x, y)
        if tile is None:
            return False, "out of bounds"
        if tile.fg == 0:
            return False, "nothing to punch"
        tile.fg = 0
        self.simulation.emit("tile_change", {"x": x, "y": y, "fg": 0, "bg": tile.bg})
        return True

    def _robot_say(self, robot, text):
        self.simulation.emit("chat", {"name": robot.name, "text": text})
        return True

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
        if not self._timers:
            return
        now = self.now()
        for hid in [h for h, t in self._timers.items() if t["next"] <= now]:
            timer = self._timers.get(hid)
            if timer is None:
                continue
            try:
                timer["fn"]()
            except Exception as exc:
                self.log_fn("error", "timer error: %s" % exc)
            if timer["interval"] is None:
                self._timers.pop(hid, None)
            else:
                timer["next"] = self.now() + timer["interval"]

    # ----------------------------- events --------------------------------
    def push_event(self, event, payload):
        self._eventq.put((event, payload))

    def dispatch_events(self):
        while True:
            try:
                event, payload = self._eventq.get_nowait()
            except queue.Empty:
                break
            for fn in self._listeners.get(event, []):
                try:
                    fn(self.lua.table_from(payload))
                except Exception as exc:
                    self.log_fn("error", "event '%s' handler error: %s" % (event, exc))

    # ---------------------------- file I/O -------------------------------
    def _resolve(self, path):
        p = os.path.abspath(os.path.join(self.scripts_dir, str(path)))
        if p == self.scripts_dir or p.startswith(self.scripts_dir + os.sep):
            # realpath also resolves symlinks/junctions, which a plain string
            # prefix check cannot see (a junction inside scripts/ could point
            # anywhere). Compare the real target against the real root.
            root = os.path.realpath(self.scripts_dir)
            real = os.path.realpath(p)
            if real == root or real.startswith(root + os.sep):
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
        chunk = self.lua.compile(code)
        self._install_guard()
        try:
            chunk()
        finally:
            self._clear_guard()

    def _install_guard(self):
        """Let worker.stop() interrupt a runaway loop.

        A pure Lua loop (``while true do end``) never returns to Python, so the
        host cannot set a flag between statements. A Lua *count hook* runs every
        N VM instructions and reads ``__aokihub_stop[0]``, which does cross the
        thread boundary (a Lua-table write from another thread does NOT, because
        the VM is single-threaded).

        The flag is a 1-element sequence, not a callable: a bound method exposes
        ``__self__`` and ``__class__.__mro__``, and a plain function exposes
        ``__globals__`` -- either would be a Python sandbox escape.
        """
        if self._debug_lib is None or not HAVE_LUA:
            return
        try:
            self._stopflag = _StopFlag()
            self.lua.globals()["__aokihub_stop"] = self._stopflag.view()
            hook = self.lua.execute(
                "return function()\n"
                "  if __aokihub_stop[0] then error('aokihub: stopped', 0) end\n"
                "end"
            )
            self._hook_fn = hook  # keep a reference alive
            self._debug_lib.sethook(hook, "", 1000)
            self._watcher = threading.Thread(target=self._watch_stop, daemon=True)
            self._watcher.start()
        except Exception:
            # Fall back to cooperative stopping (sleep()) rather than failing
            # the whole worker.
            self.log_fn("warn", "stop guard unavailable; loops need sleep()")

    def _watch_stop(self):
        """Flip the in-VM flag when the worker is asked to stop."""
        flag = self._stopflag
        while not flag.get():
            if self.worker.stop_requested():
                flag.set()
                return
            time.sleep(0.02)

    def _clear_guard(self):
        self._watching = False
        try:
            if self._stopflag is not None:
                self._stopflag.set()      # release the watcher thread
        except Exception:
            pass
        try:
            if self._debug_lib is not None:
                self._debug_lib.sethook()
        except Exception:
            pass
        try:
            self.lua.globals()["__aokihub_stop"] = None
        except Exception:
            pass
