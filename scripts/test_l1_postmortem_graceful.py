"""Graceful reboot postmortem chain validation.

Triggers a Meshtastic admin reboot via the public CLI; on the way down
the RebootNotifier observer in firmware/core0/.../variant.cpp fires
mokya_pm_snapshot_graceful_reboot() which tags the postmortem_c0 slot
with cause=GRACEFUL_REBOOT (7) before the chip resets.

Verifies on reboot:
  - postmortem c0 slot has cause = 7 (GRACEFUL_REBOOT)
  - core = 0
  - magic was cleared by surface_on_boot

Distinguishes a soft reboot from a fault when post-mortem'ing a
field unit's reboot history.

Usage:
    python scripts/test_l1_postmortem_graceful.py
"""
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore


PM_C0_ADDR = 0x2007FB00
PM_MAGIC   = 0xDEADC0DE

OFF_MAGIC       = 0x00
OFF_CAUSE       = 0x04
OFF_TIMESTAMP   = 0x08
OFF_CORE        = 0x0C

CAUSE_GRACEFUL  = 7
CAUSE_NAMES = {
    0: "NONE", 1: "WD_SILENT", 2: "HARDFAULT", 3: "MEMMANAGE",
    4: "BUSFAULT", 5: "USAGEFAULT", 6: "PANIC", 7: "GRACEFUL_REBOOT",
}


def expect(label, actual, expected, op="=="):
    if op == "==": ok = actual == expected
    elif op == "!=": ok = actual != expected
    else: ok = False
    tag = "PASS" if ok else "FAIL"
    print(f"  [{tag}] {label:<40} actual={actual!r} {op} {expected!r}")
    return ok


def main():
    print("=== Graceful reboot postmortem chain ===\n")
    fails = 0

    # Step 1: snapshot pre-state.
    print("--- Step 1: pre-state ---")
    with MokyaSwd() as swd:
        pre_magic = swd.read_u32(PM_C0_ADDR + OFF_MAGIC)
        pre_cause = swd.read_u32(PM_C0_ADDR + OFF_CAUSE)
        print(f"  c0 magic={pre_magic:08x}  cause={pre_cause}")

    # Step 2: trigger graceful reboot via Meshtastic admin.
    # `meshtastic --reboot` calls the AdminMessage REBOOT_NOW path
    # which fires RebootNotifier::onReboot.
    print("\n--- Step 2: meshtastic --reboot ---")
    try:
        r = subprocess.run(
            ["python", "-m", "meshtastic", "--port", "COM16", "--reboot"],
            capture_output=True, text=True, timeout=30)
        print(f"  exit={r.returncode}")
        if r.stdout.strip():
            print("  stdout:", r.stdout.strip().split("\n")[-1])
    except Exception as e:
        print(f"  [FAIL] reboot command failed: {e}")
        return 2

    print("\n--- Step 3: wait for reboot + USB re-enum ---")
    time.sleep(3)
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            r = subprocess.run(
                ["python", "-c",
                 "import meshtastic.serial_interface as s;"
                 "i=s.SerialInterface('COM16');i.close();print('UP')"],
                capture_output=True, text=True, timeout=10)
            if "UP" in r.stdout:
                break
        except Exception:
            pass
        time.sleep(1)
    print("  device back online")
    time.sleep(2)

    # Step 4: read post-reboot c0 slot.
    print("\n--- Step 4: post-reboot ---")
    with MokyaSwd() as swd:
        post_magic = swd.read_u32(PM_C0_ADDR + OFF_MAGIC)
        post_cause = swd.read_u32(PM_C0_ADDR + OFF_CAUSE)
        post_core  = swd.read_mem(PM_C0_ADDR + OFF_CORE, 1)[0]
        post_ts    = swd.read_u32(PM_C0_ADDR + OFF_TIMESTAMP)
        print(f"  c0 magic={post_magic:08x}  cause={post_cause} "
              f"({CAUSE_NAMES.get(post_cause, '?')})  core={post_core}  "
              f"timestamp_us={post_ts}")

    if not expect("magic cleared by surface", post_magic, 0):
        fails += 1
    if not expect("cause = GRACEFUL_REBOOT", post_cause, CAUSE_GRACEFUL):
        fails += 1
    if not expect("core = 0", post_core, 0):
        fails += 1

    print(f"\n=== Result: {fails} failures ===")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
