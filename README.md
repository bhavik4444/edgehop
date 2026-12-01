# edgehop

Move your mouse off the edge of your laptop screen and it hops onto your phone.

`edgehop` turns a Linux laptop into a **Bluetooth LE mouse** for an Android phone. The phone sees an ordinary Bluetooth mouse and shows its own native mouse cursor, the same one you get by plugging a USB mouse in with an OTG adapter.

Push the cursor off one edge of your screen and it carries on across the phone. Push it back past the phone's edge and it returns to the laptop. There's no fake monitor and no display-settings change, and no window can ever end up "on the phone". Only the cursor crosses over.

> **Status: early prototype.** It is being built on Ubuntu 26.04 (GNOME 50, Wayland) with BlueZ 5.85 and a Samsung Galaxy S25 Ultra.

> **AI-generated code:** this code is purely AI-generated (with Claude), with human assistance and guidance: the idea, design decisions, testing and direction come from a human; the code itself was written by AI.

## Features

- **Edge hand-off.** Push the cursor off a chosen screen edge (right by default) and the mouse moves to the phone: motion, clicks, the scroll wheel and the side buttons. Push back past the phone's edge to return. Laptop apps never receive the clicks meant for the phone.
- Shows up on the phone as a normal Bluetooth mouse named **Laptop Mouse**, using the standard BLE HID-over-GATT profile. Nothing needs to be installed on the phone.
- **You pair once.** After that, the phone reconnects by itself whenever the program is running.
- **Always connected, never in the way.** While the cursor is on the laptop nothing is sent, so you use the phone normally by touch. The screen edge only hands off to the phone while the phone is actually connected. The rest of the time it behaves completely normally.
- Manual controls too: **Tab** switches to the phone from the keyboard, and **`g`** grabs your USB mouse for the phone.
- Only a mouse is exposed, not a keyboard, so the phone's on-screen keyboard keeps working while it's connected.
- The rest of the laptop's Bluetooth keeps working normally: headphones, speakers and so on.
- Pairing uses number comparison. The terminal and the phone show the same 6-digit code, and you confirm in both places.

## Requirements

- Linux with **BlueZ 5.50+**, since it uses BlueZ's GATT server and LE advertising D-Bus APIs.
- A Bluetooth adapter that supports the **peripheral** role. Check with:
  ```bash
  bluetoothctl show | grep -i roles
  ```
  You need to see `Roles: peripheral`. To keep using your other Bluetooth devices on the laptop at the same time, `Roles: central` should be listed too.
- For edge hand-off: a Wayland desktop with the **InputCapture portal**, such as GNOME 45+ or KDE Plasma 6.1+, plus **libei**. Ubuntu 24.04+ ships both (`libei1`). Check with:
  ```bash
  busctl --user get-property org.freedesktop.portal.Desktop /org/freedesktop/portal/desktop org.freedesktop.portal.InputCapture version
  ```
  Without the portal, everything except edge hand-off still works (run with `--edge off`).
- Python 3 with these system packages:
  - `python3-dbus` (dbus-python)
  - `python3-gi` (PyGObject / GLib)
  - `python3-evdev`, only needed for the `g` mouse grab

  On Ubuntu/Debian:
  ```bash
  sudo apt install python3-dbus python3-gi python3-evdev libei1
  ```
- For the `g` mouse grab: read access to `/dev/input/event*`. Being in the `input` group is enough:
  ```bash
  sudo usermod -aG input $USER   # then log out and back in
  ```
- An Android phone. Android has supported BLE mice since 5.0.

No root is needed to run it.

> **Note on uv / virtualenvs:** `dbus-python` and PyGObject are much easier to get from the distro than from PyPI, where they have to be compiled against system libraries. Run the script with the system `python3`, or use uv with a venv that can see the distro packages:
>
> ```bash
> uv venv --python /usr/bin/python3 --system-site-packages --prompt edgehop
> uv sync
> uv run edgehop
> ```

## Usage

```bash
git clone https://github.com/bhavik4444/edgehop.git
cd edgehop
python3 phone_mouse.py                # phone sits off the right edge
python3 phone_mouse.py --edge left    # ...or the left edge
```

Run it in a real terminal. The keyboard controls are read from that terminal, so it needs focus when you press them.

### First-time pairing

1. Start the program.
2. On the phone, go to **Settings → Connections → Bluetooth**, scan, and tap **Laptop Mouse**.
3. The phone and the terminal each show a 6-digit code. If they match, accept on the phone and press **`y`** in the terminal.
4. Wait for this line:
   ```
   Phone subscribed to mouse reports - ready.
   ```

From then on, just start the program and the phone reconnects to it.

### Using the edge

- Push the cursor off the chosen edge of the **outermost** screen in that direction. With a laptop screen and a monitor to its right, `--edge right` means the right edge of the monitor. The terminal prints `-> phone`, and the phone's cursor appears at its matching edge.
- Use the phone as you would with a USB mouse; right click is **Back**.
- Push back across the phone and a little past its far edge. The terminal prints `<- laptop`, and your cursor reappears at the same height it left from.
- Press **`e`** to turn edge hand-off on or off.

GNOME may ask for permission the first time. Click **Allow**.

### Controls

