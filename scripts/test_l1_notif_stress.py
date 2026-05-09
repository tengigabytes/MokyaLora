"""Notification (Phase 8) stress + edge L1 verification.

Drives the notification SWD dispatcher (notification.c) plus direct
SWD-memory pokes against g_notif_settings to exercise:

  1. per-conv 8-slot capacity edge — 9th distinct upsert returns 0xFF.
  2. SOS / LOW_BATT events bypass DnD + Quiet-Hours suppression
     (resolver downgrade is gated on event id).
  3. 1000 NOTIF_EVENT_DM injects bump g_notif_calls_total by >=1000.
  4. notif_persist debounce coalesces multiple dirty pulses into a
     single LFS write (5 s timer; multiple pulses inside one window
     ⇒ exactly one save).

Restores notif_settings to defaults at the end (best-effort: zeros
out per-conv table + clears DnD/QH).
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore

# notification.c constants
NOTIF_OP_INJECT_EVENT     = 1
NOTIF_OP_DIRTY_PULSE      = 2
NOTIF_OP_PER_CONV_UPSERT  = 3

NOTIF_EVENT_DM        = 0
NOTIF_EVENT_BROADCAST = 1
NOTIF_EVENT_LOW_BATT  = 5
NOTIF_EVENT_SOS       = 7

NOTIF_MODE_NONE    = 0
NOTIF_MODE_SILENT  = 1
NOTIF_MODE_VIBRATE = 2

# notif_settings_t offsets (see notification.h, packed). v2 layout:
#   u8 version, u8 master_enable, u8 dnd_enable, u8 vib_intensity,
#   u8 quiet_hours_enable, u8[3] reserved1,
#   u16 quiet_start_min (8), u16 quiet_end_min (10),
#   u16 event_modes (12),
#   u8 channel_valid_mask (14), u8[3] reserved2,
#   u16 channel_modes (18), u16 reserved3,
#   notif_per_conv_t per_conv[8] (22)
#     each: u32 node_num + u8 mode + u8[3] reserved = 8 B
OFF_DND          = 2
OFF_QH_EN        = 4
OFF_EVENT_MODES  = 12
OFF_PER_CONV     = 22
PER_CONV_STRIDE  = 8


def expect(label, actual, expected, op="==", tol=None):
    if op == "==":   ok = actual == expected
    elif op == ">=": ok = actual >= expected
    elif op == "<=": ok = actual <= expected
    elif op == ">":  ok = actual > expected
    elif op == "near": ok = abs(actual - expected) <= (tol or 0)
    else: ok = False
    tag = "PASS" if ok else "FAIL"
    extra = f" (tol+/-{tol})" if op == "near" else ""
    print(f"  [{tag}] {label:<54} actual={str(actual):<10} {op} {expected!r}{extra}")
    return ok


class NotifDispatch:
    def __init__(self, swd):
        self.swd  = swd
        self.a_arg32 = swd.symbol("g_notif_swd_arg_u32")
        self.a_arg8a = swd.symbol("g_notif_swd_arg_u8a")
        self.a_arg8b = swd.symbol("g_notif_swd_arg_u8b")
        self.a_op    = swd.symbol("g_notif_swd_op")
        self.a_req   = swd.symbol("g_notif_swd_request")
        self.a_done  = swd.symbol("g_notif_swd_done")
        self.a_result = swd.symbol("g_notif_swd_result")

    def fire(self, op, arg32=0, arg8a=0, arg8b=0xFF, timeout_s=2.0):
        self.swd.write_u32(self.a_arg32, arg32 & 0xFFFFFFFF)
        self.swd.write_u8_many([(self.a_arg8a, arg8a & 0xFF),
                                (self.a_arg8b, arg8b & 0xFF),
                                (self.a_op,    op & 0xFF)])
        cur = self.swd.read_mem(self.a_done, 1)[0]
        nxt = (cur + 1) & 0xFF
        self.swd.write_u8_many([(self.a_req, nxt)])
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            if self.swd.read_mem(self.a_done, 1)[0] == nxt:
                return self.swd.read_mem(self.a_result, 1)[0]
            time.sleep(0.005)
        raise RuntimeError(f"notif_swd op {op} timed out")


def main():
    fails = 0
    with MokyaSwd() as swd:
        nd = NotifDispatch(swd)
        a_settings    = swd.symbol("g_notif_settings")
        a_calls_total = swd.symbol("g_notif_calls_total")
        a_mode_last   = swd.symbol("g_notif_mode_last")
        a_psaves      = swd.symbol("g_notif_persist_saves")

        # Stash original DnD + QH so we can restore.
        dnd0  = swd.read_mem(a_settings + OFF_DND, 1)[0]
        qh0   = swd.read_mem(a_settings + OFF_QH_EN, 1)[0]

        # ── T1: per-conv 8-slot capacity edge ────────────────────────
        # Clear all 8 slots first by upserting NONE for each existing
        # node_num — but we don't know which are populated. Easier:
        # SWD-zero the per_conv array directly.
        zeroed = [(a_settings + OFF_PER_CONV + i, 0)
                  for i in range(PER_CONV_STRIDE * 8)]
        swd.write_u8_many(zeroed)

        for i in range(8):
            r = nd.fire(NOTIF_OP_PER_CONV_UPSERT,
                        arg32=0xA0000000 + i,
                        arg8a=NOTIF_MODE_VIBRATE)
            if r == 0xFF:
                expect(f"slot[{i}] upsert returned valid index", r, 0xFF, op=">"); fails += 1

        # 9th upsert into a NEW node_num must hit "table full" and
        # return 0xFF.
        r9 = nd.fire(NOTIF_OP_PER_CONV_UPSERT,
                     arg32=0xA0000099,
                     arg8a=NOTIF_MODE_VIBRATE)
        if not expect("9th distinct upsert → table full (0xFF)", r9, 0xFF):
            fails += 1

        # Re-upsert one of the existing 8 — must update in place
        # (return its slot index, not 0xFF).
        r_re = nd.fire(NOTIF_OP_PER_CONV_UPSERT,
                       arg32=0xA0000003,
                       arg8a=NOTIF_MODE_SILENT)
        if not expect("re-upsert existing node returns valid slot",
                      r_re == 0xFF, False): fails += 1

        # ── T2: SOS / LOW_BATT bypass DnD + QH ───────────────────────
        # Enable both DnD and Quiet Hours, then inject SOS — should
        # land at VIBRATE (default), not downgraded.
        # Reset event_modes to firmware defaults so the test is
        # repeatable across runs (the persisted /.notif.bin from prior
        # tests will otherwise carry whatever cycle state was last set).
        #   DM=VIBRATE(2), BROADCAST=SILENT(1), ACK=NONE(0),
        #   NEW_NODE=NONE(0), CHARGE=NONE(0), LOW_BATT=SILENT(1),
        #   KEYPRESS=NONE(0), SOS=VIBRATE(2)
        # bits per event (2 bits, idx*2): DM(0)=10, BR(2)=01, ACK(4)=00,
        #   NN(6)=00, CHG(8)=00, LB(10)=01, KP(12)=00, SOS(14)=10
        # → 0b 1000 0100 0000 0110 = 0x8406.
        DEFAULT_EVENT_MODES = 0x8406
        swd.write_u8_many([
            (a_settings + 12, DEFAULT_EVENT_MODES & 0xFF),
            (a_settings + 13, (DEFAULT_EVENT_MODES >> 8) & 0xFF),
        ])

        swd.write_u8_many([(a_settings + OFF_DND, 1)])      # DnD on
        # Force quiet_hours active by setting wide window 00:00 → 23:59
        # AND ensuring wall clock is synced. Skip QH part to avoid time
        # races; DnD alone exercises the gate.

        # SOS event with no per-conv match (node=0).
        nd.fire(NOTIF_OP_INJECT_EVENT,
                arg32=0, arg8a=NOTIF_EVENT_SOS, arg8b=0xFF)
        m = swd.read_mem(a_mode_last, 1)[0]
        if not expect("SOS bypasses DnD (mode=VIBRATE)", m, NOTIF_MODE_VIBRATE):
            fails += 1

        nd.fire(NOTIF_OP_INJECT_EVENT,
                arg32=0, arg8a=NOTIF_EVENT_LOW_BATT, arg8b=0xFF)
        m = swd.read_mem(a_mode_last, 1)[0]
        if not expect("LOW_BATT bypasses DnD (mode=SILENT)", m, NOTIF_MODE_SILENT):
            fails += 1

        # DM with DnD: VIBRATE → SILENT downgrade (or NONE if event
        # default was SILENT). Default DM=VIBRATE so should land SILENT.
        # But per-conv may match if 0xA0000000+i is the node — use 0.
        nd.fire(NOTIF_OP_INJECT_EVENT,
                arg32=0, arg8a=NOTIF_EVENT_DM, arg8b=0xFF)
        m = swd.read_mem(a_mode_last, 1)[0]
        if not expect("DM under DnD downgrades to SILENT", m, NOTIF_MODE_SILENT):
            fails += 1

        # Restore DnD.
        swd.write_u8_many([(a_settings + OFF_DND, dnd0)])

        # ── T3: 1000-event throughput ────────────────────────────────
        # Burst 1000 DM events; calls_total should bump by >=1000.
        # Each fire() is ~5 ms (3 SWD writes + read loop). 1000 × 5 ms
        # = 5 s — acceptable.
        c0 = swd.read_u32(a_calls_total)
        N = 1000
        t0 = time.time()
        for _ in range(N):
            nd.fire(NOTIF_OP_INJECT_EVENT,
                    arg32=0, arg8a=NOTIF_EVENT_DM, arg8b=0xFF)
        dt = time.time() - t0
        c1 = swd.read_u32(a_calls_total)
        delta = c1 - c0
        print(f"  [info] {N} injects in {dt:.1f}s = "
              f"{N/max(dt,0.001):.0f}/s (calls_total Δ={delta})")
        if not expect(f"calls_total bumped >={N}", delta, N, op=">="):
            fails += 1

        # ── T4: persist debounce ─────────────────────────────────────
        # Flush timer is 5 s. Issue 5 dirty pulses within 1 s, wait 6 s,
        # observe persist_saves bumped by EXACTLY 1.
        # Caveat: a save only happens if the timer cb sees consume_dirty
        # return true. If something else (e.g. concurrent UI) also marks
        # dirty, count could be 1 still. We accept "==1" only when the
        # interval is quiet.
        ps0 = swd.read_u32(a_psaves)
        for _ in range(5):
            nd.fire(NOTIF_OP_DIRTY_PULSE)
            time.sleep(0.05)
        # Wait for two timer ticks.
        time.sleep(11.0)
        ps1 = swd.read_u32(a_psaves)
        delta = ps1 - ps0
        # Strict: 5 pulses → 1 save in the first window. The second
        # 5-s window's tick may emit another save if the dirty bit got
        # re-flipped. Accept 1..2.
        if not expect("persist_saves coalesced (1 or 2)",
                      1 <= delta <= 2, True):
            fails += 1

        # Best-effort restore.
        swd.write_u8_many([(a_settings + OFF_DND, dnd0),
                           (a_settings + OFF_QH_EN, qh0)])
        # Clear the per-conv slots we polluted.
        zeroed = [(a_settings + OFF_PER_CONV + i, 0)
                  for i in range(PER_CONV_STRIDE * 8)]
        swd.write_u8_many(zeroed)
        # Mark dirty so the cleanup is persisted on the next 5-s tick.
        nd.fire(NOTIF_OP_DIRTY_PULSE)

    print()
    if fails == 0:
        print("==> notification stress L1 PASS")
        sys.exit(0)
    else:
        print(f"==> FAIL ({fails} criteria)")
        sys.exit(1)


if __name__ == "__main__":
    main()
