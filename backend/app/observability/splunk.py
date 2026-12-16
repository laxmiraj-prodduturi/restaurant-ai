"""Minimal Splunk HTTP Event Collector (HEC) logging handler.

Records are queued and sent in batches from a background thread, so a slow or
unreachable Splunk never blocks a request. If the queue is full, records are
dropped and counted instead of raising.
"""

from __future__ import annotations

import atexit
import json
import logging
import queue
import socket
import threading
import time

import httpx


class SplunkHECHandler(logging.Handler):
    def __init__(
        self,
        url: str,
        token: str,
        index: str | None = None,
        source: str = "restaurant_ai",
        verify_tls: bool = True,
        batch_size: int = 50,
        flush_interval: float = 2.0,
        max_queue: int = 10_000,
    ) -> None:
        super().__init__()
        self._url = url.rstrip("/") + "/services/collector/event"
        self._headers = {"Authorization": f"Splunk {token}"}
        self._index = index
        self._source = source
        self._host = socket.gethostname()
        self._batch_size = batch_size
        self._flush_interval = flush_interval
        self._queue: queue.Queue[str] = queue.Queue(maxsize=max_queue)
        self._client = httpx.Client(timeout=5.0, verify=verify_tls)
        self._stop = threading.Event()
        self.dropped = 0
        self._thread = threading.Thread(target=self._run, name="splunk-hec", daemon=True)
        self._thread.start()
        atexit.register(self.close)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            rendered = self.format(record)
            try:
                event = json.loads(rendered)
            except ValueError:
                event = {"message": rendered}
            payload = {
                "time": record.created,
                "host": self._host,
                "source": self._source,
                "sourcetype": "_json",
                "event": event,
            }
            if self._index:
                payload["index"] = self._index
            self._queue.put_nowait(json.dumps(payload, default=str))
        except queue.Full:
            self.dropped += 1
        except Exception:  # noqa: BLE001 - logging must never raise
            self.handleError(record)

    def _run(self) -> None:
        batch: list[str] = []
        last_flush = time.monotonic()
        while not self._stop.is_set() or not self._queue.empty():
            try:
                batch.append(self._queue.get(timeout=0.5))
            except queue.Empty:
                pass
            due = time.monotonic() - last_flush >= self._flush_interval
            if batch and (len(batch) >= self._batch_size or due or self._stop.is_set()):
                self._send(batch)
                batch = []
                last_flush = time.monotonic()

    def _send(self, batch: list[str]) -> None:
        try:
            self._client.post(self._url, content="\n".join(batch), headers=self._headers)
        except httpx.HTTPError:
            self.dropped += len(batch)

    def close(self) -> None:
        if not self._stop.is_set():
            self._stop.set()
            self._thread.join(timeout=5)
            self._client.close()
        super().close()
