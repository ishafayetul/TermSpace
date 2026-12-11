# TermSpace

TermSpace is a native Ubuntu terminal with saved workspaces and a local Developer Notebook. It uses Python, PyGObject, GTK 4 and VTE. Each pane runs a real shell on an independent Linux PTY. The application works offline and has no account, telemetry, update service or network listener.

![TermSpace on Ubuntu showing the Tokyo Night theme and three split panes](docs/termspace-x11.png)

The running GTK application with a three-pane workspace, demonstration output and a font zoom indicator.

## Install on Ubuntu 24.04 LTS (x86_64)

Download `termspace_1.2.0_amd64.deb` and `termspace_1.2.0_amd64.deb.sha256` from the [v1.2.0 release](https://github.com/ishafayetul/TermSpace/releases/tag/v1.2.0). Run the following commands in the download directory. To build a package from this checkout, follow the development instructions below.

```bash
sha256sum -c termspace_1.2.0_amd64.deb.sha256
sudo apt update
sudo apt install ./termspace_1.2.0_amd64.deb
termspace
```

Remove the package with `sudo apt remove termspace`. APT upgrades and removal preserve your local preferences, workspaces, and Notebook data. To upgrade from 1.1.0, close TermSpace and install the new package using the same commands. TermSpace does not register itself as your default terminal.

## Develop and build

On Ubuntu, install the system bindings if needed.

```bash
sudo apt update
sudo apt install python3 python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-vte-3.91 gcc libc6-dev
scripts/check_dependencies.sh
scripts/build_assistance.sh
scripts/run_dev.sh
/usr/bin/python3 -m unittest discover -s tests -v
scripts/build_deb.sh
```

Use the system Python for the GI bindings. The compiler builds the optional Bash adapter and is only needed when building from source. A local Debian build creates `dist/termspace_1.2.0_<architecture>.deb` and its checksum. The Bash adapter ships in that archive. Run native tests from a test display. See [Testing](docs/TESTING.md) for the X11 and Wayland commands and release evidence.

```bash
termspace --new-window
termspace --working-directory ~/projects
termspace --workspace Robotics
termspace --version
termspace --help
```

Opening from the CLI or automatic restore skips startup commands. The GUI refuses to run as root. A normal user can still initiate elevated commands inside their shell.

## First workspace

1. Open TermSpace and press **Ctrl+Shift+D** to split the first pane side by side.
2. Use each pane's menu to name it. Drag the divider to adjust the layout.
3. Press **Ctrl+Shift+S** to save the window as a workspace.
4. Reopen it from the Workspace selector in the header. For export and other layout operations, choose **Manage workspaces**.

## Windows, tabs and panes

- Use the header bar to open tabs, split the active pane, configure settings, or open a new window in a directory.
- Right-click a tab to rename it, change its accent, duplicate its layout, move it to a new window, save it as a workspace, or close tabs. Drag tabs to reorder them.
- Use a pane's menu for copying, reviewed paste, searching, renaming, editing startup commands, splitting, moving or swapping, clearing scrollback and resetting the terminal.
- Drag split dividers to resize panes. Maximizing, swapping and moving panes preserve their running shells. Duplicating creates new sessions.
- Settings include optional pane headers, status text and adjustable resource limits.
- Use **Settings → Appearance → Terminal background opacity (%)** and the **−** or **+** buttons to adjust all terminal backgrounds. Use 100% for a solid background. Transparency requires a desktop compositor.

## Themes and terminal fonts

**Settings → Themes** previews and immediately applies the application theme. Tokyo Night is the default. System theme follows Ubuntu’s light or dark preference. Use the tab or pane menu to choose a terminal-only theme. Pane settings take precedence over tab settings, followed by the workspace and application themes. **Apply to all terminals** clears theme overrides in open windows.

The theme editor supports creating, editing, renaming, duplicating, deleting, importing and exporting custom themes. Custom theme JSON is limited to 16 KiB and accepts only declared color, font, cursor and spacing fields.

**Settings → Appearance** controls the terminal font, spacing, cursor, padding and zoom. TermSpace uses JetBrains Mono when installed in automatic mode and falls back to system monospace. Zoom defaults to 1 pt per action between 6 and 40 pt. It can target the focused pane, the current tab including nested splits, or every terminal across open windows. New splits inherit the parent size. **Reset all pane sizes** restores each terminal’s configured default.

Use **Apply to this workspace** to set typography for the current window, or **Use in this workspace** in Themes to set its theme. Save or update the workspace to retain these choices.

## Workspaces and profiles

Save the current window or an individual tab as a workspace. Manage workspaces from the header menu. Open in the current window or a new window, update, rename, duplicate, delete, export, import or make a workspace the default. The [robotics example](docs/examples/robotics.json) provides four panes for ROS 2 Bringup, Gazebo Simulation, Navigation and Topic Monitoring.

Use the **Workspace** selector, left sidebar, or **Ctrl+Alt+W** to access active, pinned, recent, and saved layouts. Selecting an active workspace focuses its live window. Selecting a saved workspace opens its layout with fresh shells in a new window. Explicit current-window replacement asks before closing live terminals.

Workspaces capture tree structure, split ratios, names, accents, shell profile references, directories, window dimensions, appearance settings and per-pane font sizes. Layout restoration creates fresh PTYs. Saved shell profiles can configure executable, arguments, initial directory, fonts, ANSI colors, cursor, scrollback, bell, accents and environment overrides. Built-in Bash, Zsh and Fish profiles appear when the corresponding executables are available.

Imported workspaces use Default Shell and discard startup commands and any recognized per-pane trust flags. The import review shows the directories that would be used when a workspace is opened. Exports may contain commands and local paths. Profile definitions stay local. When a local workspace contains startup commands, the opening dialog shows the exact script, target pane, directory, shell and arguments. You can skip execution, cancel, or approve that single opening. An authorized script occupies its pane until it exits.

## Developer Notebook

Use the Notebook button in the header to open the right sidebar. Start with a blank note or a template, then edit it in Markdown. Each saved workspace has its own Notebook, and the Global Notebook is available in every window. To capture terminal text, select it and choose a Notebook action from the terminal context menu. See [Workspace and Notebook guide](docs/WORKSPACE_NOTEBOOK.md) for templates, presets, command reuse, and backup and recovery.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| Ctrl+Shift+N / T | New window / tab |
| Ctrl+Shift+D / E | Split left/right / top/bottom |
| Ctrl+Shift+W / R / M | Close / rename / maximize or restore pane |
| Ctrl+Shift+C / V / F | Copy / reviewed paste / search |
| Ctrl+Shift+S | Save workspace |
| Ctrl+Alt+W / Ctrl+Shift+B | Quick Workspace Switcher / toggle Workspace sidebar |
| Ctrl+Alt+M / N | Toggle Notebook / new note |
| Ctrl+Alt+F / P | Find notes / toggle Markdown preview |
| Ctrl+Tab / Ctrl+Shift+Tab | Next / previous tab |
| Alt+Arrow | Focus a pane in that direction |
| Ctrl+Plus, Ctrl+Equal, Ctrl+Numpad Plus, Ctrl+Wheel Up | Increase terminal font size |
| Ctrl+Minus, Ctrl+Numpad Minus, Ctrl+Wheel Down | Decrease terminal font size |
| Ctrl+0, Ctrl+Numpad 0 | Reset terminal font size |
| F11 | Toggle fullscreen |

Shortcuts are editable in Settings. TermSpace reserves terminal control keys and rejects duplicate bindings. Shift+Insert and middle-click review the primary selection, and Ctrl+Shift+Insert reviews the regular clipboard. Search defaults to literal matching. Simple regex search is bounded and supports case sensitivity and next/previous results.

## Intelligent Command Assistance

Open **Settings → Intelligent Command Assistance**, enable assistance, allow integration in new Bash panes, and save. Open a new Bash tab or split. On Ubuntu 24.04 with Bash 5.2, try `git sta`, `docker com` or `cd ~/Doc`. Installed tools and matching paths determine which suggestions appear. SmartFix can offer `git status` while typing `gti status` or after the failed command returns to the prompt.

| Shortcut | Action |
| --- | --- |
| Right Arrow | Insert the visible ghost suggestion when the cursor is at the end |
| Ctrl+Right Arrow | Insert through the end of the next suggested shell word |
| Alt+Enter | Insert the displayed SmartFix correction into the editable buffer |
| Ctrl+Shift+F8 | Focus or close the candidate list when several suggestions are available |
| Up/Down Arrow | Select a candidate while the list is focused |
| Escape | Dismiss an active suggestion |
| Tab / Enter | Use the shell's native completion or execute the current buffer |

Acceptance is an edit. You can review, edit or undo it in Readline before pressing Enter. Ghost text defaults to 40% opacity. The settings page controls suggestion sources, SmartFix, candidate count, colors, opacity, debounce and shortcuts. Leave a shortcut field empty to disable it. **Clear suggestion cache** discards the in-memory suggestion data in open panes. Bash history stays under the shell's control.

| Shell | Behavior |
| --- | --- |
| Bash 5.2, standard local interactive profile | TermSpace ghost text, path and command suggestions, SmartFix and failed-command recovery |
| Fish | Fish supplies its native autosuggestions and completion. TermSpace leaves its keys and configuration alone. |
| Zsh | ZLE, native Tab completion and configured Zsh plugins continue to run. TermSpace SmartFix and its overlay are unavailable. |
| Login, custom-argument or unsupported shells | Normal terminal behavior. Bash vi editing mode and `ble.sh` are also left to the shell. |

TermSpace uses a bundled startup wrapper for opted-in panes. It sources the regular `.bashrc` and installs prompt hooks for that process. Settings changes that enable or reauthorize the adapter take effect in new panes. Turn off assistance or revoke **Allow TermSpace integration in new Bash panes** to disconnect running panes and prevent new integrations. Close and reopen an existing pane to restart Bash without the wrapper. Source users can remove the locally built `shell/assist.so`. The Debian package owns the adapter files and removes them during package removal. There are no shell startup-file edits to undo.

Context suggestions use a small declarative catalog. Shell expressions, multiline buffers, sensitive-looking values and uncertain shell states fall back to native editing. Inline text follows VTE cell widths and wraps within the visible viewport. Bidirectional text uses native completion. History suggestions are limited to recognized read-only command forms. SmartFix can infer likely option, subcommand and path mistakes after a command fails, subject to the catalog and local filesystem. The Bash bridge does not inspect error messages. [Architecture](docs/ARCHITECTURE.md) · [Threat model](SECURITY.md) · [Tests and benchmarks](docs/TESTING.md)

## Configuration and security

| Location | Contents |
| --- | --- |
| `$XDG_CONFIG_HOME/termspace/catalog.json` | Preferences, custom themes, local profiles and workspaces |
| `$XDG_STATE_HOME/termspace/layout.json` | Last closed window layout, when enabled |
| `$XDG_STATE_HOME/termspace/notebooks/` | Global and Workspace notes, custom templates, and previous versions |

The defaults are `~/.config/termspace` and `~/.local/state/termspace`. TermSpace expects mode `0700` on its directories and `0600` on private files. It preserves files that fail access or JSON checks. If a configuration is corrupt, exit TermSpace and move the affected file to a backup path before reopening. If the system GTK/VTE libraries are missing, run the dependency checker and use Ubuntu's package manager.

TermSpace is a native terminal emulator, not a sandbox. Commands run with the shell user's permissions. The application cannot protect against compromised system libraries, shell configuration, or commands the user chooses to run. See [Security](SECURITY.md) for the threat model, reporting and update procedure.

## Known limits

- A detached background job can survive terminal closure. Workspace restore does not reconnect running jobs, SSH sessions or tmux servers.
- The paste guard reserves middle-click within the terminal. VTE still provides X11/Wayland primary selection when the user selects terminal text.
- Search supports literal text and a subset of regular expressions. VTE searches at most one match per wrapped logical line.
- Hyperlink handling is off by default. When enabled, Ctrl+click reviews an OSC 8 HTTP or HTTPS destination before opening the system browser.
- Window placement follows the compositor. Session restore saves the most recently closed window layout when enabled.
- Ubuntu 24.04 is the supported baseline. Retest VTE clipboard and lifecycle behavior before releasing on another version.

## License

TermSpace original code and artwork are MIT licensed. See [LICENSE](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development, testing and bug reports. Follow [SECURITY.md](SECURITY.md) for vulnerability reports.
