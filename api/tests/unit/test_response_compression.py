"""What the composed API compresses, and what it must leave as it is."""

from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from hamcrest import assert_that, equal_to, greater_than, has_entries, has_key, less_than, not_

from api.api_app import create_app

_GZIP = {"Accept-Encoding": "gzip"}


def test_a_large_json_response_is_gzipped_for_a_client_that_accepts_it():
    client = TestClient(create_app())

    compressed = client.get("/api/v1/openapi.json", headers=_GZIP)
    plain = client.get("/api/v1/openapi.json", headers={"Accept-Encoding": "identity"})

    assert_that(compressed.headers, has_entries({"content-encoding": "gzip"}))
    assert_that(plain.headers, not_(has_key("content-encoding")))
    assert_that(compressed.json(), equal_to(plain.json()))
    assert_that(int(compressed.headers["content-length"]) * 4, less_than(len(plain.content)))


def test_an_event_stream_is_never_compressed():
    # Compressed, events would wait in the encoder instead of reaching the browser as they happen.
    app = create_app()
    event = "data: " + "x" * 5000 + "\n\n"
    app.add_api_route("/probe-stream", lambda: StreamingResponse(iter([event, event]), media_type="text/event-stream"))

    response = TestClient(app).get("/probe-stream", headers=_GZIP)

    assert_that(response.headers, not_(has_key("content-encoding")))
    assert_that(len(response.text), greater_than(10_000))
