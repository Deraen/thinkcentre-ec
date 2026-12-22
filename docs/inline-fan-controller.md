# Inline fan controller for the M70q Gen 3 (draft)

Status: design draft, not built. Nothing here has been tested on hardware.

The firmware gives only three fan modes, and writes to the duty byte (EC 0x76) are ignored
(see [m70q-gen3-research.md](m70q-gen3-research.md)). The only remaining way to choose the fan
speed is in hardware: a small microcontroller spliced into the fan cable that reads the
board's PWM signal and drives the fan with its own.

## Goals

1. **Remap the board's curve.** A lower idle floor, a gentler ramp, and a cap below the 5200 rpm
   "full speed". This works with no connection to the PC.
2. **Optional host control.** Over USB, Linux sets the duty directly, with a heartbeat. If the
   host goes quiet, the controller falls back to goal 1.
3. **Keep the board happy about RPM.** The board must never see an RPM it doesn't expect for its
   duty (see "Tach: pass through or spoof" below), and a real fan stall must still reach it.
4. **Fail safe.** Any fault (no power to the MCU, crash, reset, firmware bug) means the fan
   runs fast, never that it stops.

## Known numbers from the EC

| Board duty (EC 0x76) | % | Fan |
|---|---|---|
| 78 | 31 % | mode 2 idle, ~1080–1150 rpm |
| 88 | 35 % | mode 3 idle, ~1250–1350 rpm |
| 93–99 | 36–39 % | under load, ~1500–1850 rpm |
| 103 | 40 % | mode 2 load peak, ~1960–1980 rpm (`captures/load_215531.log`) |
| 217 | 85 % | mode 4 "full speed", ~5200 rpm |

So in normal use the board stays between about 30 % and 40 %, even at its load peak. The remap
table needs fine steps in that range, and everything above it can be coarse.

## Must measure first (fan cable)

Before ordering parts, open the case and measure on the fan connector with the fan running:

- **Pinout and supply voltage.** 12 V or 5 V? Small blower fans in Tiny machines can be either,
  and the answer decides the power stage.
- **PWM idle level and type.** Measure with the fan unplugged: does the board drive the PWM line
  push-pull (3.3 V or 5 V), or is it open drain? Then with the fan plugged in: what pull-up
  voltage does the fan add?
- **Tach pull-up voltage.** Probably 3.3 V on the board side.
- **PWM frequency.** Expected 25 kHz (Intel 4-wire spec). Check with a scope or a logic analyser.
- **Connector part number.** Then the splice can be made with a pair of mating connectors
  instead of cutting the original cable.

## Hardware

```
 board fan header                                     fan
 ─────────────────                                   ─────
 V+  ─────────────────────────┬─────────────────────── V+
                              │
                         [buck / LDO] → 3.3 V / 5 V → MCU
 GND ─────────────────────────┴─────────────────────── GND
 TACH ─────────────────────────────┬────────────────── TACH   (straight through)
                                   └─[22k]─┬─ GPIO tach_in (optional, read only)
                                           └─[clamp to 3.3 V]
 PWM_in ──[10k]──┬── GPIO pwm_in
                 └─[clamp to 3.3 V]
                                   GPIO pwm_out ─[1k]─ Q (N-MOSFET, e.g. 2N7002) ── PWM to fan
                                                 [100k pull-down on gate]
```

- **Tach is drawn wired straight through** here, which is the simplest version. See the next
  section for why the board may need a spoofed tach instead, and the extra transistor that takes.
- **PWM output is open drain.** The fan's own pull-up gives the high level, so nothing needs
  level shifting. This is inverting: gate high means the PWM line is low (fan off phase).
  Firmware accounts for that.
- **Hardware fail-safe:** the 100k gate pull-down keeps the MOSFET off whenever the GPIO isn't
  driven (no power, reset, bootloader, crash). The PWM line then floats high through the fan's
  pull-up, and a 4-wire fan treats a constant high as 100 %. So a dead controller means a loud
  fan, not a stopped one.
- **PWM input** goes through a series resistor and a clamp, because the RP2040's GPIOs are not
  5 V tolerant.
- **Power** comes from the fan's V+ through a small buck converter (if 12 V) or straight into the
  board's 5 V/VSYS pin (if 5 V). The MCU draws only a few tens of mA.

### Tach: pass through or spoof

Slowing the fan below what the board asked for has two possible problems if the board sees the
real tach:

1. **Low-RPM alarm.** The lowest RPM seen in stock use is ~1080 (mode 2, idle, duty 78). The EC
   or BIOS may treat anything much lower as a failing fan: a POST "fan error", a beep, or forcing
   full speed. Where the threshold is (only 0 = stall, or something like 1000) is unknown.
2. **Closed-loop control.** If the EC targets an RPM rather than a duty, it raises its duty when
   the fan runs slower than expected. Because the remap follows the board's duty, the two settle
   back at the EC's target RPM and the remap does nothing, or they oscillate. The existing
   captures can't tell open loop from closed loop: idle duty does drift (78–86) while RPM
   wanders, but that could be temperature.

What is known from other machines (2026-12-23 search, nothing ThinkCentre Tiny specific found):
Noctua's FAQ says some boards flag a CPU fan error below a fixed threshold, giving 900 rpm as an
example, and some briefly run the fan at 100 % when they see a low RPM before going back to
automatic control. Lenovo desktop manuals list a "Fan error" at POST; on newer models you press
Esc within 5 s to boot with limited performance, otherwise the machine shuts down. Dell and HP
forums show the same pattern when people swap in slower aftermarket fans. So a low-RPM threshold
is likely, and its value on this EC is the thing to measure.

