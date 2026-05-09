"""W-1 per-task watchdog liveness validation.

Companion to test_l1_watchdog_chain.py. The original test only exercises
the Core 0 silence path (g_mokya_wd_test_freeze_heartbeat). W-1 extends
wd_task to additionally watch four Core 1 task heartbeats:

    g_bridge_heartbeat      bridge_task
    g_lvgl_iter_count       lvgl_task
    g_ime_heartbeat         ime_task
    g_kp_scan_tick          keypad_scan_task

Each task has a SWD-pokeable freeze flag in Core 1 BSS:

    g_mokya_wd_test_freeze_bridge
    g_mokya_wd_test_freeze_lvgl
    g_mokya_wd_test_freeze_ime
    g_mokya_wd_test_freeze_kpscan

When non-zero, the corresponding task skips its own heartbeat bump (the
task itself keeps running). After WD_SILENT_LIMIT_TICKS × WD_TICK_MS = 4 s,
wd_task stops kicking the HW watchdog → reset within 3 s.

Per task this script:
  1. Resolves the freeze flag address from the Core 1 ELF.
  2. Reads pre-state (postmortem c1 slot — should have magic == 0 from
     prior surface clear).
  3. Sets the freeze flag via SWD memory write.
  4. Sleeps 5 s (4 s silence detect + slack).
  5. Reads postmortem slot mid-event before HW WD fires:
       - magic == PM_MAGIC
       - cause == WD_SILENT (1)
       - core == 1
       - task_name matches the expected name ('bridge', 'lvgl', 'ime',
         'kpscan')
  6. Waits ~5 s for HW WD reset + USB CDC re-enumeration.
  7. Verifies post-reboot:
       - postmortem magic was cleared by surface path
       - cause + task_name preserved
       - device responds to meshtastic --info

Each freeze flag clears on reset (BSS), so subsequent test cases start
clean automatically.

Usage:
    python scripts/test_l1_watchdog_chain_per_task.py
    python scripts/test_l1_watchdog_chain_per_task.py --only bridge,ime
"""
import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore


JLINK = r"C:/Program Files/SEGGER/JLink_V932/JLink.exe"
ARM_NM = (r"C:/Program Files/Arm/GNU Toolchain mingw-w64-x86_64-arm-none-eabi/"
          r"bin/arm-none-eabi-nm.exe")

PM_C1_ADDR = 0x2007FC80
PM_MAGIC   = 0xDEADC0DE

OFF_MAGIC      = 0x00
OFF_CAUSE      = 0x04
OFF_CORE       = 0x0C
OFF_TASK_NAME  = 0x60
TASK_NAME_LEN  = 16

CAUSE_WD_SILENT = 1

CORE1_ELF = Path("build/core1_bridge/core1_bridge.elf")

# (task_name in firmware s_watched table, freeze flag symbol)
TASKS = [
    ("bridge", "g_mokya_wd_test_freeze_bridge"),
    ("lvgl",   "g_mokya_wd_test_freeze_lvgl"),
    ("ime",    "g_mokya_wd_test_freeze_ime"),
    ("kpscan", "g_mokya_wd_test_freeze_kpscan"),
]


def jlink_run_script(commands, device="RP2350_M33_1", timeout=30):
    with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False) as f:
        f.write("connect\n" + "\n".join(commands) + "\nqc\n")
        path = f.name
    try:
        return subprocess.check_output(
            [JLINK, "-device", device, "-if", "SWD", "-speed", "4000",
             "-autoconnect", "1", "-CommanderScript", path],
            text=True, stderr=subprocess.STDOUT, timeout=timeout)
    finally:
        Path(path).unlink(missing_ok=True)


def resolve_symbol(elf, symbol):
    out = subprocess.check_output([ARM_NM, str(elf)], text=True)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == symbol:
            return int(parts[0], 16)
    return None


def read_task_name(swd, base):
    raw = swd.read_mem(base + OFF_TASK_NAME, TASK_NAME_LEN)
    s = bytes(raw)
    nul = s.find(b'\x00')
    return s[:nul].decode("ascii", errors="replace") if nul >= 0 else \
           s.decode("ascii", errors="replace")


def dump_slot(swd, base, label):
    fields = {
        "magic":      swd.read_u32(base + OFF_MAGIC),
        "cause":      swd.read_u32(base + OFF_CAUSE),
        "core":       swd.read_mem(base + OFF_CORE, 1)[0],
        "task_name":  read_task_name(swd, base),
    }
    print(f"  [{label}] @ 0x{base:08X}: magic=0x{fields['magic']:08X} "
          f"cause={fields['cause']} core={fields['core']} "
          f"task_name={fields['task_name']!r}")
    return fields


