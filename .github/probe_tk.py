"""Probe: how often does creating a Tk interpreter fail on this machine, and does a retry help?"""
import os
import subprocess
import sys
import threading
import time
import tkinter as tk

mode = sys.argv[1]


def first_line(exc):
    text = str(exc).strip().splitlines()
    return (text[0] if text else type(exc).__name__)[:160] + (" | " + text[-1][:160] if len(text) > 1 else "")


def loop(n, label, between=None):
    fails = []
    for i in range(n):
        try:
            root = tk.Tk(className="neon")
        except tk.TclError as exc:
            entry = [i, first_line(exc)]
            try:
                root = tk.Tk(className="neon")
                entry.append("retry ok")
            except tk.TclError as exc2:
                entry.append("retry failed: " + first_line(exc2))
                fails.append(entry)
                continue
            fails.append(entry)
        root.geometry("200x100")
        tk.Entry(root).pack()
        root.update()
        root.destroy()
        if between:
            between(i)
    print(f"[{label}] {n} interpreters, {len(fails)} failed", flush=True)
    for entry in fails:
        print("   ", entry, flush=True)


if mode == "version":
    r = tk.Tcl()
    print("Tcl", r.eval("info patchlevel"), "library", r.eval("info library"), flush=True)
elif mode == "loop":
    loop(300, "plain loop")
elif mode == "threads":
    stop = threading.Event()

    def busy():
        lib = os.path.join(sys.base_prefix, "tcl")
        n = 0
        while not stop.is_set():
            for name in os.listdir(lib):
                os.path.isdir(os.path.join(lib, name))
            os.environ["NEON_PROBE"] = str(n)
            n += 1
            time.sleep(0.001)

    t = threading.Thread(target=busy, daemon=True)
    t.start()
    loop(300, "loop with a busy thread (listdir + environ)")
    stop.set()
elif mode == "fresh":
    code = "import tkinter as tk\nr = tk.Tk(className='neon')\nr.update()\nr.destroy()\n"
    fails = 0
    messages = []
    for i in range(60):
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        if done.returncode != 0:
            fails += 1
            messages.append(done.stderr.strip().splitlines()[-1][:200] if done.stderr.strip() else "?")
    print(f"[fresh processes] 60 processes with one interpreter each, {fails} failed", flush=True)
    for m in messages:
        print("   ", m, flush=True)
elif mode == "opens":
    r = tk.Tcl()
    script = """
    set fails 0
    set path [file join [file dirname [info library]] tk8.6 ttk vistaTheme.tcl]
    if {![file exists $path]} { set path [file join [file dirname [info library]] tk9.0 ttk vistaTheme.tcl] }
    for {set i 0} {$i < 5000} {incr i} {
        if {[catch {set f [open $path]; close $f} msg]} { incr fails; set last $msg }
    }
    if {$fails} { return "$fails of 5000 opens failed: $last" }
    return "0 of 5000 opens failed ($path)"
    """
    print("[opens in one interpreter]", r.eval(script), flush=True)

if mode == "live":
    # Destroyed windows whose interpreters stay alive (as when a callback keeps the root referenced).
    kept = []
    loop(150, "destroyed but never freed", between=None) if False else None
    fails = []
    for i in range(150):
        try:
            root = tk.Tk(className="neon")
        except tk.TclError as exc:
            fails.append((i, first_line(exc)))
            continue
        tk.Entry(root).pack()
        root.update()
        root.destroy()
        kept.append(root)
    print(f"[destroyed but never freed] 150 interpreters, {len(fails)} failed", flush=True)
    for entry in fails:
        print("   ", entry, flush=True)
elif mode in ("neon", "neon-freed"):
    import gc
    import tempfile
    from pathlib import Path
    sys.path.insert(0, os.getcwd())
    from neon.config import Settings
    from neon.core import build_agent
    from neon.gui.assistant import Assistant
    from neon.gui.window import NeonWindow
    from neon.llm import MockProvider
    from neon.voice.mock import MockTTS

    data = Path(tempfile.mkdtemp())
    fails = []
    for i in range(60):
        agent = build_agent(Settings(provider="mock", data_dir=data), provider=MockProvider(), voice=True)
        assistant = Assistant(agent, tts=MockTTS())
        try:
            root = tk.Tk(className="neon")
        except tk.TclError as exc:
            fails.append((i, first_line(exc)))
            continue
        window = NeonWindow(root, assistant)
        assistant.start()
        end = time.monotonic() + 0.1
        while time.monotonic() < end:
            root.update()
            time.sleep(0.005)
        window.close()
        if mode == "neon-freed":
            del window, root, assistant, agent
            gc.collect()
    print(f"[{mode}] 60 Neon windows, {len(fails)} failed", flush=True)
    for entry in fails:
        print("   ", entry, flush=True)

if mode == "collide":
    # The suspected mechanism: Tcl's standard channels keep the handle values they saw first;
    # once that handle is closed, Windows hands the same value to Tcl's next file, and Tcl
    # mistakes the file for its old standard channel.
    import tempfile
    tmp = tempfile.TemporaryFile()
    saved = os.dup(1)
    sys.stdout.flush()
    os.dup2(tmp.fileno(), 1)  # like pytest's output capture
    interp = tk.Tcl()
    interp.eval("chan names")  # creates this thread's standard channels, on the current handles
    os.dup2(saved, 1)  # like the end of a test phase: that handle is closed
    os.close(1)  # and nothing holds the value now
    script = """
    set fails 0
    set path [file join [info library] init.tcl]
    for {set i 0} {$i < 200} {incr i} {
        if {[catch {set f [open $path]; close $f} msg]} { incr fails; set last $msg }
    }
    if {$fails} { return "$fails of 200 opens failed: $last" }
    return "0 of 200 opens failed"
    """
    result = interp.eval(script)
    os.dup2(saved, 1)
    print("[collide]", result, flush=True)
