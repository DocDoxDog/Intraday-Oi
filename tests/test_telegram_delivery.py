from src.telegram_delivery import post_json_with_retry, retry_delay


class Response:
    def __init__(self, status_code, payload=None, headers=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}
        self.text = text

    def json(self):
        return self._payload


def test_429_honors_retry_after_and_then_succeeds():
    responses = [Response(429, {"parameters": {"retry_after": 3}}), Response(200)]
    sleeps = []

    def post(*args, **kwargs):
        return responses.pop(0)

    history = post_json_with_retry(
        "https://example.test",
        {"chat_id": "1"},
        post=post,
        sleep=sleeps.append,
    )
    assert sleeps == [3]
    assert [x.status_code for x in history] == [429, 200]


def test_permanent_400_does_not_retry():
    sleeps = []

    def post(*args, **kwargs):
        return Response(400, text="bad request")

    try:
        post_json_with_retry("https://example.test", {}, post=post, sleep=sleeps.append)
    except RuntimeError as exc:
        assert "HTTP 400" in str(exc)
    else:
        raise AssertionError("expected failure")
    assert sleeps == []


def test_retry_delay_uses_exponential_backoff():
    assert retry_delay(Response(500), 1) == 1.0
    assert retry_delay(Response(500), 2) == 2.0
    assert retry_delay(Response(500), 5) == 12.0


def test_multipart_429_honors_retry_after_and_then_succeeds():
    from src.telegram_delivery import post_multipart_with_retry

    responses = [Response(429, {"parameters": {"retry_after": 2}}), Response(200)]
    sleeps = []

    def post(*args, **kwargs):
        responses[0].headers = {}
        return responses.pop(0)

    history = post_multipart_with_retry(
        "https://example.test",
        data={"chat_id": "1"},
        files={"photo": ("chart.png", b"png", "image/png")},
        post=post,
        sleep=sleeps.append,
    )
    assert sleeps == [2]
    assert [x.status_code for x in history] == [429, 200]
