"""Shared Bleak event loop and GATT characteristics for Air11 transports."""

from __future__ import annotations

import asyncio
import sys
import threading

from as11_rpc import TransportError

try:
    from bleak import BleakClient, BleakScanner
except ImportError:
    sys.exit("bleak not installed. Run: pip install bleak")

TX_CHAR_UUID = "a6220002-35f1-4b20-afae-cb089d2044aa"   # app -> device
RX_CHAR_UUID = "a6220003-35f1-4b20-afae-cb089d2044aa"   # device -> app


class BleLoop:
    """Keep Bleak callbacks running between synchronous requests."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None

    def _submit(self, coro, *, timeout: float | None = None):
        """Schedule coro onto the background loop and wait for the result."""
        if self._loop is None:
            raise TransportError("transport not connected")
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=timeout)

    def _start_loop(self) -> None:
        ready = threading.Event()

        def runner():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            ready.set()
            try:
                self._loop.run_forever()
            finally:
                # Drain any pending tasks cleanly.
                pending = asyncio.all_tasks(self._loop)
                for t in pending:
                    t.cancel()
                self._loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True)
                )
                self._loop.close()

        self._thread = threading.Thread(target=runner, name="ble-loop",
                                        daemon=True)
        self._thread.start()
        ready.wait()

    def _stop_loop(self) -> None:
        if self._loop is None:
            return
        self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        self._loop = None
        self._thread = None
