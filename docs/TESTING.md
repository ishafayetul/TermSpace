# Testing and release evidence

## Tests

Run portable validation and storage checks with `/usr/bin/python3 -m unittest discover -s tests -p test_model.py -v`. Run the full suite on an isolated GTK display. The GTK suite sends test input to that display and temporarily owns its clipboard.

```bash
TERMSPACE_TEST_XEVENTS=1 xvfb-run -a /usr/bin/python3 -m unittest discover -s tests -v
GDK_BACKEND=wayland /usr/bin/python3 -m unittest discover -s tests -v
```

For Wayland, launch the second command from an isolated Wayland session or set `WAYLAND_DISPLAY` to the socket of a test compositor. Set `TERMSPACE_TEST_XEVENTS=1` only on the isolated X11 display to exercise the XTest keyboard and middle-click paths. These native X11 inputs use the system X11 and XTest libraries. Missing GTK/VTE or a test display skips native cases.

### Recorded on Ubuntu 24.04.5 x86-64

| Check | Result |
| --- | --- |
| Python, PyGObject, GTK and VTE | 3.12.3, 3.48.2, 4.14.5 and 0.76.0 (Ubuntu VTE revision 0.76.0-1ubuntu0.1) |
| X11, Xvfb | 25 tests passed, with synthetic Shift+Insert, Ctrl+Shift+Insert, Ctrl+Shift+V and middle-click |
| Wayland, headless GNOME Shell | 25 tests passed, with VTE paste-signal review, native shells, sizing and OSC 52 query coverage |
| CLI routing | The running instance opened a second window for a relative directory containing spaces. A missing workspace returned status 2. |
| Interactive software | Bash completion and job signals, Nano and Htop, terminal Unicode output in Japanese and Bengali |
| Native tool invocation | Git and Python versions, OpenSSH and Docker version commands, ROS 2 help |
| Stress and cleanup | 16 distinct live PTYs, 12 rapid tab openings/closings, 12,000 lines of output, closed children reaped and an unrelated process survived |
| Security regression | Bounded JSON, import trust stripping, startup command consent, shell metacharacters as data, paste review, plain-text titles, blocked URI schemes, owner-only storage, symlink and overwrite defenses, root launch refusal, OSC 52 query suppression |
| OSC 52 clipboard ownership | X11 retained its original clipboard data. The Wayland headless seat can revoke selection ownership on focus changes. It showed no replacement provider, and the PTY received no query response. |
| Network trace | An isolated Wayland startup and idle shell produced local Unix-socket traffic, with zero IPv4/IPv6 socket operations and zero listen calls |
| Debian package | Installed and removed with apt in a disposable Ubuntu 24.04 container. Confirmed dependency resolution, launcher version, GI imports, desktop files, and preservation of a configuration fixture. The packaged launcher also opened a native X11 window and started Bash. SHA-256 and desktop-file checks passed. |
| Secret and archive checks | The staged source passed the Ubuntu Gitleaks scanner. The Debian archive contained no maintainer scripts or privileged file modes. |

GTK 4.14 emits deprecation notices for some stable GTK APIs used by the source. VTE 0.76's GTK4 `set_pty(None)` path crashed during development. The implementation disposes the unparented widget through GObject. Live tests verify that VTE reaps its managed children using that path.

## Appearance redesign verification

Executed on Ubuntu 24.04.5 with GTK 4.14.5 and VTE 0.76.0. X11 passed 33 tests. Headless GNOME Wayland passed 32 and skipped the X11-only input case.

