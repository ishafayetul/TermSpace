"""Native workspace navigation shared by the sidebar and keyboard switcher."""

from uuid import uuid4

from . import model
from .dialogs import prompt
from .layout import H, V, accent, button, menu
from .native import Gdk, GLib, GObject, Gtk, Pango
from .preferences import margins


def match(name, query):
    name, query = name.casefold(), query.casefold().strip()
    if name.startswith(query):
        return 0
    if query in name:
        return 1
    letters = iter(name)
    if all(letter in letters for letter in query):
        return 2
    return 3


class SidePanel:
    def __init__(self, window, widget, key, *, right=False):
        self.window, self.widget, self.key, self.right = window, widget, key, right
        self.container = Gtk.Paned(orientation=H, wide_handle=True, vexpand=True, hexpand=True)
        if right:
            self.container.set_end_child(widget)
            self.container.set_shrink_end_child(False)
            self.container.set_resize_end_child(False)
            self.container.set_shrink_start_child(False)
        else:
            self.container.set_start_child(widget)
            self.container.set_shrink_start_child(False)
            self.container.set_resize_start_child(False)
            self.container.set_shrink_end_child(False)
        self.timer = 0
        self.initializing = False
        self.position_frame = 0
        self.preferred = window.app.settings[key + "_width"]
        widget.set_visible(window.app.settings[key])
        if right:
            self.container.connect("map", lambda *_: self.queue_position())
        else:
            self.container.set_position(self.preferred)
        self.container.connect("notify::position", self.resized)

    def place(self):
        if not self.widget.get_visible():
            return
        available = self.container.get_width()
        width = min(self.preferred, max(155, available - 300)) if available else self.preferred
        self.initializing = True
        self.container.set_position(available - width if self.right else width)
        self.initializing = False

    def queue_position(self):
        if not self.widget.get_visible() or self.position_frame:
            return
        frames = 0

        def after_allocation(*_):
            nonlocal frames
            frames += 1
            if self.widget.get_visible() and (frames < 2 or not self.container.get_width()):
                return GLib.SOURCE_CONTINUE
            self.position_frame = 0
            self.place()
            return GLib.SOURCE_REMOVE
        self.position_frame = self.container.add_tick_callback(after_allocation)

    def resized(self, *_):
        available = self.container.get_width()
        if (self.initializing or self.position_frame or not self.widget.get_visible()
                or not self.container.get_mapped() or available < 460):
            return
        position = self.container.get_position()
        width = available - position if self.right else position
        maximum = 640 if self.right else 420
        if not 155 <= width <= maximum or available - width < 260 or width == self.preferred:
            return
        self.preferred = width
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(350, self.save_width)

    def save_width(self):
        self.timer = 0
        if not self.window.closed:
            self.save(**{self.key + "_width": self.preferred})
        return GLib.SOURCE_REMOVE

    def save(self, **settings):
        app = self.window.app
        app.workspace_operation(self.window, lambda: app.transaction(
            lambda value: value["settings"].update(settings)), title="Could not save panel preferences")

    def toggle(self, show=None):
        show = not self.widget.get_visible() if show is None else show
        if show == self.widget.get_visible():
            return
        self.widget.set_visible(show)
        if show:
            if self.right:
                self.queue_position()
            else:
                self.place()
        self.save(**{self.key: show})

    def close(self):
        if self.position_frame:
            self.container.remove_tick_callback(self.position_frame)
            self.position_frame = 0
        if self.timer:
            GLib.source_remove(self.timer)
            self.save_width()


