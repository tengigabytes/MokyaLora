"""LFS metadata-corrupt → auto-format recovery (M-4).

Procedure:
  1. Snapshot the current g_c1_storage_format_count (baseline).
  2. Halt MCU. Use J-Link `erase` to wipe the first LFS block at
     0x10C20000 — that's where LFS keeps its superblock + initial
     journal pages. The wipe sets every byte to 0xFF.
  3. Reset + g. The SoC reboots into c1_storage_init().
  4. Verify on reboot:
       - g_c1_storage_format_count incremented by 1 (mount failed →
         auto-format kicked in)
       - g_c1_storage_st_failures == 0 (fresh LFS still passes the
         self_test battery)
       - g_c1_storage_blocks_used resets to a small value

Production-relevant: any flash-corruption event (cosmic-ray bit-flip,
fab defect, brown-out during erase) should leave the firmware bootable
and recover storage automatically rather than bricking.

⚠️ DESTRUCTIVE TEST. Wipes /.draft_*, /.dm_*, /.mie_lru.bin,
/.notif.bin, /.waypoints, /clock.bin. Runs c1_storage_self_test which
also writes/deletes a few files. Acceptable for HW-in-the-loop testing.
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

# LFS region per firmware/core1/src/storage/lfs_blockdev.h
LFS_REGION_XIP_BASE = 0x10C20000
LFS_BLOCK_SIZE      = 0x1000        # 4 KB


def jlink_run(commands, device="RP2350_M33_0", timeout=20):
    with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False) as f:
        f.write("connect\n" + "\n".join(commands) + "\nqc\n")
        path = f.name
    try:
        out = subprocess.check_output(
            [JLINK, "-device", device, "-if", "SWD", "-speed", "4000",
             "-autoconnect", "1", "-CommanderScript", path],
            text=True, stderr=subprocess.STDOUT, timeout=timeout)
        return out
    finally:
        Path(path).unlink(missing_ok=True)


def jlink_erase_block(addr, size=LFS_BLOCK_SIZE):
    """Halt + erase one flash block + leave halted (caller resets)."""
    end = addr + size - 1
    return jlink_run(["h", f"erase 0x{addr:08X} 0x{end:08X}"])


def jlink_reset_run():
    return jlink_run(["r", "g"])


def wait_for_boot(swd, deadline_s=30):
    a_magic = swd.symbol("g_c1_storage_st_magic")
    deadline = time.time() + deadline_s
    while time.time() < deadline:
        try:
            m = swd.read_u32(a_magic)
            if m == 0x53544F50:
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


def expect(label, actual, expected, op="=="):
    if op == "==": ok = actual == expected
    elif op == ">": ok = actual > expected
    elif op == ">=": ok = actual >= expected
    else: ok = False
    tag = "PASS" if ok else "FAIL"
    print(f"  [{tag}] {label:<40} actual={actual!r} {op} {expected!r}")
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--addr", type=lambda x: int(x, 0),
                    default=LFS_REGION_XIP_BASE,
                    help="flash addr to corrupt (default LFS superblock)")
    args = ap.parse_args()

    print(f"=== M-4 LFS metadata corrupt → auto-format ===")
    print(f"Target flash addr: 0x{args.addr:08X} "
          f"({LFS_BLOCK_SIZE} B block, LFS superblock)")
    fails = 0

    # Step 1: snapshot pre-state.
    with MokyaSwd() as swd:
        if not wait_for_boot(swd):
            print("  [FATAL] device not in stable state at start")
            return 2
        pre = snap(swd)
        print(f"\nPRE-state:  format_count={pre['format_count']}  "
              f"st_passes={pre['st_passes']}  blocks_used={pre['blocks_used']}")

    # Step 2: halt + erase.
    print(f"\n[JLink] erase 0x{args.addr:08X} for {LFS_BLOCK_SIZE} B...")
    try:
        out = jlink_erase_block(args.addr)
        # JLink prints "Erase done." on success
        if "rase" in out and "ailed" not in out.lower():
            print("  erase: OK")
        else:
            print(f"  [FAIL] erase output unexpected: ...{out[-200:]}")
            fails += 1
    except subprocess.CalledProcessError as e:
        print(f"  [FAIL] erase failed: {e}")
        return 2

    # Step 3: reset + run.
    print("\n[JLink] r + g")
    jlink_reset_run()

    # Step 4: verify recovery.
    print("\nWaiting for boot...")
    with MokyaSwd() as swd:
        if not wait_for_boot(swd, deadline_s=45):
            print("  [FAIL] device did not finish boot self_test in 45 s — "
                  "auto-format may have hung or LFS init failed catastrophically")
            return 1
        post = snap(swd)
        print(f"\nPOST-state: format_count={post['format_count']}  "
              f"st_passes={post['st_passes']}  st_failures={post['st_failures']}  "
              f"blocks_used={post['blocks_used']}")

        # The auto-format must have happened (format_count up by 1+).
        if not expect("format_count incremented",
                      post["format_count"] - pre["format_count"], 1, op=">="):
            fails += 1
        # Fresh LFS still passes self_test.
        if not expect("self_test failures == 0", post["st_failures"], 0):
            fails += 1
        if not expect("self_test passes > 0", post["st_passes"], 0, op=">"):
            fails += 1
        # blocks_used should be small after a fresh format — exact value
        # depends on what self_test wrote, but should be ≪ pre-state if
        # there was meaningful user data before.
        if not expect("blocks_used reasonable (< 32)",
                      post["blocks_used"], 32, op="<="):
            print(f"    note: pre={pre['blocks_used']} post={post['blocks_used']}")
            # not fatal — depends on what self_test left

    print(f"\n=== Result: {fails} failures ===")
    return 0 if fails == 0 else 1


# expect helper: support `<=`
def _patch():
    global expect
    orig = expect
    def expect2(label, actual, expected, op="=="):
        if op == "<=":
            ok = actual <= expected
            tag = "PASS" if ok else "FAIL"
            print(f"  [{tag}] {label:<40} actual={actual!r} <= {expected!r}")
            return ok
        return orig(label, actual, expected, op)
    expect = expect2
_patch()


if __name__ == "__main__":
    sys.exit(main())
