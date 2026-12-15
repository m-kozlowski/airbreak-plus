# Air11 OpenOCD and Firmware Dump

Use OpenOCD to back up the Air11 firmware. You can also save the key for
Bluetooth updates and set the device clock.

## Dump the Firmware

Connect and power the device as described in [Connection](connection.md#swd),
then dump the flash in one command from the repository root:

```bash
./run-ocd.sh as11 -c dump -c shutdown
```

This command saves the firmware as `as11.bin` in the directory where you
ran it. If factory protection prevents OpenOCD from reading the bootloader,
it prints a warning and saves only the model definition and application
as `as11-apcx.bin`. Keep an unchanged copy under a name that identifies
the device.

## Interactive Session

To run several commands against the device, start OpenOCD and open its console:

```bash
./run-ocd.sh as11
```

```bash
telnet localhost 4444
```

The optional steps below use this prompt; each also works as a `-c COMMAND`
argument to `run-ocd.sh`.

## Optional: Retrieve the OTA Key

If you plan to flash future updates over Bluetooth, the current SWD session can
also be used to
[retrieve the device OTA key](../../as11/ota_protocol.md#retrieving-the-local-ota-key).

## Optional: Sync the RTC

Since the device is already open and connected over SWD, you can also check or
correct its hardware clock. This optional maintenance step is independent of
the firmware dump, patching, and flashing workflow.

Read the hardware RTC:

```tcl
rtc::now
```

Set it from the host UTC clock:

```tcl
rtc::sync
```

Or set an explicit UTC date and time:

```tcl
rtc::set_time YYYY-MM-DD HH:MM:SS
```

Continue with [Patching](patching.md).
