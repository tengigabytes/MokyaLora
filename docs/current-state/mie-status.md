# MIE Status

Last updated: 2026-05-07.
MokyaInput Engine — Traditional Chinese phonetic IME for RP2350B.

---

## Current Version: Phase 1.6.1

| Parameter | Value |
|-----------|-------|
| LRU capacity | 128 entries (kCap=128) |
| Dictionary | MIE4 v4 (`dict_mie_v4.bin`), magic `MIE4` |
| Font | MIEF v1, `mie_unifont_sm_16.bin` (~831 KB, 19 320 glyphs) |
| Host test suite | 120 GoogleTest cases — all PASS |
| Hardware regression | 6 passages on Rev A — see table below |

---

## Architecture

```
firmware/mie/
├── include/mie/
│   ├── trie_searcher.h     — Bopomofo trie lookup
│   ├── ime_logic.h         — ImeLogic class (LRU + candidate ranking)
│   └── lru_cache.h         — LruCache<kCap=128>
├── src/
│   ├── trie_searcher.cpp
│   └── ime_logic.cpp
├── hal/
│   ├── hal_port.h          — IHalPort interface
│   ├── rp2350/             — FreeRTOS + PSRAM adapter
│   └── pc/                 — host test adapter
└── tests/                  — 120 GoogleTest cases
```

Core 1 integration: `firmware/core1/src/ime/ime_task.cpp`
- Task priority: tskIDLE_PRIORITY + 3
- Stack: 4 KB (static)
- LRU persist: deferred to first task iteration after LFS mount

---

## Hardware Regression Results (Phase 1.6.1)

| Passage | Chars | Cold rank-0 | Warm rank-0 | Δ warm | in-top-8 | Keystrokes/char |
|---------|-------|------------|------------|-------|---------|----------------|
| user1.txt (228 CJK) | 228 | 54.4 % | 64.1 % | +9.7 pp | 99.1 % | 5.54 |
| short/repetitive | ~50 | baseline | +18–23 pp | high | — | — |
| long novel excerpt | ~400 | flat | flat | ~0 pp | — | — |

Long-passage flat (< +1 pp warm lift) was tracked as **P1.6.1**.
**Closed as accepted limit on 2026-05-07** — see `known-issues.md` "Accepted
limits" table.  Root cause is structural (high-freq chars at rank 0 from
base dict cannot be lifted; non-rank-0 chars in long passages are mostly
one-shot and would not benefit from a larger cache or LFU weighting either
— LFU experiment commit `01af1b9` was a documented null result).  The
Phase 1.6.1 numbers above are meaningful for the real use case.  Re-open
only if a new typing scenario shows worse-than-baseline UX, or a new
ranking architecture (cross-session histogram or bi-gram context) is
approved as separate scope.

---

## LRU Persistence (Phase 7)

- File: `/.mie_lru.bin` on LFS
- Format: 8-byte header + N × 48-byte LruEntry (N ≤ 128)
- Max blob: 8 + 128×48 = 6152 bytes
- Load strategy: two-step header-first malloc avoids peak 6152 B alloc at boot
- SWD counters: `g_lru_persist_saves`, `g_lru_persist_loads`, `g_lru_persist_failures`
- Force-save trigger: `g_lru_persist_save_request` (bridge task forwarded)

---

## Known Gaps

| ID | Description | Priority |
|----|-------------|---------|
| ~~P1.6.1~~ | ~~Long-passage warm lift flat — kCap=128 insufficient~~ | **CLOSED 2026-05-07** as accepted design limit |
| — | Bi-gram / context ranking not implemented (= TODO_NEXT L-7) | LOW — no longer motivated by P1.6.1 |
| — | `mie-smarten-ranking.md` design doc → archived, awaiting implementation if scope ever approved | LOW |
| — | Full corpus regression (all user*.txt passages) not in CI | MEDIUM (= TODO_NEXT M-10) |
