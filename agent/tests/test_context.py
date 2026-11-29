from myagent_agent.context import get_active_window_context


class FakeWindowApi:
    def __init__(self, title="Facebook - Google Chrome", process=r"C:\Program Files\Google\Chrome\Application\chrome.exe"):
        self.title = title
        self.process = process

    def foreground_window(self):
        return 123

    def window_title(self, _hwnd):
        return self.title

    def process_name(self, _hwnd):
        return self.process


def test_collects_only_foreground_app_and_window_title():
    assert get_active_window_context(FakeWindowApi()) == {
        "application": "chrome.exe",
        "title": "Facebook - Google Chrome",
    }


def test_sanitizes_control_characters_and_limits_window_title():
    context = get_active_window_context(FakeWindowApi("Inbox\nSecret\x00Title" + "x" * 400, "browser.exe"))
    assert context["title"].startswith("Inbox Secret Title")
    assert len(context["title"]) == 240


def test_ignores_the_myagent_window():
    assert get_active_window_context(FakeWindowApi("MyAgent", "MyAgent.exe")) is None


def test_returns_none_when_there_is_no_foreground_window():
    class EmptyApi(FakeWindowApi):
        def foreground_window(self):
            return 0
    assert get_active_window_context(EmptyApi()) is None


def test_returns_none_when_platform_api_fails():
    class BrokenApi(FakeWindowApi):
        def window_title(self, _hwnd):
            raise OSError("access denied")
    assert get_active_window_context(BrokenApi()) is None
