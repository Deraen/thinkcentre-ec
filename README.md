# thinkcentre-ec

Linux kernel module that shows fan RPM and board temperatures on Lenovo
ThinkCentre tiny desktops and lets you switch the firmware fan mode.

On these machines the ACPI embedded controller is a firmware stub
(`H_EC._STA` returns 0), so Linux binds no EC driver and the fan shows as 0 or
nothing at all. The firmware itself reads the EC through a memory-mapped window,
and this driver reads that same window.

Supported: **ThinkCentre M70q Gen 3** (board 330B, BIOS M43K, EC firmware M43C).

This builds on Aaryan Mehta's [thinkcentre-fan-control](https://github.com/blazingphoenix7/thinkcentre-fan-control)
for Windows (M70t Gen 6); see [Credits](#credits). The M70q Gen 3 differs: its EC
answers on ports 0x62/0x66 but returns only zeros there, and the real data is in
the MMIO window. See [docs/m70q-gen3-research.md](docs/m70q-gen3-research.md).

## What you get

`sensors` on an M70q Gen 3, idle in `balanced` mode:

```
thinkcentre_ec-virtual-0
Adapter: Virtual device
fan1:        1182 RPM
VRM:          +40.5°C
Ambient:      +14.2°C
M.2:          +37.9°C
PCH:          +48.0°C
EC 3C:        +54.8°C
EC 3E:        +52.1°C
pwm1:             40%
```

The `pwm1` percentage printed here does not match the driver's raw value: the sysfs
file `pwm1` read 80 of 255 (31%) at the same time. Use the sysfs value.

CPU core and package temperatures are left to `coretemp`.

Fan mode, via the firmware's own WMI method (the same call Lenovo's Windows tooling makes):

| `fan_mode` | `platform_profile` | Behaviour |
|---|---|---|
| `balanced` | `balanced` | Default ("Balance mode" in BIOS). ~1150 rpm idle |
| `performance` | `performance` | Slightly higher idle (~1300 rpm) |
| `full-speed` | `max-power` | Fan pinned at ~5200 rpm |

```sh
cat /sys/firmware/acpi/platform_profile
echo max-power | sudo tee /sys/firmware/acpi/platform_profile

# or, without platform_profile:
cat /sys/bus/wmi/drivers/thinkcentre_ec/*/fan_mode
echo full-speed | sudo tee /sys/bus/wmi/drivers/thinkcentre_ec/*/fan_mode
```

The mode is not persistent: it resets to the BIOS setting on reboot. The BIOS
setting itself can be changed with `think-lmi`
(`/sys/class/firmware-attributes/thinklmi/attributes/IntelligentCoolingPerformanceMode`).

Exact RPM control is not possible: the EC runs its own fan curve, nothing the
firmware exposes sets a duty cycle, and writes to the duty byte (EC 0x76) are ignored.

## Install

Download `thinkcentre-ec-dkms_*.deb` from Releases, then:

```sh
sudo apt install ./thinkcentre-ec-dkms_*_all.deb
sudo modprobe thinkcentre_ec   # autoloads on next boot
```

### Secure Boot

DKMS signs the module with the machine's MOK key. With Secure Boot on, that key
must be enrolled once, or the module is rejected with `Key was rejected by service`:

```sh
sudo mokutil --import /var/lib/shim-signed/mok/MOK.der
# reboot, choose "Enroll MOK" in the blue MokManager screen, enter the password
```

Alternatively, disable Secure Boot in the BIOS.

## Build from source

```sh
make -C src                 # build against the running kernel
sudo insmod src/thinkcentre_ec.ko
dpkg-buildpackage -b -us -uc   # build the .deb (needs debhelper, dh-dkms)
```

Tagging `vX.Y.Z` on GitHub builds the `.deb` and attaches it to a release.

## Safety

- The driver only **reads** the EC window, with byte loads, exactly like the firmware's ACPI code.
- The fan mode is changed only through the firmware's WMI method, with the values the firmware defines.
- It binds only on matching DMI **and** EC firmware id `M43C*`. `force=1` skips both checks;
  don't use it on other models unless you have checked their ACPI tables.

## Tools

`tools/` contains the userspace scripts used to reverse-engineer this (root required):

- `ec_window.py`: dump/watch/log the EC RAM window
- `fanmode.py`: switch fan mode without a kernel module (works with Secure Boot on, needs lockdown off)
- `ec_probe.py`: read-only probe of the classic EC ports 0x62/0x66
- `pwm_write_test.py`: one-shot guarded write test of the duty byte (EC 0x76); it showed the byte is not writable
- `ec_pages.py`: read EC pages through the firmware's EC mailbox (read command only); no fan curve is visible there

## Other models

Other ThinkCentres probably use the same scheme with different offsets. To add one:
dump the ACPI tables (`acpidump -b; iasl -d dsdt.dat`), then look for `0xFE0B`
SystemMemory regions and the `WMG0` method. Issues and pull requests with findings are welcome.

## Credits

This driver exists because of the reverse engineering that Aaryan Mehta did on the
ThinkCentre M70t Gen 6 for [thinkcentre-fan-control](https://github.com/blazingphoenix7/thinkcentre-fan-control)
(MIT). Its findings were the starting point here:

- The ACPI EC on these desktops is a firmware stub, which is why every tool reports 0 RPM,
  yet a real EC still sits behind it and the tach can be read directly
  ([EC decode](https://github.com/blazingphoenix7/thinkcentre-fan-control/blob/main/docs/research/ec-decode-m70t.md)).
- The method: probe the EC read-only, then diff idle against CPU load to find the RPM
  word and the temperature bytes.
- Coarse control goes through Lenovo's GameZone WMI `SetSmartFanMode`, and true full speed
  through the BIOS `IntelligentCoolingPerformanceMode` setting.
- Exact-RPM control is not reachable: the bounded write tests showed the load-correlated
  EC bytes are read-only, and `_FSL` depends on an `FNSL` method that no static table defines.
  This saved repeating risky write experiments here.

The M70q-specific parts (the MMIO window, its offsets, the WMI2 mode numbers and the
SMI path) were worked out for this project. No code was copied; `tools/ec_probe.py`
implements the same standard ACPI EC read handshake.

## License

GPL-2.0-or-later
