"""Real-execution test: drives an actual Tk window with the real PyAutoGUI backend.

Opt-in because it moves the real mouse. On Linux run it under a virtual display:
    MYAGENT_REAL_GUI_TESTS=1 XDG_SESSION_TYPE=x11 xvfb-run -a python -m pytest agent/tests/test_computer_real.py
On Windows, set MYAGENT_REAL_GUI_TESTS=1 and leave the mouse alone while it runs."""
import asyncio
import json
import os
import subprocess
import sys
import textwrap
import time

import pytest

if not os.environ.get("MYAGENT_REAL_GUI_TESTS"):
    pytest.skip("opt-in: set MYAGENT_REAL_GUI_TESTS=1 (it moves the real mouse)", allow_module_level=True)
if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
    pytest.skip("needs a display (run under xvfb-run)", allow_module_level=True)
pytest.importorskip("tkinter")
pytest.importorskip("pyautogui")

from myagent_agent.computer import ControlPolicy  # noqa: E402
from myagent_agent.computer.backend import PyAutoGuiBackend  # noqa: E402
from myagent_agent.computer.service import ComputerService  # noqa: E402
from myagent_agent.safety import SafetyError  # noqa: E402

APP = textwrap.dedent('''
    import json, os, sys, tkinter as tk
    out, geo, stop = sys.argv[1:4]
    root = tk.Tk(); root.geometry("420x160+60+60"); root.title("MyAgent test window")
    entry = tk.Entry(root, width=40); entry.pack(pady=10)
    def save():
        open(out, "w", encoding="utf-8").write(entry.get())
    button = tk.Button(root, text="Save", command=save); button.pack(pady=10)
    root.update(); entry.focus_force()
    def center(w): return [w.winfo_rootx() + w.winfo_width() // 2, w.winfo_rooty() + w.winfo_height() // 2]
    json.dump({"entry": center(entry), "button": center(button)}, open(geo, "w"))
    def poll():
        if os.path.exists(stop): root.destroy()
        else: root.after(100, poll)
    poll(); root.mainloop()
''')


@pytest.fixture()
def window(tmp_path):
    out, geo, stop = tmp_path / "out.txt", tmp_path / "geo.json", tmp_path / "stop"
    script = tmp_path / "app.py"
    script.write_text(APP)
    proc = subprocess.Popen([sys.executable, str(script), str(out), str(geo), str(stop)])
    for _ in range(100):
        if geo.exists():
            break
        time.sleep(0.1)
    assert geo.exists(), "test window did not start"
    time.sleep(0.5)
    yield json.loads(geo.read_text()), out
    stop.write_text("x")
    proc.wait(timeout=10)


def make(tmp_path, mode="assisted"):
    policy = ControlPolicy(None)
    policy.set_mode(mode)
    return ComputerService(policy, PyAutoGuiBackend(), None, tmp_path / "screens")


async def approved(svc, action, args):
    await svc.gate(action, args)          # the generic backend can't see windows, so raw clicks ask first
    return await getattr(svc, action)(args)


def test_real_click_type_and_press(tmp_path, window):
    geo, out = window
    svc = make(tmp_path)

    async def go():
        ex, ey = geo["entry"]
        bx, by = geo["button"]
        assert await svc.gate("click", {"x": ex, "y": ey})            # unknown window => asks in assisted mode
        await approved(svc, "click", {"x": ex, "y": ey})
        await approved(svc, "type_text", {"text": "Salut Omar café"})  # includes a non-ASCII character
        await approved(svc, "click", {"x": bx, "y": by})
        for _ in range(30):
            if out.exists():
                break
            await asyncio.sleep(0.1)

    asyncio.run(go())
    assert out.read_text(encoding="utf-8") == "Salut Omar café"


def test_real_screenshot_and_emergency_stop(tmp_path, window):
    geo, _ = window
    svc = make(tmp_path)

    async def go():
        msg = await svc.screenshot({})
        assert "no vision model" in msg
        shots = list((tmp_path / "screens").glob("screen-*.png"))
        assert shots and shots[0].stat().st_size > 1000
        await svc.emergency_stop()
        with pytest.raises(SafetyError, match="emergency-stopped"):
            await svc.gate("click", {"x": 1, "y": 1})

    asyncio.run(go())
    from PIL import Image
    assert Image.open(next((tmp_path / "screens").glob("screen-*.png"))).size[0] > 100
