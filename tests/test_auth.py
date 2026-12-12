"""Tests for the mock auth system (accounts, protocol, core, Lua binding).

Everything here runs on 127.0.0.1 against a private server instance. No test
touches an external host.
"""

import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "aokihub"))

import accounts  # noqa: E402
import auth_proto  # noqa: E402
import login_core  # noqa: E402


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture()
def store(tmp_path):
    return accounts.AccountStore(os.path.join(str(tmp_path), "a.db"),
                                 lockout_threshold=3, lockout_window=300,
                                 lockout_seconds=60, token_ttl=3600)


@pytest.fixture()
def server(store):
    srv = auth_proto.AuthServer(store=store)
    ok, msg = srv.start()
    assert ok, msg
    yield srv
    srv.stop()


@pytest.fixture()
def core(tmp_path):
    return login_core.LoginCore(
        config_path=os.path.join(str(tmp_path), "login_config.json"))


@pytest.fixture()
def connected(core, server):
    code, msg = core.connect(server.port, wait=True)
    assert code == accounts.E_OK, msg
    return core


# --------------------------------------------------------------------------- #
# account store (no network)
# --------------------------------------------------------------------------- #
def test_username_validation():
    for bad in ("ab", "_bad", "has space", "x" * 40, "bad!"):
        ok, code = accounts.validate_username(bad)
        assert not ok and code == accounts.E_BAD_USERNAME
    for good in ("abc", "Alice_1", "a.b-c"):
        ok, _ = accounts.validate_username(good)
        assert ok


def test_password_validation():
    assert accounts.validate_password("short")[0] is False
    assert accounts.validate_password("longenough1")[0] is True
    assert accounts.validate_password("x" * 200)[0] is False


def test_register_and_duplicate(store):
    assert store.register("alice", "password123")[0] == accounts.E_OK
    assert store.register("alice", "password123")[0] == accounts.E_TAKEN


def test_created_at_present(store):
    store.register("bob", "password123")
    stamp = store.created_at("bob")
    assert stamp and stamp.endswith("Z")


def test_password_is_hashed_not_stored_plain(store):
    store.register("carol", "supersecret1")
    conn = store._conn()
    row = conn.execute("SELECT pw_hash FROM accounts WHERE username='carol'"
                       ).fetchone()
    assert "supersecret1" not in row["pw_hash"]
    assert row["pw_hash"].startswith(("$argon2", "pbkdf2-sha256$"))


# --------------------------------------------------------------------------- #
# login outcomes
# --------------------------------------------------------------------------- #
def test_valid_login(connected):
    connected.register("dave", "password123", wait=True)
    code, msg = connected.login("dave", "password123", wait=True)
    assert code == accounts.E_OK
    assert connected.state == login_core.LOGGED_IN
    assert connected.token


def test_wrong_password(connected):
    connected.register("erin", "password123", wait=True)
    code, _ = connected.login("erin", "wrongpass99", wait=True)
    assert code == accounts.E_WRONG_PASSWORD
    assert connected.state in (login_core.CONNECTED, login_core.AUTHENTICATING)


def test_unknown_account(connected):
    code, _ = connected.login("ghost", "password123", wait=True)
    assert code == accounts.E_UNKNOWN_ACCOUNT


def test_lockout_after_repeated_failures(connected):
    connected.register("frank", "password123", wait=True)
    for i in range(3):
        connected.login("frank", "bad%d" % i, wait=True)
    # Even the correct password is refused while locked out.
    code, _ = connected.login("frank", "password123", wait=True)
    assert code == accounts.E_LOCKED_OUT


def test_banned_account(server, connected, store):
    connected.register("gina", "password123", wait=True)
    store.ban("gina")
    code, _ = connected.login("gina", "password123", wait=True)
    assert code == accounts.E_BANNED


def test_guest_login(connected):
    code, msg = connected.guest(wait=True)
    assert code == accounts.E_OK
    assert connected.username and connected.username.startswith("guest_")
    assert connected.state == login_core.LOGGED_IN


# --------------------------------------------------------------------------- #
# tokens
# --------------------------------------------------------------------------- #
def test_token_revocation_via_server(server, store, core):
    store.register("ivy", "password123")
    core.connect(server.port, wait=True)
    core.login("ivy", "password123", wait=True)
    token = core.token
    assert store.verify_token(token)[0] == accounts.E_OK
    core.logout(wait=True)
    assert store.verify_token(token)[0] == accounts.E_BAD_TOKEN


