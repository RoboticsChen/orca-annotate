"""Orca native chat annotations for X11 and XWayland."""
import os
from pathlib import Path
import re
import sys
import time
import unicodedata

import gi
from Xlib import X, XK, Xatom, display, error, protocol

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, Gdk, GLib, Gtk, Pango

ZH = GLib.get_language_names()[0].startswith("zh")
LABEL = "批注" if ZH else "Annotate"
NOTES = Path.home() / ".orca-annotate" / "notes"


def clipped(text):
    text = text.replace("\xa0", " ").strip()
    return text if len(text) <= 1500 else text[:1499] + "…"


def note(quote, comment):
    lines = ["> " + line if line.strip() else ">" for line in clipped(quote).splitlines()]
    opening = "我在对话里选中了这一段：" if ZH else "I selected this passage in our chat:"
    middle = "我的批注：" if ZH else "My note:"
    return "\n\n".join([opening, "\n".join(lines), middle, re.sub(r"\n{3,}", "\n\n", comment.strip())]) + "\n"


def save(comment, contents):
    title = "批注 " if ZH else "Note - "
    room = 32
    for char in " ".join(comment.split()):
        if unicodedata.category(char).startswith("C"):
            continue
        room -= 1 if char.isascii() else 2
        if room < 0:
            title += "…"
            break
        title += chr(ord(char) + 0xfee0) if char in '/\\:"`@#' else char
    path = NOTES / f"{title}.md"
    number = 1
    while True:
        try:
            with path.open("x", encoding="utf-8") as output:
                output.write(contents)
            return path
        except FileExistsError:
            number += 1
            path = NOTES / f"{title} {number}.md"


def focused_window(connection, node):
    """Match the X11 focus to the AT-SPI application before delivering a paste."""
    try:
        window = connection.get_input_focus().focus
        if window in (X.NONE, X.PointerRoot):
            return None
        pid = window.get_full_property(connection.intern_atom("_NET_WM_PID"), Xatom.CARDINAL)
        if pid and len(pid.value) == 1 and pid.value[0] == node.get_process_id():
            return window
    except (error.XError, GLib.Error):
        return None


def paste_into(connection, window):
    # Address only the selected Orca window. Global XTEST input can trigger
    # the Remote Desktop portal on XWayland.
    keycode = connection.keysym_to_keycode(XK.XK_v)
    if not keycode or connection.get_input_focus().focus != window:
        return False
    for kind in (protocol.event.KeyPress, protocol.event.KeyRelease):
        event = kind(time=X.CurrentTime, root=connection.screen().root, window=window,
                     child=X.NONE, root_x=0, root_y=0, event_x=0, event_y=0,
                     state=X.ControlMask, detail=keycode, same_screen=True)
        window.send_event(event)
    connection.flush()
    return True


def chat_palette(chat):
    # A selected span can have syntax highlighting. Use the chat container.
    try:
        attrs, _, _ = Atspi.Text.get_attribute_run(chat, 0, True)
        colors = []
        for name in ("bg-color", "fg-color"):
            rgb = bytes(map(int, attrs[name].split(",")))
            if len(rgb) != 3:
                return None
            colors.append("#" + rgb.hex())
        if colors[0] != colors[1]:
            return tuple(colors)
    except (GLib.Error, KeyError, TypeError, ValueError):
        return None


def classes(node):
    return node.get_attributes().get("class", "").split()


def chat_for(node):
    transcript = False
    while node:
        if node.get_state_set().contains(Atspi.StateType.EDITABLE):
            return None
        if node.get_role() == Atspi.Role.LANDMARK:
            transcript = True
        if "native-chat-appearance" in classes(node):
            return node if transcript else None
        node = node.get_parent()


def composer(node):
    # Skip the potentially very long transcript. Only search this split's chat.
    if node.get_role() == Atspi.Role.LANDMARK:
        return None
    if "tiptap" in classes(node) and node.get_state_set().contains(Atspi.StateType.EDITABLE):
        return node
    for child in node:
        if child:
            found = composer(child)
            if found:
                return found


