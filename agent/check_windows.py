from myagent_agent.computer.backend import WindowsBackend

b = WindowsBackend()
apps = b._start_apps()
print(len(apps), "start apps; first 5:", apps[:5])
print("find bloc-notes:", b.find_app("bloc-notes"))
wins = b.list_windows()
pad = [w for w in wins if "notepad" in w.process.lower()]
print("notepad window:", pad)
if pad:
    for e in b.inspect(pad[0]):
        print(e.line())
