from __future__ import annotations

from myagent_agent.desktop_apps import launch_allowed_app
from myagent_agent.safety import SafetyError


def test_windows_launch_uses_only_the_allowlisted_executable():
    launched = []
    result = launch_allowed_app(
        "calculator",
        system="Windows",
        startfile=lambda target: launched.append(target),
    )
    assert result == "Opened Calculator."
    assert launched == ["calc.exe"]


def test_windows_launch_resolves_office_install_path_when_shell_open_fails():
    commands = []
    def fail_startfile(_target):
        raise OSError("not found on PATH")
    result = launch_allowed_app(
        "word",
        system="Windows",
        startfile=fail_startfile,
        which=lambda _name: None,
        registered_path=lambda _name: r"C:\\Program Files\\Microsoft Office\\root\\Office16\\WINWORD.EXE",
        popen=lambda args, **kwargs: commands.append((args, kwargs)),
    )
    assert result == "Opened Word."
    assert commands[0][0][0].endswith("WINWORD.EXE")
    assert commands[0][1]["close_fds"] is True


def test_missing_windows_app_returns_a_clear_message():
    with __import__("pytest").raises(SafetyError, match="couldn.t find Notepad"):
        launch_allowed_app(
            "notepad",
            system="Windows",
            startfile=lambda _target: (_ for _ in ()).throw(OSError("missing")),
            which=lambda _name: None,
            registered_path=lambda _name: None,
        )


def test_macos_app_launch_does_not_use_a_shell():
    commands = []
    result = launch_allowed_app(
        "excel",
        system="Darwin",
        popen=lambda args, **kwargs: commands.append((args, kwargs)),
    )
    assert result == "Opened Excel."
    assert commands[0][0] == ["open", "-a", "Microsoft Excel"]


def test_arbitrary_app_and_command_are_rejected():
    import pytest
    with pytest.raises(SafetyError, match="approved app list"):
        launch_allowed_app("powershell")
    with pytest.raises(SafetyError, match="approved app list"):
        launch_allowed_app("C:/Windows/System32/cmd.exe")


def test_windows_excel_creates_a_new_blank_workbook_with_com():
    class FakeWorkbooks:
        def __init__(self):
            self.add_calls = 0

        def Add(self):
            self.add_calls += 1

    class FakeExcel:
        def __init__(self):
            self.Visible = False
            self.Workbooks = FakeWorkbooks()

    instances = []

    def factory(progid):
        assert progid == "Excel.Application"
        app = FakeExcel()
        instances.append(app)
        return app

    result = launch_allowed_app("excel", system="Windows", excel_factory=factory)

    assert result == "Opened Excel with a new blank workbook."
    assert len(instances) == 1
    assert instances[0].Visible is True
    assert instances[0].Workbooks.add_calls == 1


def test_windows_excel_reports_com_failure_without_claiming_success():
    def factory(_progid):
        raise RuntimeError("Excel is not installed")

    with __import__("pytest").raises(SafetyError, match="Could not create a blank Excel workbook"):
        launch_allowed_app("excel", system="Windows", excel_factory=factory)


def test_windows_excel_requires_pywin32_if_no_com_factory_is_available(monkeypatch):
    import builtins
    original_import = builtins.__import__

    def blocked_import(name, *args, **kwargs):
        if name == "win32com.client":
            raise ImportError("not installed")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked_import)
    with __import__("pytest").raises(SafetyError, match="pywin32"):
        launch_allowed_app("excel", system="Windows", excel_factory=None)
