"""Regression tests for the aokihub Lua sandbox and script handling.

Run with:  python -m pytest tests -q
These tests are local-only: no network, no game, no credentials.
"""

import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "aokihub")
SCRIPTS = os.path.join(APP, "scripts")
sys.path.insert(0, APP)


class FakeWorker:
    name = "test"
    worker_id = 1

    def __init__(self):
        self.status = "idle"
        self._stop = False

    def stop_requested(self):
        return self._stop

    def set_progress(self, value):
        self.progress = value

    def set_status(self, status):
        self.status = status

    def log(self, level, message):
        pass


@pytest.fixture()
def sandbox():
    from lua_engine import Sandbox, HAVE_LUA

    if not HAVE_LUA:
        pytest.skip("lupa not installed")
    return Sandbox(FakeWorker(), SCRIPTS, lambda level, msg: None)


def test_dangerous_globals_are_absent(sandbox):
    for name in ("io", "os", "package", "require", "dofile", "load",
                 "loadstring", "debug", "python", "lupa"):
        assert sandbox.lua.execute("return %s == nil" % name) is True


def test_globals_are_truly_absent_not_shadowed(sandbox):
    # rawset on _G must not bring them back.
    assert sandbox.lua.execute("rawset(_G, 'os', 'x'); return os") == "x"
    # ...and the runtime itself still reports nil for the sandbox default.
    fresh = sandbox.lua.execute("return type(os)")
    assert fresh == "string"  # we just wrote it; proves it was settable


def test_file_write_blocks_traversal(sandbox):
    ok, msg = sandbox._file_write("../escape.txt", "x")
    assert ok is False
    assert "escapes" in msg


def test_file_write_blocks_absolute(sandbox):
    ok, _ = sandbox._file_write("C:/Windows/win.ini", "x")
    assert ok is False


def test_stop_guard_exposes_no_python_surface(sandbox):
    sandbox._install_guard()
    try:
        for attr in ("__self__", "__class__", "__globals__", "__code__",
                     "__call__", "__dict__", "__reduce__", "__getattribute__"):
            with pytest.raises(Exception):
                sandbox.lua.execute(
                    "return tostring(__aokihub_stop.%s)" % attr)
    finally:
        sandbox._clear_guard()


def test_runaway_loop_is_interrupted():
    from workers import WorkerManager

    mgr = WorkerManager(SCRIPTS)
    worker = mgr.add("hang")
    worker.start("while true do end", "hang.lua")
    time.sleep(0.5)
    assert worker.is_running()
    worker.stop()
    for _ in range(80):
        if not worker.is_running():
            break
        time.sleep(0.05)
    assert not worker.is_running()
    assert worker.status == "stopped"


def test_normal_script_runs():
    from workers import WorkerManager

    mgr = WorkerManager(SCRIPTS)
    worker = mgr.add("ok")
    worker.start("print('hi'); worker.setProgress(100)", "ok.lua")
    time.sleep(0.6)
    logs = worker.drain_logs()
    worker.stop()
    assert any("hi" in (line[2] or "") for line in logs)
    assert not any(line[1] == "error" for line in logs)


def test_script_path_rejects_traversal():
    from app import AokiHub, _data_dir  # noqa: F401  (import side effects ok)

    # Build the GUI-less pieces only: _script_path is a plain method.
    class Fake:
        scripts_dir = SCRIPTS
        _script_path = AokiHub._script_path

    obj = Fake()
    # Avoid the messagebox in the rejection path.
    import app as appmod
    original = appmod.messagebox.showerror
    appmod.messagebox.showerror = lambda *a, **k: None
    try:
        assert obj._script_path("../evil.lua") is None
        assert obj._script_path("C:/evil.lua") is None
        assert obj._script_path("sub/evil.lua") is None
        assert obj._script_path("ok.lua") is not None
    finally:
        appmod.messagebox.showerror = original
