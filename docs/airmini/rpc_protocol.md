# AirMini RPC Protocol

AirMini firmware exposes JSON-RPC over Bluetooth Classic Serial Port Profile
(SPP) and CAN. This reference covers application `SW03900.01.4.0.3.50927`
with configuration `CF03900.01.03.00.50927`. JSON-RPC and the binary NCP
encoding share numeric command IDs and channel permissions.

For a CLI download example, see [as11_config logged-data](../tools/as11_config.md#logged-data).
DataItem metadata, event families, and periodic collections are described in
the [AirMini CONF block format](conf_block_format.md).

## Contents

- [Message format](#message-format)
- [Method index](#method-index)
- [Method reference](#method-reference) (alphabetical)
- [Notifications](#notifications)
- [Permission channels](#permission-channels)
- [Transport](#transport)
- [Error codes](#error-codes)

## Message format

Requests are UTF-8 JSON objects. Use the contract version listed in the
[method index](#method-index). Method names, parameter keys, and selectors
are case-sensitive. Omit `params` for methods that take no arguments.

```json
{"jsonrpc":"1.0","method":"Get","id":1,"params":["TherapyMode"]}
```

Responses use `jsonrpc: "2.0"` and echo the request ID. Numeric and string
IDs are accepted. The serialized ID must fit in 11 bytes, including any
quotes. A small positive integer fits all methods.

```json
{"jsonrpc":"2.0","id":1,"result":{"TherapyMode":"AutoSet"}}
```

Errors replace `result` with `error`. The optional `data` member carries
method-specific detail.

```json
{"jsonrpc":"2.0","id":1,"error":{"code":-11201,"message":"InvalidObject","data":{"InvalidObjects":["_MOP"]}}}
```

Request examples show the complete envelope. Response examples show the
`result` value unless the complete envelope matters. Notifications omit
`id` and can arrive while a request is awaiting its response.

## Method index

`Command` is the numeric dispatcher ID. `Version` is the advertised request
version or, for the four FIG pairing and reconnect methods, the version used
on the wire. A dash marks a method with no advertised version. `Stock access`
refers to the [channel permissions](#permission-channels). Individual
methods also check device state and object availability.

| Method | Command | Version | Stock access | Parameters | Purpose |
|--------|--------:|---------|--------------|------------|---------|
| [`BtDisconnect`](#btdisconnect) | `0x39` | 1.0 | all | none | disconnect the Bluetooth link |
| [`CheckSessionIntegrity`](#checksessionintegrity) | `0x4b` | 2.0 | BT plaintext | `response` | finish FIG session authentication |
| [`ClearAutoConnectList`](#clearautoconnectlist) | `0x56` | 1.0 | service | none | clear the Bluetooth auto-connect list |
| [`ConfirmKeyExchange`](#confirmkeyexchange) | `0x49` | 2.0 | BT plaintext | `clientConfirmation` | confirm first-time FIG pairing |
| [`DiscardPairKey`](#discardpairkey) | `0x57` | 1.0 | BT encrypted | none | remove the stored FIG pair key |
| [`EnterMaskFit`](#entermaskfit) | `0x41` | 1.0 | application | `maskFitPressure` | request mask-fit state |
| [`EnterStandby`](#enterstandby) | `0x1a` | 1.0 | application | none | request standby state |
| [`EnterTherapy`](#entertherapy) | `0x1b` | 1.0 | application | none | request therapy state |
| [`GenerateAuthCode`](#generateauthcode) | `0x4c` | 1.1 | application | `nonce`, `keyLocation`, `algorithm` | compute an authentication code |
| [`Get`](#get) | `0x43` | 1.0 | application | array of object names | read DataItems and profiles |
| [`GetDateTime`](#getdatetime) | `0x04` | 1.0 | all | none | read the device RTC |
| [`GetHistory`](#gethistory) | `0x5b` | 1.0 | application | `Settings.fromDateTime` | download settings history |
| [`GetLoggedData`](#getloggeddata) | `0x11` | 1.0 | application | array of `{dataId, fromTime}` | download retained events and periodic samples |
| [`GetRtcAndSystemClocks`](#getrtcandsystemclocks) | `0x47` | - | service | none | read the RTC and high-resolution counter |
| [`GetVersion`](#getversion) | `0x06` | 2.0 | all | none | read identification and advertised capabilities |
| [`RequestSession`](#requestsession) | `0x4a` | 2.0 | BT plaintext | none | begin FIG reconnect authentication |
| [`Set`](#set) | `0x44` | 1.0 | application | object of names and values | write DataItems and profiles |
| [`StartKeyExchange`](#startkeyexchange) | `0x48` | 2.0 | BT plaintext | `clientPk` | begin first-time FIG pairing |
| [`StartStream`](#startstream) | `0x13` | 1.0 | application | `dataIds`, `sampleIntervalMs`, `reportIntervalMs` | configure live sampling |
| [`StorePassKey`](#storepasskey) | `0x52` | 1.0 | service | `passKey` | store the FIG passkey |
| [`SubscribeEvent`](#subscribeevent) | `0x3a` | 1.0 | application | `dataIds` | select event families and value changes |
| [`VerifyPassKey`](#verifypasskey) | `0x53` | 1.0 | service | `passKey` | check the stored FIG passkey |

### Advertised methods outside the JSON interface

`FlowGenerator.RPC` in [GetVersion](#getversion) is a static capability map.
Bluetooth JSON channels return a shorter map than CAN. The following entries
have no JSON request name in this release. Sending one by name returns
`Method Not Found` on either transport.

| Advertised on | Method names |
|---------------|--------------|
| CAN and Bluetooth | `InitiateUpgrade`, `UpgradeDataBlock`, `CheckUpgradeFile`, `ApplyAuthenticatedUpgrade`, `EraseData` |
| CAN | `SetDateTime`, `ApplyUpgrade`, `GetLedStatus`, `EnterTest`, `SetNextPowerUpDateTime`, `ResetDevice`, `StoreSecurityData`, `VerifySecurityData` |
| Bluetooth | `GetPairKey`, `GetSessionKey` |

Clock writes use binary NCP command `0x05`. The four FIG pairing and
reconnect methods and `GetRtcAndSystemClocks` are recognized by JSON but
omitted from both maps. AirMini has no `StartSpool` or `PullSpoolFragments`
JSON method. For stored data, use [GetLoggedData](#getloggeddata) or
[GetHistory](#gethistory).

## Method reference

### BtDisconnect

Requests disconnection of the Bluetooth link. The link can close before the
caller receives the reply.

```json
{"jsonrpc":"1.0","method":"BtDisconnect","id":1}
```

### CheckSessionIntegrity

Completes [RequestSession](#requestsession) on plaintext Bluetooth. Supply
the 32-byte HMAC-SHA256 of the decoded challenge under the stored pair key,
encoded as 64 hexadecimal characters.

```json
{"jsonrpc":"2.0","method":"CheckSessionIntegrity","id":2,"params":{"response":"<64 hexadecimal characters>"}}
```

```json
{"confirmation":true}
```

A failed proof returns `VerificationFailure`. After confirmation, use the
encrypted JSON channel with the session key `SHA256(masterPairKey || nonce)`.
The digest input is the concatenation of the two byte strings.

### ClearAutoConnectList

Clears the device's Bluetooth auto-connect list. Requires a service channel,
`FGState` equal to `TestMode`, and test submode `0x12`.

```json
{"jsonrpc":"1.0","method":"ClearAutoConnectList","id":1}
```

### ConfirmKeyExchange

Completes [StartKeyExchange](#startkeyexchange) on plaintext Bluetooth.
The client proof, server proof, and nonce are each 32 bytes encoded as hex.

```json
{"jsonrpc":"2.0","method":"ConfirmKeyExchange","id":2,"params":{"clientConfirmation":"<64 hexadecimal characters>"}}
```

```json
{"serverConfirmation":"<64 hexadecimal characters>","nonce":"<64 hexadecimal characters>"}
```

Verify the server proof before retaining the pair key. Derive the
current session key with `SHA256(masterPairKey || nonce)` over the decoded
bytes. A proof mismatch returns `VerificationFailure`.

### DiscardPairKey

Removes the stored FIG pair key. Requires the encrypted Bluetooth
channel. The operating system manages its Bluetooth bond separately.

```json
{"jsonrpc":"1.0","method":"DiscardPairKey","id":1}
```

### EnterMaskFit

Requests mask-fit state. `maskFitPressure` is a JSON number in the pressure
DataItem's engineering units. A value outside its current limits returns
`InvalidMaskFitPressure`. An unavailable state transition returns
`CannotTransitionToThatMode`.

```json
{"jsonrpc":"1.0","method":"EnterMaskFit","id":1,"params":{"maskFitPressure":10.0}}
```

The result contains `FGState` and includes the pressure in mask-fit state.

```json
{"FGState":"MaskFit","maskFitPressure":10.0}
```

### EnterStandby

Requests standby. The result reports the state reached. A rejected
transition returns `CannotTransitionToThatMode` and can include the current
`FGState` in the error data.

```json
{"jsonrpc":"1.0","method":"EnterStandby","id":1}
```

```json
{"FGState":"Standby"}
```

### EnterTherapy

Requests therapy. The result reports `FGState`. The current device state
can prevent the transition and produce `CannotTransitionToThatMode`.

```json
{"jsonrpc":"1.0","method":"EnterTherapy","id":1}
```

```json
{"FGState":"Therapy"}
```

### GenerateAuthCode

Returns an authentication code from the selected device key-provider entry.
`keyLocation` is an integer. The supported algorithm is `HMAC_SHA256`.
Encode the nonce as 32 to 512 bytes in hexadecimal. An unsupported
algorithm, malformed argument, or unavailable key location returns
`Invalid Params`.

```json
{"jsonrpc":"1.1","method":"GenerateAuthCode","id":1,"params":{"nonce":"<64 to 1024 hexadecimal characters>","keyLocation":0,"algorithm":"HMAC_SHA256"}}
```

```json
{"authCode":"<64 hexadecimal characters>"}
```

### Get

Reads individual DataItems and structured profile objects. Pass an array of
nonempty names. The result is an object keyed by the requested names.

```json
{"jsonrpc":"1.0","method":"Get","id":1,"params":["TherapyMode","MachineMetrics","ActiveProfiles"]}
```

Use canonical names on the wire. For example, the CONF tag `MOP` resolves
to `TherapyMode`, and `IPC` resolves to `CPAP-SetPressure`. The CLI can
resolve aliases locally. Prefixing a tag with an underscore does not form
an RPC selector. Some canonical names themselves begin with an underscore.

| Selector | Result |
|----------|--------|
| `FGState` | Current device state, e.g. `"Standby"` or `"Therapy"` |
| `TherapyMode` | Configured mode, e.g. `"CPAP"`, `"AutoSet"`, or `"HerAuto"` |
| `_BREATH_LOGGING_ENABLED` | Breath-recording gate, `"0"` or `"1"` |
| `ActiveProfiles` | Active therapy and feature profiles |
| `MachineMetrics` | Run meters and dates including `LastTherapyUseDateTime` |

Enums use symbolic strings, or numeric strings if the value has no label.
Numeric DataItems use descriptor scaling. A failed value read can yield `null`.
For a mixed request, `InvalidObject` can include both readable values and an
`InvalidObjects` array in `error.data`. Available fields depend on the
[profile schema](conf_block_format.md#g16----rpc-json-node-permission-table).

### GetDateTime

Reads the device RTC. The wire format is `YYYY-MM-DDTHH:MM:SS.mmmZ`.
The device labels its RTC calendar fields as UTC without a time-zone or
daylight-saving conversion. This call is available before FIG authentication.

```json
{"jsonrpc":"1.0","method":"GetDateTime","id":1}
```

```json
{"dateTime":"2026-09-08T20:12:55.575Z"}
```

### GetHistory

Downloads settings snapshots from the inclusive lower bound
`Settings.fromDateTime`. The only supported history object is `Settings`.
A missing object returns `InvalidObject`. A missing or malformed timestamp
returns `Invalid Params`.

```json
{"jsonrpc":"1.0","method":"GetHistory","id":1,"params":{"Settings":{"fromDateTime":"2008-01-01T00:00:00.001Z"}}}
```

```json
{"historyStreamId":1}
```

Collect [HistoricalEvents](#historicalevents) with the returned
`historyStreamId`. This method and [GetLoggedData](#getloggeddata) share
one transfer job. Starting either replaces the previous job.

### GetLoggedData

Downloads retained events and periodic series. Pass up to ten entries, each
with an exact `dataId` (1 to 48 characters) and an inclusive `fromTime`.
The device selects periodic samples starting at the first sample at or after
the requested time, even when it falls inside a storage block.

```json
{"jsonrpc":"1.0","method":"GetLoggedData","id":1,"params":[{"dataId":"UsageEvents-TherapyStatusEvent","fromTime":"2008-01-01T00:00:00.001Z"},{"dataId":"TherapyOneMinutePeriodic-Leak","fromTime":"2008-01-01T00:00:00.001Z"}]}
```

```json
{"logStreamId":1,"dataIds":[{"dataId":"UsageEvents-TherapyStatusEvent","valid":true},{"dataId":"TherapyOneMinutePeriodic-Leak","valid":true}]}
```

Check `valid` separately for each selector. Collect [LoggedData](#loggeddata)
with the returned `logStreamId` until every accepted selector is complete.
A valid selector can have zero records. More than ten entries returns
`TooManySignalsRequested`. An unavailable transfer job can return
`DataNotReady`.

Event IDs include `UsageEvents-TherapyStatusEvent` and
`TherapyEvents-RespiratoryEvent`. Periodic IDs use the stored series name,
such as `TherapyOneMinutePeriodic-InspiratoryPressure` or
`Diagnostic25HzPeriodic-BlowerFlow`. List both sets for the selected image
with [airmini_descriptors](../tools/airmini_descriptors.md).

```sh
airmini_descriptors.py firmware.bin events
airmini_descriptors.py firmware.bin collections --verbose
```

`fromTime` and the settings-history `fromDateTime` take a 24-character UTC
timestamp with three fractional digits and a trailing `Z`. The accepted
year range is 2000 to 2099. For settings snapshots, use [GetHistory](#gethistory)
and its dedicated notification format.

There is no end-time, page-size, or continuation-token parameter. When
resuming from the last timestamp, allow for replay and for distinct records
with equal timestamps. A backward clock adjustment can make records
unreachable through a time-based query.

### GetRtcAndSystemClocks

Reads the RTC and a high-resolution device counter. Requires a service
channel and `FGState` equal to `TestMode`. The result includes `RtcTime`
when the RTC value can be formatted. The unit of `HighResTime` is unspecified.

```json
{"jsonrpc":"2.0","method":"GetRtcAndSystemClocks","id":1}
```

```json
{"RtcTime":"2026-09-08T20:12:55.575Z","HighResTime":123456}
```

### GetVersion

Returns identification for the flow generator and Bluetooth module, plus
the channel-specific capability map under `FlowGenerator.RPC`. The example
shows two entries from that map. This call is available before FIG pairing.

```json
{"jsonrpc":"2.0","method":"GetVersion","id":1}
```

```json
{
  "FlowGenerator": {
    "IdentificationProfiles": {
      "Software": {
        "ApplicationIdentifier": "SW03900.01.4.0.3.50927",
        "BootloaderIdentifier": "SW03901.00.3.0.0.48255",
        "ConfigurationIdentifier": "CF03900.01.03.00.50927",
        "DataModelVersionIdentifier": "1.0.0.270"
      },
      "Hardware": {"HardwareIdentifier":"<device-specific identifier>"},
      "Product": {"UniversalIdentifier":"<device-specific UUID>"}
    },
    "RPC": {"GetDateTime":"1.0","GetVersion":"2.0"}
  },
  "BluetoothModule": {
    "IdentificationProfiles": {
      "Software": {"ApplicationIdentifier":"<Bluetooth module version>"},
      "Hardware": {"HardwareIdentifier":"<device-specific identifier>"},
      "Product": {"UniversalIdentifier":"<device-specific UUID>"}
    }
  }
}
```

### RequestSession

Begins a new Bluetooth session using the stored FIG pair key. Omit
`params`, including on reconnect. A `clientId` object is invalid on AirMini.

```json
{"jsonrpc":"2.0","method":"RequestSession","id":1}
```

```json
{"challenge":"<64 hexadecimal characters>","nonce":"<64 hexadecimal characters>"}
```

Both fields encode 32 bytes as hex. Use the challenge for
[CheckSessionIntegrity](#checksessionintegrity) and the nonce for the new
session key.

### Set

Writes named DataItems or nested profile members. The result reports
current values. Numeric inputs use the DataItem's engineering units and enum
inputs use the labels defined by the device model.

```json
{"jsonrpc":"1.0","method":"Set","id":1,"params":{"SmartStartStopFeature":{"SmartStart":"Off"}}}
```

RPC exposure and direct-write protection are separate descriptor flags.
Profile writes also depend on schema and runtime availability. A malformed
top-level argument returns `Invalid Params`. A failed member update
returns `SettingApplicationFailure`, which can include current values and
an `InvalidObjects` object. A multi-member write can succeed partially.
Read back the affected objects before retrying.

### StartKeyExchange

Begins FIG pairing with the AirMini's four-digit passkey on plaintext
Bluetooth. The SRP group is 1024 bits. Both public values are 128 bytes,
encoded as 256 hex characters, and the salt is 32 bytes encoded as hex.

```json
{"jsonrpc":"2.0","method":"StartKeyExchange","id":1,"params":{"clientPk":"<256 hexadecimal characters>"}}
```

```json
{"serverPk":"<256 hexadecimal characters>","salt":"<64 hexadecimal characters>"}
```

Complete the exchange with [ConfirmKeyExchange](#confirmkeyexchange).
The [FIG implementation](../../python/lib/resmed_fig.py) provides the SRP
group and proof calculation.

### StartStream

Configures one live stream and routes its notifications to the caller.
Each request replaces the previous selection, intervals, and destination,
including a stream configured on the other transport.

```json
{"jsonrpc":"1.0","method":"StartStream","id":1,"params":{"dataIds":["BlowerFlow-100hz","BlowerPressure-100hz"],"sampleIntervalMs":40,"reportIntervalMs":200}}
```

```json
{"dataIds":[{"dataId":"BlowerFlow-100hz","valid":true},{"dataId":"BlowerPressure-100hz","valid":true}],"streamId":1}
```

| Parameter | Accepted values |
|-----------|-----------------|
| `dataIds` | Up to 30 canonical DataItem names, each 1 to 48 characters |
| `sampleIntervalMs` | Integer from 10 to 65000 ms |
| `reportIntervalMs` | Integer from 10 to 300000 ms |

Both intervals round down to multiples of 10 ms. After rounding, the report
interval must be at least one sample interval and at most five. An invalid
sample or report interval returns `SampleRateNotAchievable` or
`ReportingRateNotSupported`, respectively. An invalid relationship between
them returns `Invalid Request`.

A selector with `valid:false` is omitted from sampling. A valid selector
can still have an inactive producer. Match [StreamData](#streamdata) by
`streamId`. A Bluetooth disconnect stops sampling when the current stream
destination is Bluetooth. A stream routed to CAN survives that disconnect.

To stop sampling, replace the selection with an empty list. The interval
fields can be omitted for this request.

```json
{"jsonrpc":"1.0","method":"StartStream","id":2,"params":{"dataIds":[]}}
```

### StorePassKey

Stores a four-digit FIG passkey on a service channel. The parameter is a
string so leading zeroes are significant. Requires calibration test submode
`0x11` in `TestMode`, otherwise the device returns `NotInCalibrationMode`.

```json
{"jsonrpc":"1.0","method":"StorePassKey","id":1,"params":{"passKey":"1234"}}
```

### SubscribeEvent

Subscribes to event families and changes to individual DataItems. Supply
up to 30 selectors, each 1 to 48 characters. Use the exact family name or
canonical DataItem name. Text DataItems cannot be monitored for changes.

```json
{"jsonrpc":"1.0","method":"SubscribeEvent","id":1,"params":{"dataIds":["UsageEvents-TherapyStatusEvent","TherapyEvents-RespiratoryEvent","TherapyMode"]}}
```

```json
{"subscriptionId":1,"dataIds":[{"dataId":"UsageEvents-TherapyStatusEvent","valid":true},{"dataId":"TherapyEvents-RespiratoryEvent","valid":true},{"dataId":"TherapyMode","valid":true}]}
```

Each request replaces the shared subscription and routes notifications to
the caller. Use an empty `dataIds` array to cancel. Check each selector's
`valid` flag and match [EventNotification](#eventnotification) by
`subscriptionId`. For an accepted DataItem, the device queues its current
value followed by changes. An initial value does not date the transition
that produced it.

### VerifyPassKey

Checks a four-digit passkey on a service channel. It has the same parameter
type and calibration requirement as [StorePassKey](#storepasskey). A
mismatch returns `VerificationFailure`.

```json
{"jsonrpc":"1.0","method":"VerifyPassKey","id":1,"params":{"passKey":"1234"}}
```

## Notifications

Notifications use `jsonrpc: "2.0"` and have no request ID. Use the ID in
`params` to match data to its stream, subscription, or download.

| Method | Command | Correlation |
|--------|--------:|-------------|
| [LoggedData](#loggeddata) | `0x12` | `logStreamId` |
| [StreamData](#streamdata) | `0x14` | `streamId` |
| `HeartBeat` | `0x1e` | connection |
| [EventNotification](#eventnotification) | `0x3b` | `subscriptionId` |
| `FgPowerup` | `0x58` | unspecified |
| [HistoricalEvents](#historicalevents) | `0x5c` | `historyStreamId` |

### LoggedData

Each `params.data[]` entry contains a `dataId`, a periodic chunk or event
list, and a boolean `complete`. In a periodic chunk, `startTime` is the
first sample time and `interval` is in **seconds**. Values already include
the signal's scaling.

```json
{
  "jsonrpc":"2.0",
  "method":"LoggedData",
  "params":{
    "logStreamId":1,
    "data":[{
      "dataId":"TherapyOneMinutePeriodic-Leak",
      "periodic":{
        "startTime":"2026-09-08T20:00:00.000Z",
        "interval":60.00,
        "values":[1.2,1.3,1.1]
      },
      "complete":false
    }]
  }
}
```

An empty periodic chunk can contain only `values: []` inside `periodic`.
Event records use `time` for the device timestamp and family-specific
fields for the payload. A terminal event list can also be empty.

```json
{
  "jsonrpc":"2.0",
  "method":"LoggedData",
  "params":{
    "logStreamId":1,
    "data":[{
      "dataId":"UsageEvents-TherapyStatusEvent",
      "events":[],
      "complete":true
    }]
  }
}
```

Consume records in the final chunk. Silence or a disconnect before
`complete: true` leaves that selector's transfer incomplete. Completion
marks the end of the available records for this request. It does not
acknowledge that the recorder has flushed the latest therapy session.

### StreamData

`data` contains one object per signal, keyed by its canonical name.
`startTime` is the RTC time of the first acquisition in the report.
`intervalMs` is the **sample** interval in milliseconds. Sample `i` has
nominal time `startTime + i * intervalMs`, starting at zero.

```json
{
  "jsonrpc":"2.0",
  "method":"StreamData",
  "params":{
    "data":[{"BlowerFlow-100hz":[0.120,0.124]},{"BlowerPressure-100hz":[8.0,8.1]}],
    "intervalMs":40,
    "startTime":"2026-09-08T20:00:00.000Z",
    "streamId":1
  }
}
```

A report carries at most five samples per signal. The sampler can drop
acquisitions when its queue fills. There is no sample sequence number.

### EventNotification

A DataItem subscription produces `ValueChange` records. Enum values use
symbolic labels where available and numeric ordinals otherwise. Other
numeric changes use raw integers. For example, `_BREATH_LOGGING_ENABLED`
reports numeric `0` or `1` here and strings `"0"` or `"1"` in [Get](#get).

```json
{
  "jsonrpc":"2.0",
  "method":"EventNotification",
  "params":{
    "subscriptionId":1,
    "dataId":"TherapyMode",
    "events":[{
      "reportTime":"2026-09-08T20:00:00.000Z",
      "event":"ValueChange",
      "value":"AutoSet"
    }]
  }
}
```

An event-family subscription reports event names and payload fields from
the selected family. Live records use `reportTime`. The same stored event
uses `time` in [LoggedData](#loggeddata).

| Selector | Events | Payload |
|----------|--------|---------|
| `UsageEvents-TherapyStatusEvent` | `MaskOn`, `MaskOff` | Boundaries of breath logging |
| `TherapyEvents-RespiratoryEvent` | `CentralApneaEnd`, `ObstructiveApneaEnd`, `ApneaEnd` | `durationSeconds`. Each apnea produces one classification |
| `TherapyEvents-RespiratoryEvent` | `HypopneaEnd`, `ReraEnd` | Event time only |
| `TherapyEvents-RespiratoryEvent` | `CsrStart`, `CsrEnd` | Subtract `backdateSeconds` from the event timestamp for the boundary |

`FGState` reports the therapy state machine. `_BREATH_LOGGING_ENABLED`
controls recording of the one-minute therapy and 25 Hz diagnostic series.
Logging can begin after entry into therapy. Read the gate or subscribe to
its changes to determine the recording state on connection.

### HistoricalEvents

Settings history is delivered in `Settings.SettingProfilesSet`. A snapshot
can include `ActiveProfiles`, `FeatureProfiles`, `TherapyProfiles`, and
`Attributes.AppliedDateTime`. Unlike ordinary `LoggedData`, the top-level
`params.complete` is a **string** with value `"true"` or `"false"`.

```json
{
  "jsonrpc":"2.0",
  "method":"HistoricalEvents",
  "params":{
    "historyStreamId":1,
    "Settings":{"SettingProfilesSet":[]},
    "complete":"true"
  }
}
```

Process all snapshots in the terminal notification, including when it
contains both a record and `"complete":"true"`.

## Permission channels

Host requests use the odd virtual channel ID (VCID). The adjacent even
VCID selects the command permissions and carries the device response.

| Permission/response VCID | Request VCID | Catalog response/request capacity | Role |
|-------------------------|--------------|----------------------------------:|------|
| `0x0380` | `0x0381` | 600 / 600 | CAN NCP |
| `0x0382` | `0x0383` | 2048 / 2048 | CAN JSON |
| `0x0390` | `0x0391` | 600 / 600 | BT plaintext NCP |
| `0x0392` | `0x0393` | 2048 / 2048 | BT plaintext JSON |
| `0x0394` | `0x0395` | 632 / 600 | BT encrypted NCP |
| `0x0396` | `0x0397` | 2080 / 2048 | BT encrypted JSON |
| `0x0780` | `0x0781` | 600 / 600 | internal serial NCP |

Capacities are in bytes. JSON buffers reserve termination space. Encrypted
Bluetooth payloads also carry an IV, plaintext length, and block padding.

| Access set | Permission VCIDs |
|------------|------------------|
| all | `0x0780`, `0x0396`, `0x0382`, `0x0390`, `0x0380`, `0x0394`, `0x0392` |
| application | `0x0780`, `0x0396`, `0x0382`, `0x0380`, `0x0394` |
| service | `0x0780`, `0x0382`, `0x0380` |
| BT plaintext | `0x0390`, `0x0392` |
| BT encrypted | `0x0396`, `0x0394` |

These sets apply to the numeric command. Each encoding also needs its own
decoder and formatter. A recognized command on a disallowed channel can
be dropped without a JSON error response.

## Transport

Both the JSON and NCP envelopes travel over Bluetooth Classic SPP and CAN.

### Bluetooth Classic SPP

The host connects to the RFCOMM serial port (channel 5)
and exchanges FIG frames. Buffer the byte stream until a complete frame
is available. A socket read can contain part of a frame or multiple frames.

| Offset | Bytes | Field |
|-------:|------:|-------|
| 0 | 4 | Sync bytes `BE BA FE CA` |
| 4 | 2 | VCID, little-endian |
| 6 | 2 | Payload length, little-endian |
| 8 | 4 | IEEE CRC32 of the payload, little-endian |
| 12 | 4 | IEEE CRC32 of header bytes 4 through 11, little-endian |
| 16 | variable | Payload |

Pair or restore the FIG session on plaintext JSON. Send authenticated
application requests on encrypted JSON after confirmation. The encrypted
payload is a 16-byte IV followed by AES-256-CBC ciphertext. The plaintext
is a little-endian 16-bit JSON byte length, the JSON bytes, and zero padding
to a 16-byte boundary. The outer payload CRC covers the IV and ciphertext.
See the [SPP transport](../../python/lib/airmini_spp.py) and
[FIG codec](../../python/lib/resmed_fig.py).

### CAN

The JSON envelope and method names are the same over CAN. The CAN IDs select
the channel directly. The first CAN data byte marks a complete single-frame
datagram (`0x03`), a start (`0x01`), a continuation (`0x00`), or an end
(`0x02`). A start frame contains the little-endian datagram CRC32 and the
first three payload bytes. Continuation and end frames carry up to seven
payload bytes each. A single-frame datagram carries up to seven bytes after
the marker.

## Error codes

The dispatcher shares the following codes with NCP. Some apply only to
binary or service operations. Preserve the numeric code when handling
errors. Both `-11205` and `-11206` carry the message `DataNotReady`.
An unlisted code is formatted as `Unspecified`.

| Code | Message |
|-----:|---------|
| 0 | `NoError` |
| -10001 | `BinaryDecoderUndefined` |
| -10002 | `JsonDecoderUndefined` |
| -10003 | `BinaryFormatterUndefined` |
| -10004 | `JsonFormatterUndefined` |
| -10005 | `UnsupportedCommand` |
| -10006 | `CommandNotAllowed` |
| -10101 | `LoadMemoryFailure` |
| -10102 | `LoadMemoryInvalidType` |
| -10103 | `ReadRequestTooLarge` |
| -10104 | `ReadExceedBoundary` |
| -10105 | `PeriodicSamplerInvalidOffset` |
| -10201 | `NodeModeChangeFailure` |
| -11001 | `Busy` |
| -11002 | `TooManySignalsRequested` |
| -11003 | `NotInCalibrationMode` |
| -11004 | `StorageFailure` |
| -11005 | `VerificationFailure` |
| -11101 | `CannotTransitionToThatMode` |
| -11102 | `InvalidMaskFitPressure` |
| -11201 | `InvalidObject` |
| -11202 | `SettingApplicationFailure` |
| -11203 | `SampleRateNotAchievable` |
| -11204 | `ReportingRateNotSupported` |
| -11205 | `DataNotReady` |
| -11206 | `DataNotReady` |
| -11302 | `NoUpgradeFilePending` |
| -11303 | `UpgradeFileIsTooLarge` |
| -11305 | `UpgradeFileIntegrityFailure` |
| -11306 | `UpgradeFileAuthenticationFailure` |
| -11307 | `AddressOutOfRange` |
| -11308 | `UpgradeFileIncompatible` |
| -11309 | `UpgradeFileInvalid` |
| -11310 | `CannotApplyUpgradeInTherapy` |
| -32600 | `Invalid Request` |
| -32601 | `Method Not Found` |
| -32602 | `Invalid Params` |
| -32603 | `Internal Error` |
| -32700 | `Parse Error` |