| Check | Result |
| --- | --- |
| Native input on isolated X11 | Ctrl+Plus, Equal, Minus and 0, keypad variants, Ctrl+wheel in both directions, French AZERTY reset, disabled bindings, shortcut conflict detection, and divider drag |
| Zoom and persistence | Independent panes, nested splits, tab and all-window scopes, split inheritance, new-tab defaults, 6–40 pt limits, reset all, workspace restore, and PTY row/column updates without window resizing |
| Live theme switching | All built-in choices, GNOME light/dark preference changes, nested panes and multiple tabs, running Nano, Htop and Vim Tiny, retained shell processes and output |
| Package-manager simulation | Theme changes overlapped a running `apt-get -s --no-download install`. The simulation completed with the same shell PID, PTY and prior output. |
| Theme security | Valid JSON round-trip, rejected executable and unsupported fields, invalid colors and fonts, oversized and malformed JSON, symlink components, traversal and overwrite attempts. Existing storage, clipboard and workspace security tests also passed. |
| Startup and idle network trace | No IPv4 or IPv6 socket operations or listeners observed on isolated X11. |

Three-run medians on the same Xvfb/Cairo setup, compared with the tracked version before the redesign.

| Panes | Startup, before → after | Idle CPU, before → after | RSS, before → after |
| --- | ---: | ---: | ---: |
| 1 | 235 → 231 ms | 0.08 → 0.10% | 174.0 → 174.9 MiB |
| 16 | 441 → 461 ms | 0.14 → 0.10% | 185.0 → 188.6 MiB |

Live Tmux, a real package installation, physical Wayland input, and screen readers remain unverified. VTE manages terminal selection through reflow. Workspaces reference custom themes by name, so a workspace moved to another installation needs the corresponding theme JSON for the same appearance.

## Measurements

Xvfb with the Cairo renderer. Startup runs from the benchmark's Python entry point until Bash prints a readiness marker in every pane. CPU is TermSpace process time over a two-second idle interval. Memory is the application process's `smaps_rollup`, excluding child shells. PSS apportions shared pages.

| Panes | Startup | Idle CPU, one core | RSS | PSS |
| --- | ---: | ---: | ---: | ---: |
| 1, median of five | 237 ms | 0.09% | 172.9 MiB | 76.1 MiB |
| 16, one run | 462 ms | 0.24% | 184.2 MiB | 87.4 MiB |

The one-pane RSS exceeded the preferred 100 MB target in this fixture. Startup met the two-second target. Real compositor and renderer configurations can change memory use.

```bash
/usr/bin/python3 -m tests.benchmark_native 1
/usr/bin/python3 -m tests.benchmark_native 16
```

## Remaining manual checks

- Verify desktop menu discovery and package-manager integration on a full Ubuntu desktop installation.
- Exercise physical drag-and-drop, HiDPI and accessibility, Japanese/Bengali input methods, and desktop-wide clipboard transfer on GNOME Wayland and X11.
- Exercise live SSH, Docker, database and ROS sessions against dedicated test services, plus Zsh, Fish, Vim and tmux if installed.
- Repeat multi-window and resize workloads over a longer run and record memory and CPU on the intended hardware.
- To verify browser confirmation manually, enable links and Ctrl+click a synthetic HTTPS OSC 8 link on a test display. Check the exact destination is shown, and cancel the launch. Repeat with the setting off and with a non-HTTP scheme.

## Command assistance verification

Build the Bash adapter before running the native suite.

```bash
scripts/build_assistance.sh
TERMSPACE_TEST_XEVENTS=1 xvfb-run -a /usr/bin/python3 -m unittest discover -s tests -v
xvfb-run -a /usr/bin/python3 -m tests.benchmark_assistance 1
xvfb-run -a /usr/bin/python3 -m tests.benchmark_assistance 16
```

For headless GNOME Wayland, use an isolated compositor and D-Bus session. `TERMSPACE_TEST_WAYLAND_INPUT=1` gives the two assistance tests a temporary virtual keyboard and pointer through Mutter. Set it only for the isolated compositor. A desktop test session with regular keyboard focus can run the suite without that variable.

