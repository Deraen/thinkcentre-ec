# ThinkCentre M70q Gen 3: fan RPM and EC temperatures on Linux

Machine: 11UD000QMX, board 330B, BIOS M43KT34A, EC firmware string "M43CT17A"
(EC RAM 0xE8). Ubuntu 26.04 live, kernel 7.0.0-30. Secure Boot on, lockdown `none`.

## The ACPI EC is a stub, as on the M70t
- `\_SB.PC00.LPCB.H_EC` (PNP0C09): `_STA` returns Zero, `ECAV`=0, no EmbeddedControl
  OperationRegion. Linux binds no EC, so `/sys/kernel/debug/ec` stays empty after `ec_sys`.
- `_FSL`/`_FST` (SSDT1, `TFN1`) are Intel DPTF template code gated on `ECAV`, so they are dead.
  This board has no `FNSL`.

## Ports 0x62/0x66 are not useful here (unlike the M70t)
The EC answers the RD_EC handshake (status 0x08 after the 0x80 command, OBF after the
address), but every byte from 0x00 to 0xFF reads 0x00, both idle and under load. See
`ec_probe.py`.

The EC also exposes a virtual SuperIO at 0x2E/0x2F (no unlock, chip ID 0x01 0x11):
LDN 0x11 = PM1 0x62/0x66, 0x12 = 0xAA6/0xAAA, 0x17 = 0xAA8/0xAAC, 0x1E = 0xAA9/0xAAD,
0x13 = 0x0AB0, 0x04 = 0x0A00, 0x03 = UART 0x3F8. These were enumerated read-only (only
the LDN select was changed, then restored); no other channel was sent anything.

## The real data: memory-mapped EC RAM at 0xFE0B0200
The firmware reads EC RAM through an LPC/eSPI memory window: EC offset N is at
physical `0xFE0B0200 + N` (`\_SB.GERC`). It uses plain byte reads with no handshake.
`0xFE0B00EC..F0` is a mailbox (`GEMC`/`SEMC`) for something else. Never touch it.

| EC off | Meaning | Source / evidence |
|---|---|---|
| 0x5C:0x5D | **Fan RPM, u16 big-endian** | `WMI1.WQD4` FANH/FANL; 1300 idle → ~1975 under load → ~1160 |
| 0x30 | CPU temp, °C (PECI) | `WQD1` ECCT, `\_TZ.TZ00._TMP` (acpitz). Often **0 when idle** = invalid |
| 0x32 | PCH temp, °C | `WQD2` PCHT, ~38 |
| 0x26:0x27 | "Ambient", 8.8 fixed point | `WQD3` AMBT. Reads 11.25 °C, which is implausible; possibly an offset |
| 0x24:0x25 | Temp 8.8, follows load with lag (35→50) | diff |
| 0x3C:0x3D | Temp 8.8, follows load with lag (46→61) | diff |
| 0x28:0x29 | Temp 8.8, steady ~33 (inlet?) | diff |
| 0x3E:0x3F | Temp 8.8, steady ~44 | diff |
| 0x3A:0x3B | Tracks 0x30 + ~11 under load, otherwise equals 0x26 | diff |
| 0x76 | **Fan PWM duty, 0–255** (80 ≈ 1150 rpm, 217 ≈ 5200 rpm) | diff + mode test |
| 0x7E, 0x80 | Step change under load (190→198, 102→106) | diff |

Sample log: `captures/load_*.log` (1 s samples: 10 s idle, 40 s `stress-ng`, 40 s cooldown).

## Coarse control
- `think-lmi` exposes `IntelligentCoolingPerformanceMode` (current: `Balance mode`;
  possible values: `Performance mode;Balance mode;Full Speed`), applied on reboot.
- No `platform_profile`. The WMI GUID here is `887B54F3-DDDC-...`, one digit off the
  `887B54E3-...` that `lenovo-wmi-gamezone` binds to, so that driver does not load.

