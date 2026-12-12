# Aokihub

A clean, offline, black-themed planning utility — plus defensive tooling
produced from a **static, read-only** triage of the risky third-party
"Lucifer v2.89" tool.

> **This project contains NO malware and NO game automation.** The `aokihub`
> app does not control or automate any game, does not use the network, and does
> not handle credentials.

---

## Contents

| Path | Description |
|---|---|
| `releases/aokihub.exe` | Standalone Windows build (no Python required) |
| `aokihub/app.py` | Source for the aokihub desktop app (Python + Tkinter) |
| `aokihub/pack.json` | Sample catalog read by the app |
| `aokihub/run_aokihub.bat` | Run from source |
| `aokihub/build_exe.ps1` | Rebuild the `.exe` with PyInstaller |
| `detection/lucifer_v289.yar` | YARA detection / blocklisting rules |
| `tools/quarantine-lucifer.ps1` | Quarantine / purge / restore helper |
| `docs/lucifer_v2.89_triage_report.md` | Static triage report |

---

## aokihub app

A benign, local planner:

- **Dashboard** — status cards
- **Catalog** — read-only browser for a local `pack.json`
- **Planner** — Farm / Plant / Splice / Rotation tasks with local countdowns
- **Timers** — countdown timer
- **Notes** — saved locally

### Run the prebuilt app
Download `releases/aokihub.exe` and run it. No install needed.

### Run from source
```powershell
cd aokihub
python app.py
```

### Rebuild the .exe
```powershell
cd aokihub
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

Requires Python 3.10+ (Tkinter included) and PyInstaller.

State/notes are written to `%LOCALAPPDATA%\aokihub\` when running the `.exe`.

---

## Defensive tooling

### YARA rules — `detection/lucifer_v289.yar`
```powershell
yara -r .\detection\lucifer_v289.yar "C:\path\to\samples"
```
Requires YARA 4.2+ (`pe`, `math`, `hash` modules).

### Quarantine helper — `tools/quarantine-lucifer.ps1`
```powershell
powershell -ExecutionPolicy Bypass -File .\tools\quarantine-lucifer.ps1 -WhatIf
powershell -ExecutionPolicy Bypass -File .\tools\quarantine-lucifer.ps1 -Force
```
Never executes a sample; records SHA-256 manifests and can restore.

---

## ⚠️ Malware samples are NOT included
The original `Lucifer v2.89.exe` and its `items.dat` are **deliberately
excluded** from this repository. Do not run them. Hashes for blocklisting are
in the triage report.

## License
MIT — see `LICENSE`.
