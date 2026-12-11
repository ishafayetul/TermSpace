"""Local template management. Definitions contain headings and block types only."""

from . import model, note_templates as templates, notebook
from .dialogs import ask, choose_file, prompt
from .layout import menu
from .native import Gtk
from .note_sections import fields_dialog
from .preferences import margins, select
from .store import export_file, import_file


class TemplateManager:
    def __init__(self, panel):
        self.panel = panel
        self.parent = panel.window
        self.store = panel.app.templates

    def edit(self, name="", fields=(), *, ident="", expected=None):
        def edit_sections(new_name):
            def save(entries):
                document = templates.document(model.label(new_name), entries)
                self.store.save(document, ident=ident, expected=expected)
                self.panel.status.set_text("Template saved")
            fields_dialog(self.parent, "Template sections", fields, save, template=True)
        prompt(self.parent, "Template name", name, edit_sections)

    def from_note(self):
        text = self.panel.buffer.get_text(*self.panel.buffer.get_bounds(), False)
        try:
            notebook.valid_text(text)
            _, parts = templates.sections(text)
            fields = []
            for heading, content in parts[:40]:
                heading = model.label(heading[2:].strip())
                content = content.strip()
                if content in templates.TASK_STATUSES:
                    kind = "task-status"
                elif content in templates.ISSUE_STATUSES:
                    kind = "issue-status"
                else:
                    kind = next((key for key, snippet in templates.FIELD_TYPES.items()
                                 if snippet and content == snippet.strip()), "text")
                fields.append((heading, kind))
        except model.Invalid as exc:
            self.panel.status.set_text(str(exc))
            return
        self.edit((self.panel.title.get_text() + " template")[:80], fields)

    def choose(self, action):
        items = self.panel.run(self.store.load)
        if items is None:
            return
        entries = sorted(items.items(), key=lambda item: item[1]["name"].casefold())
        select(self.parent, action + " template", [value["name"] for _, value in entries], action,
               lambda index: self.perform(action, *entries[index]))

    def perform(self, action, ident, document):
        name, fields = templates.validate_template(document)
        if action == "Edit":
            self.edit(name, fields, ident=ident, expected=document)
        elif action == "Duplicate":
            self.edit((name + " copy")[:80], fields)
        elif action == "Delete":
            ask(self.parent, "Delete template?", f"Remove the custom template {name}?",
                [(Gtk.ResponseType.CANCEL, "Cancel"), (1, "Delete")],
                lambda result, _: self.panel.run(lambda: self.store.save(None, ident=ident, expected=document))
                if result == 1 else None)
        elif action == "Export":
            choose_file(self.parent, save=True, name="termspace-template.json", kind="template",
                        callback=lambda path: self.panel.run(lambda: export_file(
                            path, document, notebook.TEMPLATE_BYTES, strict=True)))

    def import_template(self):
        def load(path):
            name, fields = templates.validate_template(import_file(path, notebook.TEMPLATE_BYTES, strict=True))
            self.edit(name, fields)
        choose_file(self.parent, save=False, name="", kind="template",
                    callback=lambda path: self.panel.run(lambda: load(path)))

    def present(self):
        dialog = Gtk.Dialog(title="Custom note templates", transient_for=self.parent, modal=True,
                            destroy_with_parent=True)
        box = margins(dialog.get_content_area(), 16)
        actions = [("Create template…", self.edit), ("Import template…", self.import_template)]
        actions.extend((action + " template…", lambda action=action: self.choose(action))
                       for action in ("Edit", "Duplicate", "Export", "Delete"))
        for label, action in actions:
            widget = Gtk.Button(label=label)
            widget.connect("clicked", lambda _, action=action: (dialog.destroy(), action()))
            box.append(widget)
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        dialog.connect("response", lambda *_: dialog.destroy())
        dialog.present()
