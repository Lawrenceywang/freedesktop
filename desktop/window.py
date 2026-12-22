"""GTK runs on the main thread. One cancellable worker owns XTEST and WebRTC."""

import asyncio
import os
import threading

import gi

from .access import Profile
from .signaling import PAGES
from .x11 import XInput

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402


class Worker:
    def __init__(self, settings, profile, serve, notify, done):
        self.settings, self.profile, self.serve = settings, profile, serve
        self.notify, self.done = notify, done
        self.stopping = threading.Event()
        self.loop = self.task = None
        self.thread = threading.Thread(
            target=self.run, name="desktop-host", daemon=True
        )

    def stop(self):
        if self.stopping.is_set():
            return
        self.stopping.set()
        if self.task and not self.task.done():
            try:
                self.loop.call_soon_threadsafe(self.task.cancel)
            except RuntimeError:
                pass

    async def main(self):
        self.loop, self.task = asyncio.get_running_loop(), asyncio.current_task()
        if self.stopping.is_set():
            return
        device = XInput()
        try:
            await self.serve(
                device,
                self.profile,
                self.settings,
                lambda message: GLib.idle_add(self.notify, message),
            )
        finally:
            device.close()

    def run(self):
        error = ""
        try:
            asyncio.run(self.main())
        except asyncio.CancelledError:
            pass
        except (RuntimeError, ValueError) as exc:
            error = str(exc)
        except Exception as exc:
            error = "无法共享桌面 · " + type(exc).__name__
        finally:
            GLib.idle_add(self.done, error)