STYLE = b"""
window.annotation { background: transparent; }
.annotation button {
    background: none; border: none; box-shadow: none; text-shadow: none;
    min-height: 0; min-width: 0; padding: 0; font-size: 13px; font-weight: 500;
}
.annotation button.trigger {
    color: @chat_fg; background: @chat_bg; padding: 5px 11px; border-radius: 16px;
    border: 1px solid alpha(@chat_fg, 0.25);
}
.annotation button.trigger image { margin-right: 4px; }
.annotation button.trigger:hover { background: mix(@chat_bg, @chat_fg, 0.12); }
.annotation .card {
    background: @chat_bg; color: @chat_fg;
    border: 1px solid alpha(@chat_fg, 0.22); border-radius: 14px;
    padding: 12px 14px 10px;
}
.annotation .quote {
    border-left: 3px solid alpha(@chat_fg, 0.48); padding-left: 9px;
    color: alpha(@chat_fg, 0.68); font-size: 13px;
}
.annotation textview, .annotation textview text {
    background-color: @chat_bg; color: @chat_fg; font-size: 14px; caret-color: @chat_fg;
}
.annotation .hint { color: alpha(@chat_fg, 0.55); font-size: 12px; }
.annotation .placeholder { color: alpha(@chat_fg, 0.48); font-size: 14px; }
.annotation button.cancel { color: alpha(@chat_fg, 0.75); padding: 6px 9px; border-radius: 8px; }
.annotation button.cancel:hover { background: alpha(@chat_fg, 0.08); }
.annotation button.save { color: @chat_bg; background: @chat_fg; padding: 6px 12px; border-radius: 8px; }
.annotation button.save:hover { background: mix(@chat_fg, @chat_bg, 0.14); }
.annotation button.save:disabled { background: alpha(@chat_fg, 0.09); color: alpha(@chat_fg, 0.42); }
.annotation.solid .card, .annotation.solid button.trigger { border-radius: 0; }
"""


def surface(popup=False):
    kind = Gtk.WindowType.POPUP if popup else Gtk.WindowType.TOPLEVEL
    window = Gtk.Window(type=kind, title=LABEL, decorated=False, resizable=False,
                        skip_taskbar_hint=True)
    window.set_keep_above(True)
    context = window.get_style_context()
    context.add_class("annotation")
    screen = window.get_screen()
    visual = screen.get_rgba_visual()
    if visual and screen.is_composited():
        window.set_visual(visual)
    else:
        context.add_class("solid")
    return window


def button(label, style, action):
    widget = Gtk.Button(label=label)
    widget.get_style_context().add_class(style)
    widget.connect("clicked", action)
    return widget


def position(area, x, y, width, height):
    # Keep the pointer clear of both the button and the first editable line.
    left, top = area.x + 4, area.y + 4
    right = area.x + area.width - width - 4
    bottom = area.y + area.height - height - 4
    origin_y = y + 12 if y + 12 <= bottom else y - height - 12
    return max(left, min(x + 8, right)), max(top, min(origin_y, bottom))


def show_near(window, x, y):
    # GDK reports pointer position, monitor workarea and widget size in logical
    # pixels. AT-SPI's screen coordinates can be physical pixels on XWayland.
    area = window.get_display().get_monitor_at_point(x, y).get_workarea()
    window.get_child().show_all()
    size = window.get_preferred_size().natural_size
    window.move(*position(area, x, y, size.width, size.height))
    window.show()


