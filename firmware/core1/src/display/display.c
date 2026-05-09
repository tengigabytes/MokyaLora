/* display.c — Core 1 ST7789VI display driver: PIO + DMA bus, panel init,
 * partial flush, TE polling.
 *
 * The PIO program (tft_8080.pio) drives nWR + D[7:0]; nCS, DCX, nRST, TE stay
 * on the SIO so they can change at command/data boundaries without spending
 * PIO bandwidth. A single DMA channel pushes pixel/parameter bytes into the
 * SM TX FIFO with DREQ paced by the PIO autopull.
 *
 * Backlight is owned by firmware/core1/src/power/lm27965.c — callers
 * invoke display_init() first (panel up, backlight still off) and then
 * lm27965_init() to bring the backlight up cleanly.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

#include "display.h"
#include "st7789vi.h"

#include "hardware/dma.h"
#include "hardware/gpio.h"
#include "hardware/pio.h"
#include "pico/stdlib.h"

#include "tft_8080.pio.h"

/* ── GPIO map (Rev A schematic) ──────────────────────────────────────────── */
#define PIN_TFT_nCS    10u
#define PIN_TFT_DCX    11u
#define PIN_TFT_nWR    12u
#define PIN_TFT_D0     13u   /* D0..D7 = 13..20, contiguous */
#define PIN_TFT_nRST   21u
#define PIN_TFT_TE     22u

/* ── Bus + PIO selection ─────────────────────────────────────────────────── */
#define DISPLAY_PIO          pio1
#define DISPLAY_PIO_CLKDIV   2.0f   /* 53 ns write cycle @ 150 MHz sys_clk */

/* ── Driver state ────────────────────────────────────────────────────────── */
static uint  s_sm;
static uint  s_pio_offset;
static int   s_dma_ch;

/* 2-byte ring source for solid-colour fills — must be 2-byte aligned so the
 * PIO autopull / DMA ring (size=1, i.e. 2 bytes) wraps correctly. */
static uint8_t __attribute__((aligned(2))) s_solid_pix[2];

/* Per-row scratch buffers for display_flush_rect_strided() — F-11
 * ping-pong DMA double-buffer. The CPU byte-swaps row N+1 into the
 * idle bank while DMA streams row N from the active bank, so per-row
 * cost drops from (byte-swap + DMA wait) serialised to max(byte-swap,
 * DMA wait). 2 × 480 B = 960 B total; the 480 B over the previous
 * single-buffer is offset by the BUFFER_SIZE_UP 4 KB → 2 KB
 * reduction in CMakeLists. */
static uint8_t s_flush_scratch[2][DISPLAY_W * 2u]
    __attribute__((aligned(4)));

/* ── Low-level bus helpers ───────────────────────────────────────────────── */

static inline void bus_flush(void)
{
    while (!pio_sm_is_tx_fifo_empty(DISPLAY_PIO, s_sm))
        tight_loop_contents();
    /* Allow the last byte to clock out (4 PIO cycles ≈ 80 ns). */
    sleep_us(1);
}

static inline void bus_write_byte(uint8_t b)
{
    pio_sm_put_blocking(DISPLAY_PIO, s_sm, (uint32_t)b);
}

static void bus_send_cmd(uint8_t cmd)
{
    bus_flush();
    gpio_put(PIN_TFT_DCX, 0);
    bus_write_byte(cmd);
    bus_flush();
    gpio_put(PIN_TFT_DCX, 1);
}

static void bus_send_data(uint8_t d)
{
    bus_write_byte(d);
}

/* ── Address window ──────────────────────────────────────────────────────── */

static void set_window(uint16_t x0, uint16_t y0, uint16_t x1, uint16_t y1)
{
    bus_send_cmd(ST7789_CASET);
    bus_send_data((uint8_t)(x0 >> 8)); bus_send_data((uint8_t)(x0 & 0xFF));
    bus_send_data((uint8_t)(x1 >> 8)); bus_send_data((uint8_t)(x1 & 0xFF));
    bus_send_cmd(ST7789_RASET);
    bus_send_data((uint8_t)(y0 >> 8)); bus_send_data((uint8_t)(y0 & 0xFF));
    bus_send_data((uint8_t)(y1 >> 8)); bus_send_data((uint8_t)(y1 & 0xFF));
}

/* ── DMA pixel push ──────────────────────────────────────────────────────── */

/* Pre-built channel config templates so each flush avoids the SDK helper
 * overhead. set_read_increment is the only field that ever changes. */