| Key | Action |
|---|---|
| `e` | Edge hand-off on / off |
| `Tab` | Switch DESK ↔ PHONE by hand |
| Arrows / `W` `A` `S` `D` | Move the cursor (PHONE mode) |
| `Space` | Left click |
| `h` | Hold or release the left button (for dragging) |
| `r` | Right click (Android treats this as **Back**) |
| `m` | Middle click |
| `k` / `j` | Scroll up / down |
| `+` / `-` | Speed up / slow down |
| `g` | Grab the real USB mouse and use it on the phone (press again to release) |
| `y` / `n` | Accept / reject a pairing request |
| `?` | Show help |
| `q` / `Ctrl+C` | Quit |

### Options

| Option | What it does |
|---|---|
| `--edge right\|left\|top\|bottom\|off` | Which screen edge the phone sits beyond (default `right`). `off` disables edge hand-off. |
| `--phone-size WxH` | How far the phone's cursor travels, in mouse units (default `1080x2340`). Used to tell when you've crossed back over the phone. If the cursor returns to the laptop too early, make it bigger; if you have to push too far, make it smaller. |
| `--mouse /dev/input/eventN` | Which input device `g` grabs. By default the program picks a mouse automatically: it prefers one with "gaming" or "g360" in its name and skips virtual devices such as ydotool. |

To list your input devices:

```bash
python3 -c "import evdev; [print(p, evdev.InputDevice(p).name) for p in evdev.list_devices()]"
```

## How it works

```
 screen edge hit ──► InputCapture portal ──► libei events ─┐
 (GNOME / Wayland)   (compositor stops the                 │
                      laptop cursor)                       ▼
 keyboard / evdev ─────────────────────────────► edgehop: HID report builder
                                                           │
                                     BlueZ (D-Bus): GATT server + advertising
                                                           │ BLE
                                                           ▼
                                             Android: native mouse pointer
```

**Bluetooth side**
- The program registers an external **GATT application** with BlueZ. It contains:
  - a **HID service** (`0x1812`): HID Information, a Report Map, a Control Point, Protocol Mode and an Input Report
  - a **Battery service** (`0x180F`), because Android likes to see one on a HID device
- It advertises as a peripheral with the HID service UUID and the mouse appearance value (`0x03C2`). Reading the report map requires an encrypted link, which makes Android bond (pair) with the laptop.
- Each mouse report is 7 bytes: 5 buttons, 16-bit relative X and Y, an 8-bit wheel and an 8-bit horizontal pan.
- Motion is collected and sent every 8 ms, about 125 Hz, so a 1000 Hz gaming mouse doesn't flood the BLE link.
- On start and on exit, the program drops any link the phone still has open. If the phone stayed connected across a restart, it would keep its subscription to the old mouse service and never subscribe to the new one. The phone's address is saved in `~/.config/edgehop/phone`, so the program never touches other Bluetooth devices.

**Edge side**
- The program asks the [InputCapture portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.InputCapture.html) for a **pointer barrier** along the outer edge of the screens. It only arms the barrier while the phone is connected.
- When the cursor hits the barrier, the compositor stops the laptop cursor and streams the pointer input to edgehop over **libei**, called through `ctypes`. edgehop turns that input into HID reports for the phone.
- Android mice only move by relative amounts; nothing can place the cursor at a specific spot. So on entry, edgehop first pins the phone's cursor against the edge you came in through. From then on it counts how far you've moved across the phone. When you push past that edge again, it releases the capture and puts the laptop cursor back where it left.
- If edgehop quits or crashes, the portal session closes and GNOME gives the cursor back automatically.

## Troubleshooting

- **"Laptop Mouse" doesn't show up on the phone.** Check `bluetoothctl show` for `Roles: peripheral`, and look for `Advertising as 'Laptop Mouse'.` in the program output.
- **It's paired, but the phone doesn't reconnect or the cursor doesn't move.** Restart the program; it resets the phone's link on start. If that doesn't help, remove "Laptop Mouse" (it may show as your laptop's name) in the phone's Bluetooth settings and pair again. Do the same any time you change the HID descriptor, because Android caches it.
- **Paired with a different phone?** Delete `~/.config/edgehop/phone`.
- **Nothing happens at the screen edge.** Check that the status line shows `edge=<side> edge` (it shows `off` until the phone is connected). Look for the `Edge hand-off: screens [...]` line. It should list your monitors and name the edge being used.
- **The cursor comes back too early or too late.** Adjust `--phone-size`. Turning off pointer acceleration on the phone, if One UI offers it, makes this much more consistent.
- **Cursor speed feels off.** Use `+` / `-`. Android also has its own pointer speed setting under **Settings → General management → Mouse and trackpad**.
- **`g` says it can't find or grab a mouse.** Make sure you're in the `input` group, or pass `--mouse /dev/input/eventN`.

## Roadmap

- [x] The laptop acts as a BLE mouse for the phone, staying connected while idle.
- [x] Edge hand-off via the InputCapture portal. The original plan was a virtual third monitor, which turned out to be unnecessary and would have let windows wander onto a screen that doesn't exist.
- [ ] Auto-calibrate the phone size, so `--phone-size` isn't needed.
- [ ] Run in the background (systemd user service), with a tray icon or notification for status.
- [ ] Optional keyboard forwarding while the cursor is on the phone.

## License

No license chosen yet.