class Window(Gtk.Window):
    def __init__(self, settings, serve):
        super().__init__(title="freedesktop")
        self.settings, self.serve = settings, serve
        self.profile = Profile.load()
        self.worker = None
        self.closing = False
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon_name("preferences-desktop-remote-desktop")
        self.set_resizable(False)
        self.set_border_width(24)
        self.connect("delete-event", self.on_close)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_size_request(354, -1)
        self.add(box)

        def label(text, style=None):
            item = Gtk.Label(label=text, xalign=0)
            if style:
                item.get_style_context().add_class(style)
            box.pack_start(item, False, False, 0)
            return item

        label("").set_markup('<span size="x-large" weight="bold">远程桌面</span>')
        self.state = label("正在启动…", "dim-label")
        self.state.set_max_width_chars(36)
        self.state.set_line_wrap(True)

        self.fields = Gtk.Grid(column_spacing=12, row_spacing=12)
        box.add(self.fields)
        self.username = Gtk.Entry(text=self.profile.username, hexpand=True)
        self.password = Gtk.Entry(text=self.profile.password, hexpand=True)
        self.username.set_max_length(32)
        self.password.set_max_length(6)
        self.password.set_input_purpose(Gtk.InputPurpose.DIGITS)
        self.password.set_visibility(False)
        self.password.set_icon_from_icon_name(
            Gtk.EntryIconPosition.SECONDARY, "view-reveal-symbolic"
        )
        self.password.set_icon_tooltip_text(
            Gtk.EntryIconPosition.SECONDARY, "显示或隐藏密码"
        )
        self.password.connect("icon-press", self.reveal)
        for row, (title, field) in enumerate(
            [("本机 ID", self.username), ("6 位密码", self.password)]
        ):
            self.fields.attach(Gtk.Label(label=title, xalign=0), 0, row, 1, 1)
            field.set_size_request(-1, 40)
            self.fields.attach(field, 1, row, 1, 1)
            field.connect("changed", self.edited)
            field.connect("activate", self.save)

        new = Gtk.Button(label="换一个密码")
        new.connect("clicked", self.randomize)
        self.apply = Gtk.Button(label="保存修改")
        self.apply.set_sensitive(False)
        self.apply.connect("clicked", self.save)
        self.buttons = Gtk.Box(spacing=10)
        self.buttons.pack_start(new, True, True, 0)
        self.buttons.pack_start(self.apply, True, True, 0)
        self.fields.attach(self.buttons, 1, 2, 1, 1)
        self.hint = label("暂停共享后可查看密码、修改 ID 和密码", "dim-label")
        box.add(Gtk.Separator())
        label("在 Windows 或手机用本机 ID 和密码登录", "dim-label")
        url = label(settings.site or PAGES)
        url.set_selectable(True)
        url.set_line_wrap(True)
        url.set_max_width_chars(38)
        self.toggle = Gtk.Button(label="恢复共享")
        self.toggle.set_size_request(-1, 46)
        self.toggle.connect("clicked", self.toggle_share)
        self.toggle.get_style_context().add_class("suggested-action")
        box.add(self.toggle)
        self.toggle.grab_focus()

    def reveal(self, entry, *_):
        visible = not entry.get_visibility()
        entry.set_visibility(visible)
        entry.set_icon_from_icon_name(
            Gtk.EntryIconPosition.SECONDARY,
            "view-conceal-symbolic" if visible else "view-reveal-symbolic",
        )

    def randomize(self, *_):
        self.password.set_text(Profile.new_password())
        if not self.password.get_visibility():
            self.reveal(self.password)

    def edited(self, *_):
        self.apply.set_sensitive(True)
        self.state.set_text("点击保存修改，恢复共享时也会自动保存")

    def save(self, *_):
        if self.worker:
            return False
        try:
            profile = Profile(
                self.username.get_text().strip(), self.password.get_text()
            )
            if self.profile != profile:
                profile.save()
            self.profile = profile
        except (ValueError, OSError) as exc:
            self.state.set_text(str(exc))
            return False
        self.username.set_text(profile.username)
        self.apply.set_sensitive(False)
        self.state.set_text("已保存 · 共享已暂停")
        return True

    def notify(self, text):
        if self.worker and not self.worker.stopping.is_set():
            self.state.set_text(text)

    def lock_profile(self, locked):
        # The ID remains legible and selectable while waiting for connections.
        self.username.set_editable(not locked)
        self.password.set_sensitive(not locked)
        self.buttons.set_sensitive(not locked)
        self.hint.set_visible(locked)

    def finished(self, error):
        self.worker = None
        if self.closing:
            Gtk.main_quit()
            return
        self.lock_profile(False)
        self.toggle.set_sensitive(True)
        self.toggle.set_label("恢复共享")
        self.toggle.get_style_context().remove_class("destructive-action")
        self.toggle.get_style_context().add_class("suggested-action")
        self.state.set_text(error or "共享已暂停")

    def toggle_share(self, *_):
        if self.worker:
            self.toggle.set_sensitive(False)
            self.state.set_text("正在暂停…")
            self.worker.stop()
            return
        if self.save():
            self.start_sharing()

    def start_sharing(self):
        if self.worker or self.closing:
            return
        if os.getenv("XDG_SESSION_TYPE", "x11") != "x11":
            self.state.set_text("请登录 Xorg 桌面后再开启共享")
            self.hint.hide()
            return
        if self.password.get_visibility():
            self.reveal(self.password)
        self.lock_profile(True)
        self.toggle.set_label("暂停共享")
        self.toggle.get_style_context().remove_class("suggested-action")
        self.toggle.get_style_context().add_class("destructive-action")
        self.state.set_text("正在启动…")
        self.worker = Worker(
            self.settings, self.profile, self.serve, self.notify, self.finished
        )
        self.worker.thread.start()

    def on_close(self, *_):
        if self.worker:
            self.closing = True
            self.worker.stop()
            self.hide()
        else:
            Gtk.main_quit()
        return True


def run(settings, serve):
    if os.geteuid() == 0:
        raise RuntimeError("请以普通桌面用户运行")
    if not Gtk.init_check()[0]:
        raise RuntimeError("请在 Linux 图形桌面中运行")
    window = Window(settings, serve)
    window.show_all()
    # Start once per application launch. Restoring a minimized window must
    # respect a user's pause, so this is deliberately not a map-event handler.
    window.start_sharing()
    Gtk.main()
