"""AirMini RFCOMM connection for macOS, where Python has no Bluetooth sockets.

IOBluetooth needs the main thread's run loop, so it runs in a helper process
that exchanges data with MacRfcommSocket over a socket pair.
"""

from __future__ import annotations

import select
import socket
import subprocess
import sys
import time


SERIAL_PORT_SERVICE = 0x1101
# The AirMini can drop a connection made right after the button press.
BUTTON_WAIT_SECONDS = 5
CALL_SECONDS = 15
OPEN_SECONDS = 10
DISCONNECT_SECONDS = 5
POLL_SECONDS = 0.02
CONNECT_SECONDS = 45  # for all steps together
HELPER_EXIT_SECONDS = 3


class MacRfcommSocket:
    """The part of the socket interface that AirMiniSppTransport uses."""

    def __init__(self) -> None:
        self._socket, self._helper_socket = socket.socketpair()
        self._helper: subprocess.Popen | None = None

    def settimeout(self, seconds: float) -> None:
        self._socket.settimeout(seconds)

    def connect(self, address: tuple[str, int]) -> None:
        print("Press the Bluetooth button on the AirMini, then press Return.",
              file=sys.stderr, flush=True)
        if sys.stdin.isatty():
            sys.stdin.readline()
        print("Connecting...", file=sys.stderr, flush=True)
        time.sleep(BUTTON_WAIT_SECONDS)
        device, channel = address
        fd = self._helper_socket.fileno()
        # start_new_session: Ctrl-C must not stop the helper before BtDisconnect.
        self._helper = subprocess.Popen(
            [sys.executable, __file__, device, str(channel), str(fd)],
            pass_fds=(fd,), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, text=True, start_new_session=True,
        )
        self._helper_socket.close()
        try:
            if not select.select([self._helper.stdout], [], [], CONNECT_SECONDS)[0]:
                raise OSError("macOS Bluetooth is not responding; turn it off and on, "
                              "then run the command again")
            status = self._helper.stdout.readline().strip()
        except KeyboardInterrupt:
            self.close()
            raise
        if status != "connected":
            raise OSError(status or "the macOS Bluetooth helper stopped")

    def sendall(self, data: bytes) -> None:
        self._socket.sendall(data)

    def recv(self, size: int) -> bytes:
        return self._socket.recv(size)

    def shutdown(self, how: int) -> None:
        self._socket.shutdown(how)

    def close(self) -> None:
        self._socket.close()
        self._helper_socket.close()
        helper, self._helper = self._helper, None
        if helper is None:
            return
        try:
            helper.wait(timeout=HELPER_EXIT_SECONDS)
        except subprocess.TimeoutExpired:
            helper.kill()
            helper.wait()
        helper.stdout.close()


def _check(status: int, action: str) -> None:
    if status:
        raise OSError(f"{action} failed, macOS error {status & 0xFFFFFFFF:#010x}")


def _run_helper(address: str, channel_number: int,
                parent: socket.socket) -> None:
    # Import before defining the delegate, or incoming data crashes PyObjC.
    import IOBluetooth
    import objc
    from Foundation import NSDate, NSObject, NSRunLoop

    class ChannelDelegate(NSObject):
        def init(self):
            self = objc.super(ChannelDelegate, self).init()
            self.status, self.closed, self.received = None, False, []
            return self

        def rfcommChannelOpenComplete_status_(self, channel, status):
            self.status = status

        def rfcommChannelData_data_length_(self, channel, data, length):
            self.received.append(bytes(data[:length]))

        def rfcommChannelClosed_(self, channel):
            self.closed = True

    def run_callbacks() -> None:
        NSRunLoop.currentRunLoop().runUntilDate_(
            NSDate.dateWithTimeIntervalSinceNow_(POLL_SECONDS))

    def parent_closed() -> bool:
        return (bool(select.select([parent], [], [], 0)[0])
                and not parent.recv(1, socket.MSG_PEEK))

    def wait_until(condition, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while not condition():
            if parent_closed():
                raise SystemExit(1)
            if time.monotonic() > deadline:
                return False
            run_callbacks()
        return True

    def paired_device():
        for device in IOBluetooth.IOBluetoothDevice.pairedDevices() or []:
            if device.addressString().replace("-", ":").upper() == address:
                return device
        raise OSError("pair it in System Settings > Bluetooth first")

    def disconnect(device) -> None:
        device.closeConnection()
        if not wait_until(lambda: not device.isConnected(), DISCONNECT_SECONDS):
            raise OSError("the existing Bluetooth connection did not close")

    def call(device) -> None:
        def answered() -> bool:
            return device.getServiceRecordForUUID_(
                IOBluetooth.IOBluetoothSDPUUID.uuid16_(SERIAL_PORT_SERVICE)
            ) is not None

        # Connects first. Poll: macOS may not report the end of the query.
        device.performSDPQuery_(None)
        if not (wait_until(device.isConnected, CALL_SECONDS)
                and wait_until(answered, CALL_SECONDS)):
            raise OSError("no answer; press the button and run the command again")

    def open_channel(device):
        delegate = ChannelDelegate.alloc().init()
        status, channel = device.openRFCOMMChannelAsync_withChannelID_delegate_(
            None, channel_number, delegate)
        _check(status, "opening the RFCOMM channel")
        if not wait_until(lambda: delegate.status is not None, OPEN_SECONDS):
            channel.closeChannel()
            raise OSError("no answer; press the button and run the command again")
        _check(delegate.status, "opening the RFCOMM channel")
        return channel, delegate

    def relay_until_closed(channel, delegate) -> None:
        mtu = channel.getMTU()
        while True:
            while delegate.received:
                parent.sendall(delegate.received.pop(0))
            if delegate.closed:
                return
            if select.select([parent], [], [], 0)[0]:
                outgoing = parent.recv(4096)
                if not outgoing:
                    return
                for start in range(0, len(outgoing), mtu):
                    chunk = outgoing[start:start + mtu]
                    _check(channel.writeSync_length_(chunk, len(chunk)),
                           "Bluetooth write")
            run_callbacks()

    device = paired_device()
    channel = None
    try:
        # The AirMini opens links by itself, but data stops on them.
        if device.isConnected():
            disconnect(device)
        call(device)
        channel, delegate = open_channel(device)
        print("connected", flush=True)
        relay_until_closed(channel, delegate)
    finally:
        if channel is not None:
            channel.closeChannel()
        device.closeConnection()


def main(address: str, channel_number: str, parent_fd: str) -> int:
    # connect() reads the first line of stdout.
    try:
        with socket.socket(fileno=int(parent_fd)) as parent:
            _run_helper(address.upper(), int(channel_number), parent)
    except ImportError as exc:
        print(f"{exc}; run `python3 -m pip install pyobjc-framework-IOBluetooth`",
              flush=True)
        return 1
    except OSError as exc:
        print(exc, flush=True)
        return 1
    return 0


__all__ = ["MacRfcommSocket"]


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
