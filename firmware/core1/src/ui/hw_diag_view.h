/* hw_diag_view.h — Hardware diagnostics view (L-1 row 4 col 1).
 *
 * Two-mode view: a scrolling menu of sub-pages, and per-page
 * full-screen interactive content. ↑/↓ + OK on the menu pick a page;
 * BACK from a page returns to the menu; BACK from the menu returns to
 * the launcher. All four arrow keys are owned by the active page (no
 * parent stealing ◀/▶ for paging).
 *
 * Pages cover GNSS NMEA stream, GNSS RF/sat diag, GNSS configuration,
 * LED brightness, TFT backlight, button matrix, sensor readings,
 * charger physical quantities, charger control, and notifications.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include "view_router.h"

#ifdef __cplusplus
extern "C" {
#endif

const view_descriptor_t *hw_diag_view_descriptor(void);

#ifdef __cplusplus
} /* extern "C" */
#endif
