# Hardware Status

Last updated: 2026-05-01. Based on Rev A bring-up log.
Full narrative: `docs/archive/rev-a-bringup-log.md`.

---

## Rev A Bring-Up — 26-Step Matrix

| Step | Description | Status |
|------|-------------|--------|
| 1 | Board receipt & visual inspection | ✅ |
| 2 | Power-on — 3.3 V rail | ✅ |
| 3 | USB enumeration (MSD + CDC) | ✅ |
| 4 | J-Link SWD attach | ✅ |
| 5 | Flash Core 0 stub + blink | ✅ |
| 6 | Core 0 UART smoke test | ✅ |
| 7 | Core 1 image at 0x10200000 | ✅ |
| 8 | Shared SRAM IPC ring | ✅ |
| 9 | PSRAM (APS6404L) — clock, MAX_SELECT fix | ✅ (P2-15 fixed) |
| 10 | SPI TFT (ST7789) display | ✅ |
| 11 | LVGL render smoke test | ✅ |
| 12 | Keypad PIO+DMA scan | ✅ |
| 13 | I2C bus time-mux module | ✅ |
| 14 | BQ25622 charger I2C | ✅ |
| 15 | LM27965 LED driver | ✅ |
| 16 | BQ27441 fuel gauge stub | ✅ |
| 17 | LPS22HH barometer | ✅ |
| 18 | LIS2MDL magnetometer | ✅ |
| 19 | LSM6DSV16X IMU | ✅ |
| 20 | Teseo-LIV3FL GNSS | ✅ |
| 21 | MIEF font + LVGL CJK render | ✅ |
| 22 | LoRa RF (Core 0 Meshtastic mesh) | ✅ |
| 23 | IPC end-to-end DM round-trip | ✅ |
| 24 | LFS file system on Core 1 | ✅ |
| 25 | LFS persist: draft / LRU / notif / dm | ✅ |
| 26 | SWD L1 test suite all PASS | ✅ |

---

## Active Hardware Issues

| ID | Component | Issue | Workaround | Rev B fix |
|----|-----------|-------|-----------|----------|
| H-2 | PSRAM | MAX_SELECT=0 inherited from flash settings | `qmi_set_max_select(1)` at boot | fixed in flash-map init |
| H-5 | BQ27441 | Cold-boot I2C NACK on first poll (~20% of boots) | 500 ms retry loop in fuel_gauge_task | TBD — may need GPOUT pull-up |
| H-9 | I2C bus | Both sensor+power buses share i2c1 (GPIO 34/35 + 6/7 both i2c1-only on RP2350) | FreeRTOS mutex time-mux | Rev B reroutes sensor bus to i2c0-capable pins |
| H-10 | Power button | GPIO 33 not yet driven — SOS Z-1/Z-2/Z-3 blocked | N/A | Implement GPIO 33 driver |
| H-11 | DORMANT mode | Wake-up from DORMANT not validated | System stays in SLEEP only | Validate in Rev B bringup |
| H-14 | W25Q128JW flash | @75 MHz ~1e-5 transient error rate | CLKDIV=2 → 37.5 MHz (P2-16 fix) | Use 37.5 MHz permanently |

---

## Power / Charging Quick Reference

| Rail | Nominal | Source |
|------|---------|--------|
| VSYS | 3.5–5.5 V | BQ25622 SYS pin |
| VDD_CORE | 1.1 V | RP2350B internal SMPS |
| 3V3 | 3.3 V | RP2350B 3V3 LDO |
| VBAT | 3.0–4.2 V | Li-Po cell |
| VIREF_USB | 5 V | USB VBUS (optional) |

BQ25622 config (firmware defaults):
- VREG = 4.200 V, ICHG = 500 mA, IINDPM = 1000 mA
- Watchdog 50 s, 1 Hz kick from Core 1 `charger_task`
- TS / TDIE ADC polled every 10 s

---

## GPIO / I2C Bus Map (Rev A)

| Bus | GPIO | Peripheral | Address |
|-----|------|-----------|---------|
| i2c1 (power) | 6 SDA / 7 SCL | BQ25622 | 0x6B |
| i2c1 (power) | 6 SDA / 7 SCL | BQ27441 | 0x55 |
| i2c1 (power) | 6 SDA / 7 SCL | LM27965 | 0x36 |
| i2c1 (sensor) | 34 SDA / 35 SCL | LPS22HH | 0x5D |
| i2c1 (sensor) | 34 SDA / 35 SCL | LIS2MDL | 0x1E |
| i2c1 (sensor) | 34 SDA / 35 SCL | LSM6DSV16X | 0x6A |
| i2c1 (sensor) | 34 SDA / 35 SCL | Teseo-LIV3FL | 0x3A |

Both bus pairs are i2c1-only on RP2350 (GPIO mod-4 = 2/3). All drivers
must go through `i2c_bus_acquire` / `i2c_bus_release`.

---

## Rev B Watchlist

1. Reroute sensor bus (GPIO 34/35) to i2c0-capable pins (e.g. GPIO 32/33) — restores two independent peripherals
2. GPIO 33 power button driver implementation (unblocks SOS Z-1/Z-2/Z-3)
3. Validate DORMANT wake-up sequence
4. Investigate BQ27441 cold-boot NACK (possible GPOUT pull-up needed)
5. Flash CLKDIV=2 lock (document as permanent, not a workaround)
6. FPC connector revision (mechanical fit issue noted at Rev A inspection)
7. Audio path removal (NAU8315 mic + speaker deferred to Rev C or removed)
8. USB VID/PID application (before any production run)
