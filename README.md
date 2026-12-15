# Better Arctis Manager

A small SteelSeries GG replacement for the **Arctis Nova 5 / Nova 5X Wireless** on Linux.
It covers the headset and audio features only: no accounts, overlays or game integrations.

| Feature | How |
|---|---|
| **ChatMix** | Creates two outputs, *Arctis Game* and *Arctis Chat*, looped into the headset, with a Game ↔ Chat balance slider (as in GG). |
| **Auto-switch** | When the headset powers on, it becomes the default output (*Arctis Game*) and mic. When it powers off, the previous output and mic come back. Can be turned off. |
| **Battery** | Shows the level and charging state. A tray icon shows the battery, and you get a notification at 15%. |
| **Microphone** | Mic volume (16 steps), sidetone (off + 10 steps), mute LED brightness. |
| **Headset** | Volume limiter, auto power-off timer. |
| **Equalizer** | 10-band EQ (±10 dB, 0.5 dB steps) with the stock presets: Flat, Bass Boost, Focus, Smiley. |

Settings you change are written to the headset's flash, like GG does, and also remembered in
`~/.config/better-arctis-manager/settings.json`.

## Requirements

- Python 3 + PyQt6 (`python3-pyqt6` / `python-pyqt6`)
- PipeWire (with `pipewire-pulse`) or PulseAudio, plus `pactl`

The headset protocol talks to `/dev/hidraw` directly, so it needs no `hidapi`/`pyusb`.

## Install

```sh
./install.sh            # copies the app to ~/.local, adds a menu entry + autostart, installs a udev rule (sudo)
./install.sh --uninstall
```

After installing the udev rule, unplug and replug the dongle once.

To run it from the source tree instead: `python3 -m arctis_nova5` (`--minimized` starts it in the tray).

## Using ChatMix

Pick **Arctis Game** as the output for games and music. Pick **Arctis Chat** as the output in
Discord, TeamSpeak and similar apps (or move streams in `pavucontrol` / the KDE audio applet).
Then balance them with the slider: centered, both play at full volume; moving it towards one
side lowers the other. Double-click the slider to re-center.

The Nova 5 (`0x2232`) has no hardware ChatMix dial: its status report always carries the same
game/chat bytes, so the balance is done in software, as GG does on Windows. If a variant does
report a moving dial, the slider follows it.

If the headset was your default output, *Arctis Game* becomes the default automatically.
Quitting the app, or unplugging the dongle, removes both outputs and moves streams back to the headset.

## Notes

- **fwupd** (the Linux firmware updater) polls the receiver every ~20 s and briefly re-binds its
  HID interface. The app reconnects automatically. To stop the polling, which also stops Linux from
  offering firmware updates for the headset, add `DisabledPlugins=steelseries` under `[fwupd]` in
  `/etc/fwupd/fwupd.conf`.

## Credits

The HID protocol comes from [HeadsetControl](https://github.com/Sapd/HeadsetControl).
The ChatMix approach is inspired by [Linux-Arctis-Manager](https://github.com/elegos/Linux-Arctis-Manager).

**VIBE-CODED with Claude Code. Software quality and security may be insufficient depending on your use case.**
