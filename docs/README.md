# MokyaLora Docs

Navigation guide for the `docs/` tree.

---

## Where to look

| I want to know... | Go to |
|---|---|
| What firmware features are done / in-flight | `current-state/firmware-status.md` |
| What hardware bring-up steps are done | `current-state/hardware-status.md` |
| Current MIE LRU accuracy + known gaps | `current-state/mie-status.md` |
| Active bugs and unverified items | `current-state/known-issues.md` |
| Upcoming work, prioritised | `TODO_NEXT.md` |
| Latest validation test results | `test-reports/2026-05-validation-report.md` |
| LVGL per-view performance benchmark | `test-reports/2026-05-lvgl-benchmark.md` |
| System specs, operating modes, mandatory HW rules | `requirements/system-requirements.md` |
| Full BOM, power tree, GPIO map | `requirements/hardware-requirements.md` |
| Driver needs, UI/UX, IME requirements (WHAT) | `requirements/software-requirements.md` |
| Memory map, IPC byte layout, boot sequence (HOW) | `design-notes/firmware-architecture.md` |
| Core 1 driver dev rules + FreeRTOS pitfalls | `design-notes/core1-driver-development.md` |
| Heap / stack / static-buffer ledger | `design-notes/core1-memory-budget.md` |
| GPIO pin map (KiCad ↔ firmware sync) | `design-notes/mcu-gpio-allocation.md` |
| Power rail definitions, charger config | `design-notes/power-architecture.md` |
| LoRa / GNSS RF frontend, TCXO, antenna | `design-notes/rf-matching.md` |
| IPC RAM layout, SPSC ring protocol | `design-notes/ipc-ram-replan.md` |
| TFT layouts, bringup tooling | `bringup/tft-layouts.md`, `bringup/bringup-tooling.md` |
| Full Phase 2 narrative history | `archive/phase2-log.md` |
| Rev A bring-up log (steps + photos) | `archive/rev-a-bringup-log.md` |
| Superseded MIE design notes | `design-notes/archived/` |

---

## Naming conventions

| Prefix | Meaning |
|---|---|
| `Mn` | Milestone — completed deliverable (M1–M5, fixed) |
| `Bn` | Config build-out — IPC config surface expansion (B2, B3) |
| `Phase n` | Feature phase — LFS migration, notification, RTC (Phase 6–9) |
| `Pn-x` | Numbered bug (P0-2, P2-11, …) |
| `H-x` | Hardware issue (H-5, H-9, H-10, …) |

---

## Directory tree

```
docs/
├── README.md                        ← you are here
├── TODO_NEXT.md                     ← prioritised work backlog
├── current-state/
│   ├── firmware-status.md           — milestone matrix + P-x resolved
│   ├── hardware-status.md           — 26-step bring-up + active HW issues
│   ├── mie-status.md                — MIE Phase 1.6.1 + LRU accuracy
│   └── known-issues.md              — active bugs + DONE-but-untested
├── requirements/                    — system / hardware / software SRS
├── design-notes/
│   ├── firmware-architecture.md     — authoritative implementation spec
│   ├── core1-driver-development.md
│   ├── core1-memory-budget.md
│   ├── ipc-ram-replan.md
│   ├── mcu-gpio-allocation.md
│   ├── power-architecture.md
│   ├── rf-matching.md
│   └── archived/                    — superseded design notes (read-only)
├── bringup/                         — active bringup tooling docs
├── manufacturing/
│   ├── fab-notes.md
│   └── compliance.md
├── ui/                              — UI layout reference
└── archive/                         — frozen history logs
    ├── phase2-log.md
    └── rev-a-bringup-log.md
```
