"""Injectable request measurements for benchmark and telemetry composition."""

from collections.abc import Callable
from dataclasses import dataclass
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import perf_counter_ns

from starlette.datastructures import State
from starlette.types import ASGIApp, Message, Receive, Scope, Send

METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"})


@dataclass(frozen=True, slots=True)
class RequestSample:
    method: str
    operation_id: str
    status_code: int
    duration_ns: int
    response_bytes: int


type RequestObserver = Callable[[RequestSample], None]


class RequestSampleBuffer:
    """Deliver samples from a bounded queue on one application-lifespan thread."""

    def __init__(self, observer: RequestObserver, *, capacity: int = 128) -> None:
        if capacity <= 0:
            raise ValueError("The sample buffer capacity must be positive")
        self._observer = observer
        self._queue: Queue[RequestSample] = Queue(maxsize=capacity)
        self._closing = Event()
        self.dropped = 0
        self._thread = Thread(target=self._consume, name="taqamind-request-metrics", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def offer(self, sample: RequestSample) -> None:
        try:
            self._queue.put_nowait(sample)
        except Full:
            self.dropped += 1

    def close(self) -> None:
        self._closing.set()
        self._thread.join(timeout=0.25)

    def _consume(self) -> None:
        while not self._closing.is_set() or not self._queue.empty():
            try:
                sample = self._queue.get(timeout=0.05)
            except Empty:
                continue
            try:
                self._observer(sample)
            except Exception:
                # Telemetry failures are isolated from subsequent samples and HTTP responses.
                continue


class RequestMetricsMiddleware:
    def __init__(self, app: ASGIApp, *, state: State) -> None:
        self.app = app
        self.state = state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        samples: RequestSampleBuffer | None = getattr(self.state, "request_samples", None)
        if scope["type"] != "http" or samples is None:
            await self.app(scope, receive, send)
            return
        status = 500
        response_bytes = 0
        started = perf_counter_ns()

        async def measured_send(message: Message) -> None:
            nonlocal status, response_bytes
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body":
                response_bytes += len(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, receive, measured_send)
        finally:
            route = scope.get("route")
            operation = getattr(route, "operation_id", None) or "unmatched"
            raw_method = scope["method"]
            method = raw_method if raw_method in METHODS else "OTHER"
            samples.offer(
                RequestSample(
                    method, operation, status, perf_counter_ns() - started, response_bytes
                )
            )
