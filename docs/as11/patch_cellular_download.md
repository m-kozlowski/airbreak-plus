# AirbreakDownload

`patch-cellular-download` registers the `AirbreakDownload` JSON RPC root through
the shared [RPC dispatcher](patch_rpc_dispatcher.md). It uses the firmware's
cellular HTTP client and upgrade staging storage to fetch one file into
`nor:2:\UPGRADE\Upgrade.abc`.

The patch downloads and retains the file. It does not validate or install it.

## Start a download

Set `AirbreakDownload` to an object containing the complete HTTP URL:

```bash
./python/as11_config.py -d can:/dev/ttyACM0 set AirbreakDownload \
    '{"url":"http://server.example/file.ota"}' \
    --type json
```

Only plain `http://` URLs are accepted. The URL must contain a host and an
absolute path; an optional port may follow the host. The server must return a
`Content-Length` header, and the response may contain up to 2252800 bytes.

A request is rejected while another local or cloud firmware download occupies
the native upgrade path. Optional `"force":true` replaces `external` metadata
after the native fetch task has reset, starting the supplied URL from byte zero.
The maintenance downloader exposes this as `--force`. Local requests do not
require cloud registration or a pending broker command.

## Read the state

```bash
./python/as11_config.py -d can:/dev/ttyACM0 get AirbreakDownload
```

The result has this form:

```json
{
  "state": "downloading",
  "bytesStored": 524288,
  "size": 0
}
```

| `state` | Meaning |
|---------|---------|
| `idle` | No request has been made. |
| `queued` | The request is waiting for the cellular FileFetcher. |
| `downloading` | The native FileFetcher has accepted the request. |
| `complete` | The complete response has been stored in upgrade staging. |
| `error` | The native fetch or storage path failed. |
| `external` | The upgrade path is populated without a local request marker. |
| `unavailable` | The cellular FileFetcher task is not available. |

`bytesStored` is the native persistent transfer counter. `size` is zero while
the response length is not yet known and contains the complete downloaded size
after `state` becomes `complete`. A download interrupted by a transport failure
retains its URL and stored bytes. Repeat `Set` with the same URL to resume;
setting a different URL starts a new file. While `state` is `error`, the
optional `retryable` boolean distinguishes transport failures suitable for
automatic retry from HTTP and storage failures.

Resuming sends `Range: bytes=<bytesStored>-` and appends the response at that
offset. The native HTTP client accepts `2xx`, including `200`; it does not
validate `Content-Range`. The server must honor the requested offset, and the
resource at the URL must remain unchanged between attempts.

## Extract the file

Reading the external NOR over CAN requires the
[fgbl-service extension](../guide/as11/features.md#fgbl-service).
Once the state becomes `complete`, enter service mode and read the chip.

```bash
./python/as11_flash.py -d can:/dev/ttyACM0 service read-nor nor.bin
./python/as11_nor_tool.py nor.bin upgrade-get downloaded.abc
```

The commands for fgbl-service are documented in
[as11_flash](../tools/as11_flash.md#fgbl-service). The staging format and
extraction commands are documented in
[as11_nor_tool](../tools/as11_nor_tool.md#staged-upgrade).
