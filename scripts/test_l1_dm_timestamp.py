"""DM UTC unix-second timestamp (Phase 9b) L1 verification.

Drives the inbound DM injection trigger (dm_persist.c) at known wall-
clock states and reads back the captured dm_msg_t.epoch via the
existing query trigger. Verifies:

  1. Pre-sync ingest: wall_clock_now_unix() returns 0 → ingested
     epoch == 0.
  2. Post-sync ingest: epoch matches the wall_clock anchor (within
     5 s tolerance for timer-tick granularity).
  3. ack_epoch ordering: when an outbound DM is acked, ack_epoch
     >= the message's own epoch.

Reuses the outbound argument slots (peer / packet_id / text / text_len)
since the firmware aliases them; the test serialises inbound vs
outbound paths.
"""
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mokya_swd import MokyaSwd  # type: ignore

# Wall-clock dispatcher op-codes (must match wall_clock.c).
WC_OP_SET_UNIX = 1
WC_OP_FLUSH    = 2

DM_ACK_DELIVERED = 2

PEER_ID  = 0x4D4F4B41   # 'MOKA'
PACKET_ID = 0xCAFE9B01


def expect(label, actual, expected, op="==", tol=None):
    if op == "==": ok = actual == expected
    elif op == ">=": ok = actual >= expected
    elif op == "<=": ok = actual <= expected
    elif op == ">": ok = actual > expected
    elif op == "near": ok = abs(actual - expected) <= (tol or 0)
    else: ok = False
    tag = "PASS" if ok else "FAIL"
    extra = f" (tol+/-{tol})" if op == "near" else ""
    print(f"  [{tag}] {label:<54} actual={str(actual):<14} {op} {expected!r}{extra}")
    return ok


def write_text_to_diag(swd, text_bytes):
    addr = swd.symbol("g_dm_persist_last_text")
    swd.write_u8_many([(addr + i, b) for i, b in enumerate(text_bytes)])


def fire_wc(swd, op, arg):
    a_arg  = swd.symbol("g_wc_swd_arg")
    a_op   = swd.symbol("g_wc_swd_op")
    a_req  = swd.symbol("g_wc_swd_request")
    a_done = swd.symbol("g_wc_swd_done")
    swd.write_u32(a_arg, arg & 0xFFFFFFFF)
    swd.write_u8_many([(a_op, op)])
    cur = swd.read_mem(a_done, 1)[0]
    nxt = (cur + 1) & 0xFF
    swd.write_u8_many([(a_req, nxt)])
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if swd.read_mem(a_done, 1)[0] == nxt: return
        time.sleep(0.02)
    raise RuntimeError(f"wc op {op} timed out")


def inject_inbound(swd, peer_id, seq, text):
    """Inbound DM via the Phase 9b trigger. Reuses the outbound arg
    slots (peer + text + text_len + packet_id-as-seq)."""
    text_bytes = text.encode("utf-8")
    write_text_to_diag(swd, text_bytes)
    swd.write_u32(swd.symbol("g_dm_inject_outbound_peer"), peer_id)
    # outbound_packet_id field is repurposed as inbound seq — see
    # dm_persist.c poll handler.
    swd.write_u32(swd.symbol("g_dm_inject_outbound_packet_id"), seq)
    addr_len = swd.symbol("g_dm_inject_outbound_text_len")
    n = len(text_bytes)
    swd.write_u8_many([(addr_len, n & 0xFF), (addr_len + 1, (n >> 8) & 0xFF)])
    a_req  = swd.symbol("g_dm_inject_inbound_request")
    a_done = swd.symbol("g_dm_inject_inbound_done")
    cur = swd.read_mem(a_done, 1)[0]
    nxt = (cur + 1) & 0xFF
    swd.write_u8_many([(a_req, nxt)])
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if swd.read_mem(a_done, 1)[0] == nxt: return
        time.sleep(0.02)
    raise RuntimeError("inbound inject timed out")


def inject_outbound(swd, peer_id, packet_id, text, want_ack=True):
    text_bytes = text.encode("utf-8")
    write_text_to_diag(swd, text_bytes)
    swd.write_u32(swd.symbol("g_dm_inject_outbound_peer"), peer_id)
    swd.write_u32(swd.symbol("g_dm_inject_outbound_packet_id"), packet_id)
    swd.write_u8_many([(swd.symbol("g_dm_inject_outbound_want_ack"),
                        1 if want_ack else 0)])
    addr_len = swd.symbol("g_dm_inject_outbound_text_len")
    n = len(text_bytes)
    swd.write_u8_many([(addr_len, n & 0xFF), (addr_len + 1, (n >> 8) & 0xFF)])
    a_req  = swd.symbol("g_dm_inject_outbound_request")
    a_done = swd.symbol("g_dm_inject_outbound_done")
    cur = swd.read_u32(a_done)
    new_req = cur + 1
    swd.write_u32(a_req, new_req)
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if swd.read_u32(a_done) == new_req: return
        time.sleep(0.02)
    raise RuntimeError("outbound inject timed out")


def inject_ack(swd, packet_id, state):
    swd.write_u32(swd.symbol("g_dm_inject_ack_packet_id"), packet_id)
    swd.write_u8_many([(swd.symbol("g_dm_inject_ack_state"), state & 0xFF)])
    a_req  = swd.symbol("g_dm_inject_ack_request")
    a_done = swd.symbol("g_dm_inject_ack_done")
    cur = swd.read_u32(a_done)
    new_req = cur + 1
    swd.write_u32(a_req, new_req)
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if swd.read_u32(a_done) == new_req: return
        time.sleep(0.02)
    raise RuntimeError("ack inject timed out")


