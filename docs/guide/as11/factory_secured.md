# Factory-secured Air11 devices

Some Air11 devices with the factory 2.1.0 bootloader have flash
protection turned on. Their bootloader cannot be read or overwritten, so
the standard SWD installation leaves it in place, and it refuses to
start Airbreak. This procedure removes the protection and writes a
complete image with OpenFGBL in place of the factory bootloader. It
works only over SWD.

The protection shows up in any of these places:

- `_SBE` reads `On` over Bluetooth or CAN.
- OpenOCD's `identify` shows `SECURITY: enabled`.
- The [SWD backup](openocd.md#back-up-the-firmware) reports
  `FGBL is protected`.

For an unprotected bootloader, use the
[standard SWD installation](flashing.md#swd) instead.

> [!WARNING]
> **This procedure erases the factory bootloader.** Removing the
> protection is possible only by erasing the flash bank that holds it.
> Your SWD backup does not contain the protected bootloader, so you can
> put it back only from a separate copy.

## Contents

- [Before you start](#before-you-start)
- [Install](#install)
- [Check the result](#check-the-result)
- [If something goes wrong](#if-something-goes-wrong)

## Before you start

You need the [SWD backup](openocd.md#back-up-the-firmware) of this
device, `as11-apcx.bin`, and a full 2 MiB image built from it. Which
image depends on what you want to install:

| What to install | Build command | Image to write |
|---|---|---|
| Airbreak with OpenFGBL | `make as11 OPENFGBL=1` | `build/as11-patched.bin` |
| OpenFGBL with the original application | `make as11-openfgbl-full` | `build/as11-openfgbl-full.bin` |

`make` builds from `as11.bin` if that file exists and from
`as11-apcx.bin` only otherwise, and it prints which file it used. Make
sure it used the backup you just made and not an older file. If
AirBreaker saved the backup, check the name you gave it, and pass it
with `AS11_FIRMWARE=PATH` if needed.

Keep the [programmer connected](connection.md#swd) and the device on its
own power supply. Have a Telnet client ready (`telnet-ssl` on Debian and
Ubuntu, `brew install telnet` on macOS). If something goes wrong, you
will need it to reach the OpenOCD console.

## Install

> [!WARNING]
> **Keep power and SWD connected until OpenOCD has verified the entire
> image.** Between the erase and the end of verification, the device has
> no working bootloader.

Run the command from the repository root. For OpenFGBL with the
original application, replace `build/as11-patched.bin` with
`build/as11-openfgbl-full.bin`. The word `confirm-erase` is required
and confirms that you want to erase the factory bootloader.

```bash
./run-ocd.sh as11 -c "unlock_and_flash build/as11-patched.bin confirm-erase"
```

OpenOCD first checks the image and the device and stops before erasing
anything if a check fails. It then removes the protection, writes the
image and verifies both flash banks. On success, it restarts the device
and exits.

## Check the result

The home screen should appear after the restart. If you installed
Airbreak, [check the features](flashing.md#verify) you included. Then
[reassemble the device](disassembly.md#reassembly). From now on, the
device runs OpenFGBL, and you can install later builds over
[CAN in service mode](flashing.md#can-in-service-mode) or
[Bluetooth](flashing.md#bluetooth-updates).

## If something goes wrong

Before you share any log, remove device identifiers and keys from it.

**`preflight failed before erase`** means a check failed and nothing has
been erased. Correct the problem that OpenOCD reports and run the
command again.

**OpenOCD verified all 2 MiB, but the restart failed.** The image is
complete, so you can close the session. If the device starts,
[check the result](#check-the-result). If it does not,
[report the startup failure][support] with the OpenOCD output before you
try another write.

**OpenOCD reports `Do not reset`.** The write did not finish. **Leave
OpenOCD running and keep power and SWD connected.** Keep the image at
the path that OpenOCD printed with the error. Then connect to the same
session from a second terminal:

```bash
telnet localhost 4444
```

- If the connection dropped during verification, restore the SWD
  connection and run the `verify_halted` command that OpenOCD printed.
  It checks both banks, or only bank 1 if bank 0 has already passed.
- If OpenOCD reports `Flash mismatch`, failed during the erase or
  programming, or cannot finish the verification, **stop here** and keep
  the session open. [Report the failure][support] with the stage, the
  exact error and any diagnostic output that OpenOCD asked for.

When `verify_halted` succeeds and both banks have passed, clear the boot
requests and restart the device from the same console:

```tcl
bkp_fix; reset
```

After the restart, [check the result](#check-the-result).

[support]: https://github.com/m-kozlowski/airbreak-plus/issues
