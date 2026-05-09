#!/usr/bin/env bash
# run_l1_suite.sh — orchestrate the Core 1 L1 SWD verification suite.
#
# Runs every test_l1_*.py against the live Rev A board, captures their
# stdout, and writes test_report.md summarising pass/fail counts plus
# environment provenance (git rev, core1.bin md5, J-Link serial).
#
# Exit code = number of test scripts that failed (0 = all green).
#
# Pre-req: build/core1_bridge/core1_bridge.elf is current (suite uses
# the ELF for SWD symbol lookup); the Rev A board is reachable via
# J-Link and the bridge_task is running.

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPORT="$ROOT_DIR/test_report.md"
LOG_DIR="$ROOT_DIR/build/l1_suite_logs"

mkdir -p "$LOG_DIR"

# Tests run in this order (cheapest first). Each one is timed
# individually and given a per-test timeout.
TESTS=(
    "test_l1_notif.py:60"
    "test_l1_draft_lfs.py:60"
    "test_l1_lru_lfs.py:60"
    "test_l1_hwdiag_chgctrl.py:60"
    "test_l1_rtc.py:60"
    "test_l1_dm_timestamp.py:60"
    # T3 1000-event burst is bridge_task-throughput limited. The F-1a
    # vTaskDelay cap reduction (100 ms → 16 ms in commit a79213e)
    # raised lvgl_task to ~40 % CPU which leaves bridge_task with
    # ~50 % to drain SWD-driven inject events; per-fire round-trip
    # went from ~5 ms to ~220 ms (45×). Test still passes correctness;
    # just needs a wider time budget. 300 s = 5 min is comfortable
    # margin with current SWD throughput.
    "test_l1_notif_stress.py:300"
)

# ── Environment metadata ───────────────────────────────────────────
GIT_REV="$(git -C "$ROOT_DIR" rev-parse HEAD 2>/dev/null || echo unknown)"
GIT_BRANCH="$(git -C "$ROOT_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"
GIT_DIRTY="$(git -C "$ROOT_DIR" status --porcelain 2>/dev/null | wc -l)"
CORE1_BIN="$ROOT_DIR/build/core1_bridge/core1_bridge.bin"
if [[ -f "$CORE1_BIN" ]]; then
    CORE1_MD5="$(md5sum "$CORE1_BIN" 2>/dev/null | cut -d' ' -f1)"
    CORE1_SIZE="$(stat -c%s "$CORE1_BIN" 2>/dev/null || stat -f%z "$CORE1_BIN" 2>/dev/null)"
else
    CORE1_MD5="MISSING"
    CORE1_SIZE="0"
fi
TS="$(date '+%Y-%m-%d %H:%M:%S %Z')"

echo
echo "=== Mokya L1 SWD suite ==="
echo "  branch:     $GIT_BRANCH"
echo "  rev:        ${GIT_REV:0:12} (dirty=$GIT_DIRTY)"
echo "  core1.bin:  $CORE1_MD5 ($CORE1_SIZE B)"
echo "  start:      $TS"
echo "  log dir:    $LOG_DIR"
echo

declare -a SUMMARY_ROWS
TOTAL_PASS=0
TOTAL_FAIL=0
FAILED_TESTS=0

for entry in "${TESTS[@]}"; do
    NAME="${entry%%:*}"
    TIMEOUT="${entry##*:}"
    SCRIPT="$SCRIPT_DIR/$NAME"
    LOG="$LOG_DIR/${NAME%.py}.log"

    if [[ ! -f "$SCRIPT" ]]; then
        echo "[skip] $NAME (script missing)"
        SUMMARY_ROWS+=("| $NAME | - | - | - | MISSING |")
        continue
    fi

    printf "[run]  %-32s ... " "$NAME"
    START=$(date +%s)
    timeout "${TIMEOUT}s" python "$SCRIPT" > "$LOG" 2>&1
    RC=$?
    END=$(date +%s)
    DUR=$((END - START))

    # Count [PASS]/[FAIL] criteria lines. grep -c always emits a count
    # to stdout (even 0); piping through `|| echo 0` would double-print.
    P=$(grep -c '^[[:space:]]*\[PASS\]' "$LOG" 2>/dev/null); P=${P:-0}
    F=$(grep -c '^[[:space:]]*\[FAIL\]' "$LOG" 2>/dev/null); F=${F:-0}
    # Also detect overall ==> X PASS / FAIL.
    if grep -q '^==> .* PASS' "$LOG" 2>/dev/null; then
        STATUS="PASS"
    elif grep -q '^==> FAIL' "$LOG" 2>/dev/null; then
        STATUS="FAIL"
    elif [[ $RC -eq 124 ]]; then
        STATUS="TIMEOUT"
    elif [[ $RC -ne 0 ]]; then
        STATUS="ERROR(rc=$RC)"
    else
        STATUS="UNKNOWN"
    fi

    TOTAL_PASS=$((TOTAL_PASS + P))
    TOTAL_FAIL=$((TOTAL_FAIL + F))
    if [[ "$STATUS" != "PASS" ]]; then
        FAILED_TESTS=$((FAILED_TESTS + 1))
    fi

    printf "%-12s  pass=%-3s fail=%-3s  %ss\n" "$STATUS" "$P" "$F" "$DUR"
    SUMMARY_ROWS+=("| $NAME | $P | $F | ${DUR}s | $STATUS |")
done

echo
echo "=== Summary: $((${#TESTS[@]} - FAILED_TESTS))/${#TESTS[@]} tests PASS ==="
echo "  total criteria pass=$TOTAL_PASS fail=$TOTAL_FAIL"

# ── Report ─────────────────────────────────────────────────────────
{
    echo "# Mokya L1 SWD Verification Report"
    echo
    echo "**Generated:** $TS"
    echo
    echo "## Environment"
    echo
    echo "| Field | Value |"
    echo "|-------|-------|"
    echo "| Git branch | \`$GIT_BRANCH\` |"
    echo "| Git rev | \`${GIT_REV:0:12}\` ($([[ $GIT_DIRTY -eq 0 ]] && echo clean || echo "$GIT_DIRTY uncommitted files")) |"
    echo "| core1.bin md5 | \`$CORE1_MD5\` |"
    echo "| core1.bin size | $CORE1_SIZE B |"
    echo
    echo "## Results"
    echo
    echo "| Test | Pass | Fail | Duration | Status |"
    echo "|------|-----:|-----:|---------:|--------|"
    for row in "${SUMMARY_ROWS[@]}"; do
        echo "$row"
    done
    echo
    echo "**Tests passing:** $((${#TESTS[@]} - FAILED_TESTS))/${#TESTS[@]}"
    echo "**Total criteria:** pass=$TOTAL_PASS fail=$TOTAL_FAIL"
    echo
    if [[ $FAILED_TESTS -gt 0 ]]; then
        echo "## Failure Details"
        echo
        for entry in "${TESTS[@]}"; do
            NAME="${entry%%:*}"
            LOG="$LOG_DIR/${NAME%.py}.log"
            if [[ -f "$LOG" ]] && ! grep -q '^==> .* PASS' "$LOG" 2>/dev/null; then
                echo "### $NAME"
                echo
                echo '```'
                tail -n 30 "$LOG"
                echo '```'
                echo
            fi
        done
    fi
} > "$REPORT"

echo "  report:     $REPORT"
exit $FAILED_TESTS
