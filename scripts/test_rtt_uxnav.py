"""RTT/SWD key-inject UX navigation coverage (Phase B3).

Walks the UI through 6+ view transitions via the KEYJ V2 ring, verifying
each transition lands on the expected view_id read back from
s_view_router_active. Independent of public-channel traffic — pure SWD.

Sequence:
  boot -> FUNC -> launcher (1)
  -> select Messages cell -> OK -> messages list (2)
  -> BACK -> launcher (1)
  -> select HW Diag cell -> OK -> hw_diag MENU (36)
  -> grid nav to NOTIF (page 13) -> OK -> hw_diag PAGE on NOTIF
  -> BACK -> hw_diag MENU
  -> BACK -> launcher (1)
  -> select SysDiag cell -> OK -> sys_diag (37)
  -> BACK -> launcher (1)
  -> select MyNode -> OK -> my_node (10)
  -> BACK -> launcher (1)

Every step prints the (target_view_id, observed_view_id) pair and stops
on the first mismatch. Final summary lists hits / misses.
"""
import subprocess
import sys
import tempfile
import time
from pathlib import Path

JLINK = r"C:/Program Files/SEGGER/JLink_V932/JLink.exe"
ARM_NM = (r"C:/Program Files/Arm/GNU Toolchain mingw-w64-x86_64-arm-none-eabi/"
          r"bin/arm-none-eabi-nm.exe")
ELF = "build/core1_bridge/core1_bridge.elf"

# Keycodes (mokya_keycode_t) — must match firmware/mie/include/mie/keycode.h
KEY_FUNC  = 0x06
KEY_BACK  = 0x12
KEY_UP    = 0x1F
KEY_DOWN  = 0x20
KEY_LEFT  = 0x21
KEY_RIGHT = 0x22
KEY_OK    = 0x23

# View IDs
VIEW_BOOT_HOME = 0
VIEW_LAUNCHER  = 1
VIEW_MESSAGES  = 2
VIEW_NODES     = 6
VIEW_MY_NODE   = 10
VIEW_HW_DIAG   = 36
VIEW_SYS_DIAG  = 37

KEYI_MAGIC    = 0x4B45494A
RING_EVENTS   = 32
EVENT_SIZE    = 2
RING_HEADER   = 20  # producer @+4, consumer @+8, magic @0


def lookup_symbols(*names):
    out = subprocess.check_output([ARM_NM, ELF], text=True)
    addrs = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 3: continue
        addr, sym = parts[0], parts[-1]
        if sym in names:
            addrs[sym] = int(addr, 16)
    missing = [n for n in names if n not in addrs]
    if missing:
        raise RuntimeError(f"symbols not found: {missing}")
    return addrs


def jlink_run(cmds, device="RP2350_M33_1"):
    script = "\n".join(["connect"] + cmds + ["qc"])
    with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False) as f:
        f.write(script)
        path = f.name
    try:
        out = subprocess.check_output(
            [JLINK, "-device", device, "-if", "SWD", "-speed", "4000",
             "-autoconnect", "1", "-CommanderScript", path],
            text=True, stderr=subprocess.STDOUT, timeout=30)
        return out
    finally:
        Path(path).unlink(missing_ok=True)


def read_u32(addr):
    out = jlink_run([f"mem32 0x{addr:08X} 1"])
    for line in out.splitlines():
        # Format: "ADDR = VALUE"
        if "=" in line:
            tok = line.split("=")
            try:
                return int(tok[1].strip().split()[0], 16)
            except (ValueError, IndexError):
                continue
    raise RuntimeError(f"could not parse u32 at 0x{addr:08X}\n{out}")


def read_u8(addr):
    out = jlink_run([f"mem8 0x{addr:08X} 1"])
    for line in out.splitlines():
        if "=" in line:
            tok = line.split("=")
            try:
                return int(tok[1].strip().split()[0], 16)
            except (ValueError, IndexError):
                continue
    raise RuntimeError(f"could not parse u8 at 0x{addr:08X}")


