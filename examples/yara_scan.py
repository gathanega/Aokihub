#!/usr/bin/env python3
"""
Example: load the rewritten Themidа/Growtopia YARA rules and scan files/folders.

Install:
    pip install yara-python

Usage:
    python yara_scan.py <path> [rules_dir]
"""

import sys
import pathlib

try:
    import yara
except ImportError:
    sys.exit("yara-python not installed. Run: pip install yara-python")


def compile_rules_dir(rules_dir: str):
    """Compile every .yar file in a directory into one ruleset."""
    files = {p.stem: str(p) for p in pathlib.Path(rules_dir).glob("*.yar")}
    if not files:
        sys.exit(f"No .yar files in {rules_dir}")
    return yara.compile(filepaths=files)


def scan_path(rules, path: str):
    target = pathlib.Path(path)
    files = [target] if target.is_file() else [f for f in target.rglob("*") if f.is_file()]
    hits = 0
    for f in files:
        try:
            matches = rules.match(str(f), timeout=60)
        except yara.Error:
            continue
        if matches:
            hits += 1
            names = ", ".join(sorted({m.rule for m in matches}))
            print(f"[MATCH] {f}\n        -> {names}")
    if hits == 0:
        print("[clean] no rules matched")


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    target = sys.argv[1]
    rules_dir = sys.argv[2] if len(sys.argv) > 2 else str(pathlib.Path(__file__).resolve().parent.parent / "detection")
    rules = compile_rules_dir(rules_dir)
    print(f"Rules loaded from: {rules_dir}")
    scan_path(rules, target)


if __name__ == "__main__":
    main()
