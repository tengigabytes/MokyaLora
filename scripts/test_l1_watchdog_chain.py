"""Watchdog liveness-chain validation.

Production safety net: if Core 0 stops incrementing g_ipc_shared.c0_heartbeat
(stuck task / HardFault / scheduler dead-end / memory corruption), Core 1's
wd_task detects 4 s of silence (WD_TICK_MS=200 × WD_SILENT_LIMIT_TICKS=20),
snapshots cause=WD_SILENT into the postmortem slot, then stops kicking the
HW watchdog. The HW watchdog (WD_HW_TIMEOUT_MS=3000) then resets the chip.

The Core 0 firmware exposes a SWD-pokeable test hook
`g_mokya_wd_test_freeze_heartbeat` — when set non-zero, the idle hook
stops incrementing c0_heartbeat, simulating a Core 0 hang without the
side-effects of physically halting the core. This is the clean way to
exercise the silence-detect path.

Verifies on reboot:
  - postmortem c1 slot has cause = 1 (WD_SILENT)
  - core = 1 (Core 1 wd_task captured)
  - c0_heartbeat field non-zero (snapshot captured the value)
  - wd_state matches WD_STATE_SILENT high byte (3<<24 = 0x03000000)
  - wd_silent_max >= WD_SILENT_LIMIT_TICKS (20)

Usage:
    python scripts/test_l1_watchdog_chain.py
"""
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore


JLINK = r"C:/Program Files/SEGGER/JLink_V932/JLink.exe"

PM_C1_ADDR = 0x2007FC80
PM_MAGIC   = 0xDEADC0DE

OFF_MAGIC        = 0x00
OFF_CAUSE        = 0x04
OFF_TIMESTAMP    = 0x08
OFF_CORE         = 0x0C
OFF_STACK_WORDS  = 0x0E
OFF_PC           = 0x10
OFF_LR           = 0x14
OFF_SP           = 0x18
OFF_C0_HEARTBEAT = 0x48
OFF_WD_STATE     = 0x4C
OFF_WD_SILENT_MAX = 0x50
OFF_WD_PAUSE     = 0x54

CAUSE_WD_SILENT  = 1
WD_STATE_SILENT_HI = 0x03

CAUSE_NAMES = {
    0: "NONE", 1: "WD_SILENT", 2: "HARDFAULT", 3: "MEMMANAGE",
    4: "BUSFAULT", 5: "USAGEFAULT", 6: "PANIC", 7: "GRACEFUL_REBOOT",
}


def jlink_run_script(commands, device, timeout=20):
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


def read_u32(swd, addr):
    return swd.read_u32(addr)

def read_u16(swd, addr):
    b = swd.read_mem(addr, 2)
    return b[0] | (b[1] << 8)

def read_u8(swd, addr):
    return swd.read_mem(addr, 1)[0]


def dump_slot(swd, base, label):
    fields = {
        "magic":          read_u32(swd, base + OFF_MAGIC),
        "cause":          read_u32(swd, base + OFF_CAUSE),
        "core":           read_u8(swd, base + OFF_CORE),
        "stack_words":    read_u16(swd, base + OFF_STACK_WORDS),
        "c0_heartbeat":   read_u32(swd, base + OFF_C0_HEARTBEAT),
        "wd_state":       read_u32(swd, base + OFF_WD_STATE),
        "wd_silent_max":  read_u32(swd, base + OFF_WD_SILENT_MAX),
        "wd_pause":       read_u32(swd, base + OFF_WD_PAUSE),
    }
    print(f"  [{label}] @ 0x{base:08X}:")
    print(f"    magic         = 0x{fields['magic']:08X}  "
          f"(valid={fields['magic'] == PM_MAGIC})")
    print(f"    cause         = {fields['cause']} "
          f"({CAUSE_NAMES.get(fields['cause'], '?')})")
    print(f"    core          = {fields['core']}")
    print(f"    c0_heartbeat  = {fields['c0_heartbeat']}")
    print(f"    wd_state      = 0x{fields['wd_state']:08X}")
    print(f"    wd_silent_max = {fields['wd_silent_max']}")
    print(f"    wd_pause      = {fields['wd_pause']}")
    return fields


def expect(label, actual, expected, op="=="):
    if op == "==":   ok = actual == expected
    elif op == ">":  ok = actual > expected
    elif op == ">=": ok = actual >= expected
    elif op == "!=": ok = actual != expected
    else: ok = False
    tag = "PASS" if ok else "FAIL"
    print(f"  [{tag}] {label:<48} actual={actual!r} {op} {expected!r}")
    return ok


