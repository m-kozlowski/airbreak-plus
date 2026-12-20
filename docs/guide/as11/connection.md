# Air11 connections

There are three ways to reach an Air11 from a computer. Bluetooth and
CAN work with the case closed, while SWD needs it open.

| Connection | What you need | What it is for |
|---|---|---|
| [Bluetooth](#bluetooth) | A computer with Bluetooth Low Energy | Checking the bootloader and installing later updates |
| [CAN](#can) | A USB-CAN adapter and a pass-through cable | Backup and installation with bootloader 1.1.0, the fgbl-service extension or OpenFGBL |
| [SWD](#swd) | An SWD programmer, a TC2050 cable and jumper wires | Backup and installation with any bootloader |

An [AirCANnect](https://github.com/m-kozlowski/aircannect) bridge can
take the place of the USB-CAN adapter or of the computer's Bluetooth.
It connects to the Air11 over CAN or Bluetooth and to the computer over
the network, and the commands reach it as `tcp:HOST`.

## Contents

- [Bluetooth](#bluetooth)
- [CAN](#can)
  - [CAN targets](#can-targets)
- [SWD](#swd)
  - [Hardware](#hardware)
  - [Wiring](#wiring)

## Bluetooth

Bluetooth needs the `bleak` and `cryptography` Python packages. On
Debian or Ubuntu, install `python3-bleak` and `python3-cryptography`.
On Windows and macOS, follow [Bluetooth on Windows](../wsl_setup.md#bluetooth-for-air11)
or [Python packages on macOS](../macos_setup.md#python-packages).

Scan for nearby devices to find the Air11's address, then pair with
it. The device shows a code that you enter when prompted. You only
need to pair once, and you can give the device a short alias to use
instead of its address:

```bash
python3 python/as11_config.py devices scan
python3 python/as11_config.py devices pair ADDRESS
python3 python/as11_config.py devices alias ADDRESS bedroom
```

The commands in these guides then reach the device with `-d ble:ADDRESS`
or `-d ble:bedroom`. To check the bootloader, continue with
[Quickstart step 1](quickstart.md#1-check-the-bootloader).

## CAN

The Air11's CAN bus runs through the power connector. A pass-through
cable sits between the power supply and the device, so the device keeps
its normal power while the USB-CAN adapter connects to the CAN pair.
[CAN connection](../../as11/can_connection.md) shows the pinout, how to
build the cable and which adapters are known to work.

Serial (SLCAN) adapters also need the `pyserial` package, which is
`python3-serial` on Debian and Ubuntu. On Windows and macOS, see
[Serial adapters on Windows](../wsl_setup.md#serial-adapters) or
[Python packages on macOS](../macos_setup.md#python-packages).

### CAN targets

The commands in these guides use `TARGET` for the CAN connection.
Replace it with the value for your adapter:

| Connection | Target |
|---|---|
| SLCAN adapter on Linux | `can:/dev/ttyACM0` or `can:/dev/ttyUSB0` |
| SLCAN adapter on Windows | `can:COM5` |
| [SocketCAN](../../as11/can_connection.md#socketcan-example) | `can:can0` |
| AirCANnect | `tcp:HOST` |

With the adapter connected, continue with [CAN backup](service_dump.md).

## SWD

SWD connects a programmer directly to the processor on the main board.
It works with every bootloader, but you need to
[open the case](disassembly.md) to reach the programming footprint.

### Hardware

- an SWD programmer, such as a genuine ST-Link or a WeAct MiniDebugger
- a [TC2050-IDC](https://www.digikey.com/product-detail/en/TC2050-IDC/TC2050-IDC-ND/2605366)
  cable, or a TC2050-IDC-NL probe that you hold in place by hand
- jumper wires to match the programmer's header

### Wiring

Fit the TC2050 connector to the footprint with its pin 1 marker on pin 1
of the board. Then connect these cable pins to the programmer:

| TC2050 pin | Programmer signal | Notes |
|---|---|---|
| `1` | `VREF` | Only for a genuine ST-Link, which uses it to sense the target voltage |
| `2` | `SWDIO` | Required |
| `4` | `SWCLK` | Required |
| `5` | `GND` | Required |
| `10` | `NRST` | Required |

![TC2050 connector pinout](../../images/tc2050_pinout.jpg)

On a genuine ST-Link/V2, these signals are on header pins `1`, `7`,
`9`, `20` and `15`, as shown in the
[ST-Link/V2 header](../../images/ST-LINK_V2_Official_Header.png). Clones
use other layouts, so go by the signal names printed on your programmer.

> [!WARNING]
> **Power the Air11 from its own supply and never from the programmer.**
> Many clone programmers supply power on their `VREF` or `3.3V` pin.
> Connecting that pin to TC2050 pin 1 back-powers the Air11 board and can
> damage the board or the programmer. Leave pin 1 unconnected unless
> you use a genuine ST-Link.

With the programmer connected, continue with
[SWD with OpenOCD](openocd.md).
