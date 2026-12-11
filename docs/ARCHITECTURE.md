# Architecture

The source and Debian launcher run `main.py` with Ubuntu's Python in isolated import mode. `termspace/__main__.py` parses only local launch options and refuses root GUI use before loading GTK. `application.py` owns Gtk.Application, menus, resources and catalog transactions. Existing instances handle launch requests using GTK's local application bus.

`window.py` manages Gtk.ApplicationWindow, Gtk.Notebook, keyboard dispatch and search. `layout.py` represents a tab as a binary tree. A branch stores orientation, ratio and its Gtk.Paned. A leaf holds one stable Pane and its VTE Session. Structural edits rebuild split containers around retained pane widgets. Tab transfer reuses the tab page and all PTYs.

`terminal.py` manages VTE's asynchronous spawn and child-exit signals. VTE creates and sizes the PTY. The application tracks the pending/running/failed/exited state and disposes unparented VTE widgets on close. Terminal sizing, bracketed paste and rendering remain inside VTE. An absolute coreutils launcher ensures the working directory still exists at the point of exec. A workspace cannot fall back to executing its reviewed command elsewhere when that directory disappears.

`model.py` defines validation and resource ceilings. `store.py` holds descriptor-relative private persistence, per-catalog locks and fsynced replacement. File names are constant, while workspace identifiers are keys in a versioned catalog. Version 1 is the first schema. Optional fields are normalized through defaults and future versions require explicit migrations. Export uses a separate user-selected path and does not overwrite existing files.

`preferences.py` and `dialogs.py` provide native GTK forms and responses. Process output and clipboard previews are treated as plain text. The [threat model](../SECURITY.md) records the boundaries and known risks.

## Workspace navigation and Notebook

`workspace_view.py` adds the header selector, sidebar and switcher. These controls share the application's workspace catalog. `application.py` resolves live windows by stable workspace ID and sends fresh opens through the existing workspace command review. Legacy IDs are derived from the original saved name and persisted when a layout is next updated or renamed. The catalog keeps its version 1 layout schema and adds optional fields. Stored layouts and exports continue to validate through `model.workspace`.

The two panels use nested GTK panes around the existing terminal container. Changes to panel geometry leave the terminal widgets, tab tree and VTE sessions mounted. Live workspace switching uses GTK windows, and in-window replacement requires consent when sessions are running. Normal workspace restore recreates PTYs.

`notebook.py` stores one bounded, versioned JSON document per scope. Note content is canonical Markdown with separate metadata, and each note has a revision token. The descriptor-relative store locks the latest read-modify-write operation, checks the revision, writes a private previous version, and atomically replaces the current file. This keeps layout updates independent of note updates. Busy or conflicting autosaves leave the editor buffer available for retry or recovery. The app reads scopes on demand. Each loaded scope is bounded at 2 MiB and saves use a debounced GTK callback.

`notebook_view.py` provides local editing, preview, capture review and exports. The preview is GTK text and style tags. The Markdown source keeps content and section structure together. `note_templates.py`, `note_sections.py` and `note_template_view.py` implement declarative templates, presets, structured editing and versioned template exchange. Terminal capture starts from an explicit VTE selection. Command insertion reuses the authenticated Readline bridge and requires a verified, empty foreground Bash prompt, an unchanged editor snapshot, and explicit consent. See the [Workspace and Notebook guide](WORKSPACE_NOTEBOOK.md) for the storage paths and operating limits.

## Intelligent Command Assistance

`terminal.py` starts opted-in local Bash 5.2 panes with `shell/assist.bash` and one inherited Unix `SOCK_SEQPACKET` connection. The launcher uses the same VTE PTY for all native input and output. The wrapper loads the adapter and sources the normal Bash configuration. `shell/assist.c` listens to Bash's prompt and Readline lifecycle hooks. It sends bounded snapshots of the cursor and editable buffer from the primary prompt, plus the shell's exit status, name-only command catalog, PATH, home directory and filtered history data. TermSpace gets the cwd from the tracked local child process.

`assist_view.py` owns the connection, pending work, candidate state and GTK overlay for one pane. It checks process credentials, foreground process group, widget focus and the editor snapshot. The renderer positions faded text using VTE's reported cursor and cell metrics. The overlay has no terminal input, selectable text or markup. A correction is shown in a small GTK label. Candidate navigation is activated explicitly. For acceptance the adapter checks the snapshot identifier, buffer and byte cursor again, then performs an undoable Readline edit over its own buffer. Enter is handled normally by the shell.

`assistance.py` uses two shared background workers through the view, with a separate bounded executable and directory cache per pane. Executable discovery uses active PATH and names reported by Bash for built-ins, aliases and functions. Candidate providers inspect local paths or read a static command grammar for tools including Git, Docker, Compose, ROS 2, Colcon, Python, Pip, APT, Kubectl, SSH and Systemctl. Native Tab remains available for shell-specific completion providers. The feature neither invokes them nor executes their output.

Ranking starts with a literal prefix. It compares history frequency, the most recent recognized command in the same cwd, history recency, provider priority, candidate length and lexical order. For a known command in the catalog it can give a preferred continuation such as `docker compose up`. SmartFix uses banded optimal string alignment distance, with adjacent transpositions and a length-based edit limit. It checks the original command against known names or exact PATH lookup, preserves unrelated words, ranks by edit distance and then history and length, and suppresses fixes when an inline prefix is available. Failure recovery runs the same checks against the latest supported nonzero exit status and submitted line. Status 127 is used for command-not-found recovery. Other supported failures require a plausible mismatch in the catalog or a missing path.

The bridge bounds packets at 32 KiB, lines at 4 KiB, history inspection at 128 recent entries, and scans at 32 PATH elements and 4,096 entries per directory. The list size and debounce are configurable. Results carry a per-pane generation so stale workers cannot republish after input, focus or settings changes. Inactive panes keep their shell editing state and do not schedule suggestions. `model.py` validates the settings and `preferences.py` exposes permissions, appearance, shortcuts and cache controls through the existing catalog.

### Command assistance file inventory

| Area | Files |
| --- | --- |
| New bridge and providers | `shell/assist.bash`, `shell/assist.c`, `termspace/assist_view.py`, `termspace/assistance.py` |
| Native UI, session and configuration changes | `termspace/application.py`, `termspace/layout.py`, `termspace/model.py`, `termspace/native.py`, `termspace/preferences.py`, `termspace/style.css`, `termspace/terminal.py` |
| Build and local artifacts | `scripts/build_assistance.sh`, `scripts/build_deb.sh`, `.gitignore` |
| Automated coverage and benchmark | `tests/test_assistance.py`, `tests/test_gtk.py`, `tests/benchmark_assistance.py` |
| Documentation | `README.md`, `SECURITY.md`, `docs/ARCHITECTURE.md`, `docs/TESTING.md` |

Reference APIs are documented by [GNU Readline](https://tiswww.case.edu/php/chet/readline/readline.html) and [VTE](https://gnome.pages.gitlab.gnome.org/vte/gtk4/method.Terminal.get_cursor_position.html).