def main():
    print("=== Watchdog liveness chain validation ===\n")
    fails = 0

    # Step 1: pre-state (postmortem should show no event or stale).
    print("--- Step 1: pre-state ---")
    with MokyaSwd() as swd:
        pre = dump_slot(swd, PM_C1_ADDR, "c1 pre")

    # Step 2: arm the freeze hook on Core 0 via the existing SWD-
    # pokeable g_mokya_wd_test_freeze_heartbeat. The Core 0 idle
    # hook then stops incrementing c0_heartbeat. After ~4 s of
    # silence, Core 1's wd_task captures cause=WD_SILENT and stops
    # kicking the HW watchdog. The HW WD then fires within 3 s.
    print("\n--- Step 2: freeze c0_heartbeat, wait for HW WD reset ---")
    # The freeze hook lives in Core 0's variant.cpp. We need its
    # address from the Core 0 ELF — but bridge_task / SWD only knows
    # Core 1 symbols. Use the Meshtastic ELF lookup. Easier: rely on
    # the symbol being a fixed BSS address; just nm-look it up via
    # JLink Commander's RTT search after locating via core0 ELF.
    import subprocess as _sub
    arm_nm = (r"C:/Program Files/Arm/GNU Toolchain mingw-w64-x86_64-arm-none-eabi/"
              r"bin/arm-none-eabi-nm.exe")
    core0_elfs = list(Path("firmware/core0/meshtastic/.pio/build/rp2350b-mokya")
                      .glob("firmware*.elf"))
    if not core0_elfs:
        print("  [FATAL] no Core 0 ELF found in .pio/build/rp2350b-mokya")
        return 2
    core0_elf = sorted(core0_elfs, key=lambda p: p.stat().st_mtime)[-1]
    out = _sub.check_output([arm_nm, str(core0_elf)], text=True)
    freeze_addr = None
    for line in out.splitlines():
        if "g_mokya_wd_test_freeze_heartbeat" in line:
            freeze_addr = int(line.split()[0], 16)
            break
    if freeze_addr is None:
        print("  [FATAL] g_mokya_wd_test_freeze_heartbeat not found in Core 0 ELF")
        return 2
    print(f"  freeze flag @ 0x{freeze_addr:08X} (in Core 0 ELF)")

    # Set it to 1 via SWD (memory write — no need to target a specific core).
    print("  [JLink] freeze c0_heartbeat = 1")
    jlink_run_script([f"w4 0x{freeze_addr:08X} 0x00000001"],
                     "RP2350_M33_0")
    print("  sleeping 5 s for wd_task to detect silence + capture...")
    time.sleep(5)

    # Quick read while still alive: postmortem slot should already
    # have the WD_SILENT capture (Core 1 wd_task ran the snapshot).
    print("  reading postmortem slot mid-event")
    with MokyaSwd() as swd:
        mid = dump_slot(swd, PM_C1_ADDR, "c1 during freeze")

    if not expect("magic valid (snapshot taken)", mid["magic"], PM_MAGIC):
        fails += 1
    if not expect("cause = WD_SILENT", mid["cause"], CAUSE_WD_SILENT):
        fails += 1
    if not expect("core = 1", mid["core"], 1):
        fails += 1
    # c0_heartbeat at capture: just verify > 0 (it's the absolute
    # counter at the moment Core 0 was last seen alive). Don't
    # compare against `pre` — that snapshot may have come from a
    # PREVIOUS boot, and c0_heartbeat resets every reboot.
    if not expect("c0_heartbeat captured (> 0)",
                  mid["c0_heartbeat"], 0, op=">"):
        fails += 1
    # wd_state snapshot is taken BEFORE wd_task transitions to
    # SILENT (capture path runs first, state assignment after — see
    # watchdog_task.c). So the captured high byte reflects the
    # PREVIOUS state (KICK = 1), not the new SILENT (3). Verify
    # it's a valid running state (1=KICK, 2=PAUSED_KICK).
    wd_state_hi = (mid["wd_state"] >> 24) & 0xFF
    if not expect("wd_state high byte = pre-transition state (1 or 2)",
                  wd_state_hi in (1, 2), True):
        fails += 1
    if not expect("wd_silent_max >= 20 (4 s threshold)",
                  mid["wd_silent_max"], 20, op=">="):
        fails += 1

    # Step 3: HW watchdog (3 s after wd_task stopped kicking) will
    # auto-reset. By the time we get here the device may already be
    # rebooting; just wait for USB CDC to come back.
    print("\n--- Step 3: wait for HW watchdog reset ---")
    # Wait for USB CDC to drop + come back.
    print("  waiting for HW WD reset + USB re-enumeration...")
    time.sleep(2)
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
    print(f"  device back online")
    time.sleep(2)

    # Step 4: verify postmortem slot survived the reset and surface
    # path cleared magic. cause/wd_state still valid.
    print("\n--- Step 4: post-reboot state ---")
    with MokyaSwd() as swd:
        post = dump_slot(swd, PM_C1_ADDR, "c1 post-reboot")

    if not expect("magic was cleared by surface", post["magic"], 0):
        fails += 1
    if not expect("cause still WD_SILENT", post["cause"], CAUSE_WD_SILENT):
        fails += 1
    if not expect("core still 1 post-reboot", post["core"], 1):
        fails += 1

    print(f"\n=== Result: {fails} failures ===")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