## Smart fan modes (tested 2026-12-22, `fanmode.py`)
`\WMI2.WMG0` (GUID `887B54F3-...`, object "G0") method 5 sets the mode, and method 6 reads it
back from `ICE4`. `fanmode.py` replays the same AML writes without a kernel module
(`acpi_call` is blocked by Secure Boot): `ICE4` at GNVS+0xC9E, `ODV0` at GNVS+0x84F
(GNVS = 0x40EBE000), then an SMI byte to port 0xB2. It skips the DPTF notifies.

| Mode | ICE4 / SMI | Result (35 s stress-ng) |
|---|---|---|
| 2 | 1 / 0x93 | Boot default with BIOS "Balance mode". Idle ~1150–1200, load peak ~2100 rpm |
| 3 | 0 / 0x94 | Idle ~1250–1350, load peak ~2100 rpm. Not distinguishable from mode 2 in this short test |
| 4 | 2 / 0x95 | **Full speed**: duty 217/255, ~5200 rpm regardless of load |

The switch is immediate (mode 4 → 3 dropped from 5200 to ~1300 rpm within seconds), and the mode
was restored to 2 afterwards. A runtime switch is not expected to persist across reboot. Log:
`captures/modes_220858.log` (+ `.marks`).

## Duty byte write test (2026-12-22, `tools/pwm_write_test.py`)
Wrote 150 to EC 0x76 (physical 0xFE0B0276; one uncached byte store, mode 2, idle duty 78),
held for 10 s, then wrote the original back. The read-back immediately after the write was
still 78, RPM stayed at ~1080 throughout, and the kernel logged nothing. Either the window is
read-only from the host side, or the EC overwrote the byte within microseconds. Either way,
no fan control through the window. Log: `captures/pwm_write_test.txt`.

## EC mailbox pages (2026-12-22, `tools/ec_pages.py`, read command 0x80 only)
The firmware's `GEMC` mailbox (CHEC/CHED at 0xFE0B00EC/ED select a page, CHEF=0x80 reads,
CHF0 at 0xF0 is an ack counter) maps a page into 0xFE0B0000-0x0FF. Every read was acked.
- `10:00`: flags (`00`=04, `10..1c` small values, `81`=0x97).
- `10:01`: config-looking values: `00`=0x5A, `03`=0x9D, LE16 at `28`/`2a`=442, `36`=180,
  `38`=500, `3c`=415, bytes `31`=0x55, `33`=0x51.
- `10:02`..`10:1F`: all the same block (EC default for unknown pages?), including a table of
  alternating 0x66/0x6A (102/106) at `50..6f` and LE16 1256 at `40`.
- `00:03`: all zero (event flags that the GPE `_L24` handler reads and acks).
Across modes 2 → 3 → 4 → 2, none of these pages changed, and in the 0x200 RAM window only the
duty byte 0x76 changed (78 / 88 / 217). So the mode's fan curve is not visible through the
mailbox pages the firmware uses. It lives in EC-internal memory that the SMI handler reaches
some other way. No other bank was scanned (bank 0x00 may be hardware registers). Raw data:
`captures/pages/`.

## I/O range 0x0A00 (LDN 0x04), read-only (2026-12-22)
Checked because [m920q-fanctl](https://github.com/priyaranjankumar/m920q-fanctl) gets duty
control on the M920q through a Nuvoton NCT6686D at 0x0A20 (page/index/data 0x0A24-26). The
SuperIO here is a different chip (ID 0x01 0x11), and LDN 0x04 is active with base 0x0A00.
The firmware reserves 0x0A00-0x0A9F (`PNP0C02:00`). Read 0x0A00-0x0A2F with inb only, once a
second for 85 s, through idle, `stress-ng` load, mode 4 and back to mode 2. No writes, not
even page/index selects.
- 0x0A00-0x0A1F: 0x00, except 0x0A06 = 0xFF. 0x0A20-0x0A2F: all 0xFF (not decoded, so
  there is no NCT6686D-style chip).
- No byte changed while duty went 78 → 217 and RPM 1108 → 5142. Nothing here tracks the fan.
