from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi.testclient import TestClient

from taqamind.backend.app import create_app
from taqamind.backend.observability import RequestSample, RequestSampleBuffer


def test_slow_observer_does_not_delay_second_http_response():
    started = Event()
    release = Event()

    def slow_observer(_sample):
        started.set()
        release.wait(10)

    app = create_app(request_observer=slow_observer)
    with TestClient(app) as client, ThreadPoolExecutor() as requests:
        try:
            pending = requests.submit(client.get, "/api/v1/health/live")
            assert started.wait(5)
            assert pending.result(timeout=3).status_code == 200
            pending = requests.submit(client.get, "/api/v1/health/ready")
            assert pending.result(timeout=3).status_code == 503
            assert not release.is_set()
        finally:
            release.set()


def test_full_buffer_drops_new_sample_and_consumer_error_isolated():
    started = Event()
    release = Event()
    samples = []
    first, second, third = (
        RequestSample("GET", "getLiveness", 200, offset, 2) for offset in range(3)
    )

    def consumer(sample):
        if sample == first:
            started.set()
            release.wait(5)
            raise RuntimeError("observer failed")
        samples.append(sample)

    buffer = RequestSampleBuffer(consumer, capacity=1)
    buffer.start()
    try:
        buffer.offer(first)
        assert started.wait(5)
        buffer.offer(second)
        buffer.offer(third)
        assert buffer.dropped == 1
    finally:
        release.set()
        buffer.close()
    assert samples == [second]
