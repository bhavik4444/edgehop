# edgehop

Move your mouse off the edge of your laptop screen and it hops onto your phone.

`edgehop` turns a Linux laptop into a **Bluetooth LE mouse** for an Android phone. The phone sees an ordinary Bluetooth mouse and shows its own native mouse cursor, the same one you get by plugging a USB mouse in with an OTG adapter.

Push the cursor off one edge of your screens and it carries on across the phone. Push it back past the phone's edge and it returns to the laptop. There's no fake monitor and no display-settings change, and no window can ever end up "on the phone". Only the cursor crosses over.

> **Status: complete.** It works end to end and is used daily on Ubuntu 26.04 (GNOME 50, Wayland) with BlueZ 5.85 and a Samsung Galaxy S25 Ultra. Issues and pull requests are welcome; see [Contributing](#contributing).

> **AI-generated code:** this code is purely AI-generated (with Claude), with human assistance and guidance: the idea, design decisions, testing and direction come from a human; the code itself was written by AI.

## Features

- **Edge hand-off.** Push the cursor off a chosen screen edge and the mouse moves to the phone: motion, clicks, the scroll wheel and the side buttons. Push back past the phone's edge to return. Laptop apps never receive the clicks meant for the phone.
- **Feels like a USB cable.** While the cursor is on the phone, edgehop sends your mouse's **raw** movement, with no GNOME acceleration. That's exactly what the phone would get if the mouse were plugged in.
- **Runs like an app.** Start it from the app grid. It runs in the background with a **top-bar icon** to control everything, and **Quit** turns it off completely. No terminal.
- **Pair once.** After that the phone reconnects whenever edgehop is running. On the phone, **Laptop Mouse** sits in the Bluetooth list: tap it to connect or disconnect.
- **Never in the way.** While the cursor is on the laptop nothing is sent, so you use the phone normally by touch. The screen edge only hands off while the phone is connected. The rest of the time it behaves completely normally.
- Only a mouse is exposed, not a keyboard, so the phone's on-screen keyboard keeps working.
- The rest of the laptop's Bluetooth keeps working normally: headphones, speakers and so on.
- **Light.** It uses about 0% CPU while idle and roughly 60 MB of memory.

## Requirements

- Linux with **BlueZ 5.50+**, and a Bluetooth adapter that supports the **peripheral** role:
  ```bash
  bluetoothctl show | grep -i roles     # needs "peripheral" (and "central" to keep other devices working)
  ```
- For edge hand-off: a Wayland desktop with the **InputCapture portal**, such as GNOME 45+ or KDE Plasma 6.1+, plus **libei**. Ubuntu 24.04+ ships both. Check with:
  ```bash
  busctl --user get-property org.freedesktop.portal.Desktop /org/freedesktop/portal/desktop org.freedesktop.portal.InputCapture version
  ```
- System packages (Ubuntu/Debian):
  ```bash
  sudo apt install python3-dbus python3-gi python3-evdev libei1 gir1.2-ayatanaappindicator3-0.1
  ```
  The last package is for the top-bar icon. Ubuntu's built-in "AppIndicator" GNOME extension displays it.
- Read access to your USB mouse (`/dev/input/event*`) for raw input. Being in the `input` group is enough:
  ```bash
  sudo usermod -aG input $USER   # then log out and back in
  ```
- An Android phone. Android has supported BLE mice since 5.0.

### Recommended: faster Bluetooth for less lag

When Linux acts as a Bluetooth mouse, it asks the phone for a slow **30–50 ms** connection interval by default. That's very noticeable as lag. Real mice use about 7.5–15 ms. To fix it, uncomment and set these lines in the `[LE]` section of `/etc/bluetooth/main.conf`:

```ini
MinConnectionInterval=6
MaxConnectionInterval=12
ConnectionLatency=0
```

Then restart Bluetooth:

```bash
sudo systemctl restart bluetooth
```

## Install

```bash
git clone https://github.com/bhavik4444/edgehop.git
cd edgehop
./install.sh
```

This adds an **edgehop** launcher to your app grid and starts it now. It does **not** start at login; open it from the app grid when you want it. Use `./install.sh --autostart` if you do want it at login. `./uninstall.sh` removes it again.

### First-time pairing

1. Click the edgehop icon in the top bar and choose **Pair a phone…**. Pairing stays open for 2 minutes.
2. On the phone, go to **Settings → Connections → Bluetooth**, scan, and tap **Laptop Mouse**.
3. A dialog on the laptop shows the 6-digit code. If it matches the phone, accept on both.
4. Optional: after connecting, the phone shows the laptop's own Bluetooth name. To keep it as "Laptop Mouse", tap ⚙ next to it on the phone and choose **Rename**.

From then on, just start edgehop and the phone reconnects. If it doesn't, tap **Laptop Mouse** in the phone's Bluetooth list.

### The top-bar menu

| Item | What it does |
|---|---|
| *status line* | Waiting for the phone / Phone connected / Cursor is on the phone. The icon changes to match. |
| **Phone connection** | Off drops the phone and stops it reconnecting, until you switch it back on. |
| **Screen-edge hand-off** | Turns the edge on or off. |
| **Phone sits** | Left of / right of / above / below your screens. Remembered between runs. |
| **Speed** | Faster, slower, or "same as a USB cable" (1.0). Remembered between runs. |
| **Calibrate phone size…** | After clicking, you have 5 s to cross onto the phone and rest the cursor at its far side. This tells edgehop how wide the phone is, so it hands back at the right moment. Redo it if you mostly use the phone rotated. |
| **Pair a phone…** | Opens pairing for 2 minutes. Outside that window, nobody can pair. |
| **Quit edgehop** | Stops everything. Start it again from the app grid. |

### Using the edge

- Push the cursor off the chosen edge of the **outermost** screen on that side. The phone's cursor appears at its matching edge.
- Use the phone as you would with a USB mouse; right click is **Back**.
- Push back across the phone and a little past its edge to return. You come back at the same height you left from. It never hands back while you hold a button, so you can drag things on the phone.
- The first time the phone connects after edgehop starts, GNOME asks to let edgehop **capture input**. Click **Allow**. GNOME 50 can't remember this yet: its portal doesn't implement the restore-token API (`CreateSession2`). So expect the dialog once per run. To avoid it, keep edgehop running and use **Phone connection** off/on in the menu instead of quitting. edgehop already tries the restore-token API, so the prompt goes away once a newer portal supports it.

### Terminal mode (for development)

`python3 phone_mouse.py` runs the same thing in the foreground with keyboard controls instead of the icon. Press `?` for the keys:

- `Tab`: switch to the phone by hand
- arrows / WASD: move
- `Space`: click
- `c`: calibrate
- `e`: edge on/off
- `g`: grab the USB mouse for the phone
- `+` / `-`: speed
- `q`: quit

In terminal mode, pairing is always open and you confirm the code with `y`. Stop the app version first so the two don't conflict:

```bash
systemctl --user stop edgehop
```

| Option | What it does |
|---|---|
| `--edge right\|left\|top\|bottom\|off` | Which screen edge the phone sits beyond. The default is the last one used, which you can set from the menu. |
| `--phone-size N` | Overrides the calibrated phone size, in mouse units. |
| `--mouse /dev/input/eventN` | Which mouse to read. By default edgehop picks one automatically: it prefers one named "gaming"/"g360" and skips virtual devices. |
| `--tray` | Background mode with the top-bar icon. The launcher uses this. |

## Architecture

edgehop is a single Python process of about 1,900 lines, with no compiled parts. Everything runs in one GLib main loop, so there are no threads, and the loop sleeps until the next event arrives.

| File | Role |
|---|---|
| `phone_mouse.py` | Launcher. Adds `src/` to the path and calls `edgehop.main()`. |
| `src/edgehop/phone_mouse.py` | The core. It handles the BlueZ D-Bus objects: the GATT application with the HID and Battery services, the advertisement, and the pairing agent. It also builds the HID reports, owns the `Controller` that tracks the connection state, nudges the phone to re-subscribe, reads raw mouse input through evdev, saves settings in `~/.config/edgehop/`, and provides terminal mode and command-line options. |
| `src/edgehop/edge.py` | Edge hand-off. `EdgeHop` drives the InputCapture portal: session, zones, pointer barrier, enable and release. `LibEI` is a small `ctypes` wrapper for libei. This file also tracks the cursor's position on the phone and handles calibration. |
| `src/edgehop/tray.py` | The top-bar icon and menu (AyatanaAppIndicator3 + GTK 3), plus the pairing dialog and notifications. It only calls methods on the `Controller`. |
| `packaging/` | The systemd user unit (`edgehop.service`) and the app-grid launcher (`io.github.bhavik4444.edgehop.desktop`). The launcher's file name is the app ID the portal sees. |
| `install.sh` / `uninstall.sh` | Install or remove the unit and launcher. |

**States:** *waiting for phone* → *phone connected* (the barrier is armed) → *cursor on phone* (input is captured and forwarded) → back to *phone connected* when you cross the phone's edge. Switching **Phone connection** off stops advertising and drops the link until you switch it back on.

### How it works

```
 screen edge hit ──► InputCapture portal ──► compositor freezes the laptop cursor
 (GNOME / Wayland)                           and hands input to edgehop
                                                     │
 USB mouse (evdev, raw counts) ──────────► edgehop: HID report builder
                                                     │
                               BlueZ (D-Bus): GATT server + advertising
                                                     │ BLE
                                                     ▼
                                       Android: native mouse pointer
```

**Bluetooth side**
- edgehop registers an external **GATT application** with BlueZ. It contains:
  - a **HID service** (`0x1812`) with a 7-byte mouse report: 5 buttons, 16-bit X and Y, wheel and horizontal pan
  - a **Battery service**
- It advertises as a mouse (appearance `0x03C2`). Reading the report map requires an encrypted link, which makes Android bond (pair).
- Motion is batched and sent every 8 ms. That timer only runs while the cursor is on the phone.
- **Re-subscribing after a restart:** a bonded phone turns on report notifications once and assumes they stay on, like a real mouse. BlueZ forgets that setting whenever the link drops. So whenever the phone connects, edgehop briefly adds a dummy GATT service. BlueZ then sends a *Service Changed* indication, and the phone re-reads the services and subscribes again.
- On start and exit, edgehop drops any stale link to the phone. The phone's address is saved in `~/.config/edgehop/phone`, so other Bluetooth devices are never touched.

**Edge side**
- edgehop asks the [InputCapture portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.InputCapture.html) for a **pointer barrier** along the outer edge of the screens. The barrier is only armed while the phone is connected.
- When the cursor hits the barrier, the compositor freezes the laptop cursor. edgehop then reads your USB mouse's raw events (evdev) and forwards them to the phone. libei, called through `ctypes`, keeps the capture alive, and its events are used as a fallback when no USB mouse is readable. edgehop only listens to the mouse while it's on the phone.
- Android mice only move by relative amounts, so on entry edgehop pins the phone's cursor against the edge you came in through. From there it counts your movement across the phone, using the calibrated width as the limit. When you push back past that edge, it releases the capture and returns the laptop cursor to where it left.
- If edgehop quits or crashes, the portal session closes and GNOME gives the cursor back automatically.
- **Suspend:** edgehop holds a logind *delay* lock. When the laptop starts suspending, it lets go of everything (screen edge, phone link, advertising, Bluetooth services) and releases the lock, so suspend isn't held up and nothing of edgehop runs while asleep. After waking it restarts itself from scratch, like a fresh launch. The phone reconnects by itself within about half a minute, and GNOME asks for the edge permission again once you've unlocked.

## Load on the laptop

These were measured with `top` on the development laptop:

| Situation | CPU | Memory |
|---|---|---|
| Running, cursor on the laptop | 0% (the process sleeps) | ~58 MB |
| Cursor on the phone, mouse moving | ~2–3% of one core | ~58 MB |

- **Idle really is idle.** The 8 ms send timer and the raw-mouse watch only exist while the cursor is on the phone. On the laptop, edgehop just waits for D-Bus events.
- **Most of the memory is the GTK tray icon and Python itself.** Terminal mode, which has no icon, uses less.
- **Bluetooth radio:** while the phone is connected, the link exchanges a tiny packet every 7.5–15 ms, the same as any Bluetooth mouse. While waiting for the phone, it advertises about once a second. Audio and other Bluetooth devices keep working alongside it.
- **It can't harm the Bluetooth module.** edgehop uses only the standard BlueZ interfaces. It doesn't touch firmware, drivers or power limits, and the faster interval in the [recommended setting](#recommended-faster-bluetooth-for-less-lag) is within the Bluetooth spec and is what real mice ask for. The only cost is a little extra battery while the phone is connected.

## Troubleshooting

- **See what it's doing:**
  ```bash
  journalctl --user -u edgehop -f
  ```
- **"Laptop Mouse" doesn't show up on the phone.** Choose **Pair a phone…** first. Check `bluetoothctl show` for `Roles: peripheral`.
- **Connected, but no cursor on the phone.** Watch the log for `Phone subscribed to mouse reports`. If the log says the phone isn't taking mouse reports, unpair "Laptop Mouse" on the phone and pair again.
- **Paired with a different phone?** Delete `~/.config/edgehop/phone`.
- **Nothing happens at the screen edge.** The edge is only armed while the phone is connected. Check the log for the `Edge hand-off: screens [...]` line, and check **Phone sits** in the menu.
- **The cursor comes back too early or too late.** Use **Calibrate phone size…**, and redo it after rotating the phone. Turning off pointer acceleration on the phone, if One UI offers it, makes this much more consistent.
- **Laggy.** Apply the Bluetooth interval setting above.

## Roadmap

- [x] The laptop acts as a BLE mouse for the phone, staying connected while idle.
- [x] Edge hand-off via the InputCapture portal. The original plan was a virtual third monitor, which turned out to be unnecessary and would have let windows wander onto a screen that doesn't exist.
- [x] Raw mouse input, calibration, and reliable reconnects.
- [x] Background app with a top-bar icon.
- [ ] Detect phone rotation, or calibrate automatically.
- [ ] Optional keyboard forwarding while the cursor is on the phone.

## Contributing

The project is feature-complete for its original goal, but it's open to contributions. Bug reports, testing on other phones or desktops (KDE, other GNOME versions), and the roadmap items above are all welcome. Open an issue to discuss a bigger change, or send a pull request directly for small fixes. To try your changes, stop the app (`systemctl --user stop edgehop`) and run `python3 phone_mouse.py` in a terminal.

## License

[MIT](LICENSE). You're free to use, modify and share it, including commercially, as long as the copyright notice stays with it.