class Annotator:
    def __init__(self):
        self.pending = 0
        self.editor = None
        self.connection = display.Display()
        self.provider = Gtk.CssProvider()
        self.palette = None
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), self.provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.popup = surface(popup=True)
        self.pointer = self.popup.get_display().get_default_seat().get_pointer()
        trigger = button(LABEL, "trigger", self.edit)
        trigger.set_image(Gtk.Image.new_from_icon_name("document-edit-symbolic", Gtk.IconSize.MENU))
        trigger.set_always_show_image(True)
        self.popup.add(trigger)
        self.clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        self.owner = Gtk.Invisible()
        self.owner.show()
        Gtk.selection_add_target(self.owner, Gdk.SELECTION_CLIPBOARD,
                                 Gdk.Atom.intern("text/uri-list", False), 0)
        self.owner.connect("selection-get", self.provide_file)
        self.listener = Atspi.EventListener.new(self.changed)
        self.listener.register("object:text-selection-changed")

    def apply_theme(self, chat):
        palette = chat_palette(chat) or self.palette or ("#292e36", "#d5dce2")
        if palette != self.palette:
            background, foreground = palette
            definitions = f"@define-color chat_bg {background}; @define-color chat_fg {foreground};"
            self.provider.load_from_data(definitions.encode() + STYLE)
            self.palette = palette

    def changed(self, event, *_):
        if self.editor:
            return
        try:
            app = event.source.get_application()
            if not app or app.get_name() != "orca-ide":
                return
        except GLib.Error:
            return
        if self.pending:
            GLib.source_remove(self.pending)
        self.popup.hide()
        # Capture the release position before querying the accessibility tree.
        self.pending = GLib.timeout_add(40, self.selection, event.source)

    def selection(self, source):
        try:
            root = self.popup.get_screen().get_root_window()
            if root.get_device_position(self.pointer).mask & Gdk.ModifierType.BUTTON1_MASK:
                return True
            _, x, y = self.pointer.get_position()
            self.pending = 0
            if not Atspi.Text.get_n_selections(source):
                return
            chat = chat_for(source)
            if not chat:
                return
            self.window = focused_window(self.connection, source)
            if not self.window:
                return
            frame = chat
            while frame and frame.get_role() != Atspi.Role.FRAME:
                frame = frame.get_parent()
            if not frame or not frame.get_state_set().contains(Atspi.StateType.ACTIVE):
                return
            selection = Atspi.Text.get_selection(source, 0)
            if not selection:
                return
            start, end = sorted((selection.start_offset, selection.end_offset))
            text = Atspi.Text.get_text(source, start, end)
            if not text or not text.strip():
                return
            primary = Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY).wait_for_text()
            # Electron may expose just the first paragraph of a multi-block selection.
            self.quote = clipped(primary if primary and primary.startswith(text) else text)
            self.target = composer(chat)
            if not self.target:
                return
            self.apply_theme(chat)
            show_near(self.popup, x, y)
            self.pending = GLib.timeout_add(250, self.check_active, frame)
        except GLib.Error:
            self.pending = 0

    def check_active(self, frame):
        try:
            if self.popup.get_visible() and frame.get_state_set().contains(Atspi.StateType.ACTIVE):
                return True
        except GLib.Error:
            pass  # The window was closed.
        self.popup.hide()
        self.pending = 0
        return False

    def edit(self, *_):
        _, x, y = self.pointer.get_position()
        self.popup.hide()
        self.editor = surface()
        self.editor.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=11)
        box.get_style_context().add_class("card")
        box.set_size_request(340, -1)
        preview = Gtk.Label(label=" ".join(self.quote.split()), xalign=0,
                            ellipsize=Pango.EllipsizeMode.END, max_width_chars=1)
        preview.get_style_context().add_class("quote")
        box.pack_start(preview, False, False, 0)

        self.field = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=58)
        scroll.add(self.field)
        overlay = Gtk.Overlay()
        overlay.add(scroll)
        hint = Gtk.Label(label="写下批注…" if ZH else "Write a note…", xalign=0, valign=Gtk.Align.START)
        hint.get_style_context().add_class("placeholder")
        overlay.add_overlay(hint)
        overlay.set_overlay_pass_through(hint, True)
        box.pack_start(overlay, True, True, 0)

        actions = Gtk.Box(spacing=6)
        shortcut = Gtk.Label(label="Shift + Enter 换行" if ZH else "Shift + Enter for newline", xalign=0)
        shortcut.get_style_context().add_class("hint")
        actions.pack_start(shortcut, True, True, 0)
        cancel = button("取消" if ZH else "Cancel", "cancel", lambda _: self.editor.destroy())
        actions.pack_start(cancel, False, False, 0)
        save_button = button("保存 ↵" if ZH else "Save ↵", "save", self.submit)
        save_button.set_sensitive(False)
        actions.pack_start(save_button, False, False, 0)
        box.pack_start(actions, False, False, 0)

        def changed(buf):
            hint.set_visible(buf.get_char_count() == 0)
            save_button.set_sensitive(bool(buf.get_text(*buf.get_bounds(), False).strip()))

        self.field.get_buffer().connect("changed", changed)
        self.editor.add(box)
        self.editor.connect("destroy", self.closed)
        self.field.connect("key-press-event", self.key)
        self.error_label = shortcut
        show_near(self.editor, x, y)
        self.editor.present()
        self.field.grab_focus()

    def closed(self, *_):
        self.editor = None

    def key(self, widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.editor.destroy()
            return True
        enter = event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
        if enter and not event.state & Gdk.ModifierType.SHIFT_MASK:
            self.submit()
            return True
        return False

    def submit(self, *_):
        buf = self.field.get_buffer()
        comment = buf.get_text(*buf.get_bounds(), False).strip()
        if not comment:
            return
        self.fallback = note(self.quote, comment)
        try:
            self.path = save(comment, self.fallback)
        except OSError:
            self.error_label.set_text("保存失败" if ZH else "Could not save note")
            return
        self.editor.destroy()
        try:
            self.target.grab_focus()
        except GLib.Error:
            return self.copy_text()
        GLib.timeout_add(200, self.paste, self.target)

    def provide_file(self, owner, data, info, timestamp):
        data.set_uris([self.path.as_uri()])

    def copy_text(self):
        self.clipboard.set_text(self.fallback, -1)
        dialog = surface()
        box = Gtk.Box(spacing=12)
        box.get_style_context().add_class("card")
        message = "批注已复制，请按 Ctrl+V 粘贴" if ZH else "Note copied. Press Ctrl+V to paste."
        box.add(Gtk.Label(label=message))
        box.add(button("确定" if ZH else "OK", "save", lambda _: dialog.destroy()))
        dialog.add(box)
        _, x, y = self.pointer.get_position()
        show_near(dialog, x, y)

    def paste(self, target):
        try:
            if focused_window(self.connection, target) != self.window:
                return self.copy_text()
            old = self.clipboard.wait_for_text()
            if not target.get_state_set().contains(Atspi.StateType.FOCUSED):
                return self.copy_text()
            if not Gtk.selection_owner_set(self.owner, Gdk.SELECTION_CLIPBOARD, Gdk.CURRENT_TIME):
                return self.copy_text()
            if not paste_into(self.connection, self.window):
                return self.copy_text()
            GLib.timeout_add(750, self.restore, old)
        except (GLib.Error, OSError, error.XError):
            self.copy_text()

    def restore(self, old):
        if old is not None and Gdk.selection_owner_get(Gdk.SELECTION_CLIPBOARD) == self.owner.get_window():
            self.clipboard.set_text(old, -1)


if __name__ == "__main__":
    if not Gtk.init_check()[0]:
        sys.exit("Annotate Replies needs an X11 display")
    os.umask(0o077)
    NOTES.mkdir(parents=True, exist_ok=True)
    for path in NOTES.glob("*.md"):
        if path.is_file() and path.stat().st_mtime < time.time() - 90 * 86400:
            path.unlink(missing_ok=True)
    helper = Annotator()
    GLib.io_add_watch(sys.stdin, GLib.PRIORITY_DEFAULT, GLib.IO_HUP, lambda *_: Gtk.main_quit())
    print("ready", flush=True)
    Gtk.main()