def test_token_expiry(server, store, core):
    store.register("jack", "password123")
    core.connect(server.port, wait=True)
    core.login("jack", "password123", wait=True)
    token = core.token
    store.expire_token(token)
    code, _ = store.verify_token(token)
    assert code == accounts.E_TOKEN_EXPIRED


def test_token_refresh_extends(server, store):
    store.register("kim", "password123")
    code, info = store.login("kim", "password123")
    token = info["token"]
    code, new_exp = store.refresh(token)
    assert code == accounts.E_OK
    assert new_exp > time.time()


def test_login_with_saved_token(server, store, core):
    store.register("liam", "password123")
    _, info = store.login("liam", "password123")
    core.connect(server.port, wait=True)
    code, _ = core.login_with_token(info["token"], wait=True)
    assert code == accounts.E_OK
    assert core.state == login_core.LOGGED_IN


# --------------------------------------------------------------------------- #
# concurrency
# --------------------------------------------------------------------------- #
def test_concurrent_sessions(server, store):
    store.register("mia", "password123")
    store.register("noah", "password123")
    c1 = login_core.LoginCore(config_path=os.path.join(str(time.time()), "c1"))
    c2 = login_core.LoginCore(config_path=os.path.join(str(time.time()), "c2"))
    c1.connect(server.port, wait=True)
    c2.connect(server.port, wait=True)
    assert c1.login("mia", "password123", wait=True)[0] == accounts.E_OK
    assert c2.login("noah", "password123", wait=True)[0] == accounts.E_OK
    assert c1.state == login_core.LOGGED_IN
    assert c2.state == login_core.LOGGED_IN
    assert c1.username != c2.username


# --------------------------------------------------------------------------- #
# state machine / transport guard
# --------------------------------------------------------------------------- #
def test_state_transitions(server, store, core):
    store.register("olga", "password123")
    assert core.state == login_core.DISCONNECTED
    core.connect(server.port, wait=True)
    assert core.state == login_core.CONNECTED
    core.login("olga", "password123", wait=True)
    assert core.state == login_core.LOGGED_IN
    core.enter_world(wait=True)
    assert core.state == login_core.IN_WORLD
    core.logout(wait=True)
    assert core.state == login_core.CONNECTED


def test_transport_refuses_non_loopback():
    t = auth_proto.AuthTransport()
    with pytest.raises(ValueError):
        t.connect("8.8.8.8", 80)


def test_server_binds_loopback_only(server):
    assert server._sock.getsockname()[0] == "127.0.0.1"


# --------------------------------------------------------------------------- #
# persistence: token yes, password no
# --------------------------------------------------------------------------- #
def test_remember_stores_token_not_password(connected, tmp_path):
    connected.register("pete", "password123", wait=True)
    connected.login("pete", "password123", wait=True)
    connected.remember(connected.username, connected.token)
    data = open(connected.config_path, encoding="utf-8").read()
    assert connected.token in data
    assert "password123" not in data


def test_forget_clears_token(connected):
    connected.register("quinn", "password123", wait=True)
    connected.login("quinn", "password123", wait=True)
    connected.remember(connected.username, connected.token)
    connected.forget()
    assert connected.saved_token() == (None, None)


# --------------------------------------------------------------------------- #
# GUI logic without a display (form validation + state->UI mapping)
# --------------------------------------------------------------------------- #
def test_gui_error_mapping():
    # Importing login_gui pulls in tkinter, which is importable headless.
    import login_gui
    assert login_gui.error_text(accounts.E_WRONG_PASSWORD) == "wrong password"
    assert login_gui.error_text(accounts.E_LOCKED_OUT) == "locked out"
    assert login_gui.error_text(accounts.E_BANNED) == "banned"
    assert login_gui.error_text(accounts.E_TOKEN_EXPIRED) == "token expired"


def test_gui_state_mapping_uses_core():
    # status_line reflects the core state without needing widgets.
    core = login_core.LoginCore(config_path=os.path.join("tmp", "none.json"))
    assert "DISCONNECTED" in core.status_line()