The isolated X11 suite passed 43 tests on Ubuntu 24.04.5 with Bash 5.2.21, GTK 4.14 and VTE 0.76. Headless GNOME Wayland passed 42 and skipped the X11-only keyboard and wheel test. Both assistance tests passed with the virtual input fixture. Coverage includes real prompt and PTY lifecycles, optional shell integration, command and path providers, Unicode wrapping, history privacy, unsafe output, stale requests, credential mismatch, XTest keys, split isolation, undoable buffer editing and the original terminal regressions. A separate smoke test exercised native Tab completion for Zsh 5.9 and Fish 3.7.0 using Ubuntu packages extracted into an ignored test directory. The locally built Debian archive passed checksum and extraction checks and its Bash adapter ran in an isolated X11 pane. A network syscall trace over both X11 assistance tests recorded zero IPv4 and IPv6 socket operations.

The following single runs used Xvfb and Cairo, with 10,000 synthetic Bash history rows per pane. The test sent real PTY input and timed until GTK made a matching ghost suffix visible. Each warm measurement used 40 samples. The shell bridge sent 96 eligible history entries from the latest 128 entries. The typing workload was continuous. Reported CPU is percent of one core, and PSS/RSS cover the application process.

| Panes | First suggestion | Cached p50 / p95 | Typing CPU, app / shells | Idle CPU, app / shells | App RSS / PSS |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 115.76 ms | 21.35 / 24.41 ms | 19.70% / 0.00% | 0.07% / 0.00% | 185.3 / 85.5 MiB |
| 16 | 107.78 ms | 20.96 / 21.86 ms | 20.44% / 0.00% | 0.06% / 0.33% | 188.0 / 89.2 MiB |

The cold measurements include the first PATH scan. Bash CPU measurements use kernel tick counters. A displayed zero indicates work below the measurement resolution.

## Workspace and Developer Notebook verification

The upgrade was tested with Ubuntu 24.04, system Python 3.12, GTK 4.14, VTE 0.76, and the Bash 5.2 adapter. The isolated X11 run passed all 59 tests. Headless GNOME Wayland passed 58 with the X11-only keyboard and wheel fixture skipped. The suites use temporary configuration and real PTYs.

Coverage includes opening legacy layouts, fuzzy search, switching and focusing windows, retaining and duplicating Notebooks, ordering workspace groups, startup and close reviews, stable IDs across layout updates, pane continuity, autosave, rejected stale revisions, atomic write failure, permissions and symlinks, templates, status and checklist edits, safe preview, explicit terminal capture, and Readline insertion without execution. Synthetic screenshots at 1330 and 780 pixels verified panel layout and editor readability. X11 pointer tests resized both panels and moved an item within its saved workspace group. A separate native smoke test exercised custom template creation, note creation, copying between scopes, and opening a resume overview.

A syscall trace of note creation, preview, terminal capture, and command insertion reported zero IPv4 or IPv6 socket operations. Gitleaks reported zero findings in the scanned changed source, tests, and documentation.

### Performance measurements

These are medians from three runs per cell using the same isolated X11 display configuration and Cairo renderer. The comparison uses the published 1.1.0 source at `053f8e5`. Both panels were hidden at startup, and command assistance was disabled. Shell readiness includes Python startup and visible output from every PTY.

| Panes | PTY ready, 1.1.0 → upgrade | Idle CPU, percent of one core | App PSS, 1.1.0 → upgrade |
| ---: | ---: | ---: | ---: |
| 1 | 233.7 → 263.2 ms | 0.09 → 0.08% | 76.9 → 79.2 MiB |
| 16 | 476.5 → 478.2 ms | 0.13 → 0.14% | 89.1 → 91.4 MiB |

With the Notebook open, loading and displaying 220 synthetic notes took 20.7 ms in one run. The search median was 0.56 ms over 40 queries. A 120,000-byte note produced a bounded preview in 7.8 ms. A short terminal output marker was visible within 97.6 ms immediately afterward. These are local observations of the tested workloads.

The local Debian archive passed the checksum and metadata checks. The extracted package opened a real PTY and saved a Global Notebook note. The installed desktop entry and package-manager upgrade and removal still require full-system checks.
