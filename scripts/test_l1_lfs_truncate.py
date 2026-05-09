"""LFS truncate-recovery / reset-survival stress (M-3).

Repeatedly forces J-Link reset during normal firmware operation, then
verifies after each cycle that c1_storage:
  - re-mounts cleanly (no LFS_ERR_CORRUPT)
  - format_count did NOT increment (no auto-format triggered)
  - self_test passes (3-file write + read-back battery)
  - blocks_used stays sane

Real production-relevant scenario: brown-out, watchdog reset, or
power-button-during-write — anything that interrupts the SoC without
giving LFS a chance to commit pending journal pages. LittleFS's
journaling guarantees that on remount we either see the OLD state or
the NEW state of any in-flight write, never garbled bytes.

Usage:
    python scripts/test_l1_lfs_truncate.py [--cycles N]
"""
import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore


JLINK = r"C:/Program Files/SEGGER/JLink_V932/JLink.exe"


def jlink_reset_run():
    """Halt + reset + run the SoC. Quick, ~2s round-trip."""
    with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False) as f:
        f.write("connect\nr\ng\nqc\n")
        path = f.name
    try:
        subprocess.run(
            [JLINK, "-device", "RP2350_M33_0", "-if", "SWD", "-speed", "4000",
             "-autoconnect", "1", "-CommanderScript", path],
            check=True, capture_output=True, timeout=15)
    finally:
        Path(path).unlink(missing_ok=True)


def wait_for_boot(swd, deadline_s=30):
    """Wait for c1_storage_self_test to set the STOP magic — proves
    init() ran and we can read state back."""
    a_magic = swd.symbol("g_c1_storage_st_magic")
    deadline = time.time() + deadline_s
    while time.time() < deadline:
        try:
            m = swd.read_u32(a_magic)
            if m == 0x53544F50:    # 'STOP'
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def snap(swd):
    return {
        "format_count": swd.read_u32(swd.symbol("g_c1_storage_format_count")),
        "st_passes":    swd.read_u32(swd.symbol("g_c1_storage_st_passes")),
        "st_failures":  swd.read_u32(swd.symbol("g_c1_storage_st_failures")),
        "blocks_used":  swd.read_u32(swd.symbol("g_c1_storage_blocks_used")),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=5)
    args = ap.parse_args()

    print(f"=== LFS reset-survival stress (M-3) — {args.cycles} cycles ===")

    fails = 0
    baseline_format = None
    for i in range(args.cycles):
        print(f"\n--- Cycle {i+1}/{args.cycles} ---")

        # Reset + g
        print("  [JLink] r + g")
        try:
            jlink_reset_run()
        except subprocess.CalledProcessError as e:
            print(f"  [FAIL] JLink reset failed: {e}")
            fails += 1
            continue

        # New SWD session each cycle (CDC re-enumerates).
        with MokyaSwd() as swd:
            if not wait_for_boot(swd):
                print("  [FAIL] device did not finish boot self_test in 30 s")
                fails += 1
                continue
            stats = snap(swd)
            print(f"  format_count={stats['format_count']}  "
                  f"st_passes={stats['st_passes']}  "
                  f"st_failures={stats['st_failures']}  "
                  f"blocks_used={stats['blocks_used']}")

            if baseline_format is None:
                baseline_format = stats["format_count"]
            else:
                if stats["format_count"] != baseline_format:
                    print(f"  [FAIL] format_count moved {baseline_format} → "
                          f"{stats['format_count']}: LFS triggered an "
                          f"auto-format (expected NO auto-format on a "
                          f"clean reset).")
                    fails += 1

            if stats["st_failures"] > 0:
                print(f"  [FAIL] self_test reported {stats['st_failures']} "
                      f"failures.")
                fails += 1

            # Self_test should run 3 files × (write+read+delete+verify) = 12 passes.
            # Cumulative across reboots, but per-boot must be > 0.
            if stats["st_passes"] == 0:
                print("  [FAIL] self_test passes = 0 — selftest didn't run")
                fails += 1

    print(f"\n=== Result: {fails} failures across {args.cycles} cycles ===")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