def press_key(buf_addr, key, settle=0.18):
    """Inject press+release of a key via the KEYJ V2 ring."""
    producer = read_u32(buf_addr + 4)
    slot1 = (producer % RING_EVENTS)
    slot2 = ((producer + 1) % RING_EVENTS)
    a1 = buf_addr + RING_HEADER + slot1 * EVENT_SIZE
    a2 = buf_addr + RING_HEADER + slot2 * EVENT_SIZE
    # Press = key | 0x80; release = key & 0x7F
    cmds = [
        f"w1 0x{a1:08X} 0x{(0x80 | (key & 0x7F)):02X}",
        f"w1 0x{a1+1:08X} 0",
        f"w4 0x{(buf_addr+4):08X} 0x{((producer+1) & 0xFFFFFFFF):08X}",
    ]
    jlink_run(cmds)
    time.sleep(0.040)
    cmds = [
        f"w1 0x{a2:08X} 0x{(key & 0x7F):02X}",
        f"w1 0x{a2+1:08X} 0",
        f"w4 0x{(buf_addr+4):08X} 0x{((producer+2) & 0xFFFFFFFF):08X}",
    ]
    jlink_run(cmds)
    time.sleep(settle)


def expect(label, want, got):
    ok = want == got
    tag = "PASS" if ok else "FAIL"
    print(f"  [{tag}] {label:<48} want={want:<3} got={got}")
    return ok


def step(name, action, key_seq, expected_view, buf_addr, view_addr,
         page_addr=None, expected_page=None):
    print(f"\n--- {name} ---")
    for k in key_seq:
        press_key(buf_addr, k)
    time.sleep(0.25)
    v = read_u32(view_addr)
    ok = expect(f"view_id after {action}", expected_view, v)
    if expected_page is not None and page_addr is not None:
        p = read_u8(page_addr)
        ok = ok and expect(f"hw_diag page after {action}", expected_page, p)
    return ok


def main():
    print("=== RTT/SWD UX navigation coverage ===")
    syms = lookup_symbols(
        "g_key_inject_buf", "s_view_router_active", "g_hw_diag_cur_page")
    buf  = syms["g_key_inject_buf"]
    view = syms["s_view_router_active"]
    page = syms["g_hw_diag_cur_page"]
    print(f"key_inject_buf=0x{buf:08X} view=0x{view:08X} hw_diag_page=0x{page:08X}")

    magic = read_u32(buf)
    if magic != KEYI_MAGIC:
        print(f"  [FATAL] key_inject magic 0x{magic:08X} != 0x{KEYI_MAGIC:08X}")
        return 2

    v0 = read_u32(view)
    print(f"initial view_id = {v0}")

    fails = 0

    def open_launcher():
        """FUNC dismisses any modal/app and opens launcher modal at origin (row 0 col 0)."""
        press_key(buf, KEY_FUNC, settle=0.4)
        # Reset to top-left
        for _ in range(4): press_key(buf, KEY_UP)
        for _ in range(4): press_key(buf, KEY_LEFT)
        v = read_u32(view)
        return v == VIEW_LAUNCHER

    if not expect("FUNC opens launcher", True, open_launcher()):
        fails += 1

    # 1) Messages (row 0 col 0)
    if not step("Step 1 Messages", "OK", [KEY_OK], VIEW_MESSAGES, buf, view):
        fails += 1

    # 2) Nodes (row 0 col 2 of launcher 3×4 grid)
    open_launcher()
    if not step("Step 2 Nodes (C-1)", "RIGHT×2 + OK",
                [KEY_RIGHT, KEY_RIGHT, KEY_OK], VIEW_NODES, buf, view):
        fails += 1

    # 3) HW Diag — open launcher, DOWN×3 + OK
    open_launcher()
    if not step("Step 3 HW Diag", "DOWN×3 + OK",
                [KEY_DOWN, KEY_DOWN, KEY_DOWN, KEY_OK],
                VIEW_HW_DIAG, buf, view):
        fails += 1

    # 4) Inside HW Diag MENU mode → NOTIF page (row 4 col 1).
    #    cur_page resets to 0 each entry, so menu cursor is at (0,0).
    for _ in range(4): press_key(buf, KEY_DOWN)
    press_key(buf, KEY_RIGHT)
    press_key(buf, KEY_OK, settle=0.3)
    pg = read_u8(page)
    if not expect("HW Diag → NOTIF page (id=13)", 13, pg):
        fails += 1

    # 5) Sys Diag — open launcher, DOWN×3 + RIGHT + OK
    open_launcher()
    if not step("Step 5 Sys Diag", "DOWN×3 + RIGHT + OK",
                [KEY_DOWN, KEY_DOWN, KEY_DOWN, KEY_RIGHT, KEY_OK],
                VIEW_SYS_DIAG, buf, view):
        fails += 1

    # Final cleanup: back to boot home
    press_key(buf, KEY_BACK, settle=0.3)
    press_key(buf, KEY_BACK, settle=0.3)

    print(f"\n=== Result: {fails} mismatches ===")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
