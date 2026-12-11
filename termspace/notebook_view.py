"""A compact GTK Notebook view with autosave and explicit local exports."""

import re
from datetime import datetime
from itertools import islice

from . import model, note_templates as templates, notebook
from .dialogs import ask, choose_file, message, prompt
from .layout import V, button, menu
from .native import Gdk, Gtk, GLib, Pango
from .note_template_view import TemplateManager
from .preferences import margins, select
from .workspace_view import SidePanel


class NotebookPanel:
    def __init__(self, window, header):
        self.window, self.app = window, window.app
        self.store = self.app.notes
        self.scope = window.workspace_id or notebook.GLOBAL
        self.notes = {}
        self.ident = ""
        self.revision = ""
        self.loaded = False
        self.dirty = False
        self.saving_dialog = False
        self.timer = self.preview_timer = 0
        self.templates = TemplateManager(self)

        box = margins(Gtk.Box(orientation=V, spacing=7, css_classes=["workspace-side-panel"]), 8)
        box.set_size_request(155, -1)
        tools = Gtk.Box(spacing=4)
        self.scope_button = Gtk.MenuButton(label="Notebook", always_show_arrow=True, hexpand=True,
                                           css_classes=["flat"], can_shrink=True)
        tools.append(self.scope_button)
        tools.append(button("list-add-symbolic", "New note", self.new_note))
        tools.append(button("window-close-symbolic", "Hide Notebook", self.toggle))
        box.append(tools)
        self.stack = Gtk.Stack(vhomogeneous=False, hhomogeneous=False, vexpand=True)
        box.append(self.stack)
        self.build_list()
        self.build_editor()

        self.status = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["dim-label"])
        self.status.connect("notify::label", lambda label, _: label.set_tooltip_text(label.get_text() or None))
        box.append(self.status)
        self.panel = SidePanel(window, box, "notebook_sidebar", right=True)
        self.container = self.panel.container
        header.pack_end(button("accessories-text-editor-symbolic", "Toggle Notebook", self.toggle))
        self.update_scope_menu()

    def build_list(self):
        view = Gtk.Box(orientation=V, spacing=6)
        self.search = Gtk.SearchEntry(placeholder_text="Find notes")
        self.search.connect("search-changed", lambda *_: self.refresh_list())
        self.search.connect("activate", lambda *_: self.open_row(self.list.get_selected_row()))
        view.append(self.search)
        self.sort = Gtk.DropDown.new_from_strings(notebook.SORTS)
        self.sort.set_selected(2)
        self.sort.connect("notify::selected", lambda *_: self.refresh_list())
        self.sort.update_property([Gtk.AccessibleProperty.LABEL], ["Sort notes"])
        view.append(self.sort)
        self.list = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.list.connect("row-activated", lambda _, row: self.open_row(row))
        view.append(Gtk.ScrolledWindow(child=self.list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.append(button("view-refresh-symbolic", "Reload Notebook", self.reload))
        self.stack.add_named(view, "list")

    def build_editor(self):
        self.editor = Gtk.Box(orientation=V, spacing=6)
        toolbar = Gtk.Box(spacing=2)
        toolbar.append(button("go-previous-symbolic", "Back to notes", self.back))
        toolbar.append(button("document-save-symbolic", "Save note", self.save_now))
        toolbar.append(button("document-preview-symbolic", "Toggle Markdown preview", self.show_preview))
        self.actions = Gtk.MenuButton(icon_name="view-more-symbolic", css_classes=["flat"],
                                      tooltip_text="Note actions")
        self.actions.update_property([Gtk.AccessibleProperty.LABEL], ["Note actions"])
        toolbar.append(self.actions)
        self.editor.append(toolbar)
        self.title = Gtk.Entry(placeholder_text="Title", max_length=80)
        self.tags = Gtk.Entry(placeholder_text="Tags separated by commas", max_length=640)
        for field in (self.title, self.tags):
            field.connect("changed", self.changed)
            self.editor.append(field)

        self.content = Gtk.Stack(vexpand=True)
        self.view = Gtk.TextView(monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                 top_margin=6, bottom_margin=6, left_margin=7, right_margin=7)
        self.view.update_property([Gtk.AccessibleProperty.LABEL], ["Markdown editor"])
        self.buffer = self.view.get_buffer()
        self.buffer.set_enable_undo(True)
        self.buffer.connect("changed", self.changed)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.slash_command)
        self.view.add_controller(keys)
        self.content.add_named(Gtk.ScrolledWindow(child=self.view, vexpand=True), "edit")
        self.preview = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, editable=False, cursor_visible=False,
                                    top_margin=6, bottom_margin=6, left_margin=7, right_margin=7)
        self.preview.update_property([Gtk.AccessibleProperty.LABEL], ["Markdown preview"])
        self.preview.get_buffer().create_tag("heading", weight=Pango.Weight.BOLD, scale=1.15)
        self.preview.get_buffer().create_tag("code", family="monospace")
        self.preview.get_buffer().create_tag("quote", style=Pango.Style.ITALIC)
        self.content.add_named(Gtk.ScrolledWindow(child=self.preview, vexpand=True), "preview")
        self.editor.append(self.content)
        self.stack.add_named(self.editor, "editor")
        self.stack.set_visible_child_name("list")

    def update_scope_menu(self):
        saved = self.app.workspace_name(self.window.workspace_id)
        active = self.app.workspace_name(self.scope)
        retained = self.app.catalog.get("retained_notebooks", {})
        label = "Global Notebook" if self.scope == notebook.GLOBAL else (
            active or retained.get(self.scope, "Retained Notebook"))
        signature = (label, saved, active, retained)
        if getattr(self, "scope_signature", None) == signature:
            return
        self.scope_signature = signature
        self.scope_button.set_label(label)
        items = [("Global Notebook", lambda: self.change_scope(notebook.GLOBAL))]
        if saved:
            items.append((saved, lambda: self.change_scope(self.window.workspace_id)))
        if active and active != saved:
            items.append((active, lambda: self.change_scope(self.scope)))
        if retained:
            items.append(("Open retained Notebook…", self.open_retained))
        if active:
            items.append(("Apply Notebook preset…", self.preset))
            items.append(("Project resume overview…", lambda: self.overview(self.scope)))
        items.append(("Manage custom templates…", self.templates.present))
        self.scope_button.set_menu_model(menu(self.scope_button, "scope", items))

    def associate(self, ident):
        self.scope = ident or notebook.GLOBAL
        self.loaded = False
        self.ident = ""
        self.stack.set_visible_child_name("list")
        self.update_scope_menu()
        if self.panel.widget.get_visible():
            self.reload()

    def change_scope(self, scope):
        if scope != self.scope and self.flush():
            self.associate("" if scope == notebook.GLOBAL else scope)

    def open_scope(self, scope):
        if self.flush():
            self.change_scope(scope)
            self.set_visible(True)

    def open_retained(self):
        items = sorted(self.app.catalog.get("retained_notebooks", {}).items(), key=lambda item: item[1].casefold())
        select(self.window, "Retained Notebooks", [name for _, name in items], "Open",
               lambda index: self.open_scope(items[index][0]))

    def toggle(self):
        self.set_visible(not self.panel.widget.get_visible())

    def set_visible(self, value):
        if not value and not self.flush():
            return False
        self.panel.toggle(value)
        if value:
            if not self.loaded:
                self.reload()
            if self.ident and self.stack.get_visible_child_name() == "editor":
                self.view.grab_focus()
            else:
                self.search.grab_focus()
        elif tab := self.window.current():
            tab.focus()
        return True

    def reload(self):
        if not self.flush():
            return
        try:
            self.notes = self.store.load(self.scope)
        except (model.Invalid, OSError) as exc:
            self.status.set_text(self.app.error_text(exc))
            self.loaded = False
            self.notes = {}
        else:
            self.loaded = True
            self.status.set_text("")
        self.refresh_list()

    def refresh_list(self):
        while row := self.list.get_first_child():
            self.list.remove(row)
        results = notebook.matching_notes(self.notes, self.search.get_text(), notebook.SORTS[self.sort.get_selected()])
        for ident, note in results:
            row = Gtk.ListBoxRow()
            row.note = ident
            label = ("★  " if note["pinned"] else "") + note["title"]
            row.set_child(Gtk.Label(label=label, xalign=0, ellipsize=Pango.EllipsizeMode.END,
                                    margin_start=6, margin_end=6))
            row.set_tooltip_text(" · ".join([note["title"], *note["tags"]]))
            self.list.append(row)
        if results:
            self.list.select_row(self.list.get_first_child())
        else:
            self.list.append(Gtk.Label(label="No matching notes" if self.search.get_text() else "No notes yet",
                                       margin_top=8))

    def back(self):
        if self.flush():
            self.stack.set_visible_child_name("list")
            self.ident = ""
            self.reload()
            self.search.grab_focus()

    def open_row(self, row):
        if (ident := getattr(row, "note", "")) and self.flush():
            self.open_note(ident)

    def open_note(self, ident):
        note = self.notes[ident]
        self.ident = ""
        self.title.set_text(note["title"])
        self.tags.set_text(", ".join(note["tags"]))
        self.buffer.begin_irreversible_action()
        self.buffer.set_text(note["body"])
        self.buffer.end_irreversible_action()
        self.ident, self.revision = ident, note["revision"]
        self.dirty = False
        self.status.set_text("")
        self.refresh_actions()
        self.content.set_visible_child_name("edit")
        self.stack.set_visible_child_name("editor")
        self.view.grab_focus()

    def new_note(self):
        self.set_visible(True)
        if not self.flush():
            return
        choices = self.template_choices()
        names = list(choices)

        def create(index):
            template = names[index]
            prompt(self.window, "New " + template.lower(), "", lambda title: self.create(
                title, templates.body(choices[template])))
        select(self.window, "Choose note template", names, "Continue", create)

    def template_choices(self):
        custom = self.run(self.app.templates.load) or {}
        return templates.BUILTINS | dict(templates.validate_template(value) for value in custom.values())

    def preset(self):
        if not self.flush():
            return
        names = list(templates.PRESETS)

        def apply(index):
            def save():
                entries = [(title, templates.body(templates.BUILTINS[template]), {})
                           for title, template in templates.PRESETS[names[index]]]
                if entries:
                    self.store.create(self.scope, entries, skip_existing_titles=True)
                self.back()
            self.run(save)
        select(self.window, "Notebook preset", names, "Add starter notes", apply)

    def create(self, title, body="", *, fields=None):
        if not self.flush():
            return
        def save(values):
            clean = model.label(values["title"])
            items = self.store.create(self.scope, [(clean, values["body"], fields or {})])
            self.notes.update(items)
            self.loaded = True
            self.open_note(next(iter(items)))
        self.run(lambda: self.review({"title": title, "body": body}, save))

    def changed(self, *_):
        if not self.ident:
            return
        self.dirty = True
        self.status.set_text("Unsaved changes")
        self.cancel_timer("timer")
        self.timer = GLib.timeout_add(650, self.autosave)
        if self.content.get_visible_child_name() == "preview":
            self.cancel_timer("preview_timer")
            self.preview_timer = GLib.timeout_add(200, self.render_preview)

    def cancel_timer(self, key):
        if token := getattr(self, key):
            GLib.source_remove(token)
            setattr(self, key, 0)

    def close(self):
        self.cancel_timer("timer")
        self.cancel_timer("preview_timer")
        self.panel.close()

    def autosave(self):
        self.timer = 0
        self.flush()
        return GLib.SOURCE_REMOVE

    def fields(self):
        tags = list(dict.fromkeys(model.label(tag) for tag in self.tags.get_text().split(",") if tag.strip()))
        return {"title": model.label(self.title.get_text()), "tags": tags,
                "body": notebook.valid_text(self.buffer.get_text(*self.buffer.get_bounds(), False))}

    @staticmethod
    def sensitive(fields):
        return notebook.sensitive("\n".join([fields["title"], fields["body"], *fields.get("tags", [])]))

    def flush(self):
        if not self.dirty:
            return True
        self.cancel_timer("timer")
        try:
            fields = self.fields()
            if self.sensitive(fields):
                self.status.set_text("Possible credentials. Use Save to review.")
                return False
            return self.save(fields)
        except (OSError, model.Invalid) as exc:
            self.status.set_text("Save failed. " + self.app.error_text(exc))
            return False

    def save(self, fields):
        note = self.store.save(self.scope, self.ident, self.revision, fields)
        self.notes[self.ident] = note
        self.revision = note["revision"]
        self.dirty = False
        self.status.set_text("Saved locally")
        return True

    def save_now(self):
        if not self.dirty:
            return
        self.cancel_timer("timer")
        self.run(lambda: self.review(self.fields(), self.save_reviewed))

    def save_reviewed(self, fields):
        self.save(fields)
        if fields != self.fields():
            self.open_note(self.ident)

    def run(self, callback):
        try:
            return callback()
        except (OSError, model.Invalid) as exc:
            self.status.set_text(self.app.error_text(exc))
            return None

    def review(self, fields, proceed, verb="Save"):
        notebook.valid_text(fields["body"])
        matches = self.sensitive(fields)
        if not matches:
            return self.run(lambda: proceed(fields))
        if self.saving_dialog:
            return None
        self.saving_dialog = True

        def answer(response, _):
            self.saving_dialog = False
            if response in (1, 2):
                if response == 2:
                    fields["title"] = notebook.redact(fields["title"])[:80]
                    fields["body"] = notebook.redact(fields["body"])
                    if "tags" in fields:
                        fields["tags"] = [notebook.redact(tag)[:80] for tag in fields["tags"]]
                self.run(lambda: proceed(fields))

        ask(self.window, "Possible credentials", "Detected " + ", ".join(matches) +
            ". Use a credential reference where possible.", [(Gtk.ResponseType.CANCEL, "Cancel"),
             (2, f"Redact and {verb.lower()}"), (1, f"{verb} as entered")], answer)
        return None

    def show_preview(self):
        if not self.ident:
            return
        if self.content.get_visible_child_name() == "preview":
            self.content.set_visible_child_name("edit")
            self.view.grab_focus()
        else:
            self.render_preview()
            self.content.set_visible_child_name("preview")
            self.preview.grab_focus()

    def render_preview(self):
        self.preview_timer = 0
        text = self.buffer.get_text(*self.buffer.get_bounds(), False)
        target = self.preview.get_buffer()
        target.set_text("")
        try:
            notebook.valid_text(text)
        except model.Invalid as exc:
            target.set_text(str(exc))
            return GLib.SOURCE_REMOVE
        lines = list(islice(notebook.preview_lines(text[:32_768]), 2001))
        truncated = len(text) > 32_768 or len(lines) > 2000
        content = "\n".join(line for line, _ in lines[:2000])
        if truncated:
            content += "\n\n… Preview limited to the first part of this note."
        target.set_text(content)
        offset = 0
        for line, style in lines[:2000]:
            end = offset + len(line) + 1
            if style:
                target.apply_tag_by_name(style, target.get_iter_at_offset(offset), target.get_iter_at_offset(end))
            offset = end
        return GLib.SOURCE_REMOVE

    def refresh_actions(self):
        pinned = self.notes[self.ident]["pinned"]
        other = notebook.GLOBAL if self.scope != notebook.GLOBAL else self.window.workspace_id
        items = [
            ("Undo", self.buffer.undo),
            ("Redo", self.buffer.redo),
            ("Edit sections…", self.edit_sections),
            ("Insert Markdown block…", self.insert_snippet),
            ("Command block actions…", self.command_actions),
            ("Toggle checklist item", self.toggle_check),
            ("Set status…", self.set_status),
            ("Create template from note…", self.templates.from_note),
            ("Unpin" if pinned else "Pin", lambda: self.pin(not pinned)),
            ("Duplicate…", self.duplicate),
            ("Export Markdown…", lambda: self.export(True)),
            ("Export plain text…", lambda: self.export(False)),
            ("Delete…", self.delete),
            ("Discard unsaved changes…", self.discard),
        ]
        if other:
            name = "Global Notebook" if other == notebook.GLOBAL else self.app.workspace_name(other)
            if name:
                items.extend([(f"Copy to {name}…", lambda: self.transfer(other, move=False)),
                              (f"Move to {name}…", lambda: self.transfer(other, move=True))])
        self.actions.set_menu_model(menu(self.actions, "note", items))

    def pin(self, pin):
        if self.flush():
            def update():
                self.save({"pinned": pin})
                self.refresh_actions()
            self.run(update)

    def replace_body(self, body):
        self.buffer.begin_user_action()
        self.buffer.delete(*self.buffer.get_bounds())
        self.buffer.insert(self.buffer.get_start_iter(), body)
        self.buffer.end_user_action()

    def insert_snippet(self):
        names = list(templates.SNIPPETS)
        select(self.window, "Insert Markdown block", [name.capitalize() for name in names], "Insert",
               lambda index: self.buffer.insert_at_cursor(templates.SNIPPETS[names[index]]))

    def slash_command(self, _controller, key, _code, modifiers):
        if key not in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) or modifiers & Gtk.accelerator_get_default_mod_mask():
            return False
        cursor = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        if not cursor.ends_line() or self.buffer.get_has_selection():
            return False
        start = cursor.copy()
        start.set_line_offset(0)
        line = self.buffer.get_text(start, cursor, False)
        if not line.startswith("/") or line[1:] and line[1:] not in templates.SNIPPETS:
            return False
        offset, ident = start.get_offset(), self.ident
        snippet = line[1:]

        def insert(name):
            first = self.buffer.get_iter_at_offset(offset)
            last = first.copy()
            last.forward_chars(len(line))
            if self.ident != ident or self.buffer.get_text(first, last, False) != line:
                return
            self.buffer.begin_user_action()
            self.buffer.delete(first, last)
            self.buffer.insert(first, templates.SNIPPETS[name])
            self.buffer.end_user_action()
        if snippet:
            insert(snippet)
        else:
            names = list(templates.SNIPPETS)
            select(self.window, "Insert Markdown block", names, "Insert", lambda index: insert(names[index]))
        return True

    def overview(self, scope):
        if scope == self.scope and not self.flush():
            return
        name = self.app.workspace_name(scope)
        data = self.app.catalog["workspaces"].get(name)
        if not data:
            return
        summary = self.run(lambda: notebook.resume_summary(self.store.load(scope)))
        if summary is None:
            message(self.window, "Notebook unavailable", self.status.get_text())
            return
        lines = [f"Last opened: {self.format_date(data.get('last_opened', 0) * 1000)}",
                 f"Last note edit: {self.format_date(summary['modified'])}",
                 f"Recorded tasks completed: {summary['complete']} of {summary['tasks']}"]
        for key, label in (("recent", "Recent notes"), ("pinned", "Pinned notes"), ("blocked", "Blocked tasks"),
                           ("issues", "Unresolved troubleshooting"), ("progress", "Latest recorded progress"),
                           ("next_actions", "Next actions")):
            if summary[key]:
                lines.append("\n" + label + "\n" + "\n".join("• " + value for value in summary[key]))
        ask(self.window, name, "Project progress recorded in the Notebook.",
            [(Gtk.ResponseType.CLOSE, "Close")], lambda *_: None,
            text="\n".join(lines), monospace=True)

    @staticmethod
    def format_date(ms):
        if not ms:
            return "—"
        try:
            return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M")
        except (ValueError, OverflowError, OSError):
            return "—"

    def capture(self, selection, mode):
        if not self.set_visible(True) or not self.flush():
            return
        try:
            text = notebook.capture_text(selection)
            model.require(bool(text.strip()), "Select terminal text to capture.")
        except model.Invalid as exc:
            self.status.set_text(str(exc))
            return
        if mode in ("Command", "Terminal output", "Troubleshooting"):
            self.capture_as(text, mode, "new")
            return
        kinds = ["Plain text", "Command", "Terminal output", "Troubleshooting", "JSON",
                 "File reference", "Code", "Checklist"]
        proposed = notebook.suggest(text)
        kinds.remove(proposed)
        kinds.insert(0, proposed)
        select(self.window, "Format terminal selection", kinds, "Continue",
               lambda index: self.capture_as(text, kinds[index], mode))

    def capture_as(self, text, kind, mode):
        if kind == "Troubleshooting":
            preface, parts = templates.sections(templates.body(templates.BUILTINS[kind]))
            body = preface + "".join(heading + "\n" + (
                "\n" + notebook.fenced(text, "text") + "\n" if heading == "## Error message" else value)
                for heading, value in parts)
        else:
            body = notebook.format_capture(text, kind)

        def append(ident):
            if ident != self.ident:
                self.open_note(ident)
            self.buffer.insert(self.buffer.get_end_iter(), "\n\n" + body)
        if mode == "current" and self.ident:
            append(self.ident)
        elif mode == "another" and self.notes:
            targets = notebook.matching_notes(self.notes)
            select(self.window, "Append selection to note", [note["title"] for _, note in targets], "Append",
                   lambda index: append(targets[index][0]))
        else:
            prompt(self.window, "Create note from selection", kind if kind != "Plain text" else "",
                   lambda title: self.create(title, body))

    def command_actions(self):
        text = self.buffer.get_text(*self.buffer.get_bounds(), False)
        cursor = self.buffer.get_iter_at_mark(self.buffer.get_insert()).get_offset()
        command = notebook.command_at(text, cursor)
        if not command:
            self.status.set_text("Place the cursor in a shell code block.")
            return
        tab = self.window.current()
        pane = tab.active if tab else None
        bridge = pane.session.assistance if pane else None
        serial = bridge.sequence if bridge else 0
        options = [(Gtk.ResponseType.CANCEL, "Cancel"), (2, "Copy command")]
        if bridge and not notebook.sensitive(command) and bridge.notebook_can_insert(command):
            options.append((1, "Insert without running"))

        def answer(response, _):
            if response == 2:
                self.window.get_clipboard().set(command)
            elif response == 1:
                def insert():
                    if (not self.window.closed and self.window.current() is tab and tab.active is pane
                            and bridge.sequence == serial and bridge.notebook_insert(command)):
                        self.status.set_text("Review the command in the terminal before pressing Enter.")
                    else:
                        self.status.set_text("The shell prompt changed. Use Copy command.")
                    return GLib.SOURCE_REMOVE
                self.window.present()
                tab.focus(pane)
                GLib.timeout_add(60, insert)
        ask(self.window, "Reuse saved command",
            "Insertion is available at an empty, verified Bash prompt.",
            options, answer, text=command, monospace=True)

    def toggle_check(self):
        line = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        line.set_line_offset(0)
        end = line.copy()
        if not end.ends_line():
            end.forward_to_line_end()
        text = self.buffer.get_text(line, end, False)
        if match := re.match(r"^[ \t]*[-+*] \[([ xX])\]", text):
            line.forward_chars(match.start(1))
            end = line.copy()
            end.forward_char()
            self.buffer.begin_user_action()
            self.buffer.delete(line, end)
            self.buffer.insert(line, "x" if match[1] == " " else " ")
            self.buffer.end_user_action()

    def set_status(self):
        prefix, parts = templates.sections(self.buffer.get_text(*self.buffer.get_bounds(), False))
        current = next((content.strip() for name, content in parts if name[2:].strip() == "Status"), "")
        choices = (templates.ISSUE_STATUSES if current in templates.ISSUE_STATUSES else
                   templates.TASK_STATUSES if current in templates.TASK_STATUSES else
                   templates.TASK_STATUSES + templates.ISSUE_STATUSES)

        def update(index):
            for i, (name, content) in enumerate(parts):
                if name[2:].strip() == "Status":
                    if content.strip() == current and ("\n" not in current):
                        parts[i] = (name, "\n" + choices[index] + "\n\n")
                        break
            else:
                parts.append(("## Status", "\n" + choices[index] + "\n"))
            self.replace_body(prefix + "".join(heading + "\n" + value for heading, value in parts))
        select(self.window, "Note status", list(choices), "Set status", update)

    def edit_sections(self):
        from .note_sections import edit_sections
        text = self.buffer.get_text(*self.buffer.get_bounds(), False)
        edit_sections(self.window, text, self.replace_body)

    def duplicate(self):
        def save(fields):
            items = self.store.create(self.scope, [(model.label(fields["title"]), fields["body"],
                                                     {"tags": fields["tags"]})])
            self.notes.update(items)
            self.search.set_text("")
            self.open_note(next(iter(items)))
        fields = self.run(self.fields)
        if fields:
            # A copy can recover the editor buffer after a conflicting write.
            prompt(self.window, "Duplicate note", (fields["title"] + " copy")[:80],
                   lambda title: self.run(lambda: self.review(fields | {"title": title}, save)))

    def discard(self):
        if not self.dirty:
            return

        def restore():
            self.notes = self.store.load(self.scope)
            self.cancel_timer("timer")
            self.dirty = False
            if self.ident in self.notes:
                self.open_note(self.ident)
            else:
                self.back()
        ask(self.window, "Discard unsaved changes?", "Reload the latest saved version of this note.",
            [(Gtk.ResponseType.CANCEL, "Cancel"), (1, "Discard")],
            lambda response, _: self.run(restore) if response == 1 else None)

    def transfer(self, scope, *, move):
        def copy(fields):
            ident = self.ident
            items = self.store.create(scope, [(fields["title"], fields["body"],
                                              {"tags": fields["tags"], "pinned": self.notes[ident]["pinned"]})])
            if move:
                try:
                    self.store.delete(self.scope, ident, self.revision)
                except (OSError, model.Invalid):
                    raise model.Invalid("Copied to the destination. The original could not be removed.")
            self.associate("" if scope == notebook.GLOBAL else scope)
            self.notes.update(items)
            self.open_note(next(iter(items)))

        def review():
            if self.flush():
                self.review(self.fields(), copy, "Move" if move else "Copy")
        if move:
            ask(self.window, "Move note?", "The note will be copied to the destination and removed here.",
                [(Gtk.ResponseType.CANCEL, "Cancel"), (1, "Move")],
                lambda response, _: self.run(review) if response == 1 else None)
        else:
            self.run(review)

    def export(self, markdown):
        extension = "md" if markdown else "txt"
        format_note = notebook.markdown if markdown else notebook.plain_text

        def choose(fields):
            choose_file(self.window, save=True, name="termspace-note." + extension,
                        callback=lambda path: self.run(lambda: notebook.export_text(path, format_note(fields))),
                        kind="note", extension=extension)
        self.run(lambda: self.review(self.fields(), choose, "Export"))

    def delete(self):
        def remove():
            self.store.delete(self.scope, self.ident, self.revision)
            self.dirty = False
            self.back()
        ask(self.window, "Delete note?", "This removes the note and any edits currently in the editor.",
            [(Gtk.ResponseType.CANCEL, "Cancel"), (1, "Delete")],
            lambda response, _: self.run(remove) if response == 1 else None)