**Test for both, in passthrough mode with a mild remap (e.g. out = in × 0.85):** log EC duty
(0x76), real RPM and temperature at steady idle. If EC duty climbs until RPM is back where it was,
the loop is closed. Then lower the floor step by step and watch for a reaction (duty jumping to
217, an event in the EC logs, a POST warning on the next boot).

**Fix if either shows up: spoof the tach.** The MCU stops passing the real tach and generates its
own on the board's tach line, through a second open-drain MOSFET, as the RPM the stock fan *would*
have at the board's requested duty. That curve comes from a lookup table taken from the stock
captures (duty 78 → ~1100, 88 → ~1300, 103 → ~1970, 217 → ~5200; 2 pulses per revolution to
check). Safety rules for spoofing:

- **A real stall still reaches the board.** If the real tach shows < ~300 rpm while the output
  duty is above the minimum-start level, the MCU stops spoofing and outputs nothing on the tach
  line, so the board sees 0 RPM and runs its own fan-failure handling.
- **A dead MCU means 0 RPM at the board.** With the spoof MOSFET off, the board's tach input just
  sits at its pull-up, so it reads a stall. The PWM fail-safe has the fan at full speed anyway.
  So a dead controller gives a loud fan plus a fan warning. That's noisy but safe and obvious.
- **The real RPM is then only visible through the MCU** (USB `?` report). `thinkcentre_ec` would
  show the spoofed value, which is worth labelling in its docs if this gets built.

A solder jumper (or a third resistor position) selects passthrough or spoof, so the board can be
built once and configured after the test.

### Bill of materials (rough)

| Part | Notes |
|---|---|
| RP2040-Zero (Waveshare) or Seeed XIAO RP2040 | ~23 × 18 mm, has USB-C for goal 2 |
| 2 × 2N7002 or similar logic-level N-MOSFET (SOT-23) | PWM output stage, tach spoof output |
| Mini buck 12 V → 5 V (e.g. MP1584 board) | only if the fan is 12 V |
| Resistors: 1k, 10k, 22k, 100k; 2 × BAT54S or 3.3 V zeners | protection and fail-safe |
| Mating fan connectors (male + female) | to splice without cutting the stock cable |
| Kapton tape, heat-shrink | insulation in a tight case |

An ATtiny85 would also work for goal 1 only (no USB). The RP2040 is suggested for USB, PIO
and room to grow.

## Firmware (RP2040, sketch)

- **Measure the input duty** with a PWM slice in gated-count mode on the PWM input pin. Measure
  the period with a second slice or a PIO program. Average over about 50 ms.
- **Output 25 kHz** from a PWM slice (wrap = 5000 at 125 MHz, with 1/5000 resolution), inverted
  for the open-drain stage.
- **Remap** with a piecewise-linear table in flash, e.g.
  `in% → out%: 0→20, 31→22, 35→26, 40→34, 50→50, 85→75, 100→100`, plus a minimum-start rule
  (kick to 50 % for 1 s if starting from a stop) and a slew limit so the fan doesn't hunt.
- **Host override** over USB CDC serial, with a line protocol:
  `D <0-100>` (set duty), `A` (back to auto remap), `?` (report in-duty, out-duty, RPM). An
  override expires after 5 s without a new command, and the firmware falls back to the remap.
- **Watchdog** at about 500 ms. On reset the gate pull-down makes the fan run at full speed until
  firmware takes over again (fail safe, see above).
- **Safety floor:** if the board asks for ≥ 80 % (which it does only when hot, or in "full speed"
  mode), pass it through unchanged. The board's own thermal emergency path always wins.

## Linux side

- **Goal 1 needs nothing.** `thinkcentre_ec` keeps reporting the real RPM, plus EC 0x76 as the
  board's *requested* duty, which is useful for tuning the remap.
- **Goal 2:** a small daemon reads `coretemp`, computes a duty, and writes `D <n>` to
  `/dev/ttyACM0` every second. A udev rule gives the device a stable name. A later step could
  turn that into a proper hwmon `pwm1` through a tiny USB driver, but the daemon is enough to
  start with.

### Getting USB to the controller from inside the case

The M70q has no internal USB header. Options, best first:

1. **The M.2 A+E key (Wi-Fi) slot.** Not an option on this machine, because Wi-Fi is in use. On most Intel boards this slot carries USB 2.0 for
   Bluetooth. If the machine is on Ethernet and doesn't need Wi-Fi, an "M.2 A+E key to USB 2.0
   header" adapter gives a real internal USB port. Check first that the slot is wired for USB:
   with the Wi-Fi card fitted, `lsusb` should show its Bluetooth part (Intel `8087:xxxx`).
2. **The Flex I/O slot on the back.** Lenovo's optional modules for it (USB-C, serial and so
   on) imply that internal signals reach it. What it carries is unverified, and it's probably a
   proprietary connector.
3. **A short cable out through a rear port.** This always works, but it's ugly.
4. **No USB at all.** Goal 1 only, with the remap table changed by reflashing.

## Fitting it in the case

The Tiny chassis is tight. The RP2040-Zero is about 23 × 18 mm, so the plan is to put it next to
the blower on Kapton tape, or in heat-shrink on the cable. Keep it out of the blower's exhaust
path and away from the heat pipe.

## Order of work, once the hardware is here

1. Measure the fan connector (section above). Update this document.
2. Bench test with a spare 4-wire fan and a bench supply: passthrough first (out = in), then
   check the fail-safe (pull the MCU's power and the fan must go to full speed).
3. Install it in the M70q in passthrough mode. The RPM from `thinkcentre_ec` and the EC duty
   should look exactly as they do today.
4. Run the low-RPM and closed-loop test (see "Tach: pass through or spoof"). Switch to tach
   spoofing if needed.
5. Enable the full remap table. Log EC duty, MCU out-duty and RPM under idle and under load.
6. Optional: USB host control and the daemon.
