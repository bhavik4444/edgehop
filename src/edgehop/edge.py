"""
Screen-edge hand-off: push the cursor off one edge of the screen and it
continues on the phone; push it back and it returns to the laptop.

Uses the xdg-desktop-portal InputCapture portal (GNOME 45+, KDE 6.1+):
we ask the compositor for a "pointer barrier" along one outer edge of the
desktop. When the cursor hits it, the compositor stops moving its own
cursor and streams the pointer input to us over libei instead, so nothing
on the laptop sees those clicks. No fake monitor, no display settings, and
no window can ever end up "on the phone".

libei has no Python bindings packaged on Ubuntu, so it is called via ctypes.
"""
import ctypes
import os

import dbus
from gi.repository import GLib

PORTAL_BUS = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
IC_IFACE = "org.freedesktop.portal.InputCapture"
REQUEST_IFACE = "org.freedesktop.portal.Request"
SESSION_IFACE = "org.freedesktop.portal.Session"
PORTAL_CAP_POINTER = 2  # capture pointer only; the keyboard stays on the laptop

# libei event types / capabilities (libei 1.x ABI)
EI_EVENT_DISCONNECT = 2
EI_EVENT_SEAT_ADDED = 3
EI_EVENT_POINTER_MOTION = 300
EI_EVENT_BUTTON_BUTTON = 500
EI_EVENT_SCROLL_DELTA = 600
EI_EVENT_SCROLL_DISCRETE = 603
EI_CAP_POINTER = 1 << 0
EI_CAP_SCROLL = 1 << 4
EI_CAP_BUTTON = 1 << 5

# Linux input button codes -> bit in our HID report
LINUX_BUTTONS = {0x110: 1, 0x111: 2, 0x112: 4, 0x113: 8, 0x114: 16}

# Direction pointing from the laptop screen towards the phone.
EDGES = {"right": (1, 0), "left": (-1, 0), "top": (0, -1), "bottom": (0, 1)}

# App ID registered with the portal; matches packaging/<APP_ID>.desktop.
APP_ID = "io.github.bhavik4444.edgehop"

# Portal restore token, so GNOME remembers the input-capture permission.
TOKEN_FILE = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
                          "edgehop", "portal-token")


def _load_token():
    try:
        with open(TOKEN_FILE) as f:
            return f.read().strip() or None
    except OSError:
        return None


def _save_token(token):
    try:
        os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
        with open(TOKEN_FILE, "w") as f:
            f.write(token + "\n")
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass


# How far past the phone's edge you push to come back (raw mouse counts):
# enough that a quick flick at the edge doesn't bounce you back by accident.
RETURN_MARGIN = 150


