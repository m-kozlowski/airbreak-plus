# AirBreaker

AirBreaker is a window for choosing patches, building a patched firmware image and
flashing it to an AirSense / AirCurve 10 or 11, without typing commands. It runs
the same `make` builds and `run-ocd.sh` commands as the command line and reads
the same presets and local options files.

The window can:

- tick the patches you want and set their parameters
- save the choice as a [preset](../patch_options.md#presets), optionally on top of
  another preset such as `plus`
- build the selected platform's firmware with `make`, payloads included, and
  show what the patcher did
- back up and flash the device over SWD, Air10 UART, Air11 CAN or an
  AirBridge or AirCANnect TCP bridge, and install Air11 updates over
  Bluetooth

Select the platform, `air10` or `air11`, at the top of the window. For device preparation,
see the [Air10 quickstart](quickstart.md) or [Air11 quickstart](as11/quickstart.md).

## What you need

| Need | Why |
|------|-----|
| An original firmware image: `stm32.bin` for Air10, or an [Air11 input file](as11/patching.md#input-file) | The patcher starts from the original. Follow the quickstart for your device |
| Python 3.10 or newer with tkinter | Runs the window |
| `make`, `python3` and `arm-none-eabi-gcc`, plus Git for [Air11 builds](as11/patching.md#prerequisites) | Build the image. On Windows they live in [WSL](wsl_setup.md) |
| A [connection](#connections) to the device | Only for the Flash device section |

You can build without any hardware. Only the Flash device section needs a
connection to the device, and only SWD needs an opened device.

## Start the window

| System | Where the window runs | Where make and OpenOCD run |
|--------|-----------------------|----------------------------|
| [Windows](#windows) | Windows | In WSL |
| [Linux](#linux) | Linux | Directly on Linux |
| [WSL](#wsl-window-inside-wsl) | Inside WSL, shown through WSLg | Directly inside WSL |
| [macOS](#macos) | macOS | Directly on macOS |

### Windows

1. Install Python 3 from [python.org](https://www.python.org/downloads/windows/)
   (optional when WSL is set up). In the installer, keep **py launcher** and
   **tcl/tk and IDLE** selected.
2. Set up [WSL2](wsl_setup.md) with the toolchain, and with OpenOCD for flashing.
3. Double-click `airbreaker.bat` in the repository folder. It opens the window
   without a console. Without Windows Python it runs the window with `python3`
   in WSL instead, shown through WSLg; when `python3-tk` is missing there, it
   asks before installing it with `sudo apt-get`. If neither Python is
   available, the batch file tells you what to install.

`python python\airbreaker.py` in a terminal shows the same window, with error
output in the terminal.

Keep the repository in a normal Windows folder, for example under
`C:\Users\you`; make and OpenOCD run in WSL from that folder. Files outside it
are passed to WSL as converted paths.

When `make`, `python3` or the ARM toolchain is missing in WSL, the window lists
the packages and offers to open a WSL console that installs them with
`sudo apt-get`, where sudo asks for your WSL password. On a WSL distribution
without `apt-get`, install them with its own package manager.

### Linux

From the repository folder:

```bash
sudo apt install python3-tk make gcc-arm-none-eabi binutils-arm-none-eabi openocd usbutils
python3 python/airbreaker.py
```

On other distributions, install tkinter (`tk` on Arch, `python3-tkinter` on
Fedora), `make`, the ARM GCC toolchain and OpenOCD with the package manager.

The window needs a graphical session, or X forwarding over SSH.

If OpenOCD cannot open the programmer, you may need a udev rule or group
membership. The OpenOCD package normally installs the rules; unplug and replug
the programmer after installing.

### WSL (window inside WSL)

Use this if you cloned the repository inside WSL and want the window there.
Current WSL versions show Linux windows through WSLg; older setups need an X
server. From the repository folder:

```bash
sudo apt install python3-tk
python3 python/airbreaker.py
```

The toolchain from the [WSL setup](wsl_setup.md) is used as it is. If no window
appears, check that `echo $DISPLAY` is not empty and that WSLg is up to date
(`wsl --update` in PowerShell).

If you would rather keep the repository in Windows and only use WSL for the
tools, follow the [Windows](#windows) route instead.

### macOS

Install Python with Tk support through [Homebrew](https://brew.sh) if you
skipped it in the [macOS setup](macos_setup.md#install-homebrew-and-toolchain).
If you use the virtual environment from
[Python packages](macos_setup.md#python-packages), activate it first.

```bash
brew install python3 python-tk
python3 python/airbreaker.py
```

The toolchain from the [macOS Setup](macos_setup.md) is used as it is.

## A tour of the window

A row of **Steps** runs along the top: choose patches, build, dump backup,
flash. A green tick means the step is done: the window built the image from
the current options and input, a backup exists, and the device was flashed
from this window with the built image. On Air11, the backup counts only if
this window made it and the file has not changed since, because only then
does the window know that it comes from the connected device.

Below it, the options are at the top and the build and flash sections at the
bottom. You can drag the divider between them.

**Options (top)**

- **Platform** selects `air10` or `air11`. Each has its own patches, presets and
  output image, and its own remembered input, firmware and backup paths.
- **Patch groups** organize options by purpose, such as therapy unlocks,
  reporting and quality of life. Each patch has a checkbox with its description
  and a field below it for each parameter, such as `--target-rh` of
  `--patch-target-rh`.
- **Hover** a patch for its option name, default, parameters, what it requires
  and what requires it, and which file sets it now.
- Ticking a patch also ticks the patches it needs; unticking one unticks the
  patches that need it. The status line says which ones changed.
- **Preset (optional)**: pick a user preset from the list, or leave the field
  empty to start from the local options file and the defaults. Typing a new
  name and pressing Enter starts a new preset.
- **Based on**: a preset this one builds on, such as `plus` (Air10, the
  optional therapy payloads of `build/stm32-plus.bin`). Its options apply first.
- **Bold** entries are the options the preset sets itself. Save writes them and
  the base preset selection; everything else keeps following the base preset
  and the local options file.
- **Save** writes `presets/user/PLATFORM/NAME.config`, ignored by Git. Without
  a name it asks for one; with a changed name it saves a copy under that name.
  **Reload** reads the preset again. **Clear own options** shows only the base
  preset; nothing is written until you press Save.
- **Preset file** shows what Save writes, in command-line form.
- Repeatable parameters, such as Air11 `--rpc-permission`, show the inherited
  entries below the field. The field holds the preset's own additional entries.
- An orange note lists the options of the platform's local options file, if it
  has any. That file is edited by hand and applies under presets and the form;
  see [patch options](../patch_options.md#precedence).
- The title bar shows `*` when there are unsaved changes.

**Build firmware (bottom left)**

- **Input firmware**: the original image.
- **Output firmware**: `build/stm32-patched.bin` for Air10 or
  `build/as11-patched.bin` for Air11.
- **Build with OpenFGBL** (Air11) includes [OpenFGBL](as11/openfgbl.md#build)
  in a full image even if the backup has no bootloader. AirBreaker
  remembers this choice separately from your patch preset.
- **Build** runs Make with every patch and parameter as shown, through
  `AIR10_PATCH_ARGS` or `AIR11_PATCH_ARGS`, and does not save the preset. Make
  builds the payloads when needed and rebuilds the image only when the options
  or the input change.
- **Stop** ends the running command. **Verbose** (`V=1`) lists what each patch did.

**Flash device (bottom right)**

- **Connection**: how the window reaches the device; see
  [Connections](#connections). Each platform remembers its own.
- **Firmware**: the image to flash or verify. **Region**: what Flash writes
  from it; see [Regions](#regions). **Backup (dump)**: where Dump backup
  writes the firmware read from the device.
- **More** backs up the separate memory chip that holds device data. On
  Air10, use UART or AirBridge for the EEPROM. On Air11,
  [back up the NOR chip](as11/service_dump.md#back-up-the-nor-chip-and-ota-key)
  over CAN, AirCANnect or Bluetooth in service mode.
- Hover a button for the command it runs over the selected connection.

The log at the bottom shows the output. Green lines are successful steps,
orange are warnings or skipped patches, red are errors. When a command ends
the log says `Done` or `Failed` and may add a hint. A native Air11 update
ends with `Update triggered` instead; see [Flashing](#flashing).

### Connections

| Connection | Platform | Fields | Tools |
|------------|----------|--------|-------|
| SWD (OpenOCD) | Both | **Adapter**: one that `run-ocd.sh` supports (`stlink`, `jlink`); **Serial** (optional) selects one of several programmers | `run-ocd.sh` |
| UART | Air10 | **Port** of the USB-UART adapter, such as `COM3` or `/dev/ttyACM0` | `resmed_flash.py` |
| AirBridge (TCP) | Air10 | **Host**: `HOST[:PORT]` of the bridge | `resmed_flash.py` |
| CAN | Air11 | **Port** of the CAN adapter, or a SocketCAN interface such as `can0`; **Adapter type** `waveshare` for Waveshare adapters | `as11_flash.py`, `as11_config.py` |
| AirCANnect (TCP) | Air11 | **Host**: `HOST[:PORT]` of the bridge | `as11_flash.py`, `as11_config.py` |
| BLE, native | Air11 | **Device** (paired alias or address), **Apply**, optional **OTA key file** | `as11_flash.py`, `as11_config.py` |
| BLE, [OpenFGBL service](#openfgbl-over-ble) | Air11 | **Device** (advertised name, address or alias), optional **Service key file** | `as11_flash.py` |

The **Port** list shows the serial ports found on the system. The
**Device** list shows saved Air11 aliases and addresses.

For Air11 over CAN, AirCANnect or BLE, **Protocol** selects how the
window communicates with the device. AirBreaker remembers the BLE
choice separately from CAN and AirCANnect.

- **native (JSON-RPC)** talks to the running application.
- **patched bootloader** (CAN or AirCANnect) talks to OpenFGBL or the
  fgbl-service extension. The tool restarts the device into service
  mode if needed.
- **OpenFGBL service** (BLE) connects to a device already in service mode.

With native BLE, `authenticated` apply needs the device's OTA key from
the key file, `AS11_OTA_KEY` or the paired device entry. For `plain`
apply requirements, see [Air11 flashing](as11/flashing.md#bluetooth-updates).

SWD runs `run-ocd.sh` once per button with the platform's OpenOCD
configuration (`airsense` or `as11`), the adapter, one command and `shutdown`.
The other connections run the tool once per button:

| Button | SWD | UART, AirBridge | Native protocol | Service mode |
|--------|-----|-----------------|-----------------|--------------|
| Check device | `identify` | `--info` | [`as11_flash.py identify`](../tools/as11_flash.md#identify) | `service enter` |
| Dump backup | `dump BACKUP` | `--dump BACKUP` | -- | `service read-flash BACKUP --enter` |
| Flash | the region's command with `FIRMWARE` | `-f FIRMWARE` and the region | `flash -f FIRMWARE` and the region | `service flash -f FIRMWARE` and the region |
| Verify | `verify FIRMWARE` | -- | -- | -- |
| Reset | `reset run` | -- | `as11_config.py reset` | `service reset` |
| More | -- | `--dump-eeprom FILE` | -- | `service read-nor FILE --enter` |

Buttons marked `--` are disabled. Flash over SWD verifies the written image.
If you connect to the bootloader, **Check device** and **Dump backup**
leave the device in service mode. **Flash** and **Reset** restart it.

#### OpenFGBL over BLE

The device must already run [OpenFGBL](as11/openfgbl.md). Install
`bleak`, `cryptography` and `dissononce` in the Python that runs
AirBreaker. On Windows, run this command in PowerShell.

```powershell
py -3 -m pip install bleak cryptography dissononce
```

1. Hold Start/Stop while connecting power. Release it when the light
   alternates white and green.
2. Select **BLE** and **OpenFGBL service**. In **Device**, enter the
   full name shown by a Bluetooth scanner (`OpenFGBL-XXXXXXXX`), the
   device address or an existing Air11 alias.
3. If you have a [client key](../tools/as11_flash.md#openfgbl-over-ble),
   select its PEM file under **Service key file**. Leave it blank to use
   the key saved with [`devices service-key`](../tools/as11_config.md#devices)
   or a one-time key if none is saved.
4. Press **Check device**. If the log asks for approval, press and
   release Start/Stop within 30 seconds.

Each button opens a new connection. With a one-time key, approve each
connection separately. With a saved key, OpenFGBL remembers the last
approval until the device restarts.

### Regions

**Region** selects which parts of the firmware to install. On Air11,
SWD skips the bootloader during a `full image` write if it is protected
or missing from the file. Other connections keep the installed bootloader
by default.

| What to install | SWD | Air10 (UART, AirBridge) | Air11 (CAN, AirCANnect, BLE) |
|-----------------|-----|-------------------------|------------------------------|
| Application and model definition | -- | `CMX` (default) | `APCX` (default) |
| Model definition only | -- | `CCX` | `CONF` |
| Application only | -- | `CDX` | `APPL` |
| Bootloader only | `BLX` (Air10) or `FGBL` (Air11) | `BLX` | `FGBL` |
| Complete firmware including the bootloader | `full image` (default) | `all` | `FGCB` |

The model definition lists the features and settings your device offers.
To install a bootloader patch, choose the bootloader or the complete
firmware. If a bootloader write is interrupted and the device can no
longer start, recovery requires SWD.

## Building a firmware image

1. Select the platform, `air10` or `air11`.
2. Tick the patches you want, starting from a saved preset or from
   **Based on** `plus` (Air10) if you like. Hover a patch to read what it does.
3. Choose your backup as **Input firmware**.
4. On Air11, tick **Build with OpenFGBL** to replace the bootloader in
   the image. This is required for a first installation on a device with
   the [factory 2.1.0 bootloader](as11/quickstart.md#1-check-the-bootloader).
5. If the Air11 image you are building uses OpenFGBL or has no bootloader,
   untick all factory bootloader patches under **Miscellaneous**.
   **Add bootloader support for firmware dump and restore over CAN**
   is on by default and stops the build if left ticked.
6. Press **Build**. On the first OpenFGBL build, choose **View license**
   to read the terms, then **Accept** to continue or **Cancel** to stop.

The first build compiles the payloads and can take a few minutes. The
log lists each patch as `[OK]`, `[SKIP]` or `[ERROR]` and ends with `Done`
and the output image path.

Press **Save** to keep the selection as a preset for later builds; building
does not need one.

To build a saved preset from a terminal:

```bash
make AIR10_FIRMWARE=stm32.bin AIR10_PATCH_ARGS='--preset NAME' build/stm32-patched.bin
make as11 AIR11_PATCH_ARGS='--preset NAME'
```

## Flashing

> **Dump first.** Make a backup once, while the device is still running
> stock firmware. Keep the file safe so you can restore the original firmware.

For a first Air11 installation, [check the bootloader](as11/quickstart.md#1-check-the-bootloader)
and use only a method listed for your device. Over SWD, **Check device**
shows the bootloader ID and whether it is protected (`SECURITY`). On a
protected device, install in the terminal by following
[Factory-secured devices](as11/factory_secured.md).

With the native protocol, **Check device** shows the application and
bootloader IDs in the log. If the application reports an OpenFGBL version,
`Bootloader` shows that version and `Compatibility` shows the ID used for
updates. A factory version number alone does not rule out OpenFGBL.

1. Connect the device:
   - SWD: open the device and connect the programmer as in
     [Air10 wiring](wiring.md) or [Air11 connection](as11/connection.md#swd)
   - UART: see [serial connection](serial_connection.md)
   - CAN: see [Air11 CAN connection](as11/connection.md#can)
   - BLE: [pair the device](as11/connection.md#bluetooth) for the native
     protocol or [start OpenFGBL service](#openfgbl-over-ble)

   Power the device and select the matching platform and connection in the
   window.
2. Fill in the [connection's fields](#connections). For Air11, select
   **native (JSON-RPC)** to use the running application. For service
   mode, select **patched bootloader** over CAN or AirCANnect, or
   **OpenFGBL service** over BLE.
3. Press **Check device** to confirm the connection.
4. Save a backup with **Dump backup** before flashing. The native protocol
   cannot read flash. An Air11 backup in service mode always holds the
   full 2 MiB, whatever **Region** shows. UART and AirBridge require
   the [serial dump bootloader](serial_dump.md). The window asks before
   overwriting an existing backup. For an Air11 SWD backup, check the log.
   `WARNING: FGBL is protected` means the backup omits the bootloader.
   AirBreaker keeps the filename you selected, even if it is `as11.bin`.
5. Set **Firmware** to the patched image, choose [what to install](#regions)
   under **Region** and press **Flash**. The window asks you to confirm
   and warns when no backup exists. On Air11, it also warns when the
   backup was not made in this window or has changed since.
   Keep the device and the connection up until the log says `Done`.
   With **native (JSON-RPC)**, the log says `Update triggered` when the
   device accepts the update. The device installs it after a restart, so
   keep it powered until the home screen returns. The Flash step stays
   without a tick because the window does not see the result.
6. Over SWD, optionally press **Verify** to compare the device with the file.
   Press **Reset** to restart the device.

On Air11, [check the installation](as11/flashing.md#verify) after the
restart, and [reassemble the device](as11/disassembly.md#reassembly) if you
used SWD.

Over SWD, Air11 **Verify** skips the bootloader under the same conditions
as **Flash**. Closing the window while flashing asks for confirmation,
because stopping a flash can leave the device without working firmware.

On Windows and in WSL, OpenOCD runs in WSL. It needs `openocd` and `usbutils`
there (`sudo apt install openocd usbutils`) and a one-time `usbipd bind`; see
the [WSL setup](wsl_setup.md#forward-an-swd-programmer-into-wsl2-optional).
`run-ocd.sh` attaches the programmer when WSL does not see it yet.

The UART, CAN and BLE tools run with the Python that runs the window, so on
Windows they open COM ports and Bluetooth directly. That Python needs
`pyserial` for UART, AirBridge and serial CAN adapters, and `bleak` and
`cryptography` for BLE. See [serial adapters](wsl_setup.md#serial-adapters)
and [Bluetooth for Air11](wsl_setup.md#bluetooth-for-air11).
[OpenFGBL over BLE](#openfgbl-over-ble) also needs `dissononce`.

For EEPROM restore, OTA containers and other operations, use the command-line
tools; see [Air10 flashing](flashing.md) and [Air11 flashing](as11/flashing.md).

## Troubleshooting

| Message or symptom | What to do |
|--------------------|------------|
| Python 3 was not found (Windows) | Install Python from python.org with tcl/tk selected, or set up WSL |
| `No module named 'tkinter'` | Install tkinter: `sudo apt install python3-tk` |
| `WSL is missing: ...` | Let the window open the install console, or run the `sudo apt-get install` command it shows |
| `flash_new: expected a ... full image` | Check the selected platform and file size. Air10 takes a 1 MiB image. Air11 takes a 2 MiB image or a 1920 KiB backup without the bootloader. |
| `openocd: command not found` | Install OpenOCD (in WSL: `sudo apt install openocd usbutils`) |
| `Error: open failed` | OpenOCD found no programmer: check the cable and driver, or in WSL that usbipd shares it |
| `No module named 'serial'`, `pyserial is required` | Install pyserial in the Python that runs the window: `pip install pyserial`, or the `python3-serial` package |
| `bleak not installed` | Run `python -m pip install bleak cryptography` with the Python that runs the window. On Windows, use Windows Python for Bluetooth. |
| `no MAC/UUID/alias matched` | Pair the device first: `python/as11_config.py devices pair ADDRESS` |
| `WSL cannot reach <file>` | Move the file into the repository folder |
| A patch shows `[SKIP]` | It does not apply to this firmware version, or a required option is off. Read the log line |
| A setting is missing from the device menu | The build ran out of menu slots or labels; the verbose log says which. See [custom settings](../custom_settings.md) |
| Save asks about replacing the file | The preset was not written by this window, or the name is taken; saving replaces its comments and layout |

## Files

| File | What it is |
|------|------------|
| `presets/user/air10/NAME.config`, `presets/user/air11/NAME.config` | Your saved presets, ignored by Git. See [presets](../patch_options.md#presets) |
| `patch-airsense.config`, `patch-airsense-s11.config` | Local options files, edited by hand |
| `build/stm32-patched.bin`, `build/as11-patched.bin` | The images the window builds |
| `build/airbreaker-air10-input.bin`, `build/airbreaker-air11-input.bin` | Copy of an input image whose path Make cannot take, such as one with spaces; the log says when it is used |
| `stm32.bin`, `as11.bin` | Default paths of the stock dumps (the backups) |
| `.airbreaker.json` | In your home folder: the selected platform; per platform the file paths, preset, connection and its fields; the SWD adapter and serial, and Verbose |

## See also

- [Patching guide](patching.md) and [Air11 patching](as11/patching.md): what each patch does
- [Air10 flashing](flashing.md) and [Air11 flashing](as11/flashing.md): the same steps by hand, and the other methods
- [Patch options](../patch_options.md): presets, the local options files and command-line options
- [WSL setup](wsl_setup.md) and [OpenOCD](openocd.md)
