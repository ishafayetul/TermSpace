"""Trusted shell frames and a GTK overlay tied to a single VTE session."""

import os
import socket
import struct
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unicodedata import bidirectional

from . import appearance, model
from .assistance import HISTORY, Context, Engine, safe, safe_name, words, allowed
from .native import Gdk, GLib, Gtk, Pango, PangoCairo

WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="termspace-completion")
CREDENTIALS = struct.Struct("3i")
MAX_PACKET = 32768
FD = 197
SOURCE = Path(__file__).resolve().parent.parent / "shell"


def child_channel(shell, arguments, startup, environment, settings):
    if (not settings["enabled"] or not settings["bash"] or startup or arguments or
            any(key in os.environ or key in environment for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "TMUX", "STY"))):
        return None
    try:
        if not os.path.samefile(shell, "/usr/bin/bash") or not (SOURCE / "assist.so").is_file():
            return None
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_NONBLOCK)
        parent.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        return parent, child
    except OSError:
        return None


def authenticated(ancillary, pid):
    return any(level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS and
               len(data) == CREDENTIALS.size and CREDENTIALS.unpack(data)[:2] == (pid, os.getuid())
               for level, kind, data in ancillary)


def keymap(settings, reserved):
    from .preferences import accelerator_pair

    result = {}
    control = Gdk.ModifierType.CONTROL_MASK
    shift = Gdk.ModifierType.SHIFT_MASK
    alt = Gdk.ModifierType.ALT_MASK
    arrows = {Gdk.KEY_Right, Gdk.KEY_Left, Gdk.KEY_Up, Gdk.KEY_Down}
    for action, value in settings["shortcuts"].items():
        if not value:
            continue
        valid, key, mods = Gtk.accelerator_parse(value)
        pair = accelerator_pair(key, mods)
        permitted = (key in arrows and mods in (0, control, alt, control | shift) or
                     key == Gdk.KEY_Escape and not mods or key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and mods == alt or
                     Gdk.KEY_F1 <= key <= Gdk.KEY_F12 and mods in (0, alt, control | shift))
        model.require(valid and permitted, f"Invalid command assistance shortcut for {action}.")
        model.require(pair not in reserved and pair not in result, "Command assistance shortcuts must be distinct from terminal shortcuts.")
        result[pair] = action
    return result


def cells(text, columns, column, row, wide):
    clusters = []
    for char in text:
        if clusters and GLib.unichar_iszerowidth(char):
            clusters[-1] += char
        else:
            clusters.append(char)
    is_wide = GLib.unichar_iswide_cjk if wide else GLib.unichar_iswide
    for cluster in clusters:
        width = 2 if is_wide(cluster[0]) else 1
        if column + width > columns:
            column = 0
            row += 1
        yield cluster, column, row, width
        column += width