class WorkspaceNavigation:
    def __init__(self, window, header):
        self.window, self.app = window, window.app
        self.signature = None
        self.dragging = None
        self.selector = Gtk.MenuButton(label="Workspace", always_show_arrow=True, css_classes=["flat"],
                                       tooltip_text="Open a workspace")
        self.selector.set_property("can-shrink", True)
        header.pack_start(self.selector)
        header.pack_start(button("sidebar-show-symbolic", "Toggle workspace sidebar", self.toggle))
        panel = margins(Gtk.Box(orientation=V, spacing=6, css_classes=["workspace-side-panel"]), 8)
        panel.set_size_request(155, -1)
        toolbar = Gtk.Box(spacing=4)
        toolbar.append(button("list-add-symbolic", "Create workspace", self.create))
        toolbar.append(button("document-save-symbolic", "Save current layout", self.save))
        toolbar.append(button("emblem-system-symbolic", "Manage workspaces", self.manage))
        panel.append(toolbar)
        self.search = Gtk.SearchEntry(placeholder_text="Filter workspaces")
        self.search.connect("changed", lambda *_: self.fill_sidebar())
        self.search.connect("activate", lambda *_: self.activate_row(self.list.get_selected_row()))
        panel.append(self.search)
        self.list = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.list.connect("row-activated", lambda _, row: self.activate_row(row))
        panel.append(Gtk.ScrolledWindow(child=self.list, vexpand=True,
                                        hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.panel = SidePanel(window, panel, "workspace_sidebar")
        self.container = self.panel.container

    def create(self):
        def create(name):
            name = model.label(name)
            layout = model.leaf(profile_name=self.app.settings["default_profile"])
            data = {"schema_version": 1, "name": name, "tabs": [{"layout": layout}]}
            self.app.put_workspace(data)
            self.app.activate_workspace(name, self.window)
        prompt(self.window, "Create workspace", "", lambda name: self.app.workspace_operation(
            self.window, lambda: create(name)), "Start with a saved layout containing one terminal.")

    def save(self):
        self.app.save_workspace(self.window)

    def manage(self):
        self.app.workspace_manager(self.window)

    def toggle(self):
        self.panel.toggle()
        if self.panel.widget.get_visible():
            self.search.grab_focus()
        elif tab := self.window.current():
            tab.focus()

    def groups(self, query=""):
        active = {window.workspace_id for window in self.app.windows() if window.has_live_sessions()}
        groups = {"Active": [], "Pinned": [], "Recent": [], "Saved": []}
        recent = sorted(self.app.catalog["workspaces"].values(),
                        key=lambda data: (-data.get("last_opened", 0), data["name"].casefold()))
        recent_names = {data["name"] for data in recent[:8] if data.get("last_opened")}
        for name, data in self.app.catalog["workspaces"].items():
            score = match(name, query)
            if score == 3:
                continue
            if model.workspace_id(data) in active:
                group = "Active"
            elif data.get("pinned"):
                group = "Pinned"
            elif name in recent_names:
                group = "Recent"
            elif folder := data.get("group"):
                group = "Group · " + folder
            else:
                group = "Saved"
            groups.setdefault(group, []).append((score, data))
        for name, entries in groups.items():
            entries.sort(key=lambda entry: (entry[0], -entry[1].get("last_opened", 0)
                                            if name == "Recent" else entry[1].get("order", 128),
                                            entry[1]["name"].casefold()))
        return dict(sorted(groups.items(), key=lambda item: (
            {"Active": 0, "Pinned": 1, "Recent": 2, "Saved": 3}.get(item[0], 4), item[0].casefold())))

    def refresh(self):
        saved = self.app.workspace_name(self.window.workspace_id)
        if saved and saved != self.window.workspace_name:
            self.window.associate_workspace(self.window.workspace_id, saved)
        name = saved or "Workspace"
        self.selector.set_label(model.title(name, "Workspace"))
        groups = self.groups()
        default = self.app.settings["default_workspace"]
        signature = (saved, default, groups)
        if self.signature == signature:
            return
        self.signature = signature
        self.fill_sidebar(groups)
        popover = Gtk.Popover()
        box = margins(Gtk.Box(orientation=V, spacing=5), 6)
        listing = Gtk.ListBox(css_classes=["navigation-sidebar"])
        listing.connect("row-activated", lambda _, row: self.activate_row(row, popover))
        self.fill(listing, groups, contexts=False)
        box.append(Gtk.ScrolledWindow(child=listing, min_content_width=245, max_content_height=350,
                                      propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        for label, action in (("Create workspace…", self.create), ("Save current layout…", self.save),
                              ("Manage workspaces…", self.manage)):
            entry = Gtk.Button(label=label, css_classes=["flat"])
            entry.connect("clicked", lambda _, action=action: (popover.popdown(), action()))
            box.append(entry)
        popover.set_child(box)
        self.selector.set_popover(popover)

    def fill_sidebar(self, groups=None):
        self.fill(self.list, self.groups(self.search.get_text()) if groups is None or self.search.get_text()
                  else groups, contexts=True)

    def fill(self, listing, groups, *, contexts):
        while row := listing.get_first_child():
            if popover := getattr(row, "context", None):
                popover.unparent()
            listing.remove(row)
        first = None
        for group, entries in groups.items():
            if not entries:
                continue
            heading = Gtk.ListBoxRow(selectable=False, activatable=False, focusable=False)
            heading.set_child(Gtk.Label(label=group, xalign=0, css_classes=["dim-label"],
                                        ellipsize=Pango.EllipsizeMode.END,
                                        margin_top=5, margin_start=6))
            listing.append(heading)
            for _, data in entries:
                row = self.row(data, contexts=contexts, group=group)
                listing.append(row)
                first = first or row
                if model.workspace_id(data) == self.window.workspace_id and contexts:
                    listing.select_row(row)
        if not listing.get_selected_row() and first:
            listing.select_row(first)
        if not first:
            listing.append(Gtk.Label(label="No matching workspaces", margin_top=8))

    def row(self, data, *, contexts, group):
        name = data["name"]
        row = Gtk.ListBoxRow()
        row.workspace = name
        line = Gtk.Box(spacing=5, margin_start=5, margin_end=3)
        line.append(Gtk.Image(icon_name=data.get("icon") or "folder-symbolic"))
        label = Gtk.Label(label=name, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        line.append(label)
        tags = [label for condition, label in (
            (group == "Active", "Active"), (data.get("pinned"), "Pinned"),
            (name == self.app.settings["default_workspace"], "Default"),
            (model.workspace_id(data) == self.window.workspace_id, "Current"),
        ) if condition]
        tabs = data["tabs"]
        details = f"{len(tabs)} tabs · {sum(1 for tab in tabs for _ in model.leaves(tab['layout']))} panes"
        row.set_tooltip_text(" · ".join([name, *tags, details]))
        row.update_property([Gtk.AccessibleProperty.LABEL], [row.get_tooltip_text()])
        for condition, icon in (("Default" in tags, "emblem-default-symbolic"),
                                ("Pinned" in tags and group != "Pinned", "starred-symbolic")):
            if condition:
                line.append(Gtk.Image(icon_name=icon))
        if "Current" in tags:
            row.add_css_class("workspace-current")
        if contexts:
            more = Gtk.MenuButton(icon_name="view-more-symbolic", css_classes=["flat"],
                                  tooltip_text="Actions for " + name)
            more.set_menu_model(menu(more, "workspace", self.actions(name, data)))
            line.append(more)
            row.context = Gtk.PopoverMenu()
            row.context.set_parent(row)
            gesture = Gtk.GestureClick(button=3)
            gesture.connect("pressed", lambda _gesture, _, x, y: self.show_context(row, name, x, y))
            row.add_controller(gesture)
            if group not in {"Active", "Recent"}:
                self.enable_reorder(label, row, name, group)
        row.set_child(line)
        accent(row, data.get("accent", ""))
        return row

    def enable_reorder(self, label, row, name, group):
        def prepare(*_):
            token = uuid4().hex
            self.dragging = token, group, name
            return Gdk.ContentProvider.new_for_value(token)

        def drop(_target, value, _x, _y):
            pending = self.dragging
            if not pending or pending[:2] != (value, group) or pending[2] == name:
                return False
            GLib.idle_add(self.finish_reorder, pending[2], name)
            return True
        source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        source.connect("prepare", prepare)
        source.connect("drag-end", lambda *_: setattr(self, "dragging", None))
        label.add_controller(source)
        target = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
        target.connect("drop", drop)
        row.add_controller(target)

    def finish_reorder(self, source, destination):
        if not self.window.closed:
            self.app.reorder_workspace(self.window, source, destination)
        return GLib.SOURCE_REMOVE

    def show_context(self, row, name, x, y):
        data = self.app.catalog["workspaces"].get(name)
        if data:
            row.context.set_menu_model(menu(row, "context", self.actions(name, data)))
            area = Gdk.Rectangle()
            area.x, area.y, area.width, area.height = int(x), int(y), 1, 1
            row.context.set_pointing_to(area)
            row.context.popup()

    def actions(self, name, data):
        app, win = self.app, self.window
        active = bool(app.workspace_windows(name))
        actions = [
            ("Focus existing workspace window" if active else "Open workspace",
             lambda: app.activate_workspace(name, win)),
            ("Open in new window", lambda: app.activate_workspace(name, win, mode="new")),
            ("Open in current window", lambda: app.activate_workspace(name, win, mode="current")),
            ("Update from current window…", lambda: app.save_workspace(win, update=name)),
            ("Open Notebook", lambda: win.notebook_panel.open_scope(model.workspace_id(data))),
            ("Project resume overview…", lambda: win.notebook_panel.overview(model.workspace_id(data))),
            ("Unpin" if data.get("pinned") else "Pin",
             lambda: app.workspace_metadata(win, name, pinned=not data.get("pinned"))),
        ]
        if name != app.settings["default_workspace"]:
            actions.append(("Set as default", lambda: app.workspace_operation(win, lambda: app.transaction(
                lambda value: value["settings"].update(default_workspace=name)))))
        actions.extend([
            ("Rename…", lambda: app.rename_workspace(win, name, duplicate=False)),
            ("Duplicate…", lambda: app.rename_workspace(win, name, duplicate=True)),
            ("Change icon…", lambda: prompt(win, "Workspace icon", data.get("icon", ""),
                                           lambda icon: app.workspace_metadata(win, name, icon=icon),
                                           "Use an installed symbolic icon name, such as folder-symbolic.")),
            ("Change color…", lambda: prompt(win, "Workspace color", data.get("accent", ""),
                                            lambda color: app.workspace_metadata(win, name, accent=color),
                                            "Use #RRGGBB, or clear the field to reset it.")),
            ("Change group…", lambda: prompt(win, "Workspace group", data.get("group", ""),
                                            lambda group: app.workspace_metadata(win, name, group=group),
                                            "Clear the field to remove the workspace from its group.")),
            ("Export…", lambda: app.export_workspace(win, name)),
            ("Delete…", lambda: app.delete_workspace(win, name)),
        ])
        return actions

    def activate_row(self, row, popover=None):
        if name := getattr(row, "workspace", ""):
            if popover:
                popover.popdown()
            self.app.activate_workspace(name, self.window)

    def switcher(self):
        dialog = Gtk.Dialog(title="Switch workspace", transient_for=self.window, modal=True,
                            destroy_with_parent=True, default_width=440, default_height=340)
        box = margins(dialog.get_content_area(), 12)
        box.set_spacing(6)
        search = Gtk.SearchEntry(placeholder_text="Search workspaces")
        listing = Gtk.ListBox(css_classes=["navigation-sidebar"])
        box.append(search)
        box.append(Gtk.ScrolledWindow(child=listing, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))

        def activate(row):
            if name := getattr(row, "workspace", ""):
                dialog.destroy()
                self.app.activate_workspace(name, self.window)

        def key(_, value, _code, _mods):
            if value == Gdk.KEY_Escape:
                dialog.destroy()
                return True
            if value not in (Gdk.KEY_Up, Gdk.KEY_Down):
                return False
            row = listing.get_selected_row()
            next_row = (lambda item: item.get_next_sibling()) if value == Gdk.KEY_Down else (
                lambda item: item.get_prev_sibling())
            row = next_row(row) if row else listing.get_first_child()
            while row and not hasattr(row, "workspace"):
                row = next_row(row)
            if row:
                listing.select_row(row)
                bounds = row.compute_bounds(listing)
                if bounds[0]:
                    listing.get_adjustment().clamp_page(bounds[1].get_y(),
                                                        bounds[1].get_y() + row.get_height())
            return True

        def refresh(*_):
            groups = self.groups(search.get_text())
            self.fill(listing, groups, contexts=False)
        search.connect("changed", refresh)
        search.connect("activate", lambda *_: activate(listing.get_selected_row()))
        listing.connect("row-activated", lambda _, row: activate(row))
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", key)
        dialog.add_controller(keys)
        refresh()
        dialog.present()
        search.grab_focus()
        return dialog
