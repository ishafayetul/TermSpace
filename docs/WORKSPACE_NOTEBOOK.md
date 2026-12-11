# Workspace and Developer Notebook

## Find and reopen a workspace

Use the header Workspace selector, the left sidebar, or the Quick Workspace Switcher with **Ctrl+Alt+W**. In the switcher, type part of a workspace name and press **Up** or **Down** to select a result. Press **Enter** to open it or **Escape** to close the switcher. The results prioritize active, pinned, and recent workspaces. The sidebar lists each saved workspace once.

An **active workspace** has a live shell or a shell that is starting in an associated window. Selecting it brings that window forward. Selecting an inactive saved workspace opens its layout in a new window. The layout contains tabs, splits, profiles, directories, appearance, and startup command definitions. Fresh shells start on restore. To replace a layout in the current window, use the workspace menu and confirm any live sessions you intend to close. The startup command review applies to all GUI opening paths that can run scripts. CLI and automatic restoration start without running those scripts.

Right-click a sidebar entry or use its action button to pin, rename, duplicate, update, group, export, or delete the workspace. The same menu opens its Notebook without opening its terminal layout. Drag items within the Pinned, Saved, or named group sections to order them. Active and Recent are ordered automatically. **Manage workspaces** still provides the advanced layout actions and import. Layout export excludes local identity, pins, ordering, and recent history. Imports validate layout data, assign local identity, and strip imported execution settings.

A duplicated workspace can start with a fresh Notebook or copy its notes. When removing a workspace, choose to retain its Notebook, export a Markdown bundle and retain it, or delete it. Open a retained Notebook from the Notebook scope menu. Live terminals stay open when a saved layout is deleted. Updating a layout, renaming a workspace, or changing the default keeps the Notebook association.

## Work with notes

Open the right panel using the Notebook button or **Ctrl+Alt+M**. The scope menu opens the current Workspace Notebook, the Global Notebook, or a retained Notebook. Global notes work before any workspace is saved. Notes support tags, pins, search across title, tags and body, and sorting by name or date. Use the note action menu to duplicate, copy or move between Global and Workspace, export, or delete. Panel visibility and divider widths are remembered for new windows. At compact widths the Notebook switches between its list and editor.

Edits save locally after a short pause. Use **Save note** to retry a failed save or review a possible credential. While edits are pending, closing the panel or changing its scope first attempts to save them. If another window saved a newer version, duplicate your editor buffer to recover your changes, or use **Discard unsaved changes** to reopen the latest version. A move copies into the destination before removing the source. If removal fails, both copies remain available.

Markdown is the editable source. The preview supports headings, code fences, blockquotes, lists, checkboxes, and dividers through GTK text tags. HTML and link and image syntax are inert in the preview. Markdown export keeps the note's formatting and drops empty template sections. Plain-text export uses the preview's textual formatting. Undo and redo use the editor's text history. Both exports use a user-selected local path and refuse existing files.

### Built-in templates and presets

The built-in templates are Quick Note, Command Reference, Troubleshooting, Service Configuration, Environment Setup, Learning Notes, Task Tracker, Project Workflow, Project Overview, and Development Log. The note action menu opens **Edit sections**, inserts Markdown blocks, toggles the checklist item at the cursor, or sets a task or troubleshooting status. Sections can be rearranged, renamed, added, and removed. Return to the Markdown editor to edit the same content directly.

At the start of an editor line, enter `/` and press **Enter** for the block menu, or type a block command such as `/command`, `/output`, `/todo`, `/table`, `/warning`, or `/divider` and press **Enter**. Use **Shift+Enter** to keep a literal command line. Edit, copy, and reorder the resulting blocks as Markdown. Use **Manage custom templates** to create, edit, duplicate, import, export, or delete a reusable template. **Create template from note** captures section names and field types. Each new note gets its own Markdown copy of the template.

Saved workspaces can apply a preset from their Notebook's scope menu. **General Software Development**, **Docker and DevOps**, **Data Engineering**, **Robotics and ROS 2**, **Machine Learning**, and **Learning and Practice** add starter notes where the same title is missing. **Blank Notebook** adds nothing. Presets are optional. **Project resume overview** summarizes recorded activity, recent and pinned notes, tasks, troubleshooting, and next actions. Open it from either the workspace entry or its Notebook. It displays the project's recorded progress independently of live process state.

### Capture terminal text and reuse commands