class Assistance:
    def __init__(self, session):
        self.session = session
        self.terminal = session.terminal
        self.socket = None
        self.source = self.timer = self.generation = 0
        self.context = None
        self.failed = None
        self.sequence = 0
        self.empty_prompt = False
        self.line = ""
        self.point = 0
        self.hashed = False
        self.future = None
        self.engine = Engine()
        self.matches = self.fixes = ()
        self.selected = 0
        self.choosing = False
        self.canvas = self.panel = None
        self.signals = []
        self.adjustment_signal = None

    def attach(self, overlay):
        self.canvas = Gtk.DrawingArea(can_target=False, visible=False)
        self.canvas.set_draw_func(self.draw)
        overlay.add_overlay(self.canvas)
        overlay.set_clip_overlay(self.canvas, True)
        self.panel = Gtk.Label(accessible_role=Gtk.AccessibleRole.STATUS, halign=Gtk.Align.END, valign=Gtk.Align.END, xalign=0,
                               ellipsize=Pango.EllipsizeMode.END, max_width_chars=66,
                               margin_end=8, margin_bottom=8, visible=False, can_target=False)
        overlay.add_overlay(self.panel)
        overlay.set_clip_overlay(self.panel, True)
        terminal = self.terminal
        self.signals = [terminal.connect("notify::has-focus", self.focus),
                        terminal.connect("unmap", lambda *_: self.invalidate()),
                        terminal.connect("cursor-moved", self.redraw),
                        terminal.connect("char-size-changed", self.redraw),
                        terminal.connect("commit", lambda *_: self.invalidate())]
        adjustment = terminal.get_vadjustment()
        self.adjustment_signal = adjustment, adjustment.connect("value-changed", self.redraw)

    def configure(self, settings):
        self.options = settings["assistance"]
        self.keys = keymap(self.options, {})
        self.invalidate()
        if self.context and not self.options["history"]:
            self.context = Context(self.context.cwd, self.context.home, self.context.path, self.context.names,
                                   path_known=self.context.path_known)
        if not self.options["enabled"] or not self.options["bash"]:
            self.disconnect()
        elif self.socket:
            try:
                self.socket.send(b"H1" if self.options["history"] else b"H0", socket.MSG_NOSIGNAL)
            except OSError:
                pass
            if self.active():
                self.schedule()

    def watch(self, bridge):
        self.socket = bridge
        self.source = GLib.unix_fd_add_full(GLib.PRIORITY_DEFAULT, bridge.fileno(),
                                           GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
                                           self.receive, None)

    def disconnect(self):
        if self.source:
            GLib.source_remove(self.source)
            self.source = 0
        if self.socket:
            self.socket.close()
            self.socket = None
        self.context = self.failed = None
        self.line = ""
        self.sequence = 0
        self.empty_prompt = False
        self.clear_cache()

    def close(self):
        self.disconnect()
        for signal in self.signals:
            self.terminal.disconnect(signal)
        if self.adjustment_signal:
            adjustment, signal = self.adjustment_signal
            adjustment.disconnect(signal)

    def clear_cache(self):
        self.engine = Engine()
        if self.context:
            self.context = Context(self.context.cwd, self.context.home, self.context.path, self.context.names,
                                   path_known=self.context.path_known)
        self.failed = None
        self.invalidate()

    def invalidate(self):
        self.generation += 1
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if self.future:
            self.future.cancel()
            self.future = None
        self.matches = self.fixes = ()
        self.selected = 0
        self.choosing = False
        if self.panel:
            self.panel.set_visible(False)
            self.canvas.set_visible(False)

    def focus(self, *_):
        self.invalidate()
        if self.active():
            self.schedule()

    def active(self):
        return self.terminal.has_focus() and self.foreground_shell()

    def foreground_shell(self):
        if not self.socket or not self.session.pid or not self.terminal.get_mapped():
            return False
        root = self.terminal.get_root()
        if not isinstance(root, Gtk.Window) or not root.is_active() or not self.terminal.get_input_enabled():
            return False
        try:
            pty = self.terminal.get_pty()
            return pty is not None and os.tcgetpgrp(pty.get_fd()) == self.session.pid
        except OSError:
            return False

    def receive(self, _fd, condition, _data):
        updated = False
        for _ in range(16):
            try:
                packet, ancillary, flags, _address = self.socket.recvmsg(MAX_PACKET, socket.CMSG_SPACE(CREDENTIALS.size))
            except BlockingIOError:
                break
            except OSError:
                packet = b""
            if not packet or condition & (GLib.IOCondition.HUP | GLib.IOCondition.ERR):
                self.source = 0
                self.disconnect()
                return GLib.SOURCE_REMOVE
            if not flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) and authenticated(ancillary, self.session.pid):
                updated = self.frame(packet) or updated
        if updated:
            self.invalidate()
            self.schedule()
        return GLib.SOURCE_CONTINUE

    def frame(self, packet):
        if packet == b"X":
            self.line, self.sequence, self.failed = "", 0, None
            self.empty_prompt = False
            return True
        if not packet.endswith(b"\0"):
            return False
        try:
            kind, *fields = packet[:-1].decode("utf-8").split("\0")
            if kind == "P" and len(fields) >= 6:
                raw_status, has_path, path, home, submitted, *records = fields
                if has_path not in {"0", "1"}:
                    return False
                split = records.index("")
                status = int(raw_status)
                if not 0 <= status <= 255:
                    return False
                cwd = os.readlink(f"/proc/{self.session.pid}/cwd")
                if not cwd.startswith("/") or cwd.endswith(" (deleted)") or model.unsafe_paste(cwd):
                    return False
                names = frozenset(name for name in records[:split] if safe_name(name))
                history = tuple(line for line in records[split + 1:split + 129] if line in HISTORY)
                recent_here = (submitted if history and submitted == history[0] and self.context
                               and self.context.cwd == cwd else "")
                self.context = Context(cwd, home, path, names, history if self.options["history"] else (), recent_here,
                                       has_path == "1" and not model.unsafe_paste(path))
                self.line, self.sequence = "", 0
                self.empty_prompt = False
                self.failed = (submitted, status) if status and submitted and safe(submitted) else None
                return True
            if kind == "E" and len(fields) == 4 and self.context:
                serial, point, hashed, line = fields
                if hashed not in {"0", "1"}:
                    return False
                sequence, point = int(serial), int(point)
                data = line.encode("utf-8")
                if not self.sequence < sequence < 2**64 or not 0 <= point <= len(data) <= 4096:
                    return False
                data[:point].decode("utf-8")
                self.sequence, self.point, self.line = sequence, point, line if safe(line) else ""
                self.empty_prompt = not line
                self.hashed = hashed == "1"
                if line:
                    self.failed = None
                return True
        except (ValueError, OSError, UnicodeError):
            return False
        return False

    def schedule(self):
        if (not self.active() or not self.context or not self.sequence or
                self.point != len(self.line.encode("utf-8")) or
                (len(self.line.strip()) < self.options["minimum"] and (self.line or not self.failed))):
            return
        settings = self.options
        context = self.context
        if not settings["history"]:
            context = Context(context.cwd, context.home, context.path, context.names, path_known=context.path_known)
        query, status = self.failed if not self.line and self.failed else (self.line, None)
        if status is not None and not settings["failed"]:
            return
        engine, generation = self.engine, self.generation
        known_command = self.hashed

        def publish(future):
            if generation == self.generation and self.active() and not future.cancelled():
                try:
                    self.matches, self.fixes = future.result()
                except (OSError, ValueError):
                    return GLib.SOURCE_REMOVE
                self.redraw()
            return GLib.SOURCE_REMOVE

        def submit():
            self.timer = 0
            self.future = WORKERS.submit(engine.suggest, query, context, settings, status=status, known_command=known_command)
            self.future.add_done_callback(lambda finished: GLib.idle_add(publish, finished))
            return GLib.SOURCE_REMOVE

        self.timer = GLib.timeout_add(settings["debounce"], submit)

    def cursor(self):
        terminal = self.terminal
        column, row = terminal.get_cursor_position()
        adjustment = terminal.get_vadjustment()
        scroll = adjustment.get_value()
        height = terminal.get_char_height()
        if terminal.get_scroll_unit_is_pixels() and height:
            scroll /= height
        return column, row - round(scroll)

    def ghost(self):
        if not self.matches or self.choosing or not self.active():
            return ""
        suffix = self.matches[0].text[len(self.line):]
        column, row = self.cursor()
        if (suffix and not GLib.unichar_iszerowidth(suffix[0]) and
                0 <= row < self.terminal.get_row_count() and column <= self.terminal.get_column_count() and
                not any(bidirectional(char) in {"R", "AL", "AN"} for char in self.matches[0].text)):
            return suffix
        return ""

    def redraw(self, *_):
        if not self.panel:
            return
        scroll = self.terminal.get_vadjustment()
        at_prompt = scroll.get_value() >= scroll.get_upper() - scroll.get_page_size() - .5
        visible = at_prompt and bool(self.ghost())
        self.canvas.set_visible(visible)
        if visible:
            self.canvas.queue_draw()
        label = ""
        if at_prompt and self.active() and (self.choosing or self.options["indicator"] != "Off" and self.fixes):
            entries = self.fixes or self.matches
            if self.choosing:
                label = "\n".join(("› " if number == self.selected else "  ") + item.kind + "  " + item.text
                                  for number, item in enumerate(entries))
            else:
                label = "SmartFix  " + entries[0].text
            hint = self.options["shortcuts"]["fix" if self.fixes else "accept"]
            choose = self.options["shortcuts"]["choose"]
            if self.choosing:
                label += "\n" + " / ".join(filter(None, (self.options["shortcuts"]["previous"], self.options["shortcuts"]["next"])))
            elif len(entries) > 1 and choose:
                label += "\n" + Gtk.accelerator_get_label(*Gtk.accelerator_parse(choose)[1:]) + "  Candidates"
            if hint:
                label += "   " + Gtk.accelerator_get_label(*Gtk.accelerator_parse(hint)[1:]) + "  Insert"
        self.panel.set_text(label)
        self.panel.set_css_classes(["assist-popup"] if self.options["popup"] == "Compact" else ["assist-plain"])
        self.panel.set_visible(bool(label))

    def draw(self, _widget, cr, _width, _height):
        suffix = self.ghost()
        terminal = self.terminal
        column, row = self.cursor()
        width, height = terminal.get_char_width(), terminal.get_char_height()
        padding = self.session.font_options["padding"]
        color = self.options["color"] or self.session.current_colors[0]["terminal_fg"]
        rgba = appearance.rgba(color)
        cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, self.options["opacity"] / 100)
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(terminal.get_font())
        for cluster, col, line, span in cells(suffix, terminal.get_column_count(), column, row,
                                               terminal.get_cjk_ambiguous_width() == 2):
            if line >= terminal.get_row_count():
                break
            layout.set_text(cluster, -1)
            size, font_height = layout.get_pixel_size()
            cr.move_to(padding + col * width + max(0, (span * width - size) / 2),
                       padding + line * height + (height - font_height) / 2)
            PangoCairo.show_layout(cr, layout)

    def key(self, key, modifiers):
        if not self.socket:
            return False
        from .preferences import accelerator_pair

        pair = accelerator_pair(key, modifiers & Gtk.accelerator_get_default_mod_mask())
        action = self.keys.get(pair)
        visible = self.canvas and (self.canvas.get_visible() or self.panel.get_visible())
        if not self.active() or not visible:
            self.invalidate()
            return False
        if action == "dismiss":
            self.failed = None
            self.invalidate()
            return True
        entries = self.fixes or self.matches
        if action == "choose" and len(entries) > 1:
            self.choosing = not self.choosing
            self.redraw()
            return True
        if self.choosing and action in ("next", "previous"):
            self.selected = (self.selected + (1 if action == "next" else -1)) % len(entries)
            self.redraw()
            return True
        suggestion = ""
        if action == "fix" and self.fixes and self.panel and self.panel.get_visible():
            suggestion = entries[self.selected].text
        elif action in ("accept", "word") and self.matches and (self.choosing or self.canvas.get_visible()):
            suggestion = entries[self.selected].text
            if action == "word":
                end = next((word.end for word in words(suggestion) if word.end > len(self.line)), 0)
                suggestion = suggestion[:end]
        original = self.failed[0] if not self.line and self.failed else self.line
        serial = self.sequence
        self.invalidate()
        if not (suggestion and serial and safe(suggestion) and allowed(words(original), suggestion)):
            return False
        self.failed = None
        return self.replace_snapshot(serial, suggestion)

    def notebook_can_insert(self, text):
        return bool(text and self.empty_prompt and self.sequence and safe(text)
                    and len(text.encode("utf-8")) <= 4096 and self.foreground_shell())

    def notebook_insert(self, text):
        if self.active() and self.notebook_can_insert(text):
            return self.replace_snapshot(self.sequence, text)
        return False

    def replace_snapshot(self, serial, text):
        try:
            self.socket.send(f"{serial}\0{text}\0".encode("utf-8"), socket.MSG_NOSIGNAL)
            return True
        except OSError:
            return False