static dma_channel_config make_pixel_cfg(bool read_inc, bool ring_2b)
{
    dma_channel_config cfg = dma_channel_get_default_config(s_dma_ch);
    channel_config_set_transfer_data_size(&cfg, DMA_SIZE_8);
    channel_config_set_dreq(&cfg, pio_get_dreq(DISPLAY_PIO, s_sm, true));
    channel_config_set_read_increment(&cfg, read_inc);
    channel_config_set_write_increment(&cfg, false);
    if (ring_2b)
        channel_config_set_ring(&cfg, false, 1);  /* read ring = 2 bytes */
    return cfg;
}

/* ── Public API ──────────────────────────────────────────────────────────── */

bool display_init(void)
{
    /* SIO pins. nCS HIGH, DCX HIGH (data default), nRST HIGH. */
    gpio_init(PIN_TFT_nCS);  gpio_set_dir(PIN_TFT_nCS,  GPIO_OUT); gpio_put(PIN_TFT_nCS,  1);
    gpio_init(PIN_TFT_DCX);  gpio_set_dir(PIN_TFT_DCX,  GPIO_OUT); gpio_put(PIN_TFT_DCX,  1);
    gpio_init(PIN_TFT_nRST); gpio_set_dir(PIN_TFT_nRST, GPIO_OUT); gpio_put(PIN_TFT_nRST, 1);
    gpio_init(PIN_TFT_TE);   gpio_set_dir(PIN_TFT_TE,   GPIO_IN);

    /* PIO program load + SM init. */
    int sm_n = pio_claim_unused_sm(DISPLAY_PIO, false);
    if (sm_n < 0) return false;
    s_sm = (uint)sm_n;

    if (!pio_can_add_program(DISPLAY_PIO, &tft_8080_program)) {
        pio_sm_unclaim(DISPLAY_PIO, s_sm);
        return false;
    }
    s_pio_offset = pio_add_program(DISPLAY_PIO, &tft_8080_program);
    tft_8080_program_init(DISPLAY_PIO, s_sm, s_pio_offset,
                          PIN_TFT_D0, PIN_TFT_nWR, DISPLAY_PIO_CLKDIV);
    pio_sm_set_enabled(DISPLAY_PIO, s_sm, true);

    /* DMA channel. */
    int ch = dma_claim_unused_channel(false);
    if (ch < 0) {
        pio_sm_set_enabled(DISPLAY_PIO, s_sm, false);
        pio_remove_program(DISPLAY_PIO, &tft_8080_program, s_pio_offset);
        pio_sm_unclaim(DISPLAY_PIO, s_sm);
        return false;
    }
    s_dma_ch = ch;

    /* ST7789VI hardware reset: nRST low ≥ 10 µs, then ≥ 120 ms recovery. */
    gpio_put(PIN_TFT_nRST, 0); sleep_ms(10);
    gpio_put(PIN_TFT_nRST, 1); sleep_ms(120);

    /* Hold nCS low for the rest of the session — we are the only PIO master. */
    gpio_put(PIN_TFT_nCS, 0);

    st7789_init(bus_send_cmd, bus_send_data);

    /* Backlight is owned by the LM27965 driver — lvgl_task calls
     * lm27965_init() after this function returns. Panel is initialised
     * fully before the backlight turns on, avoiding a flash of garbage. */
    return true;
}

void display_flush_rect(uint16_t x0, uint16_t y0,
                        uint16_t x1, uint16_t y1,
                        const uint8_t *pixels)
{
    const uint32_t bytes = (uint32_t)(x1 - x0 + 1u)
                         * (uint32_t)(y1 - y0 + 1u) * 2u;

    set_window(x0, y0, x1, y1);
    bus_send_cmd(ST7789_RAMWR);

    dma_channel_config cfg = make_pixel_cfg(/*read_inc=*/true, /*ring_2b=*/false);
    dma_channel_configure(s_dma_ch, &cfg,
                          (volatile void *)&DISPLAY_PIO->txf[s_sm],
                          pixels,
                          bytes,
                          true);
    dma_channel_wait_for_finish_blocking(s_dma_ch);
    bus_flush();
}

/* F-11 helper: byte-swap one row from `src` into the scratch bank `dst`. */
static inline void byteswap_row_to(uint8_t *dst, const uint16_t *src, uint16_t w)
{
    /* Fast byte-swap using ARM REV16: swaps both halfwords in a 32-bit
     * word simultaneously. Process 2 pixels per iteration. */
    const uint32_t *src32 = (const uint32_t *)src;
    uint32_t *dst32 = (uint32_t *)dst;
    uint16_t pairs = w >> 1;
    for (uint16_t i = 0; i < pairs; i++) {
        uint32_t v = src32[i];
        __asm__ volatile ("rev16 %0, %1" : "=r"(v) : "r"(v));
        dst32[i] = v;
    }
    if (w & 1u) {
        uint16_t p = src[w - 1u];
        ((uint16_t *)dst)[w - 1u] = (uint16_t)((p >> 8) | (p << 8));
    }
}

