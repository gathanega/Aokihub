"""Tests for the protocol fuzzer (private loopback server, no external I/O)."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "aokihub"))

import fuzz  # noqa: E402
import mock_proto as mp  # noqa: E402


def test_cases_are_generated_and_cover_categories():
    cases = fuzz.build_cases()
    categories = {c[1] for c in cases}
    assert {"length", "opcode", "truncation", "strings", "desync"} <= categories
    assert len(cases) >= 15


def test_every_case_is_bytes_with_expected_outcome():
    for name, category, raw, expect in fuzz.build_cases():
        assert isinstance(name, str) and name
        assert isinstance(raw, (bytes, bytearray))
        assert expect in ("error", "close")


def test_server_survives_every_case():
    results, alive = fuzz.run_all()
    failures = [r for r in results if not r.ok]
    assert not failures, "cases with bad behaviour: %r" % failures
    assert alive, "server did not accept a fresh login after fuzzing"


def test_oversize_length_is_rejected_not_allocated():
    # A length prefix of 0xFFFFFFFF must produce OP_ERROR, never an allocation.
    server = mp.MockServer()
    ok, msg = server.start()
    assert ok, msg
    try:
        result = fuzz.run_case(server.port,
                               ("probe", "length",
                                fuzz._frame(0xFFFFFFFF, mp.OP_PING), "error"))
        assert result.ok
        assert result.outcome == "error"
        assert "exceeds limit" in result.detail
    finally:
        server.stop()


def test_fuzzer_never_touches_a_real_host():
    # The fuzzer relies on MockServer, which binds loopback only.
    assert mp.HOST == "127.0.0.1"
