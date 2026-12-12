"""
aokihub worker manager.

Tracks multiple local "workers". Each worker runs one Lua script on its own
thread with its own sandbox, reports status/progress, and streams log lines to
the UI. Optionally, each worker is bound to a robot in a shared local
simulation (see sim.py).

It is a local job host — no game, no network, no credentials.
"""

import queue
import threading
import time

from lua_engine import HAVE_LUA, LuaStop, Sandbox


class Worker:
    def __init__(self, name, scripts_dir, worker_id, simulation=None,
                 login_core=None):
        self.worker_id = worker_id
        self.name = name
        self.scripts_dir = scripts_dir
        self.simulation = simulation
        self.login_core = login_core
        self.status = "idle"           # idle | running | stopped | error
        self.script = ""
        self.progress = 0
        self.started_at = None

        self._logq = queue.Queue()
        self._stop = threading.Event()
        self._thread = None
        self._sandbox = None
        self.one_shot = False

    # ------------------------------ api ---------------------------------
    def log(self, level, message):
        self._logq.put((time.time(), str(level), str(message)))

    def set_status(self, status):
        self.status = str(status)

    def set_progress(self, value):
        try:
            self.progress = max(0, min(100, int(float(value))))
        except Exception:
            pass

    def stop_requested(self):
        return self._stop.is_set()

    def is_running(self):
        return self._thread is not None and self._thread.is_alive()

    def uptime(self):
        if self.started_at is None:
            return 0
        return int(time.time() - self.started_at)

    # ---------------------------- lifecycle ------------------------------
    def start(self, code, script_name):
        if self.is_running():
            return False, "worker is already running"
        self._stop.clear()
        self.script = script_name
        self.progress = 0
        self.status = "running"
        self.started_at = time.time()
        self._thread = threading.Thread(target=self._run, args=(code,), daemon=True)
        self._thread.start()
        return True, "started"

    def stop(self):
        self._stop.set()
        self.status = "stopping" if self.is_running() else "stopped"

    def _run(self, code):
        if not HAVE_LUA:
            self.log("error", "Lua runtime not available. Run: pip install lupa")
            self.status = "error"
            return
        robot = None
        try:
            if self.simulation is not None:
                robot = self.simulation.get_robot(self.name) or self.simulation.add_robot(self.name)
            self._sandbox = Sandbox(self, self.scripts_dir, self.log,
                                    simulation=self.simulation, robot=robot,
                                    login_core=self.login_core)
            self.log("info", "worker '%s' starting: %s" % (self.name, self.script))
            self._sandbox.run(code)
            self.log("info", "script body finished; timers/events still active")

            if getattr(self, "one_shot", False):
                # One-shot scripts (e.g. the login panel) exit once the body
                # returns; any queued events are drained first.
                self._sandbox.dispatch_events()
                self._sandbox.tick_timers()
                self.status = "stopped"
                self.log("info", "script finished")
                return

            while not self._stop.is_set():
                self._sandbox.dispatch_events()
                self._sandbox.tick_timers()
                time.sleep(0.05)

            self.status = "stopped"
            self.log("info", "worker stopped")
        except LuaStop:
            self.status = "stopped"
            self.log("warn", "worker stopped")
        except Exception as exc:
            msg = str(exc)
            if "aokihub: stopped" in msg:
                # The instruction-count guard aborted a runaway loop.
                self.status = "stopped"
                self.log("warn", "worker stopped (interrupted)")
            else:
                self.status = "error"
                self.log("error", "%s: %s" % (type(exc).__name__, msg))
        finally:
            if self.simulation is not None and self._sandbox is not None:
                self.simulation.unsubscribe(self._sandbox)
            if self._sandbox is not None:
                try:
                    self._sandbox._close_sessions()
                except Exception:
                    pass

    # ------------------------------ logs --------------------------------
    def drain_logs(self, limit=500):
        lines = []
        for _ in range(limit):
            try:
                lines.append(self._logq.get_nowait())
            except queue.Empty:
                break
        return lines


class WorkerManager:
    def __init__(self, scripts_dir, simulation=None, login_core=None):
        self.scripts_dir = scripts_dir
        self.simulation = simulation
        self.login_core = login_core
        self.workers = {}
        self._next_id = 1

    def add(self, name=None):
        wid = self._next_id
        self._next_id += 1
        name = (name or "worker%d" % wid).strip() or "worker%d" % wid
        while name in self.workers:
            name = name + "_"
        worker = Worker(name, self.scripts_dir, wid, self.simulation,
                        login_core=self.login_core)
        self.workers[name] = worker
        return worker

    def get(self, name):
        return self.workers.get(name)

    def remove(self, name):
        worker = self.workers.pop(name, None)
        if worker:
            worker.stop()
            if self.simulation is not None:
                self.simulation.remove_robot(name)
        return worker is not None

    def all(self):
        return list(self.workers.values())

    def names(self):
        return list(self.workers.keys())
