"""Tests for the localhost mock protocol (no external network)."""

import socket
import struct
import sys
import time
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "aokihub"))

import mock_proto as mp  # noqa: E402


@pytest.fixture()
def server():
    logs = []
    srv = mp.MockServer(log=logs.append)
    ok, msg = srv.start()
    assert ok, msg
    yield srv
    srv.stop()


@pytest.fixture()
def client(server):
    c = mp.MockClient(timeout=2.0)
    ok, msg = c.connect(port=server.port)
    assert ok, msg
    yield c
    c.close()


def test_framing_roundtrip():
    frame = mp.pack_message(mp.OP_PING)
    assert len(frame) == mp.HEADER.size
    length, opcode = mp.HEADER.unpack(frame)
    assert (length, opcode) == (0, mp.OP_PING)


def test_pack_rejects_oversize():
    with pytest.raises(mp.ProtocolError):
        mp.pack_message(mp.OP_SAY, b"x" * (mp.MAX_PAYLOAD + 1))


def test_reader_is_bounds_checked():
    r = mp.Reader(b"\x01\x02")
    assert r.u16() == 0x0201
    with pytest.raises(mp.ProtocolError):
        r.u8()


def test_bad_credentials_denied(client):
    ok, msg = client.login("demo", "nope")
    assert ok is False
    assert "bad credentials" in msg


def test_good_credentials_issue_token(client):
    ok, msg = client.login("demo", "demo")
    assert ok is True
    assert client.token and client.token.startswith("tok-")


def test_opcode_requires_login(server):
    c = mp.MockClient(timeout=2.0)
    c.connect(port=server.port)
    try:
        ok, msg = c.ping()
        assert ok is False
        assert "log in first" in msg
    finally:
        c.close()


def test_say_echoes_with_name(client):
    client.login("demo", "demo")
    ok, msg = client.say("hi there")
    assert ok is True
    assert msg == "demo: hi there"


def test_who_lists_logged_in(client):
    client.login("demo", "demo")
    ok, who = client.who()
    assert ok is True
    assert "demo" in who


def test_oversize_length_prefix_is_rejected(server):
    probe = socket.create_connection(("127.0.0.1", server.port), timeout=2)
    try:
        probe.sendall(struct.pack("<IH", mp.MAX_PAYLOAD + 1, mp.OP_PING))
        opcode, payload = mp.read_message(probe)
        assert opcode == mp.OP_ERROR
        assert "exceeds limit" in mp.decode_error(payload)
    finally:
        probe.close()


def test_server_binds_loopback_only(server):
    # The listener address must be 127.0.0.1, never 0.0.0.0.
    assert server._sock.getsockname()[0] == "127.0.0.1"


def test_double_login_refused(client):
    client.login("demo", "demo")
    ok, _ = client.login("demo", "demo")
    assert ok is False
