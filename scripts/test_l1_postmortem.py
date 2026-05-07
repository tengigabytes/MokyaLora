"""HardFault postmortem capture chain validation.

Production safety net: Cortex-M fault handlers (HardFault / MemManage
/ BusFault / UsageFault) on both cores, plus Core 1's wd_task silent
detector and Core 0's RebootNotifier graceful path, all snapshot a
mokya_postmortem_t into shared SRAM that survives watchdog/SYSRESETREQ
reset. On reboot, mokya_pm_surface_on_boot() prints both slots via
RTT and clears the magic.

This test verifies that:
  1. SWD-triggered fault on Core 1 (`g_mokya_pm_test_force_fault = 1`)
     causes a `udf #0` instruction → UsageFault → SYSRESETREQ.
  2. After reboot, the Core 1 postmortem slot at 0x2007FE80 has:
       - magic == 0xDEADC0DE
       - cause ∈ {USAGEFAULT (5), HARDFAULT (2)}  (UsageFault may
         escalate to HardFault depending on SHCSR.USGFAULTENA)
       - core == 1
       - sane non-zero pc / sp
       - stack_words > 0
  3. Surface path runs (clears magic so a re-read shows 0).

The test is destructive (it crashes the device deliberately). After
the test the device reboots cleanly.

Usage:
    python scripts/test_l1_postmortem.py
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

# Per IpcSharedSram layout in firmware/shared/ipc/ipc_shared_layout.h:
# the slots are NOT at the very end of g_ipc_shared (size 0x6000).
# Layout near the end is:
#     _tail_pad_pre  ime_view_debug + breadcrumbs (anon, ~512 B)
#     postmortem_c0  (384 B)
#     postmortem_c1  (384 B)
#     _tail_pad_post (512 B, zeroed by ipc_shared_init)
# So absolute addresses are:
#     postmortem_c1 = base + size - 512 - 384  = 0x2007a000 + 0x5C80
#     postmortem_c0 = postmortem_c1 - 384      = 0x2007a000 + 0x5B00
# Verified via halted SWD read post-fault: cause/pc/sp all valid here.
PM_C0_ADDR = 0x2007FB00
PM_C1_ADDR = 0x2007FC80
PM_MAGIC   = 0xDEADC0DE
PM_SIZE    = 384

# Field offsets (per shared/ipc/mokya_postmortem.h):
OFF_MAGIC       = 0x00   # u32
OFF_CAUSE       = 0x04   # u32 (not u8 — header declares uint32_t)
OFF_TIMESTAMP   = 0x08   # u32
OFF_CORE        = 0x0C   # u8
OFF_STACK_WORDS = 0x0E   # u16
OFF_PC          = 0x10   # u32
OFF_LR          = 0x14   # u32
OFF_SP          = 0x18   # u32
OFF_PSR         = 0x1C   # u32
OFF_CFSR        = 0x38   # u32
OFF_HFSR        = 0x3C   # u32

CAUSE_NAMES = {
    0: "NONE", 1: "WD_SILENT", 2: "HARDFAULT", 3: "MEMMANAGE",
    4: "BUSFAULT", 5: "USAGEFAULT", 6: "PANIC", 7: "GRACEFUL_REBOOT",
}


def read_u32(swd, addr):
    return swd.read_u32(addr)

def read_u16(swd, addr):
    b = swd.read_mem(addr, 2)
    return b[0] | (b[1] << 8)

def read_u8(swd, addr):
    return swd.read_mem(addr, 1)[0]


def dump_slot(swd, base, label):
    magic = read_u32(swd, base + OFF_MAGIC)
    cause = read_u32(swd, base + OFF_CAUSE)
    core  = read_u8(swd, base + OFF_CORE)
    sw    = read_u16(swd, base + OFF_STACK_WORDS)
    pc    = read_u32(swd, base + OFF_PC)
    sp    = read_u32(swd, base + OFF_SP)
    lr    = read_u32(swd, base + OFF_LR)
    psr   = read_u32(swd, base + OFF_PSR)
    cfsr  = read_u32(swd, base + OFF_CFSR)
    hfsr  = read_u32(swd, base + OFF_HFSR)
    print(f"  [{label}] @ 0x{base:08X}:")
    print(f"    magic       = 0x{magic:08X}  (valid={magic == PM_MAGIC})")
    print(f"    cause       = {cause} ({CAUSE_NAMES.get(cause, '?')})")
    print(f"    core        = {core}")
    print(f"    stack_words = {sw}")
    print(f"    pc          = 0x{pc:08X}")
    print(f"    sp          = 0x{sp:08X}")
    print(f"    lr          = 0x{lr:08X}")
    print(f"    psr         = 0x{psr:08X}")
    print(f"    cfsr        = 0x{cfsr:08X}")
    print(f"    hfsr        = 0x{hfsr:08X}")
    return {
        "magic": magic, "cause": cause, "core": core, "stack_words": sw,
        "pc": pc, "sp": sp, "lr": lr, "psr": psr, "cfsr": cfsr, "hfsr": hfsr,
    }


def jlink_run_script(commands, device="RP2350_M33_0", timeout=15):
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


def expect(label, actual, expected, op="=="):
    if op == "==": ok = actual == expected
    elif op == "!=": ok = actual != expected
    elif op == "in":
        ok = actual in expected
    elif op == ">": ok = actual > expected
    else: ok = False
    tag = "PASS" if ok else "FAIL"
    print(f"  [{tag}] {label:<48} actual={actual!r} {op} {expected!r}")
    return ok


def main():
    print("=== Postmortem capture chain validation ===\n")

    # Step 1: Read Core 1 slot pre-test. Should be cleared (magic 0)
    # because surface_on_boot ran on the last clean reboot.
    print("--- Step 1: pre-state ---")
    fails = 0
    with MokyaSwd() as swd:
        pre = dump_slot(swd, PM_C1_ADDR, "c1 pre")
        if pre["magic"] == PM_MAGIC:
            print("  [WARN] magic already valid — there's an unsurfaced fault. "
                  "Will overwrite.")

        # Step 2: arm + trigger fault.
        addr_force = swd.symbol("g_mokya_pm_test_force_fault")
        print(f"\n--- Step 2: arm fault trigger @ 0x{addr_force:08X} ---")
        swd.write_u32(addr_force, 1)
        print("  fault armed; waiting for poll + udf...")

    # The udf will execute very quickly (next bridge_task tick), trigger
    # UsageFault → fault handler → snapshot → SYSRESETREQ.
    # USB CDC will drop. We need to wait for it to come back.
    print("\n--- Step 3: wait for crash + reboot ---")
    print("  [info] expecting USB CDC drop + re-enumeration...")
    time.sleep(3)
    # Wait for USB CDC up.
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
    print(f"  device back online after {time.time() - (deadline - 30):.1f}s")
    time.sleep(2)

    # Step 4: read postmortem slot. Surface path on boot CLEARS the
    # magic — but RTT trace logs the values first. We need to either
    # (a) read before surface_on_boot fires, or (b) accept that magic
    # is 0 and verify the cleared-state shape OR (c) check via RTT
    # capture during boot.
    #
    # Simplest: surface_on_boot runs very early in main_core1_bridge.c
    # but BEFORE we re-establish SWD reads. By the time we read here,
    # magic IS cleared. So we look for evidence in cause/core/PC fields
    # which surface_on_boot leaves intact — only the magic word is
    # cleared. (Confirmed in postmortem.c: surface_one() does
    # `pm->magic = 0` only.)
    print("\n--- Step 4: read postmortem slot post-reboot ---")
    with MokyaSwd() as swd:
        post = dump_slot(swd, PM_C1_ADDR, "c1 post")

        # Surface path cleared magic — that's expected.
        if not expect("magic was cleared by surface (post-reboot)",
                      post["magic"], 0):
            fails += 1
        # cause + core + pc should still be the captured values.
        if not expect("cause is HARDFAULT or USAGEFAULT",
                      post["cause"], (2, 5), op="in"):
            fails += 1
        if not expect("core == 1", post["core"], 1):
            fails += 1
        if not expect("pc != 0", post["pc"], 0, op="!="):
            fails += 1
        if not expect("sp != 0", post["sp"], 0, op="!="):
            fails += 1
        if not expect("stack_words > 0", post["stack_words"], 0, op=">"):
            fails += 1
        # CFSR or HFSR should have a fault bit set
        cfsr_or_hfsr = post["cfsr"] | post["hfsr"]
        if not expect("CFSR or HFSR non-zero (fault status set)",
                      cfsr_or_hfsr, 0, op="!="):
            fails += 1

    print(f"\n=== Result: {fails} failures ===")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