def query_msg(swd, peer_id, idx):
    swd.write_u32(swd.symbol("g_dm_query_peer_id"), peer_id)
    swd.write_u8_many([(swd.symbol("g_dm_query_idx"), idx & 0xFF)])
    a_req  = swd.symbol("g_dm_query_request")
    a_done = swd.symbol("g_dm_query_done")
    cur = swd.read_u32(a_done)
    new_req = cur + 1
    swd.write_u32(a_req, new_req)
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if swd.read_u32(a_done) == new_req: break
        time.sleep(0.02)
    else:
        raise RuntimeError("query timeout")
    ok = swd.read_mem(swd.symbol("g_dm_query_ok"), 1)[0]
    if not ok: return None
    return {
        "epoch":     swd.read_u32(swd.symbol("g_dm_persist_last_epoch")),
        "ack_epoch": swd.read_u32(swd.symbol("g_dm_persist_last_ack_epoch")),
        "outbound":  swd.read_mem(swd.symbol("g_dm_persist_last_outbound"), 1)[0],
        "ack_state": swd.read_mem(swd.symbol("g_dm_persist_last_ack_state"), 1)[0],
    }


def main():
    fails = 0
    with MokyaSwd() as swd:
        a_synced = swd.symbol("g_wc_synced")

        # Snapshot original synced state. Note: we cannot un-set the
        # wall clock from SWD (no API); for the "pre-sync" test we
        # need synced==0, which only happens on a fresh boot. If the
        # board is already synced (most likely), we mark the pre-sync
        # check as skipped and only verify post-sync.
        synced_before = swd.read_mem(a_synced, 1)[0]
        print(f"  [info] g_wc_synced at start = {synced_before}")

        # ── T1: pre-sync ingest -> epoch == 0 ────────────────────────
        if synced_before == 0:
            inject_inbound(swd, PEER_ID, seq=1, text="pre-sync hello")
            time.sleep(0.10)
            m = query_msg(swd, PEER_ID, 0)
            if m is None:
                expect("pre-sync inbound stored", False, True); fails += 1
            else:
                if not expect("pre-sync epoch == 0", m["epoch"], 0):
                    fails += 1
        else:
            print("  [skip] pre-sync test: clock already synced")

        # ── T2: post-sync ingest -> epoch ~= anchor ──────────────────
        anchor = 1777939200    # 2026-05-01 00:00:00 UTC
        fire_wc(swd, WC_OP_SET_UNIX, anchor)
        time.sleep(0.05)
        inject_inbound(swd, PEER_ID, seq=2, text="post-sync hello")
        time.sleep(0.10)
        # Latest message is at idx (count-1); but with 2 messages
        # in the ring (or 1 if pre-sync skipped), grab idx -- read
        # both 0 and 1 to find one with epoch != 0.
        m_post = None
        for idx in range(2):
            m = query_msg(swd, PEER_ID, idx)
            if m and m["epoch"] != 0:
                m_post = m
                break
        if m_post is None:
            expect("post-sync inbound has non-zero epoch", False, True)
            fails += 1
        else:
            # Anchor was set ~150 ms ago. Allow 5 s tolerance for
            # tick-period rounding + bridge_task latency.
            if not expect("post-sync epoch near anchor",
                          m_post["epoch"], anchor, op="near", tol=5):
                fails += 1

        # ── T3: ack_epoch ordering ───────────────────────────────────
        # Outbound DM, then inject DELIVERED ack. Verify ack_epoch >=
        # m.epoch and ack_epoch close to "now".
        # First wait at least 2 s so the outbound msg's epoch is
        # measurably older than the ack_epoch.
        inject_outbound(swd, PEER_ID, PACKET_ID, "ping", want_ack=True)
        time.sleep(2.5)
        inject_ack(swd, PACKET_ID, DM_ACK_DELIVERED)
        time.sleep(0.10)
        # Latest outbound is the most-recent ring entry; query each
        # idx looking for outbound + matching packet_id.
        m_out = None
        for idx in range(8):
            m = query_msg(swd, PEER_ID, idx)
            if m is None: break
            if m["outbound"] and m["ack_state"] == DM_ACK_DELIVERED:
                m_out = m
                # Also fetch packet_id to confirm match.
                pkt = swd.read_u32(swd.symbol("g_dm_persist_last_packet_id"))
                if pkt == PACKET_ID:
                    break
                m_out = None
        if m_out is None:
            expect("delivered outbound found", False, True); fails += 1
        else:
            if not expect("ack_state == DELIVERED",
                          m_out["ack_state"], DM_ACK_DELIVERED): fails += 1
            if not expect("epoch > 0 (synced when sent)",
                          m_out["epoch"], 0, op=">"): fails += 1
            if not expect("ack_epoch >= epoch",
                          m_out["ack_epoch"], m_out["epoch"], op=">="):
                fails += 1
            # ack_epoch should be ~2.5 s after the send.
            if not expect("ack_epoch within 1..10s of epoch",
                          1 <= (m_out["ack_epoch"] - m_out["epoch"]) <= 10,
                          True): fails += 1

    print()
    if fails == 0:
        print("==> DM timestamp L1 PASS")
        sys.exit(0)
    else:
        print(f"==> FAIL ({fails} criteria)")
        sys.exit(1)


if __name__ == "__main__":
    main()
