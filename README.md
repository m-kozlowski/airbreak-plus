# airbreak-plus

Firmware modification toolkit for ResMed AirSense and AirCurve devices.

| Platform | Guide |
|----------|-------|
| AirSense 10 / AirCurve 10 | [Air10 Quickstart](docs/guide/quickstart.md) |
| AirSense 11 / AirCurve 11 | [Air11 Quickstart](docs/guide/as11/quickstart.md) |
| Series 9 | Partial support; no maintained guide |

## What it does

### Air10

- [Unlocks all therapy modes](docs/guide/features/general.md#all-therapy-modes)
- [Unlocks clinical settings menu with full pressure range](docs/guide/features/general.md#clinical-settings-and-pressure-range)
- [Removes motor runtime hours nag screen](docs/guide/features/general.md#motor-runtime-warning)
- [Expands EDF recording across unlocked therapy modes](docs/guide/features/general.md#edf-recording)
- [Maintains myAir cloud compatibility across therapy modes](docs/guide/features/general.md#myair-cloud-compatibility)
- [Custom VAuto pressure support](docs/guide/features/custom_vauto.md) in the VAuto slot
- [Runtime ASV and ASVAuto backup-rate control](docs/guide/features/asv_backup_rate.md)
- [Selectable Square Wave pressure shaping](docs/guide/features/squarewave.md) for S, ST, T, and PAC
- [Continuous LCD and button brightness adaptation](docs/guide/features/backlight.md)
- [Humid Start](docs/guide/features/humid_start.md): holds the heated tube back so the air reaches the target humidity sooner
- [ILI9325/ILI9328 LCD driver](docs/guide/features/general.md#replacement-lcd-driver) (the most common replacement panel available for these devices)

<p align="center">
  <img src="docs/images/unlocked-therapy-modes-1.png" alt="Unlocked therapy modes" width="180">
  <img src="docs/images/unlocked-therapy-modes-2.png" alt="Unlocked therapy modes" width="180">
  <img src="docs/images/unlocked-pressure-ranges.png" alt="Unlocked pressure ranges" width="180">
  <img src="docs/images/custom-vauto-settings.png" alt="Custom VAuto settings" width="180">
  <img src="docs/images/asv-backup-rate-setting.png" alt="ASV Backup Rate settings" width="180">
  <img src="docs/images/custom-square-wave.png" alt="Square Wave settings" width="180">
  <img src="docs/images/backlight-settings.png" alt="Backlight settings" width="180">
</p>

Best support for SX567-0401 and SX567-0402 firmware. Other versions are handled with reduced feature coverage.

### Air11

- [Unlocks all therapy modes](docs/guide/as11/features.md#supported-therapy-modes)
- [Allows custom ASV and ASVAuto pressure-support ranges](docs/guide/as11/features.md#asv-pressure-support-range)
- [Allows backup breaths to be disabled in ASV and ASVAuto](docs/guide/as11/features.md#asv-backup-rate)
- [Adds respiratory statistics to the therapy screen](docs/guide/as11/features.md#therapy-screen)
- [Adds an optional clock to the home and therapy screens](docs/guide/as11/features.md#header-clock)
- [Expands EDF recording across unlocked therapy modes](docs/guide/as11/features.md#edf-recording)
- [Maintains myAir cloud compatibility across therapy modes](docs/guide/as11/features.md#variant-reporting)
- [Unlocks configured languages and selected firmware defaults](docs/guide/as11/features.md#languages-and-defaults)
- [Allows firmware updates and clock correction over Bluetooth](docs/guide/as11/features.md#remote-access)
- [Removes the design-life warning triggered after ~20,000 hours of runtime](docs/guide/as11/features.md#device-design-life-message)

<p align="center">
  <img src="docs/images/as11-therapy-modes-1.png" alt="Unlocked therapy modes" width="180">
  <img src="docs/images/as11-therapy-modes-2.png" alt="Unlocked therapy modes" width="180">
  <img src="docs/images/as11-therapy-modes-3.png" alt="Unlocked therapy modes" width="180">
  <img src="docs/images/as11-therapy-modes-4.png" alt="Unlocked therapy modes" width="180">
  <img src="docs/images/as11-asv-psrange.png" alt="Unlocked pressure ranges" width="180">
  <img src="docs/images/as11-asv-backuprate.png" alt="ASV Backup Rate settings" width="180">
  <img src="docs/images/as11-clock.png" alt="Header clock" width="180">
  <img src="docs/images/as11-therapy-stats.png" alt="Extra info on therapy screen" width="180">
</p>

## Getting started

Windows users can prepare the common build environment with the
[WSL2 setup guide](docs/guide/wsl_setup.md).

| Guide | Air10 | Air11 |
|-------|-------|-------|
| Quickstart | [Air10 Quickstart](docs/guide/quickstart.md) | [Air11 Quickstart](docs/guide/as11/quickstart.md) |
| Disassembly | [Air10 disassembly](docs/guide/disassembly.md) | [Air11 disassembly](docs/guide/as11/disassembly.md) |
| Connections | [SWD wiring](docs/guide/wiring.md) or [serial connection](docs/guide/serial_connection.md) | [Bluetooth, CAN or SWD](docs/guide/as11/connection.md) |
| Firmware dump | [OpenOCD](docs/guide/openocd.md) | [OpenOCD](docs/guide/as11/openocd.md) or [CAN backup](docs/guide/as11/service_dump.md) |
| Patching | [Air10 patching](docs/guide/patching.md) | [Air11 patching](docs/guide/as11/patching.md) |
| Flashing | [Air10 flashing](docs/guide/flashing.md) | [Air11 flashing](docs/guide/as11/flashing.md) |

## Reference

### Air10

| Document | Content |
|----------|---------|
| [resmed_config](docs/tools/resmed_config.md) | UART configuration tool |
| [resmed_flash](docs/tools/resmed_flash.md) | UART firmware flash and dump tool |
| [as10_languages](docs/tools/as10_languages.md) | Firmware language export and rebuilding |
| [Config variables](docs/config_variables.md) | Firmware variable system and globals[] structures |
| [Variable reference](docs/var_reference.tsv) | Firmware variables with var_id, UART name, EDF signal |
| [Patching: Custom settings](docs/custom_settings.md) | Variable assignments, reclaimed resources, persistence, and menu registry |
| [Patching: Patch payloads](docs/patch_payloads.md) | Versioned payload build, code-cave allocation, stubs, and ABI slots |
| [eeprom_tool](docs/tools/eeprom_tool.md) | SPI EEPROM access (deprecated, see [native support](https://github.com/m-kozlowski/airbreak-plus/blob/master/docs/tools/resmed_config.md#calibration-eeprom)) |
| [UART protocol](docs/serial_protocol.md) | Frame format and commands |
| [oximeter protocol](docs/oximeter_protocol.md) | Oximetry data submission specification |

### Air11

| Document | Content |
|----------|---------|
| [as11_config](docs/tools/as11_config.md) | Configuration, RPC, streams, events, spools, and BLE pairing |
| [as11_flash](docs/tools/as11_flash.md) | Firmware updates over CAN or BLE and storage access over CAN with the [fgbl-service extension](docs/guide/as11/features.md#fgbl-service) |
| [CONF block format](docs/as11/conf_block_format.md) | Descriptor and schema structures |
| [Variable reference](docs/as11/var_reference.tsv) | Cross-version variable names and metadata |
| [as11_descriptors](docs/tools/as11_descriptors.md) | Offline firmware and CONF inspection |
| [Patching: Patch payloads](docs/as11/patch_payloads.md) | Versioned payload builds, code-cave allocation, native stubs, and callback integration |
| [CAN connection](docs/as11/can_connection.md) | Connectors, wiring, and tested adapters |
| [CAN protocol](docs/as11/can_protocol.md) | CAN datagrams, VCIDs, and service endpoints |
| [Bluetooth protocol](docs/as11/bluetooth_protocol.md) | BLE pairing, session, and transport |
| [RPC protocol](docs/as11/rpc_protocol.md) | JSON-RPC methods and message transport |
| [OTA protocol](docs/as11/ota_protocol.md) | Upgrade containers, authentication, and targets |
| [EDF signals](docs/as11/edf_signals.md) | Air11 EDF file and signal schemas |

### AirMini

| Document | Content |
|----------|---------|
| [as11_config](docs/tools/as11_config.md) | Bluetooth pairing, RPC, and logged-data downloads |
| [airmini_descriptors](docs/tools/airmini_descriptors.md) | CONF inspection and scalar descriptor editing for firmware 4.0.3.50927 |
| [CONF block format](docs/airmini/conf_block_format.md) | All 17 roots, record layouts and APPL consumers |
| [RPC protocol](docs/airmini/rpc_protocol.md) | JSON-RPC methods, notifications, and channel permissions over SPP and CAN |

## Related

- [airbridge](https://github.com/m-kozlowski/airbridge) - ESP32 WiFi bridge for AirSense 10 service port
- [aircannect](https://github.com/m-kozlowski/aircannect) - Wireless adapter for AirSense/AirCurve 11 devices