Select text in a terminal, then open its context menu. Append to a note, create a new note, or save the selection as a command, output, or troubleshooting record. Capture removes terminal escape sequences and retains line breaks. Local formatting suggestions can be changed in the capture dialog. TermSpace samples the selection on the explicit action. It does not collect terminal history for the Notebook.

Place the editor cursor within a shell code fence and choose **Command block actions**. Copy is available for shell blocks. **Insert without running** is offered for a supported single-line command when an opted-in local Bash pane is at a verified, empty Readline prompt. TermSpace rechecks the pane and prompt before editing. Press Enter in the terminal yourself when ready to run the command. Copy is available for multiline blocks, SSH, other shells, and interactive programs.

## Local storage and recovery

| Path | Contents |
| --- | --- |
| `$XDG_CONFIG_HOME/termspace/catalog.json` | Settings, workspace layouts, stable workspace IDs, local ordering, retained Notebook names |
| `$XDG_CONFIG_HOME/termspace/catalog.json.previous` | Previous catalog version, when one is available |
| `$XDG_STATE_HOME/termspace/notebooks/global.json` | Global Notebook |
| `$XDG_STATE_HOME/termspace/notebooks/<workspace-id>.json` | Workspace or retained Notebook |
| `$XDG_STATE_HOME/termspace/notebooks/templates.json` | Versioned custom template catalog |

The defaults for the XDG roots are `~/.config` and `~/.local/state`. TermSpace reads legacy layouts as-is. Legacy workspaces have a stable derived ID that is written into the catalog when the layout is first updated or renamed. New saved layouts get random IDs. Notebook and layout saves are independent. The Notebook is stored outside the project directory.

Back up the catalog and the Notebook directory together with TermSpace closed. Preserve owner-only mode `0700` for application directories and `0600` for data files. A successful replacement keeps the previous valid JSON as a sibling `.previous` file. To recover from a failed or interrupted write, exit TermSpace, keep a private copy of the affected file for recovery, and restore the matching `.previous` file to the original name with mode `0600`. The app rejects invalid store data and leaves it in place. The previous version contains only data that reached disk. Edits made before autosave may be lost on an abrupt termination.

## Limits and operating choices

- Default switching uses separate GTK windows so a workspace can remain active with its original PTYs. Layout restoration after quitting starts new terminal sessions. It cannot recover running processes, SSH sessions, or scrollback.
- Notebook files and backups are local plaintext. Possible-credential checks run on save, capture and export and can offer redaction. Use credential references for service documentation. Pattern checks cover common assignments, request headers, keys, and credential-bearing URLs.
- Each note supports up to 128 KiB of Markdown. Each scope allows up to 256 notes and a 2 MiB JSON file. Oversized previews show an initial portion of the note. Editing and export use the full saved content.
- Use private backup locations and keep exports out of source control when they contain local details. See [Security](../SECURITY.md) and [testing](TESTING.md).

## Implementation inventory

| Area | Files |
| --- | --- |
| New workspace navigation | `termspace/workspace_view.py` |
| New Notebook storage, UI, and templates | `termspace/notebook.py`, `termspace/notebook_view.py`, `termspace/note_templates.py`, `termspace/note_sections.py`, `termspace/note_template_view.py` |
| Updated application, layout, persistence and terminal integration | `termspace/application.py`, `termspace/window.py`, `termspace/layout.py`, `termspace/model.py`, `termspace/store.py`, `termspace/assist_view.py` |
| Updated native UI helpers and styling | `termspace/dialogs.py`, `termspace/preferences.py`, `termspace/style.css` |
| Validation and documentation | New `tests/test_notebook.py` and this guide. Updated `tests/test_gtk.py`, `README.md`, `SECURITY.md`, `docs/ARCHITECTURE.md`, and `docs/TESTING.md`. |

The upgrade uses the existing GTK, PyGObject, VTE, Bash bridge, and Python standard library. The Debian package uses the existing dependency list. Workspace IDs and optional metadata extend the existing catalog. There is no destructive migration or eager rewrite. Notebook data uses a separate, versioned file per scope.

A future in-window live switcher would require retaining multiple independent tab trees and their PTYs under one window without changing pane ownership. Window-based switching provides live continuity with the current architecture. Additional release checks include full-system package upgrade and removal, accessibility traversal, input methods, and longer-duration storage and terminal responsiveness tests.
