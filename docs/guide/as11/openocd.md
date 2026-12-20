# Air11 SWD with OpenOCD

OpenOCD talks to the Air11's processor through an SWD programmer. This
page covers checking the bootloader, backing up the firmware and the NOR
chip, reading the Bluetooth update key and setting the clock. Installing
firmware over SWD is described in [Installing firmware](flashing.md#swd).

## Contents

- [Before you start](#before-you-start)
- [Check the bootloader](#check-the-bootloader)
- [Back up the firmware](#back-up-the-firmware)
- [Back up the NOR chip](#back-up-the-nor-chip)
- [Read the OTA key](#read-the-ota-key)
- [Set the clock](#set-the-clock)
- [Interactive console](#interactive-console)

## Before you start

Install OpenOCD with `sudo apt install openocd` on Debian or Ubuntu, or
`brew install open-ocd` on macOS. On Windows, OpenOCD runs in WSL, and
the programmer has to be
[forwarded into WSL](../wsl_setup.md#forward-an-swd-programmer-into-wsl2-optional)
first.

[Open the case](disassembly.md), [connect the programmer](connection.md#swd)
and power the Air11 from its own supply. Run the commands below from the
repository root. Each one starts OpenOCD, runs the command after `-c`
and exits. To run several commands in one session, use the
[interactive console](#interactive-console).

## Check the bootloader

```bash
./run-ocd.sh as11 -c identify
```

The `Bootloader` line shows the installed bootloader: a factory version
such as `1.1.0.736edbdfd`, or `OpenFGBL` with its version. The
`SECURITY` line shows whether the bootloader is protected.
[Quickstart step 1](quickstart.md#1-check-the-bootloader) explains what
these values mean for the installation.

## Back up the firmware

```bash
./run-ocd.sh as11 -c dump
```

What OpenOCD saves depends on whether the bootloader is protected:

| OpenOCD reports | File | Contents |
|---|---|---|
| no warning | `as11.bin` | The full 2 MiB flash: bootloader (`FGBL`), model definition (`CONF`) and application (`APPL`) |
| `WARNING: FGBL is protected` | `as11-apcx.bin` | `CONF` and `APPL` only, because the protected `FGBL` cannot be read |

To save under another name, add it to the command, as in
`-c "dump my-backup.bin"`.

> [!IMPORTANT]
> Keep an unchanged copy of the backup. You build Airbreak from it, and
> it restores the factory firmware later.

## Back up the NOR chip

Besides its internal flash, the Air11 has a separate 16 MiB NOR chip.
It holds the data that belongs to this particular device: its serial
number, the factory calibration of its pressure and flow sensors, your
settings and therapy recordings, and the key for authenticated
Bluetooth updates. A firmware image from another device can replace
your firmware, but not this data, so it is worth backing up whenever
the programmer is connected.

The backup runs a small reader program on the device. Build it first,
then read the chip:

```bash
make as11-nor-sram-reader
./run-ocd.sh as11 -c "as11_nor_dump device-nor.bin"
```

A complete `device-nor.bin` is 16 MiB. Keep it private, because it
contains your device's keys and your therapy data.

The Bluetooth update key can be extracted from the backup at any time,
without the device. You need it for
[authenticated updates](flashing.md#bluetooth-updates):

```bash
python3 python/as11_nor_tool.py device-nor.bin key-get OTA -o ota-key.hex
```

## Read the OTA key

If you only need the Bluetooth update key, OpenOCD can read it without a
full NOR backup:

```bash
./run-ocd.sh as11 -c as11_keys::key
```

OpenOCD prints the key as 64 hexadecimal digits. Save them in
`ota-key.hex` and keep the file private.

## Set the clock

The device clock runs in UTC. OpenOCD can read it, set it from the
computer's clock or set it to a given time:

| Task | Command |
|---|---|
| Read the clock | `./run-ocd.sh as11 -c rtc::now` |
| Set it from the computer's clock | `./run-ocd.sh as11 -c rtc::sync` |
| Set a specific time | `./run-ocd.sh as11 -c "rtc::set_time YYYY-MM-DD HH:MM:SS"` |

## Interactive console

To run several commands without restarting OpenOCD each time, start it
without `-c` and leave it running:

```bash
./run-ocd.sh as11
```

Then connect to its console from a second terminal with a Telnet client
(`telnet-ssl` on Debian and Ubuntu, `brew install telnet` on macOS):

```bash
telnet localhost 4444
```

At the `>` prompt, type the commands from this page without `-c` and
without the quotes, for example `rtc::now`. End the session with
`shutdown` before you run `./run-ocd.sh` again.

## Next

[Build Airbreak](patching.md) from the backup.
