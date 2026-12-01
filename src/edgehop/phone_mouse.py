#!/usr/bin/env python3
"""
phone_mouse.py - make this laptop a Bluetooth LE mouse for an Android phone.

The laptop advertises as a BLE HID mouse (HID over GATT) through BlueZ's
D-Bus API. Pair the phone with "Laptop Mouse" once; after that the phone
reconnects by itself whenever this program is running.

Two modes:
  DESK  (default) - connected, but nothing is sent. Use the phone normally
                    with touch; the phone's cursor hides after a few seconds.
  PHONE           - keys (or the real mouse, with 'g') drive the phone cursor.

Only a mouse is exposed (no keyboard), so the phone's on-screen keyboard
keeps working while connected.
"""
import argparse
import os
import sys
import termios
import tty
import warnings

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

try:
    import evdev
    from evdev import ecodes
except ImportError:
    evdev = None

BLUEZ = "org.bluez"
ADAPTER_IFACE = "org.bluez.Adapter1"
DEVICE_IFACE = "org.bluez.Device1"
GATT_MANAGER_IFACE = "org.bluez.GattManager1"
AD_MANAGER_IFACE = "org.bluez.LEAdvertisingManager1"
AGENT_MANAGER_IFACE = "org.bluez.AgentManager1"
AGENT_IFACE = "org.bluez.Agent1"
SERVICE_IFACE = "org.bluez.GattService1"
CHRC_IFACE = "org.bluez.GattCharacteristic1"
DESC_IFACE = "org.bluez.GattDescriptor1"
AD_IFACE = "org.bluez.LEAdvertisement1"
OM_IFACE = "org.freedesktop.DBus.ObjectManager"
PROP_IFACE = "org.freedesktop.DBus.Properties"

APP_PATH = "/org/bluez/phonemouse"
AGENT_PATH = APP_PATH + "/agent"
ADV_PATH = APP_PATH + "/adv0"
DEVICE_NAME = "Laptop Mouse"

# HID report map: one mouse report, ID 1.
# [buttons(5 bits + 3 pad), X int16, Y int16, wheel int8, horizontal pan int8]
REPORT_MAP = bytes([
    0x05, 0x01,        # Usage Page (Generic Desktop)
    0x09, 0x02,        # Usage (Mouse)
    0xA1, 0x01,        # Collection (Application)
    0x85, 0x01,        #   Report ID (1)
    0x09, 0x01,        #   Usage (Pointer)
    0xA1, 0x00,        #   Collection (Physical)
    0x05, 0x09,        #     Usage Page (Buttons)
    0x19, 0x01,        #     Usage Minimum (1)
    0x29, 0x05,        #     Usage Maximum (5)
    0x15, 0x00,        #     Logical Minimum (0)
    0x25, 0x01,        #     Logical Maximum (1)
    0x95, 0x05,        #     Report Count (5)
    0x75, 0x01,        #     Report Size (1)
    0x81, 0x02,        #     Input (Data, Var, Abs)
    0x95, 0x01,        #     Report Count (1)
    0x75, 0x03,        #     Report Size (3)
    0x81, 0x01,        #     Input (Const) - padding
    0x05, 0x01,        #     Usage Page (Generic Desktop)
    0x09, 0x30,        #     Usage (X)
    0x09, 0x31,        #     Usage (Y)
    0x16, 0x01, 0x80,  #     Logical Minimum (-32767)
    0x26, 0xFF, 0x7F,  #     Logical Maximum (32767)
    0x75, 0x10,        #     Report Size (16)
    0x95, 0x02,        #     Report Count (2)
    0x81, 0x06,        #     Input (Data, Var, Rel)
    0x09, 0x38,        #     Usage (Wheel)
    0x15, 0x81,        #     Logical Minimum (-127)
    0x25, 0x7F,        #     Logical Maximum (127)
    0x75, 0x08,        #     Report Size (8)
    0x95, 0x01,        #     Report Count (1)
    0x81, 0x06,        #     Input (Data, Var, Rel)
    0x05, 0x0C,        #     Usage Page (Consumer)
    0x0A, 0x38, 0x02,  #     Usage (AC Pan)
    0x15, 0x81,        #     Logical Minimum (-127)
    0x25, 0x7F,        #     Logical Maximum (127)
    0x75, 0x08,        #     Report Size (8)
    0x95, 0x01,        #     Report Count (1)
    0x81, 0x06,        #     Input (Data, Var, Rel)
    0xC0,              #   End Collection
    0xC0,              # End Collection
])

BTN_LEFT, BTN_RIGHT, BTN_MIDDLE, BTN_BACK, BTN_FWD = 1, 2, 4, 8, 16

# Bluetooth address of the paired phone, saved after it first subscribes.
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
                          "edgehop")
PHONE_FILE = os.path.join(CONFIG_DIR, "phone")
# Last speed set with +/-, so it sticks between runs. Speed multiplies the
# mouse's raw counts; 1.0 = exactly what the phone gets over a USB cable.
SPEED_FILE = os.path.join(CONFIG_DIR, "mouse-speed")
DEFAULT_SPEED = 1.0
# Phone size along the crossing axis, set with the calibrate key.
EXTENT_FILE = os.path.join(CONFIG_DIR, "phone-extent")
DEFAULT_EXTENT = 1600


def _read_float(path, default, lo, hi):
    try:
        with open(path) as f:
            return min(hi, max(lo, float(f.read().strip())))
    except (OSError, ValueError):
        return default


def _write_float(path, value):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(path, "w") as f:
            f.write(f"{value:.3f}\n")
    except OSError:
        pass


# Which screen edge the phone sits beyond.
EDGE_FILE = os.path.join(CONFIG_DIR, "edge")


def _read_text(path, default):
    try:
        with open(path) as f:
            return f.read().strip() or default
    except OSError:
        return default


def _write_text(path, value):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(path, "w") as f:
            f.write(value + "\n")
    except OSError:
        pass


def load_speed():
    return _read_float(SPEED_FILE, DEFAULT_SPEED, 0.1, 8.0)


def save_speed(speed):
    _write_float(SPEED_FILE, speed)


