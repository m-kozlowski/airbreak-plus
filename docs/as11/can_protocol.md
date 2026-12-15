# Air11 CAN Protocol

Air11 exposes a local service RPC path on the hidden CAN lines in the power
connector area. The bus also carries diagnostic log traffic.

This document describes the CAN bus and Air11 DatagramCan/RPC framing only. It
does not describe any specific USB-CAN adapter protocol.

## Contents

- [Physical bus](#physical-bus)
- [Known CAN IDs](#known-can-ids)
- [DatagramCan frame format](#datagramcan-frame-format)
  - [Single-frame datagram](#single-frame-datagram)
  - [Multi-frame datagram](#multi-frame-datagram)
- [NCP binary RPC over CAN](#ncp-binary-rpc-over-can)
- [JSON RPC over CAN](#json-rpc-over-can)
- [Bluetooth passthrough](#bluetooth-passthrough)
- [Modem passthrough](#modem-passthrough)
- [Local accessories](#local-accessories)
  - [TxLink 2](#txlink-2)
- [Service access](#service-access)
- [Bootloader service mode](#bootloader-service-mode)
- [Debug log stream](#debug-log-stream)

## Physical bus

Bus settings:

| Setting | Value |
|---------|-------|
| Bitrate | 1 Mbps |
| Identifier format | standard 11-bit IDs |
| Data frames | classic CAN, 8-byte payloads |
| Transceiver | board has a TLE9250V-class CAN transceiver |


## Known CAN IDs

| CAN ID | Direction | Meaning |
|--------|-----------|---------|
| `0x381` | host to device | NCP binary RPC request datagrams |
| `0x380` | device to host | NCP binary RPC response datagrams |
| `0x383` | host to device | JSON RPC request datagrams |
| `0x382` | device to host | JSON RPC response and notification datagrams |
| `0x7ec` | host to device | bytes to the Bluetooth module UART |
| `0x7ed` | device to host | bytes from the Bluetooth module UART |
| `0x7ea` | host to device | modem passthrough commands and data |
| `0x7eb` | device to host | modem passthrough replies and data |
| `0x259` | accessory to device | power-supply identification datagrams |
| `0x25b` | accessory to device | TxLink 2 presence datagrams |
| `0x796` | device to host | CAL/S70 debug log stream |
| `0x2c8` | device to host | `FgPowerup` boot notification |
| `0x3c1` | host to patched bootloader | binary service request and response Flow Control |
| `0x3c0` | patched bootloader to host | binary service response and request Flow Control |

## DatagramCan frame format

Air11 fragments one datagram across classic 8-byte CAN frames. The low two
bits of byte 0 are the frame flag; the upper six bits are zero.

### Single-frame datagram

Payloads up to 7 bytes:

```
[0x03] [payload:0..7]
```

### Multi-frame datagram

Payloads longer than 7 bytes:

```
start:  [0x01] [crc32_le:4] [payload bytes 0..2]
middle: [0x00] [payload bytes, up to 7]
end:    [0x02] [payload bytes, up to 7]
```

CRC32 is IEEE CRC32 over the complete reassembled payload. It is checked when
the end frame arrives.

There is no datagram sequence number. The receiver depends on CAN ordering for
frames with the same arbitration ID.

## NCP binary RPC over CAN

The small CAN RPC lane carries binary `NcpCommandBuffer` records:

| Direction | CAN ID |
|-----------|--------|
| host to device | `0x381` |
| device to host | `0x380` |

NCP addresses the same RPC service registry as JSON by numeric command ID. It
also provides binary-only commands for direct DataItem access, effective
numeric bounds, bounded memory windows, and periodic raw-sample mappings. The
stack, record format, permissions, and additional commands are documented in
the [NCP binary RPC protocol](ncp_protocol.md).

## JSON RPC over CAN

The RPC payload is a UTF-8 JSON object as described in the
[RPC protocol](rpc_protocol.md),
wrapped in DatagramCan and sent on:

| Direction | CAN ID |
|-----------|--------|
| host to device | `0x383` |
| device to host | `0x382` |

Example request payload before DatagramCan fragmentation:

```json
{"jsonrpc":"2.0","method":"GetVersion","id":1}
```

The device response is a DatagramCan payload on `0x382`:

```json
{"jsonrpc":"2.0","id":1,"result":{"RPC":{"GetVersion":"2.0"}}}
```

Notifications have a `method` field and no `id`. They can arrive while a
request is waiting for its matching response.

## Bluetooth passthrough

The bridge carries the Bluetooth module's Silicon Labs BGAPI byte stream in
DatagramCan payloads. With flight mode off, either `FGState=TestMode` or
`BluetoothPassthrough=On` selects the passthrough driver mode. Forwarding
starts only when `BluetoothPassthrough` (`_BNP`) is `On` and `_BCO` is `2`.

## Modem passthrough

Air11 handles the CRLF-terminated control lines in DatagramCan payloads.
`AT-PASSTHROUGH-ON` requests the modem channel. Air11 replies `OK` when it
starts forwarding AT commands and modem responses, or `NOT-READY` if it
cannot acquire the channel. `AT-PASSTHROUGH-OFF` releases the channel.

## Local accessories

Power-supply identification and TxLink 2 presence use private DatagramCan
endpoints. Power-supply messages are described in
[Power-supply detection](power_supply_detection.md).

### TxLink 2

TxLink 2 uses two independent CAN paths:

| Purpose | CAN ID | Payload |
|---------|--------|---------|
| accessory presence | `0x25b` to device | reassembled DatagramCan payload `01 00` |
| live data and control | `0x383` / `0x382` | JSON RPC |

Air11 opens `0x25b` as an 8-byte receive-only endpoint. `_TXC` /
`TxLink2Connected` starts as `Unknown`, becomes `No` after 15 seconds without a
valid presence packet, and becomes `Yes` after `01 00`. A transition to `Yes`
emits the `TxLink2Connected` system activity event. A later valid packet can
change `No` to `Yes`. The 15-second timeout only resolves the initial `Unknown`
state and does not age `Yes` back to `No`.

The presence endpoint carries no therapy samples. TxLink live data uses the
normal `StartStream` RPC path on `0x383` / `0x382`; see
[RPC streams](rpc_streams.md). It reads current DataItem values and does not
create a separate TxLink recording.

`_TXC` also subtracts `208` from `_SCL` while its value is `Unknown` or `Yes`;
see
[Power-supply detection](power_supply_detection.md#runtime-effects).

## Service access

The CAN RPC endpoint exposes a service-level method set, including methods not
normally visible on the paired BLE patient path. Examples include
`SetDateTime`, `ApplyUpgrade`, `ResetDevice`, `StoreSecurityData`,
`VerifySecurityData`, `ClearAutoConnectList`, and `EnableSecurity`.

This is a plaintext local service lane. The protocol does not add the BLE
SRP/AES layer.

## Bootloader service mode

The [fgbl-service extension](../guide/as11/features.md#fgbl-service)
uses ISO-TP and a binary packet protocol on `0x3c1` / `0x3c0`.
It is independent of DatagramCan and application RPC.
See the [fgbl-service protocol](bootloader_service_protocol.md) for the
packet format, commands, and storage targets.

## Debug log stream

CAN ID `0x796` carries CAL/S70 debug log text. The stream can contain boot
messages, internal JSON-RPC traffic to the cellular side, and application log
lines. Typical text includes records such as:

```text
S703CChecking CalManufacturingMode
S7048RPC TX:{"jsonrpc":"2.0","id":1,"method":"Get","params":["UniversalIdentifier"]}
```

The first byte of each 8-byte CAN frame belongs to DatagramCan framing, so text
consumers should decode the datagram layer before parsing the S70 records.
