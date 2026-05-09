/* sys_diag_view.h — System diagnostics view (L-1 row 4 col 2).
 *
 * Two-mode view (matches hw_diag_view): a 3-col grid menu of sub-pages,
 * and per-page full-screen content. DPad + OK on the menu pick a page;
 * BACK from a page returns to the menu; BACK from the menu returns to
 * the launcher.
 *
 * Sub-pages:
 *   1. Resources — heap / SRAM / PSRAM / flash / LFS / MSP / uptime
 *   2. CPU + Tasks — Core 1 busy% (1s + 10s avg) + top tasks by stack
 *   3. Screen — FPS overlay toggle + pixel test (R/G/B/W/K)
 *   4. Time — wall-clock + soft RTC controls
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include "view_router.h"

#ifdef __cplusplus
extern "C" {
#endif

const view_descriptor_t *sys_diag_view_descriptor(void);

#ifdef __cplusplus
} /* extern "C" */
#endif
