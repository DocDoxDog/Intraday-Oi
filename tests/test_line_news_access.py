from src import line


def test_send_news_does_not_broadcast_by_default(monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "token")
    calls = []
    monkeypatch.setattr(line, "_post_broadcast", lambda *args, **kwargs: calls.append("broadcast"))
    line.send_news("news", recipient_ids=[])
    assert calls == []


def test_send_news_pushes_only_authorized_recipients(monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "token")
    pushed = []
    monkeypatch.setattr(line, "_post_push", lambda token, to, messages: pushed.append(to))
    line.send_news("news", recipient_ids=["u2", "u1"])
    assert pushed == ["u1", "u2"]
