"""Core 0 HardFault postmortem capture validation.

Symmetric to test_l1_postmortem.py (Core 1) — verifies that the
Meshtastic-side fault handlers (firmware/core0/.../postmortem.cpp)
correctly capture into the postmortem_c0 slot at 0x2007FB00 when
Core 0 takes a fault.

Core 0 has no dedicated SWD-pokeable fault trigger (Core 1's
g_mokya_pm_test_force_fault is Core-1-only). Instead we induce the
fault directly via SWD register manipulation:
  1. Halt Core 0.
  2. Set Core 0's PC to an unmapped address with the Thumb bit
     cleared (e.g., 0xFFFFFFFE) — a Cortex-M PC without Thumb bit
     immediately raises UsageFault on the next instruction fetch.
  3. Resume Core 0. Fault handler runs → captures cause=USAGEFAULT
     (or HARDFAULT if forced) → mokya_pm_fault_capture_c0() writes
     postmortem_c0 → SYSRESETREQ → reboot.

Verifies on reboot:
  - postmortem c0 slot has cause ∈ {HARDFAULT, USAGEFAULT}
  - core = 0
  - pc / sp non-zero (stacked exception frame copied)
  - cfsr or hfsr non-zero (some fault status set)

Usage:
    python scripts/test_l1_postmortem_c0.py
"""
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore


JLINK = r"C:/Program Files/SEGGER/JLink_V932/JLink.exe"

PM_C0_ADDR = 0x2007FB00
PM_MAGIC   = 0xDEADC0DE

OFF_MAGIC       = 0x00
OFF_CAUSE       = 0x04
OFF_TIMESTAMP   = 0x08
OFF_CORE        = 0x0C
OFF_STACK_WORDS = 0x0E
OFF_PC          = 0x10
OFF_LR          = 0x14
OFF_SP          = 0x18
OFF_PSR         = 0x1C
OFF_CFSR        = 0x38
OFF_HFSR        = 0x3C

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


def read_u32(swd, addr): return swd.read_u32(addr)
def read_u16(swd, addr):
    b = swd.read_mem(addr, 2)
    return b[0] | (b[1] << 8)
def read_u8(swd, addr): return swd.read_mem(addr, 1)[0]


def dump_slot(swd, base, label):
    f = {
        "magic":       read_u32(swd, base + OFF_MAGIC),
        "cause":       read_u32(swd, base + OFF_CAUSE),
        "core":        read_u8(swd, base + OFF_CORE),
        "stack_words": read_u16(swd, base + OFF_STACK_WORDS),
        "pc":          read_u32(swd, base + OFF_PC),
        "sp":          read_u32(swd, base + OFF_SP),
        "lr":          read_u32(swd, base + OFF_LR),
        "psr":         read_u32(swd, base + OFF_PSR),
        "cfsr":        read_u32(swd, base + OFF_CFSR),
        "hfsr":        read_u32(swd, base + OFF_HFSR),
    }
    print(f"  [{label}] @ 0x{base:08X}:")
    print(f"    magic       = 0x{f['magic']:08X}  (valid={f['magic'] == PM_MAGIC})")
    print(f"    cause       = {f['cause']} ({CAUSE_NAMES.get(f['cause'], '?')})")
    print(f"    core        = {f['core']}")
    print(f"    stack_words = {f['stack_words']}")
    print(f"    pc          = 0x{f['pc']:08X}")
    print(f"    sp          = 0x{f['sp']:08X}")
    print(f"    lr          = 0x{f['lr']:08X}")
    print(f"    psr         = 0x{f['psr']:08X}")
    print(f"    cfsr        = 0x{f['cfsr']:08X}")
    print(f"    hfsr        = 0x{f['hfsr']:08X}")
    return f


def expect(label, actual, expected, op="=="):
    if op == "==": ok = actual == expected
    elif op == "!=": ok = actual != expected
    elif op == "in": ok = actual in expected
    elif op == ">": ok = actual > expected
    else: ok = False
    tag = "PASS" if ok else "FAIL"
    print(f"  [{tag}] {label:<48} actual={actual!r} {op} {expected!r}")
    return ok


def main():
    print("=== Core 0 fault postmortem chain validation ===\n")
    fails = 0

    print("--- Step 1: pre-state ---")
    with MokyaSwd() as swd:
        pre = dump_slot(swd, PM_C0_ADDR, "c0 pre")

    # Step 2: halt Core 0, force PC to an invalid address (no Thumb
    # bit), resume. The next instruction fetch raises UsageFault
    # which escalates to HardFault if USGFAULTENA isn't enabled.
    print("\n--- Step 2: halt Core 0 + force invalid PC + resume ---")
    print("  [JLink C0] halt + SetPC 0xFFFFFFFE + go")
    jlink_run_script(
        ["h",
         "SetPC 0xFFFFFFFE",     # Thumb bit clear → UsageFault on fetch
         "g"],
        "RP2350_M33_0")

    print("  waiting for fault → SYSRESETREQ → USB re-enumeration...")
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
    print("  device back online")
    time.sleep(2)

    # Step 3: verify postmortem c0 slot.
    print("\n--- Step 3: post-reboot state ---")
    with MokyaSwd() as swd:
        post = dump_slot(swd, PM_C0_ADDR, "c0 post")

    if not expect("magic was cleared by surface", post["magic"], 0):
        fails += 1
    # PC=0xFFFFFFFE high address triggers a MemManage IACCVIOL fault
    # (bit 0 of MMFSR). Accept any of the four hardware fault causes.
    if not expect("cause is a HW fault (HARDFAULT/MEMMANAGE/BUSFAULT/USAGEFAULT)",
                  post["cause"], (2, 3, 4, 5), op="in"):
        fails += 1
    if not expect("core == 0", post["core"], 0):
        fails += 1
    # PC field captures the offending instruction — for our injected
    # PC=0xFFFFFFFE that's exactly what we expect to see.
    if not expect("pc captured (matches injected 0xFFFFFFFE)",
                  post["pc"], 0xFFFFFFFE):
        fails += 1
    if not expect("sp != 0", post["sp"], 0, op="!="):
        fails += 1
    cfsr_or_hfsr = post["cfsr"] | post["hfsr"]
    if not expect("CFSR or HFSR non-zero (fault status set)",
                  cfsr_or_hfsr, 0, op="!="):
        fails += 1
    # stack_words: Core 0 may capture 0 if the SRAM bounds check
    # failed (legitimate; stacked frame may have been right at the
    # SRAM end). Just info, not gating.
    print(f"  [INFO] stack_words = {post['stack_words']}  "
          f"(0 means Core 0 fault path's bounds check excluded the "
          f"snapshot; non-fatal)")

    print(f"\n=== Result: {fails} failures ===")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
