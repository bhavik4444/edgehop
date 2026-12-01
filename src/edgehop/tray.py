"""
Top-bar icon for running edgehop in the background (--tray).

Uses AyatanaAppIndicator (shown by Ubuntu's built-in "AppIndicator" GNOME
extension). Needs: sudo apt install gir1.2-ayatanaappindicator3-0.1
"""
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("AyatanaAppIndicator3", "0.1")
gi.require_version("Notify", "0.7")
from gi.repository import AyatanaAppIndicator3 as AppIndicator  # noqa: E402
from gi.repository import Gtk, Notify  # noqa: E402

SIDES = [("left", "Left of the screens"), ("right", "Right of the screens"),
         ("top", "Above the screens"), ("bottom", "Below the screens")]

ICON_READY = "input-mouse-symbolic"
ICON_ON_PHONE = "phone-symbolic"
ICON_WAITING = "bluetooth-disconnected-symbolic"


class Tray:
    def __init__(self, ctl):
        self.ctl = ctl
        self.updating = False
        self.dialog = None
        Notify.init("edgehop")

        self.ind = AppIndicator.Indicator.new(
            "edgehop", ICON_WAITING, AppIndicator.IndicatorCategory.HARDWARE)
        self.ind.set_title("edgehop")
        self.ind.set_status(AppIndicator.IndicatorStatus.ACTIVE)

        menu = Gtk.Menu()
        self.status_item = Gtk.MenuItem(label="Starting...")
        self.status_item.set_sensitive(False)
        menu.append(self.status_item)
        menu.append(Gtk.SeparatorMenuItem())

        self.conn_item = Gtk.CheckMenuItem(label="Phone connection")
        self.conn_item.connect("toggled", self.on_connection)
        menu.append(self.conn_item)

        self.edge_item = Gtk.CheckMenuItem(label="Screen-edge hand-off")
        self.edge_item.connect("toggled", self.on_edge)
        menu.append(self.edge_item)

        side_menu = Gtk.Menu()
        self.side_items = {}
        group = None
        for side, label in SIDES:
            item = Gtk.RadioMenuItem.new_with_label_from_widget(group, label)
            group = group or item
            item.connect("toggled", self.on_side, side)
            side_menu.append(item)
            self.side_items[side] = item
        self.side_root = Gtk.MenuItem(label="Phone sits")
        self.side_root.set_submenu(side_menu)
        menu.append(self.side_root)

        speed_menu = Gtk.Menu()
        for label, fn in (("Faster", lambda: self.ctl.speed * 1.15),
                          ("Slower", lambda: self.ctl.speed / 1.15),
                          ("Same as a USB cable (1.0)", lambda: 1.0)):
            item = Gtk.MenuItem(label=label)
            item.connect("activate", lambda _w, f=fn: self.ctl.set_speed(f()))
            speed_menu.append(item)
        self.speed_root = Gtk.MenuItem(label="Speed")
        self.speed_root.set_submenu(speed_menu)
        menu.append(self.speed_root)

        self.calib_item = Gtk.MenuItem(label="Calibrate phone size...")
        self.calib_item.connect("activate", self.on_calibrate)
        menu.append(self.calib_item)

        menu.append(Gtk.SeparatorMenuItem())
        pair = Gtk.MenuItem(label="Pair a phone...")
        pair.connect("activate", self.on_pair)
        menu.append(pair)

        menu.append(Gtk.SeparatorMenuItem())
        quit_item = Gtk.MenuItem(label="Quit edgehop")
        quit_item.connect("activate", lambda _w: self.ctl.loop.quit())
        menu.append(quit_item)

        menu.show_all()
        self.ind.set_menu(menu)

    # ---- state -> menu --------------------------------------------------
    def update(self):
        ctl = self.ctl
        self.updating = True
        try:
            ready = ctl.phone_ready()
            if not ctl.connection_on:
                text, icon = "Phone connection is off", ICON_WAITING
            elif ctl.phone_mode:
                text, icon = "Cursor is on the phone", ICON_ON_PHONE
            elif ready:
                text, icon = "Phone connected", ICON_READY
            else:
                text, icon = "Waiting for the phone...", ICON_WAITING
            self.status_item.set_label(text)
            self.ind.set_icon_full(icon, text)
            self.conn_item.set_active(ctl.connection_on)

            edge = ctl.edge
            for w in (self.edge_item, self.side_root, self.calib_item):
                w.set_visible(edge is not None)
            if edge:
                self.edge_item.set_active(edge.wanted)
                self.side_items[edge.edge].set_active(True)
            self.speed_root.set_label(f"Speed: {ctl.speed:.2f}")
        finally:
            self.updating = False

    # ---- menu -> controller ----------------------------------------------
    def on_connection(self, item):
        if not self.updating:
            self.ctl.set_connection(item.get_active())

    def on_edge(self, item):
        if not self.updating and self.ctl.edge and item.get_active() != self.ctl.edge.wanted:
            self.ctl.edge.toggle()

    def on_side(self, item, side):
        if not self.updating and item.get_active():
            self.ctl.set_edge_side(side)

    def on_calibrate(self, _item):
        self.notify("Calibrating in 5 seconds",
                    "Move onto the phone now and rest the cursor at its far side.")
        self.ctl.calibrate_soon(5)

    def on_pair(self, _item):
        self.ctl.start_pairing(120)
        self.notify("Ready to pair for 2 minutes",
                    "On the phone: Bluetooth > tap 'Laptop Mouse', then confirm the code here.")

    # ---- pairing dialog / notifications --------------------------------
    def ask_pairing(self, name, info, answer):
        self.close_dialog()
        d = Gtk.MessageDialog(message_type=Gtk.MessageType.QUESTION,
                              buttons=Gtk.ButtonsType.YES_NO,
                              text=f"Pair '{name}' with edgehop?")
        d.format_secondary_text(f"Make sure the phone shows the same {info}.")
        d.set_title("edgehop")
        d.set_keep_above(True)

        def on_response(dlg, resp):
            self.dialog = None
            dlg.destroy()
            answer(resp == Gtk.ResponseType.YES)

        d.connect("response", on_response)
        d.show_all()
        d.present()
        self.dialog = d

    def close_dialog(self):
        if self.dialog:
            self.dialog.destroy()
            self.dialog = None

    def notify(self, title, body=""):
        try:
            Notify.Notification.new(title, body, ICON_READY).show()
        except Exception:  # notifications are a nicety; never crash over them
            pass