class LibEI:
    """Minimal libei receiver: binds pointer/button/scroll and reports events."""

    def __init__(self, fd, handler):
        lib = ctypes.CDLL("libei.so.1")
        vp = ctypes.c_void_p
        lib.ei_new_receiver.restype = vp
        lib.ei_new_receiver.argtypes = [vp]
        lib.ei_configure_name.argtypes = [vp, ctypes.c_char_p]
        lib.ei_setup_backend_fd.restype = ctypes.c_int
        lib.ei_setup_backend_fd.argtypes = [vp, ctypes.c_int]
        lib.ei_get_fd.restype = ctypes.c_int
        lib.ei_get_fd.argtypes = [vp]
        lib.ei_dispatch.argtypes = [vp]
        lib.ei_get_event.restype = vp
        lib.ei_get_event.argtypes = [vp]
        lib.ei_event_get_type.restype = ctypes.c_int
        lib.ei_event_get_type.argtypes = [vp]
        lib.ei_event_get_seat.restype = vp
        lib.ei_event_get_seat.argtypes = [vp]
        for name in ("ei_event_pointer_get_dx", "ei_event_pointer_get_dy",
                     "ei_event_scroll_get_dx", "ei_event_scroll_get_dy"):
            getattr(lib, name).restype = ctypes.c_double
            getattr(lib, name).argtypes = [vp]
        for name in ("ei_event_scroll_get_discrete_dx", "ei_event_scroll_get_discrete_dy"):
            getattr(lib, name).restype = ctypes.c_int32
            getattr(lib, name).argtypes = [vp]
        lib.ei_event_button_get_button.restype = ctypes.c_uint32
        lib.ei_event_button_get_button.argtypes = [vp]
        lib.ei_event_button_get_is_press.restype = ctypes.c_bool
        lib.ei_event_button_get_is_press.argtypes = [vp]
        lib.ei_event_unref.restype = vp
        lib.ei_event_unref.argtypes = [vp]
        lib.ei_unref.restype = vp
        lib.ei_unref.argtypes = [vp]
        # ei_seat_bind_capabilities is variadic: no argtypes.
        self.lib = lib
        self.handler = handler

        self.ctx = lib.ei_new_receiver(None)
        lib.ei_configure_name(self.ctx, b"edgehop")
        rc = lib.ei_setup_backend_fd(self.ctx, fd)
        if rc != 0:
            raise OSError(-rc, "libei: connecting to the compositor failed")
        self.watch = GLib.io_add_watch(lib.ei_get_fd(self.ctx),
                                       GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._ready)

    def _ready(self, fd, cond):
        lib = self.lib
        lib.ei_dispatch(self.ctx)
        alive = True
        while True:
            ev = lib.ei_get_event(self.ctx)
            if not ev:
                break
            t = lib.ei_event_get_type(ev)
            if t == EI_EVENT_SEAT_ADDED:
                seat = lib.ei_event_get_seat(ev)
                lib.ei_seat_bind_capabilities(
                    ctypes.c_void_p(seat), ctypes.c_int(EI_CAP_POINTER),
                    ctypes.c_int(EI_CAP_BUTTON), ctypes.c_int(EI_CAP_SCROLL), None)
            elif t == EI_EVENT_POINTER_MOTION:
                self.handler("motion", lib.ei_event_pointer_get_dx(ev),
                             lib.ei_event_pointer_get_dy(ev))
            elif t == EI_EVENT_BUTTON_BUTTON:
                self.handler("button", lib.ei_event_button_get_button(ev),
                             lib.ei_event_button_get_is_press(ev))
            elif t == EI_EVENT_SCROLL_DISCRETE:
                self.handler("wheel", lib.ei_event_scroll_get_discrete_dx(ev) / 120.0,
                             lib.ei_event_scroll_get_discrete_dy(ev) / 120.0)
            elif t == EI_EVENT_SCROLL_DELTA:
                self.handler("scroll", lib.ei_event_scroll_get_dx(ev),
                             lib.ei_event_scroll_get_dy(ev))
            elif t == EI_EVENT_DISCONNECT:
                alive = False
                self.handler("disconnect", 0, 0)
            lib.ei_event_unref(ev)
        if not alive or cond & (GLib.IO_HUP | GLib.IO_ERR):
            self.watch = None
            return False
        return True

    def close(self):
        if self.watch:
            GLib.source_remove(self.watch)
            self.watch = None
        if self.ctx:
            self.lib.ei_unref(self.ctx)
            self.ctx = None


