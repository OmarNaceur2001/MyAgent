"""Agent-facing tool definitions for computer control.

Imported lazily by Toolbox so that `tools.py` and this module don't import each other at load time.
"""
from __future__ import annotations

from .service import ComputerService

COMPUTER_TOOL_NAMES = (
    "computer_status", "screenshot", "list_windows", "inspect_window", "focus_window", "ui_click", "ui_set_text",
    "click", "move_mouse", "drag", "scroll", "type_text", "press_key", "hotkey", "wait", "read_clipboard",
    "write_clipboard", "launch_application", "close_window",
)


def computer_tools(svc: ComputerService, Tool, obj, S) -> list:
    num = {"type": "number"}
    xy = {"x": {**num, "description": "Pixels from the left edge of the screen"},
          "y": {**num, "description": "Pixels from the top edge of the screen"}}

    def gated(action: str):
        async def precheck(args: dict) -> str | None:
            return await svc.gate(action, args)
        return precheck

    def tool(name, description, params, required, handler, title):
        return Tool(name, description, obj(params, required), handler, precheck=gated(name), title=title,
                    group="computer")

    return [
        tool("computer_status", "Report whether computer control is on, the screen size and which window is in front.",
             {}, [], svc.computer_status, lambda a: "Check the computer"),
        tool("list_windows", "List the visible windows (title and app). Use first to see what is open.",
             {}, [], svc.list_windows, lambda a: "List open windows"),
        tool("inspect_window",
             "Read a window's buttons, fields and menus as numbered text lines. Prefer this over screenshots. "
             "Then use ui_click / ui_set_text with the number. Omit title for the front window.",
             {"title": {**S, "description": "Part of the window title"}}, [], svc.inspect_window,
             lambda a: f"Read the controls of {a.get('title') or 'the front window'}"),
        tool("screenshot",
             "Look at the screen with the vision model, if one is configured. Optionally ask a question about it. "
             "scope 'window' captures only the front window.",
             {"question": S, "scope": {**S, "enum": ["screen", "window"]}}, [], svc.screenshot,
             lambda a: "Look at the screen"),
        tool("focus_window", "Bring a window to the front by (part of) its title.",
             {"title": S}, ["title"], svc.focus_window, lambda a: f"Switch to “{a.get('title')}”"),
        tool("ui_click", "Click a control found by inspect_window, by its number (index) or exact name.",
             {"index": num, "name": S}, [], svc.ui_click, lambda a: f"Click control {a.get('index') or a.get('name')}"),
        tool("ui_set_text", "Put text into an edit field found by inspect_window, by index or name. Verified by reading it back.",
             {"index": num, "name": S, "text": S}, ["text"], svc.ui_set_text, lambda a: "Fill in a field"),
        tool("click", "Click at screen coordinates. Use only when ui_click can't (custom or game interfaces).",
             {**xy, "button": {**S, "enum": ["left", "right", "middle"]}, "clicks": {**num, "description": "1 or 2"}},
             ["x", "y"], svc.click, lambda a: f"Click ({a.get('x')}, {a.get('y')})"),
        tool("move_mouse", "Move the pointer to screen coordinates without clicking.", xy, ["x", "y"],
             svc.move_mouse, lambda a: f"Move the pointer to ({a.get('x')}, {a.get('y')})"),
        tool("drag", "Press at one point, drag to another and release.",
             {"x1": num, "y1": num, "x2": num, "y2": num}, ["x1", "y1", "x2", "y2"], svc.drag, lambda a: "Drag"),
        tool("scroll", "Scroll the mouse wheel. Positive is up, negative is down.",
             {"amount": num, "x": num, "y": num}, ["amount"], svc.scroll, lambda a: "Scroll"),
        tool("type_text", "Type text into whatever has keyboard focus. Handles accents and Arabic. Never used for passwords.",
             {"text": S}, ["text"], svc.type_text, lambda a: "Type text"),
        tool("press_key", "Press one key: enter, tab, esc, up, down, left, right, backspace, delete, f5, ...",
             {"key": S}, ["key"], svc.press_key, lambda a: f"Press {a.get('key')}"),
        tool("hotkey", "Press a shortcut such as ctrl+s, ctrl+c, ctrl+v, alt+tab, win+d.",
             {"keys": S}, ["keys"], svc.hotkey, lambda a: f"Press {a.get('keys')}"),
        tool("wait", "Wait up to 10 seconds, e.g. for a page or program to finish loading.",
             {"seconds": num}, ["seconds"], svc.wait, lambda a: f"Wait {a.get('seconds')}s"),
        tool("read_clipboard", "Read the clipboard text.", {}, [], svc.read_clipboard, lambda a: "Read the clipboard"),
        tool("write_clipboard", "Put text on the clipboard.", {"text": S}, ["text"], svc.write_clipboard,
             lambda a: "Write the clipboard"),
        tool("launch_application",
             "Open any installed application by its name, like picking it from the Start menu. Not for files or commands.",
             {"name": {**S, "description": "e.g. 'Visual Studio Code', 'Spotify', 'Chrome'"}}, ["name"],
             svc.launch_application, lambda a: f"Open {a.get('name')}"),
        tool("close_window", "Politely close a window by (part of) its title.", {"title": S}, ["title"],
             svc.close_window, lambda a: f"Close “{a.get('title')}”"),
    ]
