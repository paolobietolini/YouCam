# YouCam for Linux

A floating camera overlay and screen recorder: a camera without a window frame, with selectable cameras, shapes and microphone input. This is a Linux port of [antirez/youcam](https://github.com/antirez/youcam) (macOS, MIT license).

Developed for KDE Plasma on Wayland. Other desktops have not been tried.

## Run

Needs Python 3, PyQt6 and GStreamer (developed with Python 3.12 and Qt 6.10). On Ubuntu and derivatives:

```sh
sudo apt install python3-pyqt6 python3-gi gir1.2-gstreamer-1.0 libxcb-cursor0 \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
  gstreamer1.0-plugins-ugly gstreamer1.0-libav gstreamer1.0-pipewire \
  xdg-desktop-portal pipewire
```

```sh
make run        # run from this folder
make install    # add to your application menu (needed for global shortcuts)
make uninstall
```

`make install` points the menu entry at this folder, so run it again if you move it.

## Use

- **Right-click the camera** for controls, or use the tray icon. Drag to move it; scroll to resize. Choose a circle, square or rectangle.
- **Recording Area → Select Area…** selects a region. Drag its corner dots to adjust it before recording, or choose **Whole Screen**. Your choice is remembered.
- **Start Recording**, **Pause / Resume** and **Stop Recording** control capture. The first time, your desktop asks which screen to share: pick the one your area is on. Movies save to `~/Desktop/YouCam-Recording-<date>-<time>.mov`.
- **Save Recordings To…** picks another folder, which is remembered. If it is missing or read-only when you start recording, you get an error and nothing is recorded.
- **Audio Input** selects a microphone and provides a gain slider and live level meter. System and app audio are not recorded. In the tray menu, the slider is in the recording panel.
- **Show Recording Panel** opens optional controls. **Hide Camera** records just the screen.
- With the camera focused: `1` `2` `3` choose the shape, `+` `-` resize, `H` hides, `Ctrl+Q` quits.

## Global shortcuts

**Ctrl+Alt+Meta+R** starts and stops; **Ctrl+Alt+Meta+P** pauses and resumes. Run `make install` first. If the menu says *Global shortcuts unavailable*, assign the keys in System Settings → Keyboard → Shortcuts.

Where the desktop has no shortcuts portal (for example GNOME before version 48), bind your own keys to `youcam.py --toggle-recording` and `youcam.py --toggle-pause`.

## Differences from the Mac version

| | Linux |
|---|---|
| Windows | Run through XWayland, so they can float and position themselves. With display scaling they may look slightly soft; recordings use the screen's full resolution. |
| Keeping controls out of recordings | KDE Plasma 6.6 or later. Elsewhere the panel and menus appear if they are inside the recorded area. The tray menu is drawn by the desktop and is always recorded. |
| Screen choice | Made in the system's screen sharing dialog. |
| Permissions | No camera or microphone prompts. |
| Save location | You can choose the folder; the Mac app always uses the Desktop. |
| Movie | Same format (H.264 and AAC in `.mov`, up to 4096 pixels, 30 fps). |

## Development

```sh
make test         # headless; no camera, microphone or screen access
make smoke-test   # opens the windows for two seconds
```

| Folder | Contents |
|---|---|
| `youcam/geometry.py`, `core.py` | Window and area geometry, pause timeline, gain, file names |
| `youcam/media/` | Camera, microphone, screen capture and movie writer (GStreamer) |
| `youcam/ui/` | Camera, recording panel, area picker and guides (Qt) |
| `youcam/recorder.py`, `app.py` | Recording states, menus and wiring |
| `youcam/portal.py`, `hotkeys.py`, `kwin.py` | Desktop integration |

[MIT license](LICENSE).
