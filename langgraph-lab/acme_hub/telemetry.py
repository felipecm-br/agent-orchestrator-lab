"""Observabilidade Two-Plane Não-Bloqueante (W3C traceparent + Fila Assíncrona).

Elimina o gargalo real da v1 (`langfuse.flush()` síncrono bloqueando HTTP 200):
  - Propaga W3C `traceparent` (Datadog / OpenTelemetry) -> mesmo `trace_id` nos dois planos;
  - Enfileira eventos em memória (bounded Queue + worker daemon); se a fila lotar, descarta
    com graça sem jamais travar o hot path da API;
  - Zero PII no payload exportado.
"""

from __future__ import annotations

import json
import logging
import queue
import re
import threading
import uuid
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from acme_hub.ports import TraceEvent

logger = logging.getLogger("acme_hub.telemetry")

W3C_TRACEPARENT_RE = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")


def extract_or_create_trace_id(traceparent: str | None) -> str:
    """Extrai o trace_id (32 hex) do header W3C `traceparent` ou gera um novo."""
    if traceparent:
        match = W3C_TRACEPARENT_RE.match(traceparent.strip().lower())
        if match:
            return match.group(1)
    return uuid.uuid4().hex


class AsyncTelemetryExporter:
    """Exportador não-bloqueante em background para OTel/Datadog + Langfuse."""

    def __init__(
        self,
        *,
        sink: Callable[[dict[str, Any]], None] | None = None,
        max_queue_size: int = 1000,
    ) -> None:
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=max_queue_size)
        self._sink = sink or self._default_json_sink
        self.dropped_count = 0
        self.exported_count = 0
        self._stop = threading.Event()
        self._worker = threading.Thread(
            target=self._run, name="acme-telemetry-worker", daemon=True
        )
        self._worker.start()

    @staticmethod
    def _default_json_sink(payload: dict[str, Any]) -> None:
        logger.info("telemetry_event=%s", json.dumps(payload, ensure_ascii=False))

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is None:
                self._queue.task_done()
                break
            try:
                self._sink(item)
                self.exported_count += 1
            except Exception:
                logger.debug("Falha isolada no sink de telemetria.", exc_info=True)
            finally:
                self._queue.task_done()

    def record(self, event: TraceEvent) -> None:
        """Nunca bloqueia a request HTTP; descarta em sobrecarga extrema."""
        payload = asdict(event)
        try:
            self._queue.put_nowait(payload)
        except queue.Full:
            self.dropped_count += 1

    def flush(self, timeout: float = 1.0) -> None:
        """Usado apenas em graceful shutdown (SIGTERM) ou em testes."""
        deadline = threading.Event()

        def _join() -> None:
            self._queue.join()
            deadline.set()

        t = threading.Thread(target=_join, daemon=True)
        t.start()
        deadline.wait(timeout=timeout)

    def close(self) -> None:
        self._stop.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self._worker.join(timeout=1.0)