def log(msg):
    # \r so lines start at column 0 while the terminal is in cbreak mode.
    sys.stdout.write("\r" + msg + "\n")
    sys.stdout.flush()


def to_bytes_array(value):
    return dbus.Array([dbus.Byte(b) for b in value], signature="y")


# --------------------------------------------------------------------------
# GATT server objects (BlueZ external GATT application)
# --------------------------------------------------------------------------
class Application(dbus.service.Object):
    def __init__(self, bus, path=APP_PATH):
        self.path = path
        self.services = []
        super().__init__(bus, self.path)

    def get_path(self):
        return dbus.ObjectPath(self.path)

    @dbus.service.method(OM_IFACE, out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self):
        objects = {}
        for s in self.services:
            objects[s.get_path()] = s.get_properties()
            for c in s.characteristics:
                objects[c.get_path()] = c.get_properties()
                for d in c.descriptors:
                    objects[d.get_path()] = d.get_properties()
        return objects


class Service(dbus.service.Object):
    def __init__(self, app, index, uuid):
        self.path = f"{app.path}/service{index}"
        self.bus = app._connection
        self.uuid = uuid
        self.characteristics = []
        super().__init__(self.bus, self.path)
        app.services.append(self)

    def get_path(self):
        return dbus.ObjectPath(self.path)

    def get_properties(self):
        return {SERVICE_IFACE: {
            "UUID": self.uuid,
            "Primary": True,
            "Characteristics": dbus.Array(
                [c.get_path() for c in self.characteristics], signature="o"),
        }}

    @dbus.service.method(PROP_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        return self.get_properties()[SERVICE_IFACE]


class Characteristic(dbus.service.Object):
    def __init__(self, service, index, uuid, flags, value=b""):
        self.path = f"{service.path}/char{index}"
        self.service = service
        self.uuid = uuid
        self.flags = flags
        self.value = bytes(value)
        self.descriptors = []
        self.notifying = False
        self.on_notify_change = None
        super().__init__(service.bus, self.path)
        service.characteristics.append(self)

    def get_path(self):
        return dbus.ObjectPath(self.path)

    def get_properties(self):
        return {CHRC_IFACE: {
            "Service": self.service.get_path(),
            "UUID": self.uuid,
            "Flags": self.flags,
            "Descriptors": dbus.Array(
                [d.get_path() for d in self.descriptors], signature="o"),
        }}

    @dbus.service.method(PROP_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        return self.get_properties()[CHRC_IFACE]

    @dbus.service.method(CHRC_IFACE, in_signature="a{sv}", out_signature="ay")
    def ReadValue(self, options):
        offset = int(options.get("offset", 0))
        return to_bytes_array(self.value[offset:])

    @dbus.service.method(CHRC_IFACE, in_signature="aya{sv}")
    def WriteValue(self, value, options):
        self.value = bytes(value)

    @dbus.service.method(CHRC_IFACE)
    def StartNotify(self):
        if not self.notifying:
            self.notifying = True
            if self.on_notify_change:
                self.on_notify_change(True)

    @dbus.service.method(CHRC_IFACE)
    def StopNotify(self):
        if self.notifying:
            self.notifying = False
            if self.on_notify_change:
                self.on_notify_change(False)

    @dbus.service.signal(PROP_IFACE, signature="sa{sv}as")
    def PropertiesChanged(self, interface, changed, invalidated):
        pass

    def notify(self, value):
        # Always emit: BlueZ forwards it to every client whose subscription
        # (CCC) is on, including a bonded phone whose subscription BlueZ
        # restored from storage without calling StartNotify on us.
        self.value = bytes(value)
        self.PropertiesChanged(CHRC_IFACE, {"Value": to_bytes_array(self.value)}, [])


class Descriptor(dbus.service.Object):
    def __init__(self, chrc, index, uuid, flags, value=b""):
        self.path = f"{chrc.path}/desc{index}"
        self.chrc = chrc
        self.uuid = uuid
        self.flags = flags
        self.value = bytes(value)
        super().__init__(chrc.service.bus, self.path)
        chrc.descriptors.append(self)

    def get_path(self):
        return dbus.ObjectPath(self.path)

    def get_properties(self):
        return {DESC_IFACE: {
            "Characteristic": self.chrc.get_path(),
            "UUID": self.uuid,
            "Flags": self.flags,
        }}

    @dbus.service.method(PROP_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        return self.get_properties()[DESC_IFACE]

    @dbus.service.method(DESC_IFACE, in_signature="a{sv}", out_signature="ay")
    def ReadValue(self, options):
        offset = int(options.get("offset", 0))
        return to_bytes_array(self.value[offset:])


def build_gatt(app):
    # HID service. Reads of the report map / report require an encrypted
    # link, which makes Android bond (pair) with us.
    hid = Service(app, 0, "1812")
    Characteristic(hid, 0, "2a4a", ["read"],                    # HID Information
                   bytes([0x11, 0x01, 0x00, 0x02]))             # v1.11, normally connectable
    Characteristic(hid, 1, "2a4b", ["read", "encrypt-read"], REPORT_MAP)  # Report Map
    Characteristic(hid, 2, "2a4c", ["write-without-response"], b"\x00")    # HID Control Point
    Characteristic(hid, 3, "2a4e", ["read", "write-without-response"], b"\x01")  # Protocol Mode = report
    report = Characteristic(hid, 4, "2a4d", ["read", "notify", "encrypt-read"],
                            bytes(7))                           # Input Report
    Descriptor(report, 0, "2908", ["read"], bytes([0x01, 0x01]))  # Report Reference: ID 1, input

    battery = Service(app, 1, "180f")
    Characteristic(battery, 0, "2a19", ["read", "notify"], bytes([100]))
    return report


class Advertisement(dbus.service.Object):
    def __init__(self, bus):
        self.path = ADV_PATH
        super().__init__(bus, self.path)

    def get_path(self):
        return dbus.ObjectPath(self.path)

    def get_properties(self):
        return {AD_IFACE: {
            "Type": "peripheral",
            "ServiceUUIDs": dbus.Array(["1812"], signature="s"),
            "Appearance": dbus.UInt16(0x03C2),  # HID mouse
            "LocalName": DEVICE_NAME,
            "Discoverable": dbus.Boolean(True),
        }}

    @dbus.service.method(PROP_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        return self.get_properties()[AD_IFACE]

    @dbus.service.method(AD_IFACE)
    def Release(self):
        pass


class Agent(dbus.service.Object):
    """Pairing agent: shows the 6-digit code and asks y/n in the terminal."""

    def __init__(self, bus, controller):
        self.ctl = controller
        super().__init__(bus, AGENT_PATH)

    @dbus.service.method(AGENT_IFACE)
    def Release(self):
        pass

    @dbus.service.method(AGENT_IFACE, in_signature="ou", async_callbacks=("ok", "err"))
    def RequestConfirmation(self, device, passkey, ok, err):
        self.ctl.ask_pairing(device, f"code {passkey:06d}", ok, err)

    @dbus.service.method(AGENT_IFACE, in_signature="o", async_callbacks=("ok", "err"))
    def RequestAuthorization(self, device, ok, err):
        self.ctl.ask_pairing(device, "no code", ok, err)

    @dbus.service.method(AGENT_IFACE, in_signature="os")
    def AuthorizeService(self, device, uuid):
        return

    @dbus.service.method(AGENT_IFACE, in_signature="o", out_signature="s")
    def RequestPinCode(self, device):
        raise dbus.DBusException("org.bluez.Error.Rejected", "PIN pairing not supported")

    @dbus.service.method(AGENT_IFACE, in_signature="o", out_signature="u")
    def RequestPasskey(self, device):
        raise dbus.DBusException("org.bluez.Error.Rejected", "passkey entry not supported")

    @dbus.service.method(AGENT_IFACE, in_signature="ouq")
    def DisplayPasskey(self, device, passkey, entered):
        log(f"Passkey: {passkey:06d}")

    @dbus.service.method(AGENT_IFACE, in_signature="os")
    def DisplayPinCode(self, device, pincode):
        log(f"PIN: {pincode}")

    @dbus.service.method(AGENT_IFACE)
    def Cancel(self):
        self.ctl.cancel_pairing()


# --------------------------------------------------------------------------
# Controller: state, input handling, report sending
# --------------------------------------------------------------------------
HELP = """
Push the cursor off the screen edge towards the phone to control it; push
back past the phone's edge to return. Keys (terminal must be focused):
  e          edge hand-off on/off
  c          calibrate: on the phone, rest the cursor at the far side, press c
  Tab        switch DESK <-> PHONE by hand (DESK = connected but idle)
  arrows/WASD move cursor            space  left click     h  hold/release left (drag)
  r          right click (= Back)    m      middle click   k / j  scroll up / down
  + / -      speed up / down         g      use the real mouse (grab) on/off
  ?          this help               q      quit
"""


class Controller:
    def __init__(self, bus, adapter_path, report, mouse_path):
        self.bus = bus
        self.adapter_path = adapter_path
        self.adapter = dbus.Interface(bus.get_object(BLUEZ, adapter_path), PROP_IFACE)
        self.report = report
        self.report.on_notify_change = self.on_notify_change
        self.mouse_path = mouse_path

        self.loop = GLib.MainLoop()
        self.phone_mode = False
        self.buttons = 0
        self.held_left = False
        self.speed = load_speed()
        self.key_step = 25
        self.dx = self.dy = 0.0
        self.wheel = 0
        self.pan = 0
        self.pending_pair = None
        self.grabbed = None
        self.grab_watch = None
        self.old_pairable = None
        self.tty_state = None
        self.stopped = False
        self.suspended = False  # stopped for a suspend; restarts after waking
        self.sleep_fd = None
        self.adv = None
        self.app = None
        self.edge = None  # EdgeHop, when screen-edge hand-off is on
        self.phone_link = False  # known phone connected (see phone_ready)
        self.last_ready = False
        self.nudge_app = None  # dummy GATT app toggled to make the phone resubscribe
        self.nudge_registered = False
        self.nudging = False
        self.nudge_tries = 0
        self.relinked = False  # dropped the link once to force a fresh resubscribe
        # This link has been checked to really carry reports. report.notifying
        # mirrors BlueZ (only StartNotify/StopNotify change it); BlueZ may keep
        # it on across a reconnect, so every new link gets one nudge first.
        self.link_checked = False
        self.raw_dev = None  # USB mouse read directly while the cursor is on the phone
        self.raw_watch = None
        self.flush_src = None  # 8 ms send timer, only runs while on the phone
        self.tray = None  # Tray, in --tray (background) mode
        self.always_pairable = True  # terminal mode; tray mode pairs on request
        self.pairing_timer = None
        self.connection_on = True  # advertising so the phone can connect

    # ---- status -------------------------------------------------------
    def status(self):
        link = "phone connected" if self.phone_ready() else "waiting for phone"
        mode = "PHONE" if self.phone_mode else "DESK"
        grab = " | real mouse" if self.grabbed else ""
        if self.edge is None:
            edge = "off"
        else:
            edge = f"{self.edge.edge} edge" if self.edge.enabled else "off"
        log(f"[{link}] mode={mode} edge={edge} speed={self.speed:.2f}{grab}")
        if self.tray:
            self.tray.update()

    # ---- settings changed from the tray ------------------------------
    def set_speed(self, speed):
        self.speed = min(8.0, max(0.1, speed))
        save_speed(self.speed)
        self.status()

    def set_edge_side(self, side):
        _write_text(EDGE_FILE, side)
        if self.edge:
            self.edge.set_side(side)
        self.status()

    def calibrate_soon(self, delay=5):
        """Tray can't be clicked while the cursor is on the phone, so wait."""
        def go():
            extent = self.edge.calibrate() if self.edge else None
            if extent:
                _write_float(EXTENT_FILE, extent)
            if self.tray:
                self.tray.notify("Calibrated" if extent else "Calibration skipped",
                                 f"Phone is {extent:.0f} units across." if extent else
                                 "Move onto the phone and rest the cursor at its far side "
                                 "before the countdown ends.")
            return False
        GLib.timeout_add_seconds(delay, go)

    def start_pairing(self, seconds=120):
        """Accept a new phone for a while (tray mode)."""
        self.adapter.Set(ADAPTER_IFACE, "Pairable", dbus.Boolean(True))
        if self.pairing_timer:
            GLib.source_remove(self.pairing_timer)
        self.pairing_timer = GLib.timeout_add_seconds(seconds, self.stop_pairing)
        if not self.connection_on:
            self.set_connection(True)
        log(f"Pairing open for {seconds} s.")

    def stop_pairing(self):
        self.pairing_timer = None
        if not self.always_pairable:
            try:
                self.adapter.Set(ADAPTER_IFACE, "Pairable", dbus.Boolean(False))
            except dbus.DBusException:
                pass
        return False

    def set_connection(self, on):
        """On: advertise so the phone can (re)connect. Off: drop the phone and
        stop advertising, so it stays disconnected until switched back on."""
        self.connection_on = on
        ad_mgr = dbus.Interface(self.bus.get_object(BLUEZ, self.adapter_path), AD_MANAGER_IFACE)
        if on:
            self.restart_advertising()
        else:
            try:
                ad_mgr.UnregisterAdvertisement(self.adv.get_path())
            except dbus.DBusException:
                pass
            self.reset_phone_link("Connection off")
        self.status()

    # ---- edge hand-off callbacks (from EdgeHop) ------------------------
    def edge_enter(self, direction):
        self.set_phone_mode(True, quiet=True)
        if not self.phone_mode:
            return
        self.dx = self.dy = 0
        # Pin the phone cursor against the edge we came in through, so the
        # laptop knows where it is (Android has no "move to x,y" for mice).
        for _ in range(8):
            self.send(-direction[0] * 4000, -direction[1] * 4000)
        self.watch_raw(True)
        log("-> phone")

    def edge_motion(self, dx, dy):
        self.dx += dx
        self.dy += dy

    def edge_button(self, bit, pressed):
        self.set_buttons(self.buttons | bit if pressed else self.buttons & ~bit)

    def edge_wheel(self, wheel, pan):
        self.wheel += wheel
        self.pan += pan

    def edge_leave(self):
        self.watch_raw(False)
        if self.phone_mode:
            self.set_phone_mode(False, quiet=True)
            log("<- laptop")

    # ---- knowing which device is the phone ----------------------------
    def saved_phone(self):
        try:
            with open(PHONE_FILE) as f:
                return f.read().strip() or None
        except OSError:
            return None

    def connected_phones(self):
        """Paired, connected devices that are (probably) our phone."""
        saved = self.saved_phone()
        om = dbus.Interface(self.bus.get_object(BLUEZ, "/"), OM_IFACE)
        for path, ifaces in om.GetManagedObjects().items():
            d = ifaces.get(DEVICE_IFACE)
            if not d or not d.get("Paired") or not d.get("Connected"):
                continue
            if not str(path).startswith(self.adapter_path + "/"):
                continue
            if saved:
                if str(d.get("Address", "")) != saved:
                    continue
            elif str(d.get("Icon", "")).startswith(("audio", "input", "video")):
                continue  # headphones, speakers, keyboards...
            yield path, d

    def remember_phone(self):
        if self.saved_phone():
            return
        phones = list(self.connected_phones())
        if len(phones) == 1:
            os.makedirs(os.path.dirname(PHONE_FILE), exist_ok=True)
            with open(PHONE_FILE, "w") as f:
                f.write(str(phones[0][1].get("Address", "")) + "\n")

    def reset_phone_link(self, why):
        """Drop the phone's link so it reconnects to the current mouse service.
        Otherwise a phone that stayed connected across a restart keeps its old
        subscription and never subscribes to the new one."""
        dropped = False
        for path, d in list(self.connected_phones()):
            try:
                dbus.Interface(self.bus.get_object(BLUEZ, path), DEVICE_IFACE).Disconnect()
                log(f"{why}: dropped link to {d.get('Alias', path)}.")
                dropped = True
            except dbus.DBusException:
                pass
        if dropped:
            self.link_checked = False
            self.update_ready()

    def phone_ready(self):
        """The phone is subscribed to mouse reports, so they actually arrive."""
        return bool(self.report.notifying) and self.link_checked

    def refresh_phone_link(self):
        """Called shortly after a device (dis)connects."""
        try:
            self.phone_link = bool(self.saved_phone()) and any(True for _ in self.connected_phones())
        except dbus.DBusException:
            self.phone_link = False
        if not self.phone_link:
            self.link_checked = False
        if self.phone_link and not self.link_checked and not self.nudging:
            self.nudging = True
            self.nudge_tries = 0
            self.retry_nudge()
        self.update_ready()
        return False  # also used as a one-shot GLib callback

    def retry_nudge(self):
        """Nudge until the phone resubscribes: the phone sometimes ignores the
        first 'Service Changed' if it arrives while it's still setting up the
        link. After a few tries, drop the link once so the phone reconnects
        from scratch."""
        if not self.phone_link or self.link_checked:
            self.nudging = False
            return False
        if self.nudge_tries > 0 and self.report.notifying:
            # Nudged at least once and BlueZ has the phone subscribed.
            self.link_checked = True
            self.nudging = False
            self.update_ready()
            return False
        if self.nudge_tries < 4:
            self.nudge_tries += 1
            self.nudge_phone()
            GLib.timeout_add(2000 if self.nudge_tries == 1 else 3000, self.retry_nudge)
            return False
        self.nudging = False
        if not self.relinked:
            self.relinked = True
            self.reset_phone_link("Phone didn't resubscribe; reconnecting it")
            return False
        log("Phone is connected but not taking mouse reports. "
            "Unpair 'Laptop Mouse' on the phone and pair again.")
        if self.tray:
            self.tray.notify("Phone isn't receiving the mouse",
                             "Unpair 'Laptop Mouse' on the phone, then use 'Pair a phone...'.")
        return False

    def reregister_hid(self):
        mgr = dbus.Interface(self.bus.get_object(BLUEZ, self.adapter_path), GATT_MANAGER_IFACE)
        self.report.notifying = False  # BlueZ forgets it along with the app

        def register(*_):
            mgr.RegisterApplication(APP_PATH, dbus.Dictionary({}, signature="sv"),
                                    reply_handler=lambda: None,
                                    error_handler=lambda e: log(f"Re-registering mouse service failed: {e}"))

        mgr.UnregisterApplication(APP_PATH, reply_handler=register, error_handler=register)

    def nudge_phone(self):
        """Make a bonded phone subscribe again.

        A bonded phone turns on report notifications once and assumes they
        stay on (real mice remember that), but BlueZ forgets it whenever the
        link drops. So after a restart the phone waits for reports that BlueZ
        never sends. Adding or removing a tiny dummy service makes BlueZ send
        the phone a 'Service Changed' indication; the phone then re-reads our
        services and subscribes again, which calls StartNotify on us."""
        mgr = dbus.Interface(self.bus.get_object(BLUEZ, self.adapter_path), GATT_MANAGER_IFACE)
        if self.nudge_registered:
            mgr.UnregisterApplication(self.nudge_app.get_path(),
                                      reply_handler=lambda: None, error_handler=lambda e: None)
        else:
            mgr.RegisterApplication(self.nudge_app.get_path(), dbus.Dictionary({}, signature="sv"),
                                    reply_handler=lambda: None,
                                    error_handler=lambda e: log(f"Nudge failed: {e}"))
        self.nudge_registered = not self.nudge_registered
        log("Asking the phone to refresh the mouse connection...")


    def update_ready(self):
        ready = self.phone_ready()
        if ready == self.last_ready:
            return
        self.last_ready = ready
        if ready:
            log("Phone ready.")
            # Ask GNOME for the screen edge only now that it's actually needed
            # (it can't remember the answer, so this keeps the dialog rare).
            if self.edge and self.edge.wanted:
                self.edge.start()
        else:
            log("Phone gone (disconnected?).")
            self.set_phone_mode(False, quiet=True)
        if self.edge:
            self.edge.sync()
        self.status()

    def on_notify_change(self, on):
        if on:
            log("Phone subscribed to mouse reports.")
            self.relinked = False
            self.link_checked = True
            try:
                self.remember_phone()
            except (dbus.DBusException, OSError):
                pass
        self.update_ready()

    def on_device_props(self, interface, changed, invalidated, path=None):
        if self.stopped:
            return  # suspending/stopped: a fresh start handles everything
        if interface == ADAPTER_IFACE and path == self.adapter_path and changed.get("Powered"):
            # Adapter came back (e.g. after a resume): advertise again.
            GLib.timeout_add(1000, self.restart_advertising)
            return
        if interface != DEVICE_IFACE or "Connected" not in changed:
            return
        try:
            props = dbus.Interface(self.bus.get_object(BLUEZ, path), PROP_IFACE)
            name = props.Get(DEVICE_IFACE, "Alias")
            address = str(props.Get(DEVICE_IFACE, "Address"))
            icon = str(props.Get(DEVICE_IFACE, "Icon")) if "Icon" in props.GetAll(DEVICE_IFACE) else ""
        except dbus.DBusException:
            # BlueZ can be too busy to answer right after a resume; the
            # address is also in the object path (.../dev_28_72_C6_...).
            tail = str(path).rsplit("/", 1)[-1]
            address = tail[4:].replace("_", ":") if tail.startswith("dev_") else ""
            name, icon = address or path, ""
        saved = self.saved_phone()
        is_phone = (address == saved) if saved else not icon.startswith(("audio", "input", "video"))
        if changed["Connected"]:
            log(f"Bluetooth connected: {name}")
            if is_phone:
                self.link_checked = False  # new link: nudge before trusting it
                self.update_ready()
            # Give the link a moment to encrypt before sending reports.
            GLib.timeout_add(1500, self.refresh_phone_link)
        else:
            log(f"Bluetooth disconnected: {name}")
            if is_phone:
                # Make the next link start exactly like a fresh run (which is
                # reliable): re-register the mouse service so BlueZ forgets
                # the old subscription, and the phone must subscribe anew.
                self.link_checked = False
                self.reregister_hid()
            self.refresh_phone_link()
            # Make sure we're advertising again so the phone can come back.
            GLib.timeout_add(500, self.restart_advertising)

    # ---- pairing ------------------------------------------------------
    def ask_pairing(self, device, info, ok, err):
        try:
            props = dbus.Interface(self.bus.get_object(BLUEZ, device), PROP_IFACE)
            name = props.Get(DEVICE_IFACE, "Alias")
        except dbus.DBusException:
            name = device
        self.pending_pair = (ok, err)
        if self.tray:
            self.tray.ask_pairing(name, info, self.answer_pairing)
            return
        log(f">>> Pairing request from '{name}' ({info}). Check the code matches the phone, then press y / n.")

    def cancel_pairing(self):
        if self.pending_pair:
            log("Pairing cancelled.")
        self.pending_pair = None
        if self.tray:
            self.tray.close_dialog()

    def answer_pairing(self, yes):
        if not self.pending_pair:
            return
        ok, err = self.pending_pair
        self.pending_pair = None
        if yes:
            ok()
            log("Pairing accepted.")
            if self.pairing_timer:  # one phone per "Pair a phone" click
                GLib.source_remove(self.pairing_timer)
                self.stop_pairing()
        else:
            err(dbus.DBusException("org.bluez.Error.Rejected", "Rejected by user"))
            log("Pairing rejected.")

    # ---- reports ------------------------------------------------------
    def send(self, dx=0, dy=0, wheel=0, pan=0):
        dx = max(-32767, min(32767, int(dx)))
        dy = max(-32767, min(32767, int(dy)))
        wheel = max(-127, min(127, int(wheel)))
        pan = max(-127, min(127, int(pan)))
        data = bytes([self.buttons & 0x1F]) + dx.to_bytes(2, "little", signed=True) \
            + dy.to_bytes(2, "little", signed=True) \
            + wheel.to_bytes(1, "little", signed=True) + pan.to_bytes(1, "little", signed=True)
        self.report.notify(data)

    def flush(self):
        """Send accumulated motion. Runs every 8 ms so a 1000 Hz mouse
        doesn't flood the Bluetooth link."""
        ix, iy = int(self.dx), int(self.dy)
        if ix or iy or self.wheel or self.pan:
            self.dx -= ix
            self.dy -= iy
            self.send(ix, iy, self.wheel, self.pan)
            self.wheel = self.pan = 0
        return True

    def set_buttons(self, buttons):
        if buttons != self.buttons:
            self.buttons = buttons
            self.flush()
            self.send()

    def click(self, bit):
        self.set_buttons(self.buttons | bit)
        GLib.timeout_add(40, lambda: (self.set_buttons(self.buttons & ~bit), False)[1])

    def set_phone_mode(self, on, quiet=False):
        if on and not self.phone_ready():
            log("Phone isn't connected yet - pair/connect first.")
            return
        self.phone_mode = on
        if on and not self.flush_src:
            self.flush_src = GLib.timeout_add(8, self.flush)
        if not on:
            self.held_left = False
            self.set_buttons(0)
            self.dx = self.dy = 0
            self.wheel = self.pan = 0
            if self.flush_src:
                GLib.source_remove(self.flush_src)
                self.flush_src = None
            if self.grabbed:
                self.release_mouse()
            if self.edge and self.edge.captured:
                self.edge.release()
        if not quiet:
            self.status()

    # ---- real mouse (evdev grab) --------------------------------------
    def find_mouse(self):
        if evdev is None:
            log("python3-evdev not installed.")
            return None
        if self.mouse_path:
            return evdev.InputDevice(self.mouse_path)
        candidates = []
        for p in evdev.list_devices():
            try:
                d = evdev.InputDevice(p)
            except OSError:
                continue
            caps = d.capabilities()
            rel = caps.get(ecodes.EV_REL, [])
            keys = caps.get(ecodes.EV_KEY, [])
            name = d.name.lower()
            if (ecodes.REL_X in rel and ecodes.BTN_LEFT in keys and ecodes.EV_ABS not in caps
                    and "virtual" not in name and "ydotool" not in name):
                score = 2 if any(s in name for s in ("g360", "gaming")) else 1
                candidates.append((score, d))
            else:
                d.close()
        if not candidates:
            return None
        candidates.sort(key=lambda c: -c[0])
        for _, d in candidates[1:]:
            d.close()
        return candidates[0][1]

    # ---- raw mouse input for edge hand-off -----------------------------
    def start_raw_input(self):
        """While the cursor is on the phone, read the USB mouse's raw counts
        (no GNOME acceleration) - exactly what the phone would get over a USB
        cable. The device is only watched while on the phone, so moving the
        mouse on the laptop costs nothing."""
        dev = self.find_mouse()
        if not dev:
            log("No USB mouse readable - using GNOME's (accelerated) pointer input instead.")
            return
        self.raw_dev = dev
        log(f"Phone gets raw input from '{dev.name}'.")

    def watch_raw(self, on):
        if on and self.raw_dev and not self.raw_watch:
            try:  # drop whatever piled up while we weren't listening
                while self.raw_dev.read_one() is not None:
                    pass
            except OSError:
                pass
            self.raw_watch = GLib.io_add_watch(self.raw_dev.fd,
                                               GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
                                               self.on_raw_input)
        elif not on and self.raw_watch:
            GLib.source_remove(self.raw_watch)
            self.raw_watch = None

    def on_raw_input(self, fd, cond):
        edge = self.edge
        try:
            for ev in self.raw_dev.read():
                if not (edge and edge.captured):
                    continue
                if ev.type == ecodes.EV_REL:
                    if ev.code == ecodes.REL_X:
                        edge.feed("motion", ev.value, 0)
                    elif ev.code == ecodes.REL_Y:
                        edge.feed("motion", 0, ev.value)
                    elif ev.code == ecodes.REL_WHEEL:
                        edge.feed("wheel", 0, -ev.value)  # feed() uses libei's +down
                    elif ev.code == ecodes.REL_HWHEEL:
                        edge.feed("wheel", ev.value, 0)
                elif ev.type == ecodes.EV_KEY and ev.value in (0, 1):
                    edge.feed("button", ev.code, ev.value == 1)
        except BlockingIOError:
            pass
        except OSError:
            log("USB mouse unplugged - falling back to GNOME's pointer input.")
            self.raw_dev = None
            self.raw_watch = None
            return False
        return True

    def grab_mouse(self):
        if not self.phone_ready():
            log("Phone isn't connected yet.")
            return
        dev = self.find_mouse()
        if not dev:
            log("No USB mouse found (pass --mouse /dev/input/eventN).")
            return
        try:
            dev.grab()
        except OSError as e:
            log(f"Couldn't grab {dev.path}: {e}")
            return
        self.grabbed = dev
        self.grab_watch = GLib.io_add_watch(dev.fd, GLib.IO_IN, self.on_mouse_event)
        self.set_phone_mode(True, quiet=True)
        log(f"Grabbed '{dev.name}' - it now moves the phone cursor. Press g (or Tab) to give it back.")
        self.status()

    def release_mouse(self):
        if self.grab_watch:
            GLib.source_remove(self.grab_watch)
            self.grab_watch = None
        if self.grabbed:
            try:
                self.grabbed.ungrab()
            except OSError:
                pass
            self.grabbed.close()
            self.grabbed = None
            log("Real mouse released back to the laptop.")

    def on_mouse_event(self, fd, cond):
        btn_map = {ecodes.BTN_LEFT: BTN_LEFT, ecodes.BTN_RIGHT: BTN_RIGHT,
                   ecodes.BTN_MIDDLE: BTN_MIDDLE, ecodes.BTN_SIDE: BTN_BACK,
                   ecodes.BTN_EXTRA: BTN_FWD}
        try:
            for ev in self.grabbed.read():
                if ev.type == ecodes.EV_REL:
                    if ev.code == ecodes.REL_X:
                        self.dx += ev.value * self.speed
                    elif ev.code == ecodes.REL_Y:
                        self.dy += ev.value * self.speed
                    elif ev.code == ecodes.REL_WHEEL:
                        self.wheel += ev.value
                    elif ev.code == ecodes.REL_HWHEEL:
                        self.pan += ev.value
                elif ev.type == ecodes.EV_KEY and ev.code in btn_map:
                    bit = btn_map[ev.code]
                    self.set_buttons(self.buttons | bit if ev.value else self.buttons & ~bit)
        except BlockingIOError:
            pass
        except OSError:
            log("Mouse unplugged.")
            self.grab_watch = None
            self.grabbed = None
            return False
        return True

    # ---- keyboard -----------------------------------------------------
    def on_stdin(self, fd, cond):
        data = os.read(fd, 64).decode(errors="ignore")
        i = 0
        while i < len(data):
            if data.startswith("\x1b[", i) and i + 2 < len(data):
                self.handle_key({"A": "UP", "B": "DOWN", "C": "RIGHT", "D": "LEFT"}.get(data[i + 2], ""))
                i += 3
            else:
                self.handle_key(data[i])
                i += 1
        return True

    def handle_key(self, k):
        if self.pending_pair and k.lower() in ("y", "n"):
            self.answer_pairing(k.lower() == "y")
            return
        if k == "q":
            self.loop.quit()
            return
        if k == "?":
            log(HELP)
            self.status()
            return
        if k == "\t":
            self.set_phone_mode(not self.phone_mode)
            return
        if k == "c":
            if self.edge:
                extent = self.edge.calibrate()
                if extent:
                    _write_float(EXTENT_FILE, extent)
            return
        if k == "e":
            if self.edge:
                self.edge.toggle()
            else:
                log("Edge hand-off is off (started with --edge off).")
            return
        if k == "g":
            if self.grabbed:
                self.release_mouse()
                self.status()
            else:
                self.grab_mouse()
            return
        if k in "+=":
            self.speed = min(8.0, self.speed * 1.15)
            save_speed(self.speed)
            self.status()
            return
        if k in "-_":
            self.speed = max(0.1, self.speed / 1.15)
            save_speed(self.speed)
            self.status()
            return

        if not self.phone_mode:
            return  # DESK mode: keys do nothing on the phone
        step = self.key_step * self.speed
        moves = {"UP": (0, -1), "w": (0, -1), "DOWN": (0, 1), "s": (0, 1),
                 "LEFT": (-1, 0), "a": (-1, 0), "RIGHT": (1, 0), "d": (1, 0)}
        if k in moves:
            mx, my = moves[k]
            self.dx += mx * step
            self.dy += my * step
        elif k == " ":
            self.click(BTN_LEFT)
        elif k == "h":
            self.held_left = not self.held_left
            self.set_buttons(self.buttons | BTN_LEFT if self.held_left else self.buttons & ~BTN_LEFT)
            log("Left button HELD (move to drag, h to release)" if self.held_left else "Left button released")
        elif k == "r":
            self.click(BTN_RIGHT)
        elif k == "m":
            self.click(BTN_MIDDLE)
        elif k == "k":
            self.wheel += 1
        elif k == "j":
            self.wheel -= 1

    # ---- lifecycle ----------------------------------------------------
    def restart_advertising(self, attempt=0):
        """(Re)start advertising. Retries for a while, because right after a
        resume the adapter isn't ready yet and BlueZ refuses."""
        if not self.connection_on:
            return False
        ad_mgr = dbus.Interface(self.bus.get_object(BLUEZ, self.adapter_path), AD_MANAGER_IFACE)
        try:
            ad_mgr.UnregisterAdvertisement(self.adv.get_path())
        except dbus.DBusException:
            pass

        def failed(e):
            # A few quick retries; the adapter's Powered signal covers the rest.
            if attempt < 5:
                GLib.timeout_add_seconds(3, lambda: self.restart_advertising(attempt + 1))
            else:
                log(f"Advertising restart failed: {e}")

        try:
            ad_mgr.RegisterAdvertisement(
                self.adv.get_path(), dbus.Dictionary({}, signature="sv"),
                reply_handler=lambda: attempt and log(f"Advertising as '{DEVICE_NAME}' again."),
                error_handler=failed)
        except (dbus.DBusException, ValueError) as e:  # never let a retry die silently
            failed(e)
        return False

    def start(self):
        self.adapter.Set(ADAPTER_IFACE, "Powered", dbus.Boolean(True))
        self.old_pairable = bool(self.adapter.Get(ADAPTER_IFACE, "Pairable"))
        if self.always_pairable:
            self.adapter.Set(ADAPTER_IFACE, "Pairable", dbus.Boolean(True))
        self.reset_phone_link("Fresh start")

        self.agent = Agent(self.bus, self)
        agent_mgr = dbus.Interface(self.bus.get_object(BLUEZ, "/org/bluez"), AGENT_MANAGER_IFACE)
        agent_mgr.RegisterAgent(AGENT_PATH, "DisplayYesNo")
        agent_mgr.RequestDefaultAgent(AGENT_PATH)

        gatt_mgr = dbus.Interface(self.bus.get_object(BLUEZ, self.adapter_path), GATT_MANAGER_IFACE)
        gatt_mgr.RegisterApplication(
            APP_PATH, dbus.Dictionary({}, signature="sv"),
            reply_handler=lambda: log("HID mouse service registered."),
            error_handler=self.fatal("Registering GATT service failed"))

        self.adv = Advertisement(self.bus)
        ad_mgr = dbus.Interface(self.bus.get_object(BLUEZ, self.adapter_path), AD_MANAGER_IFACE)
        ad_mgr.RegisterAdvertisement(
            self.adv.get_path(), dbus.Dictionary({}, signature="sv"),
            reply_handler=lambda: log(f"Advertising as '{DEVICE_NAME}'."),
            error_handler=self.fatal("Advertising failed"))

        self.bus.add_signal_receiver(
            self.on_device_props, dbus_interface=PROP_IFACE,
            signal_name="PropertiesChanged", path_keyword="path")

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for sig in (2, 15):  # SIGINT, SIGTERM
                GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, lambda: (self.loop.quit(), False)[1])

        if sys.stdin.isatty():
            self.tty_state = termios.tcgetattr(sys.stdin.fileno())
            tty.setcbreak(sys.stdin.fileno())
            GLib.io_add_watch(sys.stdin.fileno(), GLib.IO_IN, self.on_stdin)

    def fatal(self, what):
        def handler(e):
            log(f"{what}: {e}")
            self.loop.quit()
        return handler

    # ---- suspend: stop completely, start fresh after waking ------------
    def watch_sleep(self):
        """Hold a logind 'delay' lock so edgehop can let go of everything
        (screen edge, Bluetooth link, advertising) *before* the laptop sleeps,
        then let suspend continue at once. After waking, edgehop restarts
        itself from scratch, exactly like a fresh launch."""
        self.sleep_fd = None
        try:
            login = dbus.Interface(dbus.SystemBus().get_object(
                "org.freedesktop.login1", "/org/freedesktop/login1"), "org.freedesktop.login1.Manager")
            self.sleep_fd = login.Inhibit("sleep", "edgehop",
                                          "Disconnecting the phone mouse before sleep", "delay").take()
        except dbus.DBusException as e:
            log(f"Couldn't watch for suspend: {e}")
        self.bus.add_signal_receiver(self.on_prepare_for_sleep, signal_name="PrepareForSleep",
                                     dbus_interface="org.freedesktop.login1.Manager")

    def on_prepare_for_sleep(self, going):
        if going:
            log("Laptop is suspending: stopping edgehop.")
            self.suspended = True
            self.stop()
            if self.sleep_fd is not None:  # done: let the suspend go ahead now
                os.close(self.sleep_fd)
                self.sleep_fd = None
        elif self.suspended:
            log("Laptop woke up: starting edgehop fresh in 5 s.")
            GLib.timeout_add_seconds(5, self.restart_fresh)

    def restart_fresh(self):
        sys.stdout.flush()
        os.execv(sys.executable, [sys.executable, "-u"] + sys.argv)

    def stop(self):
        if self.stopped:
            return
        self.stopped = True
        if self.flush_src:
            GLib.source_remove(self.flush_src)
            self.flush_src = None
        self.watch_raw(False)
        if self.tty_state:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self.tty_state)
        if self.edge:
            self.edge.close()
        self.release_mouse()
        try:
            self.reset_phone_link("Shutting down")
        except dbus.DBusException:
            pass
        if self.nudge_registered:
            try:
                dbus.Interface(self.bus.get_object(BLUEZ, self.adapter_path), GATT_MANAGER_IFACE) \
                    .UnregisterApplication(self.nudge_app.get_path())
            except dbus.DBusException:
                pass
        for call in (
            lambda: dbus.Interface(self.bus.get_object(BLUEZ, self.adapter_path), AD_MANAGER_IFACE)
                .UnregisterAdvertisement(ADV_PATH),
            lambda: dbus.Interface(self.bus.get_object(BLUEZ, self.adapter_path), GATT_MANAGER_IFACE)
                .UnregisterApplication(APP_PATH),
            lambda: dbus.Interface(self.bus.get_object(BLUEZ, "/org/bluez"), AGENT_MANAGER_IFACE)
                .UnregisterAgent(AGENT_PATH),
            lambda: self.adapter.Set(ADAPTER_IFACE, "Pairable", dbus.Boolean(self.old_pairable)),
        ):
            try:
                call()
            except dbus.DBusException:
                pass
        log("Stopped. (The phone stays paired; it reconnects next time you run this.)")


def find_adapter(bus):
    om = dbus.Interface(bus.get_object(BLUEZ, "/"), OM_IFACE)
    for path, ifaces in om.GetManagedObjects().items():
        if GATT_MANAGER_IFACE in ifaces and AD_MANAGER_IFACE in ifaces:
            return path
    return None


def main():
    ap = argparse.ArgumentParser(description="Use this laptop as a Bluetooth mouse for a phone.")
    ap.add_argument("--mouse", help="evdev device of the real mouse, e.g. /dev/input/event5")
    ap.add_argument("--edge", choices=["right", "left", "top", "bottom", "off"], default=None,
                    help="screen edge the phone sits beyond (default: last one used, else right)")
    ap.add_argument("--phone-size", type=float, default=None,
                    help="how far the phone cursor travels across the phone, in mouse units, "
                         "used to know when you've come back over it. Normally set by "
                         "calibrating with 'c' (default: saved value, else %d)" % DEFAULT_EXTENT)
    ap.add_argument("--tray", action="store_true",
                    help="run in the background with a top-bar icon instead of terminal keys "
                         "(this is what the login service uses)")
    args = ap.parse_args()
    extent = args.phone_size or _read_float(EXTENT_FILE, DEFAULT_EXTENT, 100, 100000)
    edge_side = args.edge or _read_text(EDGE_FILE, "right")
    if edge_side not in ("right", "left", "top", "bottom", "off"):
        edge_side = "right"
    if args.edge and args.edge != "off":
        _write_text(EDGE_FILE, args.edge)

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    adapter_path = find_adapter(bus)
    if not adapter_path:
        sys.exit("No Bluetooth adapter with LE advertising + GATT server support found.")

    app = Application(bus)
    report = build_gatt(app)
    ctl = Controller(bus, adapter_path, report, args.mouse)
    ctl.app = app
    nudge = Application(bus, "/org/bluez/edgehopnudge")
    nudge_service = Service(nudge, 0, "8f2b3c4e-6a1d-4e0b-9c57-3d2e1f0a7b61")
    Characteristic(nudge_service, 0, "8f2b3c4e-6a1d-4e0b-9c57-3d2e1f0a7b62", ["read"], b"\x00")
    ctl.nudge_app = nudge
    if args.tray:
        try:
            from .tray import Tray
        except ImportError:
            from tray import Tray  # run as a plain script
        ctl.always_pairable = False  # pair only after "Pair a phone..." in the menu
        ctl.tray = Tray(ctl)
    try:
        ctl.start()
        ctl.watch_sleep()
        if not args.tray:
            log(HELP)
            log("On the phone: Settings > Connections > Bluetooth > scan, tap 'Laptop Mouse'.")
        if edge_side != "off":
            try:
                from .edge import EdgeHop
            except ImportError:
                from edge import EdgeHop  # run as a plain script
            ctl.edge = EdgeHop(ctl, edge_side, extent, log)
            # ctl.edge.start() happens when the phone first connects (update_ready)
            ctl.start_raw_input()
        ctl.status()
        ctl.loop.run()
    finally:
        ctl.stop()


if __name__ == "__main__":
    main()
