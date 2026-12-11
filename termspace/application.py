"""GTK lifecycle and transactions for local workspaces and profiles."""

import json
import os
import platform
from pathlib import Path
from string import Template
from time import time
from uuid import uuid4

import gi

from . import APP_ID, VERSION, appearance, model, themes
from .dialogs import ask, choose_file, message, prompt
from .layout import panes
from .native import Gdk, Gio, GLib, Gtk, Vte
from .assist_view import keymap as assistance_keys
from . import notebook
from .preferences import accelerator_map, preferences, select
from .store import Store, catalog, export_file, import_file, xdg
from .window import Window


class Application(Gtk.Application):
    def __init__(self, parse, *, config: Store | None = None, state: Store | None = None,
                 non_unique: bool = False):
        flags = Gio.ApplicationFlags.HANDLES_COMMAND_LINE
        if non_unique:
            flags |= Gio.ApplicationFlags.NON_UNIQUE
        super().__init__(application_id=APP_ID, flags=flags)
        self.parse = parse
        self.config = config or Store(backup=True)
        self.state = state or Store(xdg("XDG_STATE_HOME", Path.home() / ".local/state") / "termspace",
                                    "layout.json")
        self.notes = notebook.NotebookStore(self.state.root / "notebooks")
        self.templates = notebook.TemplateStore(self.notes.root)
        self.catalog = catalog({"schema_version": 1})
        self.settings = self.catalog["settings"]
        self.keys = accelerator_map(self.settings["shortcuts"])
        self.startup_error = ""
        self.started = False

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        self.styles = Gtk.CssProvider()
        self.stylesheet = Template(Path(__file__).with_name("style.css").read_text())
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self.styles,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        gtk = Gtk.Settings.get_default()
        schemas = Gio.SettingsSchemaSource.get_default()
        schema = schemas.lookup("org.gnome.desktop.interface", True) if schemas else None
        self.desktop = Gio.Settings.new_full(schema, None, None) if schema and schema.has_key("color-scheme") else None
        if self.desktop:
            self.desktop.connect("changed::color-scheme", lambda *_: self.apply_theme())
        gtk.connect("notify::gtk-theme-name", lambda *_: self.apply_theme())
        try:
            self.load_catalog(catalog(self.config.load()))
        except (OSError, model.Invalid) as exc:
            self.startup_error = self.error_text(exc)
        self.apply_theme()

    def do_activate(self) -> None:
        if windows := self.windows():
            windows[0].present()
        else:
            self.initial_window()

    def do_command_line(self, command_line) -> int:
        try:
            args = self.parse(command_line.get_arguments()[1:])
            if args.version or args.help:
                return 0
            if args.workspace:
                self.load_workspace(args.workspace, None, review=False)
            elif args.working_directory is not None:
                base = os.fsdecode(command_line.get_cwd()) if command_line.get_cwd() else None
                self.build_window(cwd=model.directory(args.working_directory, base))
            elif args.new_window:
                self.build_window()
            else:
                self.activate()
        except (model.Invalid, OSError) as exc:
            command_line.printerr_literal("TermSpace: " + self.error_text(exc) + "\n")
            return 2
        except SystemExit:
            command_line.printerr_literal("TermSpace: invalid launch options. See --help.\n")
            return 2
        return 0

    def windows(self) -> list[Window]:
        return [window for window in self.get_windows() if isinstance(window, Window) and not window.closed]

    def pane_count(self) -> int:
        return sum(1 for window in self.windows() for tab in window.tabs for _ in panes(tab.tree))

    def initial_window(self) -> None:
        if not self.started:
            self.started = True
            try:
                if self.settings["restore_layout"]:
                    data = self.state.load()
                    if "tabs" in data:
                        saved = model.workspace(data, self.settings["limits"])
                        ident = saved.get("id", "")
                        name = self.workspace_name(ident)
                        self.open_layout(saved, workspace_ref=(ident, name) if name else None)
                        return
                if self.settings["default_workspace"]:
                    self.load_workspace(self.settings["default_workspace"], None, review=False)
                    return
            except (OSError, model.Invalid) as exc:
                self.startup_error = self.error_text(exc)
        self.open_window()

    def open_window(self, *, cwd: str = "", blank: bool = False):
        try:
            if cwd:
                cwd = model.directory(cwd)
            return self.build_window(cwd=cwd, blank=blank)
        except (OSError, model.Invalid) as exc:
            self.error(self.windows()[0] if self.windows() else None, "Could not open window", exc)
            return None

    def build_window(self, data=None, commands=None, *, cwd="", blank=False, workspace_ref=None):
        limits = self.settings["limits"]
        model.require(len(self.windows()) < limits["windows"], "Window limit reached.")
        count = sum(1 for tab in data["tabs"] for _ in model.leaves(tab["layout"])) if data else int(not blank)
        model.require(self.pane_count() + count <= limits["panes"], "Pane limit reached.")
        self.started = True
        window = Window(self, data, commands, cwd=cwd, blank=blank, workspace_ref=workspace_ref)
        window.present()
        self.refresh_workspaces()
        self.refresh_styles()
        if (active := window.current()) is not None:
            active.focus()
        if self.startup_error:
            message(window, "Configuration could not be loaded", self.startup_error +
                    " The existing file is preserved. Fix its permissions or move it aside to save new settings.")
            self.startup_error = ""
        return window

    def move_tab(self, tab):
        source = tab.window
        if len(source.tabs) == 1 and not source.flush_notebook():
            return
        target = self.open_window(blank=True)
        if target is None:
            return
        source.hide_search(focus=False)
        tab.context_menu.popdown()
        source.detach_tab(tab)
        target.attach(tab)
        target.notebook.set_current_page(0)
        tab.focus()
        for pane in panes(tab.tree):
            pane.apply_settings()
        if not source.tabs:
            target.associate_workspace(source.workspace_id, source.workspace_name)
            source.dispose_sessions()
            source.destroy()
            self.refresh_styles()
            self.refresh_workspaces()

    def builtin_profiles(self) -> dict:
        named = {name: model.PROFILE | {"shell": executable}
                 for name, executable in model.SHELLS.items() if model.executable(executable)}
        return {model.DEFAULT_PROFILE: model.PROFILE.copy(), **named,
                "Custom Shell": model.PROFILE.copy()}

    def profile_names(self) -> list[str]:
        builtins = self.builtin_profiles()
        return [*builtins, *sorted(self.catalog["profiles"].keys() - builtins.keys())]

    def profile(self, name: str) -> dict:
        builtins = self.builtin_profiles()
        if name in self.catalog["profiles"] and (name not in builtins or name == "Custom Shell"):
            return model.profile(self.catalog["profiles"][name], check_paths=False)
        return builtins.get(name, builtins[model.DEFAULT_PROFILE])

    def resolve_cwd(self, value: str, name: str) -> str:
        for path in (value, self.profile(name)["working_directory"], self.settings["default_directory"],
                     str(Path.home()), "/"):
            if path:
                try:
                    return model.directory(path)
                except model.Invalid:
                    pass
        return "/"

    @staticmethod
    def error_text(exc: Exception) -> str:
        return str(exc) if isinstance(exc, model.Invalid) else (
            "The local file operation failed. Check access, disk space, and whether the destination already exists.")

    def error(self, parent, title: str, exc: Exception) -> None:
        if parent:
            message(parent, title, self.error_text(exc))
        else:
            import sys
            print(f"TermSpace: {self.error_text(exc)}", file=sys.stderr)

    def load_catalog(self, value: dict) -> None:
        settings = model.settings(value["settings"])
        keys = accelerator_map(settings["shortcuts"])
        assistance_keys(settings["assistance"], keys if settings["assistance"]["enabled"] else {})
        self.catalog, self.settings, self.keys = value | {"settings": settings}, settings, keys

    def transaction(self, change) -> None:
        def mutate(raw):
            value = catalog(raw)
            change(value)
            value = catalog(value)
            settings = value["settings"]
            keys = accelerator_map(settings["shortcuts"])
            assistance_keys(settings["assistance"], keys if settings["assistance"]["enabled"] else {})
            if settings["assistance"] == model.ASSISTANCE:
                del settings["assistance"]
            if value["settings"]["background_opacity"] == 100:
                # Omit the default so older releases can still read the catalog.
                del value["settings"]["background_opacity"]
            return value
        self.load_catalog(self.config.update(mutate))
        self.refresh_workspaces()

    def workspace_name(self, ident):
        return next((name for name, data in self.catalog["workspaces"].items()
                     if model.workspace_id(data) == ident), "")

    def workspace_windows(self, name):
        data = self.catalog["workspaces"].get(name)
        if not data:
            return []
        ident = model.workspace_id(data)
        return [window for window in self.windows()
                if window.workspace_id == ident and window.has_live_sessions()]

    def refresh_workspaces(self):
        for window in self.windows():
            if hasattr(window, "workspace_navigation"):
                window.workspace_navigation.refresh()
            if hasattr(window, "notebook_panel"):
                window.notebook_panel.update_scope_menu()

    def activate_workspace(self, name, parent, *, mode="focus"):
        def open_selected():
            active = self.workspace_windows(name)
            if mode == "focus" and active:
                target = parent if parent in active else active[0]
                target.present()
                if tab := target.current():
                    tab.focus()
                self.record_workspace_open(name, target.workspace_id, parent)
                return target
            return self.load_workspace(name, parent, review=True, replace_window=mode == "current")
        return self.workspace_operation(parent, open_selected)

    def record_workspace_open(self, name, ident, parent):
        def change(value):
            data = value["workspaces"].get(name)
            model.require(data is not None and model.workspace_id(data) == ident,
                          "Workspace changed while it was opening.")
            data.update(last_opened=int(time()))
        self.workspace_operation(parent, lambda: self.transaction(change),
                                 title="Could not record recent workspace")

    def workspace_metadata(self, parent, name, **fields):
        def change(value):
            model.require(name in value["workspaces"], "Workspace was not found.")
            value["workspaces"][name].update(fields)
        self.workspace_operation(parent, lambda: self.transaction(change))

    def reorder_workspace(self, parent, source, destination):
        def change(value):
            items = value["workspaces"]
            model.require(source in items and destination in items, "Workspace was not found.")
            first, last = items[source], items[destination]
            group = first.get("group", "")
            pinned = bool(first.get("pinned"))
            model.require(pinned == bool(last.get("pinned")) and (pinned or group == last.get("group", "")),
                          "Reorder within a group or within pinned workspaces.")
            ordered = sorted((entry for entry in items.values()
                              if bool(entry.get("pinned")) == pinned and (pinned or entry.get("group", "") == group)),
                             key=lambda entry: (entry.get("order", 128), entry["name"].casefold()))
            index = ordered.index(last)
            ordered.remove(first)
            ordered.insert(index, first)
            for order, entry in enumerate(ordered):
                entry["order"] = order
        if source != destination:
            self.workspace_operation(parent, lambda: self.transaction(change))

    def available_themes(self):
        return (*themes.NAMES, *sorted(self.catalog.get("themes", {}), key=str.casefold))

    def system_dark(self):
        if self.desktop:
            scheme = self.desktop.get_string("color-scheme")
            if scheme != "default":
                return scheme == "prefer-dark"
        return Gtk.Settings.get_default().get_property("gtk-theme-name").lower().endswith("-dark")

    def theme(self, name):
        if name == themes.SYSTEM:
            name = themes.DEFAULT if self.system_dark() else "Light"
        name = themes.ALIASES.get(name, name)
        return self.catalog.get("themes", {}).get(name) or themes.BUILTINS.get(name)

    def app_theme_name(self):
        config = self.settings
        return config["app_theme"] or {"light": "Light", "system": themes.SYSTEM}.get(
            config["theme"], themes.ALIASES.get(config["scheme"], config["scheme"]))

    def refresh_styles(self):
        theme = self.theme(self.app_theme_name()) or themes.BUILTINS[themes.DEFAULT]
        css = [self.stylesheet.substitute(theme, scope="", root="")]
        for window in self.windows():
            if override := self.theme(window.theme_name):
                scope = "." + window.style_name
                css.append(self.stylesheet.substitute(override, scope=scope, root="window" + scope + " "))
        css.extend(appearance.scrollbar_css(value) for value in
                   (*themes.BUILTINS.values(), *self.catalog.get("themes", {}).values()))
        source = "\n".join(css)
        if getattr(self, "current_css", None) != source:
            self.styles.load_from_string(source)
            self.current_css = source

    def apply_theme(self) -> None:
        theme = self.theme(self.app_theme_name()) or themes.BUILTINS[themes.DEFAULT]
        background = theme["window"]
        # Match GTK's native controls to the theme's background luminance.
        dark = sum(int(background[i:i + 2], 16) * weight
                   for i, weight in ((1, .2126), (3, .7152), (5, .0722))) < 128
        gtk = Gtk.Settings.get_default()
        if gtk.get_property("gtk-application-prefer-dark-theme") != dark:
            gtk.set_property("gtk-application-prefer-dark-theme", dark)
        self.refresh_styles()
        for window in self.windows():
            window.apply_settings()

    def set_theme(self, name, original="", data=None):
        if data is not None:
            model.custom_theme(data)
            model.require(model.label(name) == name and name not in themes.NAMES and name not in themes.ALIASES,
                          "Choose a name distinct from built-in themes.")

        def update(value):
            entries = value["themes"]
            if original:
                model.require(original in entries, "This custom theme was already removed.")
            if data is not None:
                model.require(name not in entries or name == original, "A theme with this name exists.")
                entries[name] = data
            if original and original != name:
                del entries[original]
                if value["settings"]["app_theme"] == original:
                    value["settings"]["app_theme"] = name
                for workspace in value["workspaces"].values():
                    self.replace_theme_refs(workspace, original, name)

        self.transaction(update)
        if original and original != name:
            for window in self.windows():
                if window.theme_name == original:
                    window.theme_name = name
                for tab in window.tabs:
                    for data in (tab.data, *(pane.data for pane in panes(tab.tree))):
                        if data.get("terminal_theme") == original:
                            data["terminal_theme"] = name
        self.apply_theme()

    @staticmethod
    def replace_theme_refs(workspace, original, name):
        if workspace.get("terminal_theme") == original:
            workspace["terminal_theme"] = name
        for tab in workspace["tabs"]:
            for data in (tab, *model.leaves(tab["layout"])):
                if data.get("terminal_theme") == original:
                    data["terminal_theme"] = name

    def preferences(self, parent) -> None:
        preferences(self, parent)

    def save_settings(self, data: dict) -> None:
        self.transaction(lambda value: value.update(settings=data))
        self.apply_theme()

    def save_profile(self, name: str, original: str, data: dict) -> None:
        def change(value):
            profiles = value["profiles"]
            model.require(name not in profiles or name == original, "A profile with this name exists.")
            if original and original != name:
                model.require(original in profiles, "The profile was already removed.")
                profiles.pop(original)
                if value["settings"]["default_profile"] == original:
                    value["settings"]["default_profile"] = name
                for entry in value["workspaces"].values():
                    for tab in entry.get("tabs", []):
                        for pane in model.leaves(tab["layout"]):
                            if pane["profile"] == original:
                                pane["profile"] = name
            profiles[name] = data
        self.transaction(change)

    def delete_profile(self, parent, name):
        try:
            def change(value):
                value["profiles"].pop(name, None)
                if value["settings"]["default_profile"] == name:
                    value["settings"]["default_profile"] = model.DEFAULT_PROFILE
            self.transaction(change)
        except (OSError, model.Invalid) as exc:
            self.error(parent, "Could not delete profile", exc)

    def remember_window(self, window) -> None:
        if not self.settings["restore_layout"] or not window.tabs:
            return
        try:
            snapshot = window.snapshot(window.workspace_name or "Previous layout")
            if window.workspace_id:
                snapshot["id"] = window.workspace_id
            snapshot = model.workspace(snapshot, self.settings["limits"])
            self.state.update(lambda _value: snapshot)
        except (OSError, model.Invalid) as exc:
            self.startup_error = self.error_text(exc)

    def open_layout(self, data: dict, commands: dict | None = None, *, workspace_ref=None):
        return self.build_window(data, commands, workspace_ref=workspace_ref)

    def load_workspace(self, name: str, parent, *, review: bool, replace_window: bool = False):
        if name not in self.catalog["workspaces"]:
            raise model.Invalid("Workspace was not found.")
        workspace = model.workspace(self.catalog["workspaces"][name], self.settings["limits"])
        ident = model.workspace_id(workspace)
        prepared = {}
        details = []
        for tab in workspace["tabs"]:
            for pane in model.leaves(tab["layout"]):
                pane["working_directory"] = self.resolve_cwd(pane["working_directory"], pane["profile"])
                if review:
                    profile = self.profile(pane["profile"])
                    commands = [*profile["startup_commands"], *pane["startup_commands"]]
                    if commands:
                        script = "\n".join(commands)
                        prepared[pane["id"]] = script
                        details.append(f"Tab: {tab['name'] or 'Terminal'}  •  Pane: {pane['name'] or 'Terminal'} "
                                       f"({pane['id']})\n"
                                       f"Directory: {pane['working_directory']}\n"
                                       f"Shell: {profile['shell'] or model.login_shell()}\n"
                                       f"Arguments: {json.dumps(profile['arguments'], ensure_ascii=False)}\n\n{script}")

        def open_selected(approved):
            def open_window():
                try:
                    if parent and parent.closed:
                        return
                    if not replace_window:
                        target = self.open_layout(workspace, prepared if approved else None,
                                                  workspace_ref=(ident, name))
                    else:
                        remaining = self.pane_count() - sum(1 for tab in parent.tabs for _ in panes(tab.tree))
                        incoming = sum(1 for tab in workspace["tabs"] for _ in model.leaves(tab["layout"]))
                        model.require(remaining + incoming <= self.settings["limits"]["panes"], "Pane limit reached.")
                        if not parent.flush_notebook():
                            return
                        parent.hide_search(focus=False)
                        for tab in parent.tabs[:]:
                            parent.detach_tab(tab)
                            tab.close()
                        parent.associate_workspace(ident, self.workspace_name(ident) or name)
                        parent.theme_name = workspace["terminal_theme"]
                        parent.appearance = workspace["appearance"]
                        parent.title_text = workspace["window_title"]
                        parent.set_title(parent.title_text or "TermSpace")
                        parent.set_default_size(workspace["width"], workspace["height"])
                        parent.maximize() if workspace["maximized"] else parent.unmaximize()
                        for tab in workspace["tabs"]:
                            parent.add_tab(tab, commands=prepared if approved else None, focus=False)
                        parent.notebook.set_current_page(0)
                        self.refresh_styles()
                        target = parent
                    self.record_workspace_open(self.workspace_name(ident) or name, ident, target)
                except (OSError, model.Invalid) as exc:
                    if not parent:
                        raise
                    self.error(parent, "Could not open workspace", exc)
            if replace_window:
                parent.confirm([pane for tab in parent.tabs for pane in panes(tab.tree)], open_window, force=True)
            else:
                open_window()

        if prepared:
            ask(parent, "Review workspace startup commands",
                "Commands run in their listed panes. Each pane runs its script until the shell exits.",
                [(Gtk.ResponseType.CANCEL, "Cancel"), (2, "Open without running"), (1, "Run and open")],
                lambda response, _: open_selected(response == 1) if response in (1, 2) else None,
                default=2, text="\n\n────────\n\n".join(details), monospace=True)
        else:
            open_selected(False)

    def save_workspace(self, parent, tab=None, *, update=""):
        def save(name):
            def store():
                clean = model.label(name)
                associate = tab is None and (not update or update == parent.workspace_name)
                if associate and not parent.flush_notebook():
                    return
                ident = self.put_workspace(parent.snapshot(clean, tab), replace=update)
                if associate:
                    parent.associate_workspace(ident, clean)
                    self.refresh_workspaces()
            self.workspace_operation(parent, store)
        if update:
            ask(parent, "Update workspace?", f"Replace the saved layout for {update} with this window?",
                [(Gtk.ResponseType.CANCEL, "Cancel"), (1, "Update")],
                lambda answer, _: save(update) if answer == 1 else None)
        else:
            prompt(parent, "Save workspace", "", save, "Save the layout, profiles, and appearance.")

    def put_workspace(self, data, *, replace=""):
        clean = model.workspace(data, self.settings["limits"])

        def change(value):
            workspaces = value["workspaces"]
            name = clean["name"]
            model.require(name not in workspaces or name == replace, "A workspace with this name exists.")
            model.require(not replace or replace in workspaces, "The workspace was already removed.")
            previous = workspaces.get(replace)
            if replace and replace != name:
                del workspaces[replace]
                if value["settings"]["default_workspace"] == replace:
                    value["settings"]["default_workspace"] = name
            previous = previous or {}
            metadata = {key: previous[key] for key in model.WORKSPACE_LOCAL | {"icon", "accent", "group"}
                        if key in previous}
            ident = model.workspace_id(previous) if previous else uuid4().hex
            workspaces[name] = {key: value for key, value in clean.items() if key not in model.WORKSPACE_LOCAL}
            workspaces[name].update(metadata, id=ident)
        self.transaction(change)
        return model.workspace_id(self.catalog["workspaces"][clean["name"]])

    def workspace_operation(self, parent, callback, *, title="Workspace action failed"):
        try:
            return callback()
        except (OSError, model.Invalid) as exc:
            self.error(parent, title, exc)
            return None

    def workspace_manager(self, parent):
        actions = {
            "Open in this window": lambda name: self.load_workspace(name, parent, review=True, replace_window=True),
            "Open in new window": lambda name: self.load_workspace(name, parent, review=True),
            "Update from this window": lambda name: self.save_workspace(parent, update=name),
            "Set as default": lambda name: self.transaction(lambda value: value["settings"].update(default_workspace=name)),
            "Rename": lambda name: self.rename_workspace(parent, name, duplicate=False),
            "Duplicate": lambda name: self.rename_workspace(parent, name, duplicate=True),
            "Delete": lambda name: self.delete_workspace(parent, name),
            "Export JSON": lambda name: self.export_workspace(parent, name),
        }
        names = sorted(self.catalog["workspaces"])
        dialog = Gtk.Dialog(title="Workspaces", transient_for=parent, modal=True, destroy_with_parent=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        from .preferences import margins
        dialog.get_content_area().append(margins(box, 16))
        default = self.settings["default_workspace"]
        saved = Gtk.DropDown.new_from_strings([name + ("  (default)" if name == default else "") for name in names]
                                               or ["No saved workspaces"])
        modes = Gtk.DropDown.new_from_strings(list(actions))
        for element in (Gtk.Label(label="Saved workspace", xalign=0), saved,
                        Gtk.Label(label="Action", xalign=0), modes):
            box.append(element)
        saved.update_property([Gtk.AccessibleProperty.LABEL], ["Saved workspace"])
        modes.update_property([Gtk.AccessibleProperty.LABEL], ["Workspace action"])
        saved.set_sensitive(bool(names))
        modes.set_sensitive(bool(names))
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        dialog.add_button("Import…", 2)
        dialog.add_button("Save current…", 3)
        dialog.add_button("Apply", 1).set_sensitive(bool(names))

        def response(_dialog, result):
            index, action = saved.get_selected(), modes.get_selected()
            dialog.destroy()
            if result == 1 and index < len(names):
                self.workspace_operation(parent, lambda: list(actions.values())[action](names[index]))
            elif result == 2:
                self.import_workspace(parent)
            elif result == 3:
                self.save_workspace(parent)
        dialog.connect("response", response)
        dialog.present()

    def rename_workspace(self, parent, name, *, duplicate):
        def rename(text, copy_notes=False):
            original = self.catalog["workspaces"].get(name)
            model.require(original is not None, "Workspace was not found.")
            data = dict(original, name=model.label(text))
            if not copy_notes:
                self.put_workspace(data, replace="" if duplicate else name)
                return
            ident = model.workspace_id(original)
            if not self.flush_workspace_notes(ident):
                return
            items = self.notes.load(ident)

            def copy(redact):
                entries = []
                for note in items.values():
                    clean = notebook.redact if redact else lambda value: value
                    entries.append((clean(note["title"])[:80], clean(note["body"]),
                                    {"tags": [clean(tag)[:80] for tag in note["tags"]], "pinned": note["pinned"]}))
                target = self.put_workspace(data)
                if entries:
                    self.notes.create(target, entries)
            self.review_notebook(parent, items, "Copy", copy)

        if duplicate:
            ask(parent, "Duplicate workspace", "Choose whether to copy its Notebook.",
                [(Gtk.ResponseType.CANCEL, "Cancel"), (1, "Duplicate layout"), (2, "Duplicate with Notebook")],
                lambda answer, text: self.workspace_operation(parent, lambda: rename(text, answer == 2))
                if answer in (1, 2) else None, text=(name + " copy")[:80])
        else:
            prompt(parent, "Rename workspace", name,
                   lambda text: self.workspace_operation(parent, lambda: rename(text)))

    def flush_workspace_notes(self, ident):
        for window in self.windows():
            if window.notebook_panel.scope == ident and not window.flush_notebook():
                window.present()
                return False
        return True

    def review_notebook(self, parent, items, action, proceed):
        def perform(redact=False):
            return self.workspace_operation(parent, lambda: proceed(redact))

        if any(notebook.sensitive("\n".join([note["title"], note["body"], *note["tags"]]))
               for note in items.values()):
            ask(parent, "Possible credentials", "Some notes contain possible credentials.",
                [(Gtk.ResponseType.CANCEL, "Cancel"), (1, f"{action} as entered"),
                 (2, f"Redact and {action.lower()}")],
                lambda answer, _: perform(answer == 2) if answer in (1, 2) else None)
        else:
            perform()

    def delete_workspace(self, parent, name):
        data = self.catalog["workspaces"].get(name)
        if not data:
            return
        ident = model.workspace_id(data)

        def delete(retain):
            def change(value):
                current = value["workspaces"].get(name)
                model.require(current is not None and model.workspace_id(current) == ident,
                              "Workspace changed before deletion.")
                del value["workspaces"][name]
                if retain:
                    value.setdefault("retained_notebooks", {})[ident] = name
                if value["settings"]["default_workspace"] == name:
                    value["settings"]["default_workspace"] = ""
            self.transaction(change)

        def remove(answer):
            if not self.flush_workspace_notes(ident):
                return
            if answer == 1:
                delete(True)
                return
            items = self.notes.load(ident)
            if answer == 2:
                latest = catalog(self.config.load())["workspaces"].get(name)
                model.require(latest is not None and model.workspace_id(latest) == ident,
                              "Workspace changed before deletion.")
                self.notes.delete_scope(ident, items)
                delete(False)
                for window in self.windows():
                    if window.notebook_panel.scope == ident:
                        window.notebook_panel.associate("")
            elif answer == 3:
                def choose(redact):
                    clean = [note | {"title": notebook.redact(note["title"]), "body": notebook.redact(note["body"])}
                             if redact else note for note in items.values()]
                    body = "\n\n---\n\n".join(notebook.markdown(note) for note in clean)

                    def export(path):
                        notebook.export_text(path, body, limit=notebook.SCOPE_BYTES)
                        delete(True)
                    choose_file(parent, save=True, name="termspace-notebook.md", extension="md", kind="Notebook",
                                callback=lambda path: self.workspace_operation(parent, lambda: export(path)))
                self.review_notebook(parent, items, "Export", choose)

        ask(parent, "Delete workspace?", f"Remove {name} from saved workspaces. Its live terminals stay open.",
            [(Gtk.ResponseType.CANCEL, "Cancel"), (1, "Retain Notebook"), (3, "Export and retain Notebook"),
             (2, "Delete Notebook")],
            lambda answer, _: self.workspace_operation(parent, lambda: remove(answer))
            if answer in (1, 2, 3) else None)

    def export_workspace(self, parent, name):
        data = {key: value for key, value in self.catalog["workspaces"][name].items()
                if key not in model.WORKSPACE_LOCAL}
        choose_file(parent, save=True, name="termspace-workspace.json",
                    callback=lambda path: self.workspace_operation(parent, lambda: export_file(
                        path, data, self.settings["limits"]["file_bytes"], strict=True)))

    def import_workspace(self, parent):
        def load(path):
            limits = self.settings["limits"]
            raw = import_file(path, limits["file_bytes"], strict=True)
            data = model.workspace(raw, limits, imported=True)
            items = [pane for tab in data["tabs"] for pane in model.leaves(tab["layout"])]
            preview = "\n".join(f"{pane['name'] or 'Terminal'}  •  "
                                f"{pane['working_directory'] or 'Default working directory'}" for pane in items)
            ask(parent, "Review workspace import",
                f"{data['name']} · {len(data['tabs'])} tabs · {len(items)} panes. "
                "Imported panes use Default Shell. Startup commands are removed.",
                [(Gtk.ResponseType.CANCEL, "Cancel"), (1, "Import")],
                lambda answer, _: self.workspace_operation(parent, lambda: self.put_workspace(data))
                if answer == 1 else None, text=preview, monospace=True)
        choose_file(parent, save=False, name="", callback=lambda path: self.workspace_operation(parent, lambda: load(path)))

    def about(self, parent):
        gtk = ".".join(str(value) for value in (Gtk.get_major_version(), Gtk.get_minor_version(), Gtk.get_micro_version()))
        vte = ".".join(str(value) for value in (Vte.get_major_version(), Vte.get_minor_version(), Vte.get_micro_version()))
        from .native import Gdk
        display = Gdk.Display.get_default()
        message(parent, f"TermSpace {VERSION}",
                f"MIT license\nNative Linux terminal workspaces\n\nGTK {gtk}\nVTE {vte} (GI 3.91)\n"
                f"Python {platform.python_version()}\nPyGObject {gi.__version__}\n"
                f"Display: {display.__gtype__.name}\nArchitecture: {platform.machine()}")