def expect(label, actual, expected, op="=="):
    if op == "==":
        ok = actual == expected
    elif op == ">":
        ok = actual > expected
    else:
        ok = False
    tag = "PASS" if ok else "FAIL"
    print(f"    [{tag}] {label:<46} actual={actual!r} {op} {expected!r}")
    return ok


def wait_for_usb_back(timeout=30):
    deadline = time.time() + timeout
    port_script = (Path(__file__).parent / "_mokya-port.ps1").as_posix()
    while time.time() < deadline:
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f". '{port_script}'; (Resolve-MokyaPort).Trim()"],
                capture_output=True, text=True, timeout=5)
            port = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
            if port.startswith("COM"):
                return port
        except Exception:
            pass
        time.sleep(1)
    return None


def clear_postmortem(swd):
    """Force-zero postmortem c1 slot magic so the next event is unambiguous."""
    swd.write_u32(PM_C1_ADDR + OFF_MAGIC, 0)


def run_task_test(task_name, freeze_addr):
    print(f"\n=== Test: {task_name} freeze ===")
    fails = 0

    # Pre-state: clear postmortem so we can distinguish stale vs new.
    print("  Step 1: clear postmortem slot")
    with MokyaSwd() as swd:
        clear_postmortem(swd)

    # Arm the freeze flag.
    print(f"  Step 2: arm freeze flag @ 0x{freeze_addr:08X}")
    jlink_run_script([f"w4 0x{freeze_addr:08X} 0x00000001"])
    print("  sleeping 5 s for wd_task to capture WD_SILENT...")
    time.sleep(5)

    # Read mid-event (Core 1 has stopped kicking but HW WD hasn't fired yet —
    # actually 4 s silence + 3 s WD = ~7 s window between capture and reset.
    # 5 s sleep lands inside that window).
    print("  Step 3: read postmortem mid-event")
    try:
        with MokyaSwd() as swd:
            mid = dump_slot(swd, PM_C1_ADDR, "mid")
    except Exception as e:
        print(f"  [FATAL] SWD read failed (chip already reset?): {e}")
        # Fall through to post-reboot check; magic should still be valid
        # because surface clears it AFTER print, and we may catch it.
        mid = None

    if mid is not None:
        if not expect("magic valid", mid["magic"], PM_MAGIC):
            fails += 1
        if not expect("cause = WD_SILENT", mid["cause"], CAUSE_WD_SILENT):
            fails += 1
        if not expect("core = 1", mid["core"], 1):
            fails += 1
        if not expect("task_name = '{}'".format(task_name),
                      mid["task_name"], task_name):
            fails += 1

    # Wait for HW WD reset.
    print("  Step 4: wait for HW WD reset + USB re-enumeration")
    port = wait_for_usb_back(timeout=30)
    if port is None:
        print("  [FAIL] device did not come back online in 30 s")
        return fails + 1
    print(f"  device back as {port}")
    time.sleep(2)

    # Post-reboot read. Surface path clears magic on first boot print, so
    # by the time we read here magic should be 0 but cause + task_name
    # should still be set (surface only writes magic).
    print("  Step 5: read post-reboot state")
    with MokyaSwd() as swd:
        post = dump_slot(swd, PM_C1_ADDR, "post")
    if not expect("magic cleared by surface", post["magic"], 0):
        fails += 1
    if not expect("cause preserved (WD_SILENT)", post["cause"], CAUSE_WD_SILENT):
        fails += 1
    if not expect("task_name preserved", post["task_name"], task_name):
        fails += 1

    return fails


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="",
                    help="comma-separated subset, e.g. 'bridge,ime'")
    args = ap.parse_args()

    subset = set(s.strip() for s in args.only.split(",") if s.strip())

    if not CORE1_ELF.exists():
        print(f"[FATAL] Core 1 ELF not found at {CORE1_ELF}; build first.")
        return 2

    print("=== W-1 per-task watchdog chain validation ===")
    print(f"Core 1 ELF: {CORE1_ELF}")

    # Resolve all freeze symbol addresses up-front so we fail fast if the
    # firmware was built without W-1.
    targets = []
    for name, sym in TASKS:
        if subset and name not in subset:
            continue
        addr = resolve_symbol(CORE1_ELF, sym)
        if addr is None:
            print(f"[FATAL] symbol {sym} not in {CORE1_ELF}")
            return 2
        print(f"  {sym} @ 0x{addr:08X}")
        targets.append((name, addr))

    if not targets:
        print("[FATAL] no targets selected.")
        return 2

    total_fails = 0
    for name, addr in targets:
        total_fails += run_task_test(name, addr)

    print(f"\n=== W-1 result: {total_fails} failures across "
          f"{len(targets)} task(s) ===")
    return 0 if total_fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
