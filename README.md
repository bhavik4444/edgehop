# edgehop

Move your mouse off the edge of your laptop screen and it hops onto your phone.

`edgehop` turns a Linux laptop into a **Bluetooth LE mouse** for an Android phone. The phone sees an ordinary Bluetooth mouse and shows its own native mouse cursor, the same one you get by plugging a USB mouse in with an OTG adapter. You then control it from the laptop, with the keyboard or with the laptop's real mouse.

> **Status: early prototype.** This is step 1 of a bigger idea (see [Roadmap](#roadmap)). It is being built on Ubuntu 26.04 (GNOME, Wayland) with BlueZ 5.85 and a Samsung Galaxy S25 Ultra.

> **AI-generated code:** this code is purely AI-generated (with Claude), with human assistance and guidance: the idea, design decisions, testing and direction come from a human; the code itself was written by AI.

## Features

- Shows up on the phone as a normal Bluetooth mouse named **Laptop Mouse**, using the standard BLE HID-over-GATT profile. Nothing needs to be installed on the phone.
- **You pair once.** After that, the phone reconnects by itself whenever the program is running.
- **DESK / PHONE modes.** The phone stays connected all the time. In DESK mode nothing is sent, so you use the phone normally by touch. Press Tab and the laptop takes control of the phone's cursor.
- **Real mouse forwarding.** Press `g` to grab your USB mouse and drive the phone with it, including clicks, the scroll wheel and the side buttons. Press `g` again to give it back to the laptop.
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
- Python 3 with these system packages:
  - `python3-dbus` (dbus-python)
  - `python3-gi` (PyGObject / GLib)
  - `python3-evdev`, only needed for forwarding the real mouse

  On Ubuntu/Debian:
  ```bash
  sudo apt install python3-dbus python3-gi python3-evdev
  ```
- For forwarding the real mouse: read access to `/dev/input/event*`. Being in the `input` group is enough:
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
python3 phone_mouse.py
```

Run it in a real terminal, and keep that terminal focused, because the keyboard controls are read from it.

### First-time pairing

1. Start the program.
2. On the phone, go to **Settings → Connections → Bluetooth**, scan, and tap **Laptop Mouse**.
3. The phone and the terminal each show a 6-digit code. If they match, accept on the phone and press **`y`** in the terminal.
4. Wait for this line:
   ```
   Phone subscribed to mouse reports - ready.
   ```

From then on, just start the program and the phone reconnects to it.

### Modes

| Mode | What happens |
|---|---|
| **DESK** (default) | The phone is connected, but nothing is sent. Use the phone normally by touch; its cursor hides after a few seconds. |
| **PHONE** | Keyboard input (or the grabbed mouse) moves the phone's cursor. |

Switch between them with **Tab**. You never need to disconnect or reconnect.

### Controls

| Key | Action |
|---|---|
| `Tab` | Switch DESK ↔ PHONE |
| Arrows / `W` `A` `S` `D` | Move the cursor |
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

```bash
python3 phone_mouse.py --mouse /dev/input/event11
```

`--mouse` picks which input device `g` grabs. Without it, the program picks a mouse automatically: it prefers one with "gaming" or "g360" in its name and skips virtual devices such as ydotool. To list your input devices:

```bash
python3 -c "import evdev; [print(p, evdev.InputDevice(p).name) for p in evdev.list_devices()]"
```

## How it works

```
 USB mouse / keyboard ──► phone_mouse.py ──► BlueZ (D-Bus) ──► BLE ──► Android
      (evdev / tty)       HID report builder   GATT server +          native mouse
                                               advertising            pointer
```

- The program registers an external **GATT application** with BlueZ. It contains:
  - a **HID service** (`0x1812`): HID Information, a Report Map, a Control Point, Protocol Mode and an Input Report
  - a **Battery service** (`0x180F`), because Android likes to see one on a HID device
- It advertises as a peripheral with the HID service UUID and the mouse appearance value (`0x03C2`).
- Reading the report map or the report requires an encrypted link, which makes Android bond (pair) with the laptop.
- Each mouse report is 7 bytes: 5 buttons, 16-bit relative X and Y, an 8-bit wheel and an 8-bit horizontal pan.
- Motion is collected and sent every 8 ms, about 125 Hz. A 1000 Hz gaming mouse would otherwise flood the BLE link and add lag.
- In DESK mode no reports are sent at all. The BLE connection just sits idle, which costs nothing.
- While the program runs it registers a pairing agent with BlueZ and turns pairing on for the adapter. Both are undone when it exits.

## Troubleshooting

- **"Laptop Mouse" doesn't show up on the phone.** Check `bluetoothctl show` for `Roles: peripheral`, and look for `Advertising as 'Laptop Mouse'.` in the program output.
- **It paired, but the cursor doesn't move or the phone doesn't reconnect.** Remove "Laptop Mouse" in the phone's Bluetooth settings and pair again. Do the same any time you change the HID descriptor, because Android caches it.
- **Cursor speed feels off.** Use `+` / `-`. Android also has its own pointer speed setting under **Settings → General management → Mouse and trackpad**.
- **`g` says it can't find or grab a mouse.** Make sure you're in the `input` group, or pass `--mouse /dev/input/eventN`.

## Roadmap

The goal is seamless "move the mouse off the edge of the screen and it's on the phone" behaviour, with no key presses:

- [x] **Step 1:** the laptop acts as a BLE mouse for the phone, staying connected between DESK and PHONE modes.
- [ ] **Step 2:** a virtual third monitor in GNOME (via Mutter's virtual-monitor screen-cast API) that stands in for the phone in the display layout.
- [ ] **Step 3:** automatic switching. When the cursor moves onto the virtual monitor, forward the mouse to the phone; when it leaves, give it back. This includes re-syncing the phone's cursor position to correct drift.

## License

No license chosen yet.
