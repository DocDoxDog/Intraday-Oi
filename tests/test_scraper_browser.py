import pytest

from src import scraper


class _FakeBrowser:
    def close(self):
        return None


class _FakeChromium:
    def __init__(self, fail_channel=False):
        self.fail_channel = fail_channel
        self.calls = []

    def launch(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs.get("channel") and self.fail_channel:
            raise RuntimeError("channel unavailable")
        return _FakeBrowser()


class _FakePlaywright:
    def __init__(self, fail_channel=False):
        self.chromium = _FakeChromium(fail_channel=fail_channel)


def test_launch_browser_prefers_configured_channel(monkeypatch):
    monkeypatch.setenv("PLAYWRIGHT_BROWSER_CHANNEL", "chrome")
    playwright = _FakePlaywright()

    browser = scraper._launch_browser(playwright)

    assert isinstance(browser, _FakeBrowser)
    assert playwright.chromium.calls[0]["channel"] == "chrome"
    assert playwright.chromium.calls[0]["headless"] is True


def test_launch_browser_falls_back_to_bundled(monkeypatch):
    monkeypatch.setenv("PLAYWRIGHT_BROWSER_CHANNEL", "chrome")
    playwright = _FakePlaywright(fail_channel=True)

    scraper._launch_browser(playwright)

    assert len(playwright.chromium.calls) == 2
    assert playwright.chromium.calls[0]["channel"] == "chrome"
    assert "channel" not in playwright.chromium.calls[1]
