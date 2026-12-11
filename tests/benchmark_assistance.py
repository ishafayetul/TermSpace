"""Measure real Bash → VTE → GTK ghost-text latency on an isolated display."""

import json
import os
import statistics
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, process_time, sleep

from termspace import model
from termspace.__main__ import parser
from termspace.application import Application
from termspace.assist_view import SOURCE
from termspace.native import GLib
from termspace.store import Store
from tests.test_gtk import send


def wait_for(predicate, timeout=5):
    context = GLib.MainContext.default()
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if predicate():
            return
        sleep(.001)
    raise RuntimeError("Timed out waiting for the benchmark fixture")


def shell_cpu(sessions):
    ticks = 0
    for session in sessions:
        fields = Path(f"/proc/{session.pid}/stat").read_text().rsplit(")", 1)[1].split()
        ticks += int(fields[11]) + int(fields[12])
    return ticks / os.sysconf("SC_CLK_TCK")


def sample(sessions):
    return monotonic(), process_time(), shell_cpu(sessions)


def cpu_rate(start, end):
    wall = end[0] - start[0]
    return {name: round(100 * (end[index] - start[index]) / wall, 2)
            for index, name in enumerate(("app", "shells"), 1)}


def benchmark(pane_count):
    with TemporaryDirectory() as temp:
        root = Path(temp)
        (root / ".bashrc").write_text("PS1='bench$ '\nHISTSIZE=12000\nhistory -r ~/history.fixture\n")
        (root / "history.fixture").write_text("git status\nls -a\ndocker ps\nunknown fixture\n" * 2500)
        fixture = root / "docker"
        fixture.write_text("#!/bin/sh\nexit 0\n")
        fixture.chmod(0o700)
        store = Store(root / "config")
        app = Application(parser().parse_args, config=store, state=Store(root / "state"), non_unique=True)
        store.update(lambda _: {"schema_version": 1, "settings": {"default_profile": "Bench", "assistance": {
            "enabled": True, "bash": True}}, "profiles": {"Bench": model.PROFILE | {"shell": "/usr/bin/bash",
            "environment": {"HOME": temp, "HISTFILE": "/dev/null", "PATH": f"{temp}:/usr/bin:/bin"}}}})
        app.register()
        window = app.build_window(cwd=temp)
        tab = window.current()
        panes = [tab.active]
        for split in range(4 if pane_count == 16 else 0):
            expanded = []
            for pane in panes:
                tab.split(pane, "left-right" if split % 2 == 0 else "top-bottom")
                expanded.extend((pane, tab.active))
            panes = expanded
        sessions = [pane.session for pane in panes]
        pane = tab.active
        state = pane.session.assistance
        try:
            wait_for(lambda: state.active() and all(session.assistance.sequence for session in sessions))
            durations = []
            typing_start = sample(sessions)
            for _ in range(41):
                send(pane, "\x15")
                wait_for(lambda: not state.line)
                start = monotonic()
                send(pane, "doc")
                wait_for(lambda: state.canvas.get_visible() and state.ghost().startswith("ker"))
                durations.append(1000 * (monotonic() - start))
            typing_end = sample(sessions)
            loop = GLib.MainLoop()

            def finish():
                loop.quit()
                return GLib.SOURCE_REMOVE

            idle_start = sample(sessions)
            GLib.timeout_add(3000, finish)
            loop.run()
            idle_end = sample(sessions)
            memory = {}
            for line in Path("/proc/self/smaps_rollup").read_text().splitlines():
                key, _, value = line.partition(":")
                if key in ("Rss", "Pss"):
                    memory[key] = round(int(value.split()[0]) / 1024, 1)
            cached = sorted(durations[1:])
            return {"panes": pane_count, "history_fixture_per_pane": 10000,
                    "published_history": len(state.context.history),
                    "cold_ms": round(durations[0], 2), "cached_p50_ms": round(statistics.median(cached), 2),
                    "cached_p95_ms": round(cached[37], 2), "typing_cpu_percent": cpu_rate(typing_start, typing_end),
                    "idle_cpu_percent": cpu_rate(idle_start, idle_end), "application_memory_mib": memory}
        finally:
            window.dispose_sessions()
            window.destroy()


if __name__ == "__main__":
    count = int(sys.argv[1])
    if count not in (1, 16) or not (SOURCE / "assist.so").is_file():
        raise SystemExit("Build the Bash adapter first and choose 1 or 16 panes.")
    print(json.dumps(benchmark(count)))
