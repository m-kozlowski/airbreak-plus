# Air11 Bootloader Service Protocol

Airbreak for FGBL 1.1 and 2.1 uses [fgbl-service-core](https://github.com/m-kozlowski/fgbl-service-core).
The [core protocol](https://github.com/m-kozlowski/fgbl-service-core/blob/master/docs/protocol.md)
defines CAN framing, commands, memory ranges and status values.
The [Python client](../../python/lib/as11_service.py) supports direct CAN and
the AirCANnect TCP bridge.

## ISO-TP framing

For direct CAN use the [ISO-TP profile](https://github.com/m-kozlowski/fgbl-service-core/blob/master/docs/protocol.md#iso-tp-framing).
The TCP bridge performs CAN segmentation and flow control for its client.

## Service versions

Service 0.10.0 accepts an empty SECURITY_INFO request and reports combined
boot signature enforcement. Starting with 0.16.0, clients can request
[separate policy fields](https://github.com/m-kozlowski/fgbl-service-core/blob/master/docs/protocol.md#security_info-0x09)
with selector 1. Service 0.17.0 adds
[DIAGNOSTICS](https://github.com/m-kozlowski/fgbl-service-core/blob/master/docs/protocol.md#diagnostics-0x0a)
for service entry details and on-demand checks. INFO reports the running
native FGBL build ID. OpenFGBL-specific commands return `BadCommand` on
Airbreak.

## AirCANnect TCP transport

AirCANnect exposes complete service packets over its TCP endpoint, normally on
port 39011. The host exchanges one packet at a time.

1. Connect to the TCP endpoint.
2. Send one complete service request packet, beginning with `0xa5`.
3. Read the eight-byte response header.
4. Read `payload_length + 2` more bytes.
5. Validate the service packet and CRC before sending the next request.

There is no TCP length prefix, delimiter, JSON encoding, or ISO-TP framing.
The service header provides the record length. A TCP client MUST receive the
complete response before sending another request. Binary service traffic is
separate from AirCANnect's line-oriented JSON-RPC behavior.

AirCANnect intercepts command `0x01` (`ENTER`) on this TCP endpoint and MUST
NOT forward it to the device. The request status and payload MUST be zero and
empty. AirCANnect uses the ENTER sequence for its internal INFO transaction.
Before sending `ResetDevice(Fast)`, it MUST block new bridge-managed RPC and
complete or cancel operations already in flight. It then transmits entry
traffic until the internal INFO succeeds or 30 seconds elapse.

On success, AirCANnect returns ENTER with status `OK`, the request sequence,
and exactly the 19-byte INFO payload. It leaves the connection open in normal
packet-bridge mode and MUST NOT forward the intercepted INFO response again.
CAN ownership remains exclusive to that service connection until it closes.
On timeout AirCANnect returns ENTER with `EntryTimeout`, closes the connection,
and releases ownership. Other failures MUST also release it.

When a service connection closes, AirCANnect abandons its request if the
device has not accepted it with Flow Control. A request the device may have
accepted is completed or timed out without retry, and its response is
discarded. Ownership is released once no request remains in flight.

While the service channel is in use, AirCANnect reads one request from any
other service connection and closes that connection. The channel is in use
while a connection holds ownership or a request is in flight. A request with
valid magic, version, and CRC is first answered with its command and sequence,
status `Busy`, and an empty payload. AirCANnect MUST NOT transmit that request
on CAN or disturb the connection using the channel.