void display_flush_rect_strided(uint16_t x0, uint16_t y0,
                                uint16_t x1, uint16_t y1,
                                const uint16_t *fb_base,
                                uint16_t fb_stride_px)
{
    const uint16_t w = (uint16_t)(x1 - x0 + 1u);
    const uint16_t h = (uint16_t)(y1 - y0 + 1u);
    const uint32_t row_bytes = (uint32_t)w * 2u;

    set_window(x0, y0, x1, y1);
    bus_send_cmd(ST7789_RAMWR);

    dma_channel_config cfg = make_pixel_cfg(/*read_inc=*/true, /*ring_2b=*/false);

    /* F-11 ping-pong DMA double-buffer.
     *
     * Single-buffer flow per row: CPU byte-swap + DMA setup + wait,
     * all serialised. With h rows, total = h × (byte_swap + dma_wait).
     *
     * Double-buffer pipelines CPU prep of row N+1 with DMA stream of
     * row N: total ≈ h × max(byte_swap, dma_wait). Saves ~half the
     * wait time when byte-swap and DMA cost are comparable.
     *
     * For h == 1 fall back to single-buffer to avoid prime-step
     * overhead. */
    if (h == 1u) {
        const uint16_t *src = fb_base +
                              (uint32_t)y0 * (uint32_t)fb_stride_px +
                              (uint32_t)x0;
        byteswap_row_to(s_flush_scratch[0], src, w);
        dma_channel_configure(s_dma_ch, &cfg,
                              (volatile void *)&DISPLAY_PIO->txf[s_sm],
                              s_flush_scratch[0], row_bytes, true);
        dma_channel_wait_for_finish_blocking(s_dma_ch);
        bus_flush();
        return;
    }

    /* Prime row 0 in bank 0 and kick off DMA. */
    {
        const uint16_t *src0 = fb_base +
                               (uint32_t)y0 * (uint32_t)fb_stride_px +
                               (uint32_t)x0;
        byteswap_row_to(s_flush_scratch[0], src0, w);
        dma_channel_configure(s_dma_ch, &cfg,
                              (volatile void *)&DISPLAY_PIO->txf[s_sm],
                              s_flush_scratch[0], row_bytes, true);
    }

    /* Each subsequent iteration: prep into bank `bank` while DMA
     * streams the other bank, then swap. */
    uint8_t bank = 1u;
    for (uint16_t r = 1; r < h; r++) {
        const uint16_t *src = fb_base +
                              (uint32_t)(y0 + r) * (uint32_t)fb_stride_px +
                              (uint32_t)x0;
        byteswap_row_to(s_flush_scratch[bank], src, w);
        dma_channel_wait_for_finish_blocking(s_dma_ch);
        dma_channel_configure(s_dma_ch, &cfg,
                              (volatile void *)&DISPLAY_PIO->txf[s_sm],
                              s_flush_scratch[bank], row_bytes, true);
        bank ^= 1u;
    }
    /* Drain the final row's DMA. */
    dma_channel_wait_for_finish_blocking(s_dma_ch);
    bus_flush();
}

void display_fill_solid(uint16_t rgb565)
{
    s_solid_pix[0] = (uint8_t)(rgb565 >> 8);
    s_solid_pix[1] = (uint8_t)(rgb565 & 0xFF);

    set_window(0, 0, DISPLAY_W - 1u, DISPLAY_H - 1u);
    bus_send_cmd(ST7789_RAMWR);

    dma_channel_config cfg = make_pixel_cfg(/*read_inc=*/true, /*ring_2b=*/true);
    dma_channel_configure(s_dma_ch, &cfg,
                          (volatile void *)&DISPLAY_PIO->txf[s_sm],
                          s_solid_pix,
                          (uint32_t)DISPLAY_W * DISPLAY_H * 2u,
                          true);
    dma_channel_wait_for_finish_blocking(s_dma_ch);
    bus_flush();
}

void display_wait_te_rise(void)
{
    while ( gpio_get(PIN_TFT_TE)) tight_loop_contents();
    while (!gpio_get(PIN_TFT_TE)) tight_loop_contents();
}

void display_panel_sleep(bool sleep)
{
    if (sleep) {
        /* SLPIN (0x10): datasheet V1.3 §9.1.10 — caller must wait
         * ≥ 5 ms before any subsequent command. The 120 ms cited for
         * SLPOUT only applies on wake; SLPIN itself settles fast. */
        bus_send_cmd(0x10);
        sleep_ms(5);
    } else {
        /* SLPOUT: 120 ms required before next command per
         * datasheet §9.1.11. Frame buffer contents are preserved
         * across the sleep cycle, so no redraw is strictly
         * necessary — but LVGL will refresh on the next dirty
         * area regardless. */
        bus_send_cmd(ST7789_SLPOUT);
        sleep_ms(120);
    }
}
