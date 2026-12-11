"""Native section editor for Markdown notes and declarative templates."""

from . import model, note_templates as templates, notebook
from .dialogs import message
from .layout import V, button
from .native import Gtk
from .preferences import margins


def edit_sections(parent, text, apply):
    prefix, original = templates.sections(text)
    if len(original) > 40:
        message(parent, "Too many sections", "Use the Markdown editor for notes with more than 40 sections.")
        return
    rows = [(heading[2:].strip(), content) for heading, content in original]

    def save(edited):
        if edited == rows:
            return
        result = prefix
        for name, content in edited:
            if result and not result.endswith("\n"):
                result += "\n"
            result += "## " + name + "\n" + content
        notebook.valid_text(result)
        apply(result)
    fields_dialog(parent, "Edit Markdown sections", rows, save)


def fields_dialog(parent, title, rows, save, *, template=False):
    dialog = Gtk.Dialog(title=title, transient_for=parent, modal=True, destroy_with_parent=True,
                        default_width=540, default_height=550)
    box = margins(dialog.get_content_area(), 12)
    box.set_spacing(8)
    listing = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    box.append(Gtk.ScrolledWindow(child=listing, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
    kinds = list(templates.FIELD_TYPES)

    def move(row, shift):
        index = row.get_index()
        target = index + shift
        if listing.get_row_at_index(target):
            listing.remove(row)
            listing.insert(row, target)
            row.grab_focus()

    def add(name="", content=""):
        if listing.get_row_at_index(39):
            return
        row = Gtk.ListBoxRow()
        group = margins(Gtk.Box(orientation=V, spacing=4), 4)
        tools = Gtk.Box(spacing=4)
        row.heading = Gtk.Entry(text=name, placeholder_text="Section name", max_length=80, hexpand=True)
        tools.append(row.heading)
        for icon, label, action in (
            ("go-up-symbolic", "Move section up", lambda: move(row, -1)),
            ("go-down-symbolic", "Move section down", lambda: move(row, 1)),
            ("list-remove-symbolic", "Remove section", lambda: listing.remove(row)),
        ):
            tools.append(button(icon, label, action))
        group.append(tools)
        if template:
            row.content = Gtk.DropDown.new_from_strings(kinds)
            row.content.set_selected(kinds.index(content) if content else 0)
            row.content.update_property([Gtk.AccessibleProperty.LABEL], ["Section type"])
            group.append(row.content)
        else:
            view = Gtk.TextView(monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=4,
                                bottom_margin=4, left_margin=4, right_margin=4)
            view.update_property([Gtk.AccessibleProperty.LABEL], ["Section Markdown"])
            row.content = view.get_buffer()
            row.content.set_text(content)
            group.append(Gtk.ScrolledWindow(min_content_height=70, child=view))
        row.set_child(group)
        listing.append(row)

    for heading, content in rows:
        add(heading, content)
    box.append(button("list-add-symbolic", "Add section", add))
    dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
    dialog.add_button("Apply", 1)

    def response(_, result):
        if result == 1:
            try:
                values = []
                row = listing.get_first_child()
                while row:
                    heading = model.label(row.heading.get_text())
                    content = (kinds[row.content.get_selected()] if template else
                               row.content.get_text(*row.content.get_bounds(), False))
                    values.append((heading, content))
                    row = row.get_next_sibling()
                save(values)
            except (model.Invalid, OSError) as exc:
                message(dialog, "Could not apply sections", str(exc) if isinstance(exc, model.Invalid)
                        else "Check local storage access and try again.")
                return
        dialog.destroy()
    dialog.connect("response", response)
    dialog.present()