class EdgeHop:
    """Owns the InputCapture session and turns captured input into phone input."""

    def __init__(self, ctl, edge, extent, log):
        self.ctl = ctl
        self.edge = edge
        self.dir = EDGES[edge]
        self.extent = extent  # phone size along the crossing axis, in report units
        self.log = log

        self.bus = dbus.SessionBus()
        self._register_app_id()
        self.portal = self.bus.get_object(PORTAL_BUS, PORTAL_PATH)
        self.ic = dbus.Interface(self.portal, IC_IFACE)
        self.sender = self.bus.get_unique_name()[1:].replace(".", "_")
        self.n_tokens = 0

        self.session = None
        self.started = False     # permission asked (once per run, on first phone connect)
        self.ei = None
        self.wanted = True       # user wants edge hand-off on
        self.enabled = False     # portal session currently enabled
        self.barrier_ready = False
        self.captured = False
        self.activation_id = None
        self.entry = (0.0, 0.0)
        self.zone = None         # (w, h, x, y) of the zone the barrier sits on
        self.depth = 0.0         # estimated distance into the phone (clamped)
        self.travel = 0.0        # same, unclamped (for calibration)
        self.scroll_acc = 0.0
        self.sleeping = False    # laptop suspending (logind PrepareForSleep)
        self.interrupted = False # a lock/suspend happened while GNOME's dialog was up
        self.wait_timer = None   # one-shot: ask GNOME shortly after wake + unlock
        self.restart_wanted = False

        try:
            dbus.SystemBus().add_signal_receiver(
                self._on_prepare_for_sleep, signal_name="PrepareForSleep",
                dbus_interface="org.freedesktop.login1.Manager")
        except dbus.DBusException:
            pass
        self.bus.add_signal_receiver(self._on_lock_changed, signal_name="ActiveChanged",
                                     dbus_interface="org.gnome.ScreenSaver")

        for sig, fn in (("Activated", self._on_activated), ("Deactivated", self._on_deactivated),
                        ("Disabled", self._on_disabled), ("ZonesChanged", self._on_zones_changed)):
            self.bus.add_signal_receiver(fn, signal_name=sig, dbus_interface=IC_IFACE, path=PORTAL_PATH)
        self.bus.add_signal_receiver(self._on_session_closed, signal_name="Closed",
                                     dbus_interface=SESSION_IFACE, path_keyword="path")

    def _register_app_id(self):
        """Tell the portal who we are. Without an app ID GNOME shows "An
        application wants to capture input" and can't remember the answer.
        Must happen before any other portal call on this connection, and
        needs the matching .desktop file (install.sh puts it in place)."""
        try:
            reg = dbus.Interface(self.bus.get_object(PORTAL_BUS, PORTAL_PATH),
                                 "org.freedesktop.host.portal.Registry")
            reg.Register(APP_ID, dbus.Dictionary({}, signature="sv"))
        except dbus.DBusException as e:
            self.log(f"Edge hand-off: couldn't register app ID ({e.get_dbus_message()}); "
                     "GNOME will ask for permission every time.")

    # ---- portal plumbing ---------------------------------------------
    def _request(self, call, callback, what, on_fail=None):
        """Run a portal call that answers through a Request object."""
        self.n_tokens += 1
        token = f"edgehop{os.getpid()}_{self.n_tokens}"
        path = f"{PORTAL_PATH}/request/{self.sender}/{token}"
        match = None

        def on_response(code, results):
            match.remove()
            if code != 0:
                # 1 = you clicked Cancel/Deny; 2 = ended some other way
                # (e.g. GNOME dismissed it around a lock or resume).
                self.log(f"Edge hand-off: {what} was "
                         f"{'declined' if code == 1 else 'dismissed by GNOME'}.")
                if on_fail:
                    on_fail(int(code))
                return
            callback(results)

        match = self.bus.add_signal_receiver(on_response, signal_name="Response",
                                             dbus_interface=REQUEST_IFACE, path=path)
        try:
            call(dbus.Dictionary({"handle_token": token}, signature="sv"))
        except dbus.DBusException as e:
            match.remove()
            self.log(f"Edge hand-off: {what} failed: {e.get_dbus_message()}")

    def start(self):
        """Open the capture session. Uses the newer CreateSession2 + Start API
        when the portal has it, because that one can *remember* the permission:
        GNOME's dialog offers to remember it and hands us a restore token, so
        later starts don't ask again. Falls back to the old CreateSession."""
        if self.started:
            return
        if self.sleeping or self._screen_locked():
            self._wait_then_start()
            return
        self.started = True
        self.interrupted = False
        self.log("Edge hand-off: asking GNOME for permission to use the screen edge...")
        try:
            res = self.ic.CreateSession2(dbus.Dictionary(
                {"session_handle_token": f"edgehop{os.getpid()}"}, signature="sv"))
        except dbus.DBusException as e:
            if "UnknownMethod" not in (e.get_dbus_name() or ""):
                self.log(f"Edge hand-off: session failed: {e.get_dbus_message()}")
                return
            # Older portal (e.g. GNOME 50): permission can't be remembered,
            # so GNOME asks once per edgehop run.
            self._start_legacy()
            return
        self.session = str(res["session_handle"])

        def started(results):
            token = results.get("restore_token")
            if token:
                _save_token(str(token))
                self.log("Edge hand-off: permission remembered.")
            else:
                self.log("Edge hand-off: allowed for this run only "
                         f"(portal returned {sorted(str(k) for k in results.keys())}).")
            self._connect_eis()

        def call(opts):
            opts["capabilities"] = dbus.UInt32(PORTAL_CAP_POINTER)
            opts["persist_mode"] = dbus.UInt32(2)  # remember until revoked
            token = _load_token()
            if token:
                opts["restore_token"] = token
            self.ic.Start(self.session, "", opts)

        self._request(call, started, "permission request", self._permission_failed)

    def _start_legacy(self):
        def created(results):
            self.session = str(results["session_handle"])
            self._connect_eis()

        def call(opts):
            opts["session_handle_token"] = f"edgehop{os.getpid()}"
            opts["capabilities"] = dbus.UInt32(PORTAL_CAP_POINTER)
            self.ic.CreateSession("", opts)

        self._request(call, created, "permission request", self._permission_failed)

    def _connect_eis(self):
        try:
            fd = self.ic.ConnectToEIS(self.session, dbus.Dictionary({}, signature="sv"))
            self.ei = LibEI(fd.take(), self._on_input)
        except (dbus.DBusException, OSError) as e:
            self.log(f"Edge hand-off: input connection failed: {e}")
            return
        self._setup_barrier()

    def _setup_barrier(self):
        def got_zones(results):
            zones = [tuple(int(v) for v in z) for z in results["zones"]]  # (w, h, x, y)
            zone_set = results["zone_set"]
            if not zones:
                self.log("Edge hand-off: compositor reported no screens.")
                return
            dx, dy = self.dir
            if dx > 0:
                z = max(zones, key=lambda z: z[2] + z[0])
                barrier = (z[2] + z[0], z[3], z[2] + z[0], z[3] + z[1] - 1)
            elif dx < 0:
                z = min(zones, key=lambda z: z[2])
                barrier = (z[2], z[3], z[2], z[3] + z[1] - 1)
            elif dy < 0:
                z = min(zones, key=lambda z: z[3])
                barrier = (z[2], z[3], z[2] + z[0] - 1, z[3])
            else:
                z = max(zones, key=lambda z: z[3] + z[1])
                barrier = (z[2], z[3] + z[1], z[2] + z[0] - 1, z[3] + z[1])
            self.zone = z
            screens = ", ".join(f"{w}x{h}@{x},{y}" for w, h, x, y in zones)
            self.log(f"Edge hand-off: screens [{screens}] - phone is off the {self.edge} edge.")

            def barriers_set(res):
                if list(res.get("failed_barriers", [])):
                    self.log("Edge hand-off: GNOME rejected the edge barrier.")
                    return
                self.barrier_ready = True
                self.sync()

            def call_barriers(opts):
                b = dbus.Dictionary({
                    "barrier_id": dbus.UInt32(1),
                    "position": dbus.Struct(barrier, signature="iiii"),
                }, signature="sv")
                self.ic.SetPointerBarriers(self.session, opts,
                                           dbus.Array([b], signature="a{sv}"), zone_set)

            self._request(call_barriers, barriers_set, "setting the edge")

        self._request(lambda opts: self.ic.GetZones(self.session, opts), got_zones, "reading screens")

    def sync(self):
        """Arm the edge only while hand-off is wanted AND the phone is connected,
        so the edge behaves completely normally the rest of the time."""
        if not self.session or not self.barrier_ready:
            return
        want = self.wanted and self.ctl.phone_ready()
        if want and not self.enabled:
            try:
                self.ic.Enable(self.session, dbus.Dictionary({}, signature="sv"))
                self.enabled = True
            except dbus.DBusException as e:
                self.log(f"Edge hand-off: enable failed: {e.get_dbus_message()}")
        elif not want and self.enabled:
            if self.captured:
                self.release()
            try:
                self.ic.Disable(self.session, dbus.Dictionary({}, signature="sv"))
            except dbus.DBusException:
                pass
            self.enabled = False
            # GNOME may drop the barrier on Disable; set it again now (while
            # disabled) so the next Enable has a real barrier to arm.
            self.barrier_ready = False
            self._setup_barrier()

    def set_side(self, side):
        """Move the hand-off to another screen edge."""
        if side == self.edge or side not in EDGES:
            return
        if self.captured:
            self.release()
        if self.enabled:
            try:
                self.ic.Disable(self.session, dbus.Dictionary({}, signature="sv"))
            except dbus.DBusException:
                pass
            self.enabled = False
        self.edge = side
        self.dir = EDGES[side]
        self.barrier_ready = False
        if self.session:
            self._setup_barrier()

    def toggle(self):
        if not self.session:
            # Permission not granted yet (or the dialog was cancelled):
            # switching on asks again once the phone is connected.
            self.wanted = not self.wanted
            if self.wanted:
                self.started = False
                if self.ctl.phone_ready():
                    self.start()
            self.ctl.status()
            return
        self.wanted = not self.wanted
        self.sync()
        self.ctl.status()

    def close(self):
        if self.captured:
            self.release()
        if self.session:
            try:
                dbus.Interface(self.bus.get_object(PORTAL_BUS, self.session), SESSION_IFACE).Close()
            except dbus.DBusException:
                pass
            self.session = None
        if self.ei:
            self.ei.close()
            self.ei = None

    # ---- capture lifecycle --------------------------------------------
    def _on_activated(self, session, opts):
        if str(session) != self.session:
            return
        self.activation_id = int(opts.get("activation_id", 0))
        pos = opts.get("cursor_position")
        self.entry = (float(pos[0]), float(pos[1])) if pos is not None else (0.0, 0.0)
        if not self.ctl.phone_ready():  # shouldn't happen: edge is off without a phone
            self.captured = True
            self.release()
            return
        self.captured = True
        self.depth = 0.0
        self.travel = 0.0
        self.scroll_acc = 0.0
        self.ctl.edge_enter(self.dir)

    def _on_deactivated(self, session, opts):
        if str(session) != self.session:
            return
        if self.captured:  # ended by the compositor rather than by us
            self.captured = False
            self.ctl.edge_leave()

    def _on_disabled(self, session, opts):
        if str(session) != self.session:
            return
        self.enabled = False
        self.barrier_ready = False
        if self.captured:
            self.captured = False
            self.ctl.edge_leave()
        if self.wanted:  # e.g. after a screen change: set the barrier up again
            GLib.timeout_add(500, lambda: (self._setup_barrier(), False)[1])

    # ---- asking at a sensible moment -----------------------------------
    def _screen_locked(self):
        try:
            ss = self.bus.get_object("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver")
            return bool(dbus.Interface(ss, "org.gnome.ScreenSaver").GetActive())
        except dbus.DBusException:
            return False  # not GNOME / no screensaver service: assume unlocked

    def _on_prepare_for_sleep(self, going):
        self.sleeping = bool(going)
        if going:
            self.interrupted = True
            # Hand the edge back to GNOME *now*: while edgehop holds a capture
            # session, GNOME Shell can't finish locking the screen and suspend
            # stalls for logind's full 30 s timeout. GNOME drops the session
            # on suspend anyway, so nothing is lost.
            if self.session or self.ei:
                self._lost_session("laptop is suspending")
        elif self.restart_wanted and not self._screen_locked():
            self._schedule_start()

    def _on_lock_changed(self, active):
        if active:
            self.interrupted = True
        elif self.restart_wanted and not self.sleeping:
            self._schedule_start()

    def _wait_then_start(self):
        """Ask GNOME once the laptop is awake and unlocked, so the dialog isn't
        lost behind the lock screen. Event-driven: no polling while waiting."""
        self.restart_wanted = True
        if not self.sleeping and not self._screen_locked():
            self._schedule_start()
        # else: _on_prepare_for_sleep / _on_lock_changed call _schedule_start

    def _schedule_start(self):
        if self.wait_timer:
            return

        def fire():
            self.wait_timer = None
            if not self.restart_wanted:
                return False
            self.restart_wanted = False
            if self.wanted and self.ctl.phone_ready() and not self.session:
                self.start()
            # phone not back yet: update_ready() starts it when it reconnects
            return False

        self.wait_timer = GLib.timeout_add_seconds(2, fire)  # let the desktop settle

    def _permission_failed(self, code=1):
        self.started = False
        if self.interrupted or code != 1:
            # The dialog was swept away by a lock/suspend: ask again afterwards.
            self.interrupted = False
            self._wait_then_start()
            return
        # You said no: leave the edge off until you switch it back on.
        self.wanted = False
        if getattr(self.ctl, "tray", None):
            self.ctl.tray.notify("Screen-edge hand-off is off",
                                 "GNOME's permission was declined. Switch "
                                 "'Screen-edge hand-off' back on to be asked again.")
        self.ctl.status()

    def _on_session_closed(self, *args, path=None):
        if self.session and str(path) == self.session:
            self._lost_session("GNOME closed the session")

    def _lost_session(self, why):
        """GNOME can tear the capture session down (seen e.g. around screen locks
        or display changes). A dead session never fires again, so drop it and
        build a fresh one - which, on GNOME 50, means one more Allow dialog."""
        if not self.session and not self.ei:
            return  # already handled (both signals can arrive)
        self.log(f"Edge hand-off: {why} - edge paused, will ask again when needed.")
        if self.captured:
            self.captured = False
            self.ctl.edge_leave()
        if self.ei:
            self.ei.close()
            self.ei = None
        if self.session:
            try:  # async: never block on GNOME while it is locking/suspending
                dbus.Interface(self.bus.get_object(PORTAL_BUS, self.session), SESSION_IFACE).Close(
                    reply_handler=lambda: None, error_handler=lambda e: None)
            except dbus.DBusException:
                pass
        self.session = None
        self.enabled = False
        self.barrier_ready = False
        self.started = False
        if self.wanted and self.ctl.phone_ready() and not self.sleeping:
            self._wait_then_start()
        elif self.sleeping:
            self.restart_wanted = True  # ask after wake + unlock  # e.g. after a suspend: wait for wake + unlock
        # otherwise update_ready() starts it when the phone next connects
        self.ctl.status()

    def _on_zones_changed(self, session, opts):
        if str(session) == self.session and self.wanted:
            self._setup_barrier()

    def release(self):
        """Give the pointer back to the laptop, just inside the edge it left from."""
        if not self.captured:
            return
        self.captured = False
        dx, dy = self.dir
        x, y = self.entry
        x -= dx * 2
        y -= dy * 2
        try:
            self.ic.Release(self.session, dbus.Dictionary({
                "activation_id": dbus.UInt32(self.activation_id or 0),
                "cursor_position": dbus.Struct((float(x), float(y)), signature="dd"),
            }, signature="sv"))
        except dbus.DBusException as e:
            self.log(f"Edge hand-off: release failed: {e.get_dbus_message()}")
        self.ctl.edge_leave()

    # ---- captured input -------------------------------------------------
    def feed(self, kind, a, b):
        """Input from the raw USB mouse (evdev), same kinds as libei's."""
        self._on_input(kind, a, b, source="raw")

    def calibrate(self):
        """Call with the phone cursor resting at the far side of the phone:
        the distance travelled since entering is the phone's size."""
        if not self.captured:
            self.log("Calibrate: move onto the phone first, then to its far edge, then press c.")
            return None
        if self.travel < 100:
            self.log("Calibrate: move the cursor all the way across the phone first.")
            return None
        self.extent = self.travel
        self.depth = min(self.depth, self.extent)
        self.log(f"Calibrated: phone is {self.extent:.0f} units across (saved).")
        return self.extent

    def _on_input(self, kind, a, b, source="libei"):
        if kind == "disconnect":
            # Deferred: we're inside libei's event loop and must not free it here.
            GLib.idle_add(lambda: (self._lost_session("compositor closed the input connection"), False)[1])
            return
        if not self.captured:
            return
        if source == "libei" and self.ctl.raw_dev is not None:
            return  # the raw USB mouse is the source; libei just keeps the capture alive
        if kind == "motion":
            mx, my = a * self.ctl.speed, b * self.ctl.speed
            self.ctl.edge_motion(mx, my)
            # Track how far "into" the phone we are, to know when to come back.
            # The phone cursor can't go past its far edge, hence the clamp.
            dx, dy = self.dir
            step = mx * dx + my * dy
            self.travel += step
            self.depth = min(self.depth + step, self.extent)
            # Back past the entry edge -> laptop. Not while a button is held
            # (dragging something on the phone).
            if self.depth < -RETURN_MARGIN and not self.ctl.buttons:
                self.release()
        elif kind == "button":
            bit = LINUX_BUTTONS.get(int(a))
            if bit:
                self.ctl.edge_button(bit, bool(b))
        elif kind == "wheel":
            self.ctl.edge_wheel(-b, a)  # libei: +dy = down; HID wheel: + = up
        elif kind == "scroll":  # smooth scrolling (touchpad): ~15 px per notch
            self.scroll_acc += b
            notches = int(self.scroll_acc / 15)
            if notches:
                self.scroll_acc -= notches * 15
                self.ctl.edge_wheel(-notches, 0)
