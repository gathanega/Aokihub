#!/usr/bin/env python3
"""
Pure-Python Themida / "Growtopia bot" heuristic detector.

No YARA engine required — only `pefile` for PE parsing:
    pip install pefile

It mirrors the logic of detection/themida_growtopia_rewritten.yar so it can be
embedded directly in an application.

Usage:
    python detect.py <file-or-folder>
"""

import hashlib
import math
import os
import sys

try:
    import pefile
except ImportError:
    sys.exit("pefile not installed. Run: pip install pefile")


# Exact known-bad hashes (definitive)
KNOWN_SHA256 = {
    "b799d14b9a3db986f31c87a3391c784aaf20cca15740edae3b95f5976a4f25c5":
        "Lucifer v2.89.exe",
    "74e58f70b37fa1fc5a041e45b9f39e1d26cb220d0e3a2932f35e8d480a8dc003":
        "Lucifer v2.89 items.dat",
}

# Tunables (keep in sync with the YARA rules)
MIN_SIZE = 5 * 1024 * 1024          # 5 MB
MIN_SECTIONS = 8
ENTROPY_NOSTRINGS = 7.30
ENTROPY_STRICT = 7.20
MIN_SECTION_BYTES = 0x2000


def shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    n = len(data)
    ent = 0.0
    for c in counts:
        if c:
            p = c / n
            ent -= p * math.log2(p)
    return ent


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def has_brand_string(path: str) -> bool:
    with open(path, "rb") as fh:
        data = fh.read()
    return (b"Growtopia" in data) or ("Growtopia".encode("utf-16-le") in data)


def scan(path: str):
    """Return (findings, sha256). findings = list of (rule, confidence, detail)."""
    findings = []
    digest = sha256_file(path)

    if digest in KNOWN_SHA256:
        findings.append(("THEMIDA_GT_hash", "definitive",
                         f"known sample: {KNOWN_SHA256[digest]}"))

    size = os.path.getsize(path)
    try:
        with open(path, "rb") as fh:
            if fh.read(2) != b"MZ":
                return findings, digest
    except OSError:
        return findings, digest

    try:
        pe = pefile.PE(path, fast_load=True)
    except pefile.PEFormatError:
        return findings, digest

    sections = []
    for s in pe.sections:
        name = s.Name.rstrip(b"\x00").decode("latin-1", "replace")
        raw = s.get_data()
        sections.append((name, len(raw), shannon_entropy(raw)))
    names = {n for n, _, _ in sections}

    machine = pe.FILE_HEADER.Machine
    subsystem = pe.OPTIONAL_HEADER.Subsystem
    nsec = pe.FILE_HEADER.NumberOfSections

    has_themida = any(n.startswith(".themida") for n in names)
    has_boot = ".boot" in names
    high_entropy = any(sz > MIN_SECTION_BYTES and e > ENTROPY_NOSTRINGS
                       for _, sz, e in sections)
    brand = has_brand_string(path)

    # --- STRICT: brand string in plaintext ---
    if (size > 2 * 1024 * 1024 and nsec >= MIN_SECTIONS and has_themida
            and has_boot and brand
            and any(sz > 0x1000 and e > ENTROPY_STRICT for _, sz, e in sections)):
        findings.append(("THEMIDA_GT_strict", "high",
                         "Themida sections + plaintext 'Growtopia'"))

    # --- NO-STRINGS: catches encrypted samples ---
    if (size > MIN_SIZE and machine == 0x8664 and subsystem == 2
            and nsec >= MIN_SECTIONS and has_themida and has_boot
            and high_entropy):
        findings.append(("THEMIDA_GT_nostrings", "medium-high",
                         "Themida sections + x64 GUI + high entropy"))

    # --- PORTABLE: no modules / low precision ---
    if size > MIN_SIZE and has_themida and has_boot:
        findings.append(("THEMIDA_GT_portable", "low-medium",
                         "Themida section-marker pair"))

    return findings, digest


def iter_files(path: str):
    if os.path.isfile(path):
        yield path
    else:
        for root, _, files in os.walk(path):
            for f in files:
                yield os.path.join(root, f)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    total = hits = 0
    for f in iter_files(sys.argv[1]):
        total += 1
        findings, digest = scan(f)
        if findings:
            hits += 1
            print(f"[MATCH] {f}")
            print(f"        sha256: {digest}")
            for rule, conf, detail in findings:
                print(f"        -> {rule}  ({conf})  {detail}")
    print(f"\nScanned {total} file(s); {hits} matched.")


if __name__ == "__main__":
    main()
