import json
import os
import signal
import subprocess
import sys

from PyQt6.QtCore import QSocketNotifier, Qt, QTimer
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QMainWindow, QMenu, QProgressBar, QSlider, QSystemTrayIcon, QToolTip, QVBoxLayout, QWidget,
)

from . import audio, device

APP_NAME = "Better Arctis Manager"
CONFIG_PATH = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
                           "better-arctis-manager", "settings.json")
DEFAULTS = {
    "chatmix": True,
    "auto_switch": True,
    "fallback_sink": None,
    "fallback_source": None,
    "chatmix_balance": 0,  # -100 = all game, 0 = both full, +100 = all chat
    "sidetone": 0,
    "mic_volume": 15,
    "mic_led": 2,
    "volume_limiter": False,
    "auto_off": 30,
    "eq_preset": "Flat",
    "eq": [0.0] * 10,
    "low_battery": 15,
}
AUTO_OFF_CHOICES = [(0, "Never"), (1, "1 min"), (5, "5 min"), (10, "10 min"), (15, "15 min"),
                    (30, "30 min"), (60, "1 hour"), (90, "1.5 hours")]
MIC_LED_CHOICES = ["Off", "Low", "Medium", "High"]


def load_settings():
    try:
        with open(CONFIG_PATH) as f:
            return {**DEFAULTS, **json.load(f)}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_settings(settings):
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump(settings, f, indent=2)


def battery_icon(percent, charging, connected):
    """Small tray icon: a battery outline filled to the current level."""
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    outline = QColor("#dddddd") if connected else QColor("#777777")
    p.setPen(outline)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(4, 16, 50, 32, 5, 5)
    p.fillRect(55, 26, 6, 12, outline)
    if connected:
        color = QColor("#3daee9") if charging else QColor("#27ae60") if percent > 20 else QColor("#da4453")
        p.fillRect(8, 20, int(42 * percent / 100), 24, color)
    p.end()
    return QIcon(pm)


HELP = {
    "battery": "Headset battery level, refreshed every 2 seconds. The tray icon shows it too, and you "
               "get a notification at 15%. Shows <i>Headset off</i> when the dongle is plugged in but "
               "the headset is powered off.",
    "auto_switch": "When the headset powers on, it becomes the default output and microphone. When it "
                   "powers off, your previous speakers and mic come back. Apps you pinned to a specific "
                   "device are not moved.",
    "chatmix": "Adds two outputs to your audio devices, <b>Arctis Game</b> and <b>Arctis Chat</b>, both "
               "played on the headset. Set voice apps (Discord, TeamSpeak…) to Arctis Chat and everything "
               "else to Arctis Game, so the slider below can balance them. Uncheck to send audio straight "
               "to the headset.",
    "balance": "Game ↔ Chat balance. Centered: both at full volume. Towards Game: voice chat gets quieter. "
               "Towards Chat: game audio gets quieter. Double-click to re-center.",
    "mic_volume": "Microphone level set in the headset itself (16 steps). Lower it if people hear you too "
                  "loud or distorted, raise it if they hear you too quietly. Separate from the input volume "
                  "in your system settings.",
    "sidetone": "Plays your own voice back into the headset, so you don't end up talking too loudly with "
                "your ears covered. Leftmost = off.",
    "mic_led": "Brightness of the light on the microphone that shows it is muted.",
    "limiter": "Caps the headset's maximum volume to protect your hearing.",
    "auto_off": "Turns the headset off after this long without audio, to save battery. <i>Never</i> keeps it "
                "on until you switch it off yourself.",
    "eq": "Shapes the headset's sound: bass on the left, treble on the right, ±10 dB per band. Applied by "
          "the headset hardware, not your PC, so it affects everything you hear.<br><br>"
          "<b>Flat</b>: unchanged · <b>Bass Boost</b>: more low end · <b>Focus</b>: clearer voices and "
          "footsteps · <b>Smiley</b>: punchy bass and crisp treble.",
}


class HelpIcon(QLabel):
    """Small round '?' that explains a control on hover or click."""

    def __init__(self, text):
        super().__init__("?")
        self.setToolTip(f"<p>{text}</p>")  # rich text so long tooltips wrap
        self.setFixedSize(16, 16)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)
        self.setStyleSheet("QLabel { border: 1px solid palette(mid); border-radius: 8px;"
                           " font-size: 10px; font-weight: bold; color: palette(placeholder-text); }")

    def mousePressEvent(self, event):
        QToolTip.showText(event.globalPosition().toPoint(), self.toolTip(), self)


def with_help(item, key):
    """`item` (a widget or a label text) followed by its '?' icon."""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(QLabel(item) if isinstance(item, str) else item)
    row.addWidget(HelpIcon(HELP[key]))
    row.addStretch(1)
    return box


class CenteringSlider(QSlider):
    def mouseDoubleClickEvent(self, event):
        self.setValue(0)


def debounced(parent, ms, fn):
    timer = QTimer(parent, singleShot=True, interval=ms)
    timer.timeout.connect(fn)
    return lambda *_: timer.start()  # swallow signal args (start(int) would set the interval)


class MainWindow(QMainWindow):
    def __init__(self, start_hidden):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon.fromTheme("audio-headset"))
        self.settings = load_settings()
        self.headset = None
        self.notifier = None
        self.status = None
        self.low_battery_warned = False
        self.chatmix = audio.ChatMix()
        self.last_mix = None
        self.controls_online = False
        self.audio_online = None  # headset power state last acted on by auto-switch
        self.chatmix_active = False
        self.missed_polls = 0
        self.pending = {}

        self._build_ui()
        self._build_tray()
        QApplication.instance().aboutToQuit.connect(self.cleanup)

        self.poll_timer = QTimer(self, interval=2000, timeout=self.poll)
        self.poll_timer.start()
        self.audio_timer = QTimer(self, interval=3000, timeout=self.sync_audio)
        self.audio_timer.start()
        QTimer.singleShot(0, self.poll)
        QTimer.singleShot(0, self.sync_audio)
        if not start_hidden:
            self.show()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        s = self.settings
        root = QWidget()
        layout = QVBoxLayout(root)

        # Status
        self.title = QLabel("<b>No headset found</b>")
        self.battery = QProgressBar(maximum=100, textVisible=True)
        self.battery_state = QLabel()
        status_box = QGroupBox("Status")
        sl = QVBoxLayout(status_box)
        sl.addWidget(self.title)
        self.auto_switch_box = QCheckBox("Switch audio to the headset automatically")
        self.auto_switch_box.setChecked(s["auto_switch"])
        self.auto_switch_box.toggled.connect(self.on_auto_switch_toggled)
        row = QHBoxLayout()
        row.addWidget(self.battery, 1)
        row.addWidget(self.battery_state)
        row.addWidget(HelpIcon(HELP["battery"]))
        sl.addLayout(row)
        sl.addWidget(with_help(self.auto_switch_box, "auto_switch"))
        layout.addWidget(status_box)

        # ChatMix
        mix_box = QGroupBox("ChatMix")
        ml = QFormLayout(mix_box)
        self.chatmix_enabled = QCheckBox("Create \"Arctis Game\" and \"Arctis Chat\" outputs")
        self.chatmix_enabled.setChecked(s["chatmix"])
        self.chatmix_enabled.toggled.connect(self.on_chatmix_toggled)
        self.balance = CenteringSlider(Qt.Orientation.Horizontal, minimum=-100, maximum=100, value=s["chatmix_balance"])
        self.balance.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.balance.setTickInterval(100)
        self.balance.setPageStep(10)
        self.balance_label = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.balance.valueChanged.connect(self.on_balance)
        self.balance.valueChanged.connect(debounced(self, 500, self.save_balance))
        row = QHBoxLayout()
        row.addWidget(QLabel("Game"))
        row.addWidget(self.balance, 1)
        row.addWidget(QLabel("Chat"))
        row.addWidget(HelpIcon(HELP["balance"]))
        ml.addRow(with_help(self.chatmix_enabled, "chatmix"))
        ml.addRow(row)
        ml.addRow(self.balance_label)
        layout.addWidget(mix_box)
        self.on_balance(self.balance.value())

        # Microphone
        mic_box = QGroupBox("Microphone")
        mf = QFormLayout(mic_box)
        self.mic_volume = self._slider(0, device.MIC_VOLUME_MAX, s["mic_volume"])
        self.mic_volume.valueChanged.connect(
            debounced(self, 300, lambda: self.apply("mic_volume", self.mic_volume.value(), "set_mic_volume")))
        self.sidetone = self._slider(0, device.SIDETONE_MAX, s["sidetone"])
        self.sidetone.valueChanged.connect(
            debounced(self, 300, lambda: self.apply("sidetone", self.sidetone.value(), "set_sidetone")))
        self.mic_led = QComboBox()
        self.mic_led.addItems(MIC_LED_CHOICES)
        self.mic_led.setCurrentIndex(s["mic_led"])
        self.mic_led.currentIndexChanged.connect(lambda i: self.apply("mic_led", i, "set_mic_led"))
        mf.addRow(with_help("Mic volume", "mic_volume"), self.mic_volume)
        mf.addRow(with_help("Sidetone", "sidetone"), self.sidetone)
        mf.addRow(with_help("Mute LED", "mic_led"), self.mic_led)
        layout.addWidget(mic_box)

        # Headset
        hs_box = QGroupBox("Headset")
        hf = QFormLayout(hs_box)
        self.limiter = QCheckBox("Limit maximum volume")
        self.limiter.setChecked(s["volume_limiter"])
        self.limiter.toggled.connect(lambda v: self.apply("volume_limiter", v, "set_volume_limiter"))
        self.auto_off = QComboBox()
        for minutes, label in AUTO_OFF_CHOICES:
            self.auto_off.addItem(label, minutes)
        self.auto_off.setCurrentIndex(max(0, self.auto_off.findData(s["auto_off"])))
        self.auto_off.currentIndexChanged.connect(
            lambda _: self.apply("auto_off", self.auto_off.currentData(), "set_auto_off"))
        hf.addRow(with_help(self.limiter, "limiter"))
        hf.addRow(with_help("Auto power off", "auto_off"), self.auto_off)
        layout.addWidget(hs_box)

        # Equalizer
        eq_box = QGroupBox("Equalizer")
        el = QVBoxLayout(eq_box)
        self.eq_preset = QComboBox()
        self.eq_preset.addItems([*device.EQ_PRESETS, "Custom"])
        self.eq_preset.setCurrentText(s["eq_preset"])
        self.eq_preset.currentTextChanged.connect(self.on_eq_preset)
        row = QHBoxLayout()
        row.addWidget(self.eq_preset, 1)
        row.addWidget(HelpIcon(HELP["eq"]))
        el.addLayout(row)
        grid = QGridLayout()
        self.eq_sliders = []
        self.eq_labels = []
        push_eq = debounced(self, 400, self.on_eq_changed)
        for i, freq in enumerate(device.EQ_BANDS):
            slider = QSlider(Qt.Orientation.Vertical, minimum=-20, maximum=20, value=int(s["eq"][i] * 2))
            slider.setMinimumHeight(120)
            slider.setTickPosition(QSlider.TickPosition.TicksBothSides)
            slider.setTickInterval(10)
            value = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
            slider.valueChanged.connect(lambda v, lbl=value: lbl.setText(f"{v / 2:+g}"))
            slider.valueChanged.connect(push_eq)
            value.setText(f"{slider.value() / 2:+g}")
            name = f"{freq // 1000}k" if freq >= 1000 else str(freq)
            grid.addWidget(value, 0, i, Qt.AlignmentFlag.AlignHCenter)
            grid.addWidget(slider, 1, i, Qt.AlignmentFlag.AlignHCenter)
            grid.addWidget(QLabel(name), 2, i, Qt.AlignmentFlag.AlignHCenter)
            self.eq_sliders.append(slider)
        el.addLayout(grid)
        layout.addWidget(eq_box)

        self.device_widgets = [mic_box, hs_box, eq_box]
        self.setCentralWidget(root)
        self.set_controls_enabled(False)

    @staticmethod
    def _slider(lo, hi, value):
        s = QSlider(Qt.Orientation.Horizontal, minimum=lo, maximum=hi, value=value)
        s.setTickPosition(QSlider.TickPosition.TicksBelow)
        s.setPageStep(1)
        return s

    def _build_tray(self):
        self.tray = QSystemTrayIcon(battery_icon(0, False, False), self)
        menu = QMenu()
        show = QAction("Open", self, triggered=self.show_window)
        quit_ = QAction("Quit", self, triggered=self.quit)
        menu.addAction(show)
        menu.addSeparator()
        menu.addAction(quit_)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda r: self.toggle_window() if r == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.setToolTip(APP_NAME)
        self.tray.show()

    def show_window(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def toggle_window(self):
        self.hide() if self.isVisible() else self.show_window()

    def closeEvent(self, event):
        if QSystemTrayIcon.isSystemTrayAvailable():
            event.ignore()
            self.hide()
        else:
            self.quit()

    def quit(self):
        QApplication.quit()

    def cleanup(self):
        try:
            self.chatmix.teardown()
        except (subprocess.CalledProcessError, OSError):
            pass
        if self.headset:
            self.headset.close()

    def set_controls_enabled(self, enabled):
        for w in self.device_widgets:
            w.setEnabled(enabled)

    # ------------------------------------------------------------ device
    def connect_headset(self):
        found = device.find_hidraw()
        if not found:
            return False
        try:
            self.headset = device.Headset(*found)
        except PermissionError:
            self.title.setText(f"<b>No permission on {found[0]}</b> — install the udev rule (see README)")
            return False
        except OSError:
            return False
        self.notifier = QSocketNotifier(self.headset.fd, QSocketNotifier.Type.Read, self)
        self.notifier.activated.connect(self.on_readable)
        self.title.setText(f"<b>{self.headset.name}</b>")
        self.missed_polls = 0
        try:
            self.headset.request_settings()
            while self.pending:  # settings changed while the handle was gone
                method, value = self.pending.popitem()
                getattr(self.headset, method)(value)
        except OSError:
            self.drop_handle()
            return False
        return True

    def drop_handle(self):
        """Close the hidraw handle but keep showing the last status.

        fwupd's steelseries plugin briefly detaches the kernel driver every ~20 s, which
        destroys and recreates the hidraw node: reconnect quickly instead of flashing
        'disconnected'."""
        if self.notifier:
            self.notifier.setEnabled(False)
            self.notifier.deleteLater()
            self.notifier = None
        if self.headset:
            self.headset.close()
            self.headset = None
        QTimer.singleShot(300, self.poll)

    def poll(self):
        if not self.headset and not self.connect_headset():
            self.missed_polls += 1
            if self.missed_polls == 3 and self.status:  # really gone (dongle unplugged)
                self.status = None
                self.title.setText("<b>No headset found</b>")
                self.update_status_ui()
            return
        try:
            self.headset.request_status()
        except OSError:
            self.drop_handle()

    def on_readable(self):
        try:
            reports = self.headset.read_reports()
        except OSError:
            self.drop_handle()
            return
        for data in reports:
            parsed = device.Headset.parse_report(data)
            if not parsed:
                continue
            kind, value = parsed
            if kind == "status":
                self.status = value
                self.update_status_ui()
            elif kind == "sidetone":
                self.sidetone.blockSignals(True)
                self.sidetone.setValue(value)
                self.sidetone.blockSignals(False)
                self.settings["sidetone"] = value

    def apply(self, key, value, method):
        self.settings[key] = value
        save_settings(self.settings)
        if not self.headset:
            self.pending[method] = value
            return
        try:
            getattr(self.headset, method)(value)
        except OSError:
            self.pending[method] = value  # resent after reconnect
            self.drop_handle()

    def on_eq_preset(self, name):
        if name == "Custom":
            return
        for slider, gain in zip(self.eq_sliders, device.EQ_PRESETS[name]):
            slider.setValue(int(gain * 2))  # each change schedules a (debounced) push

    def on_eq_changed(self):
        gains = [s.value() / 2 for s in self.eq_sliders]
        preset = next((n for n, g in device.EQ_PRESETS.items() if list(g) == gains), "Custom")
        self.eq_preset.blockSignals(True)
        self.eq_preset.setCurrentText(preset)
        self.eq_preset.blockSignals(False)
        self.settings["eq_preset"] = preset
        self.apply("eq", gains, "set_equalizer")

    # ------------------------------------------------------------ status
    def update_status_ui(self):
        st = self.status
        online = bool(st and st.connected)
        if online and not self.controls_online and self.headset:
            self.headset.request_settings()  # headset just came on: re-read sidetone
        self.controls_online = online
        self.set_controls_enabled(online)
        if not st:
            self.battery.setValue(0)
            self.battery_state.setText("")
            self.tray.setIcon(battery_icon(0, False, False))
            self.tray.setToolTip(f"{APP_NAME}\nNo headset found")
            self.audio_online = None  # dongle gone: PipeWire falls back on its own
            return
        if self.settings["auto_switch"] and online != self.audio_online and self.auto_switch(online):
            self.audio_online = online
        if online:
            self.battery.setValue(st.battery)
            state = "Charging" if st.charging else "On battery"
            tip = f"{self.headset.name}: {st.battery}%{' (charging)' if st.charging else ''}"
        else:
            self.battery.setValue(0)
            state = "Headset off"
            tip = f"{self.headset.name}: headset off"
        self.battery_state.setText(state)
        self.tray.setIcon(battery_icon(st.battery, st.charging, online))
        self.tray.setToolTip(tip)

        # Hardware ChatMix dial: the Nova 5 (0x2232) has none and reports constant bytes,
        # so only follow the dial once its value actually moves (in case a variant has one).
        dial = (st.game, st.chat)
        if self.last_mix is not None and dial != self.last_mix and max(dial) == 100:
            self.balance.setValue(-(100 - st.chat) if st.chat < 100 else 100 - st.game)
        self.last_mix = dial

        # Low battery warning
        if online and not st.charging and st.battery <= self.settings["low_battery"]:
            if not self.low_battery_warned:
                self.low_battery_warned = True
                self.tray.showMessage("Headset battery low", f"{self.headset.name}: {st.battery}% left",
                                      QSystemTrayIcon.MessageIcon.Warning, 10000)
        elif st.charging or st.battery > self.settings["low_battery"] + 5:
            self.low_battery_warned = False

    # ------------------------------------------------------------- audio
    @staticmethod
    def balance_levels(v):
        """Like GG: centered = both at 100 %, moving to one side lowers the other channel."""
        return (100 - max(0, v), 100 + min(0, v))  # (game, chat)

    def on_balance(self, v):
        game, chat = self.balance_levels(v)
        self.balance_label.setText(f"Game {game}%  ·  Chat {chat}%")
        self.chatmix.mix = (game, chat)
        if self.settings["chatmix"]:
            try:
                self.chatmix.apply(game, chat)
            except (subprocess.CalledProcessError, OSError):
                pass

    def save_balance(self):
        self.settings["chatmix_balance"] = self.balance.value()
        save_settings(self.settings)

    def on_chatmix_toggled(self, enabled):
        self.settings["chatmix"] = enabled
        save_settings(self.settings)
        self.sync_audio()

    def sync_audio(self):
        try:
            if self.settings["chatmix"]:
                self.chatmix_active = self.chatmix.ensure()
            else:
                self.chatmix.teardown()
                self.chatmix_active = False
        except (subprocess.CalledProcessError, OSError) as e:
            print(f"ChatMix: {e}", file=sys.stderr)

    def on_auto_switch_toggled(self, enabled):
        self.settings["auto_switch"] = enabled
        save_settings(self.settings)
        self.audio_online = None  # act on the next status report

    def auto_switch(self, online):
        """Returns False if it should be retried (headset sound card not there yet)."""
        try:
            if online:
                if self.settings["chatmix"]:
                    self.sync_audio()
                output = audio.GAME if self.chatmix_active else audio.find_headset_sink()
                if not output:
                    return False
                prev_sink, prev_source = audio.switch_to_headset(output)
                self.settings["fallback_sink"] = prev_sink or self.settings["fallback_sink"]
                self.settings["fallback_source"] = prev_source or self.settings["fallback_source"]
                save_settings(self.settings)
            else:
                audio.switch_away(self.settings["fallback_sink"], self.settings["fallback_source"])
        except (subprocess.CalledProcessError, OSError) as e:
            print(f"Auto-switch: {e}", file=sys.stderr)
        return True


INSTANCE_KEY = f"better-arctis-manager-{os.getuid()}"


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("better-arctis-manager")
    app.setQuitOnLastWindowClosed(False)

    # Single instance: a second launch just shows the running app's window.
    probe = QLocalSocket()
    probe.connectToServer(INSTANCE_KEY)
    if probe.waitForConnected(500):
        if "--minimized" not in sys.argv:
            probe.write(b"show")
            probe.waitForBytesWritten(500)
        probe.disconnectFromServer()
        return
    QLocalServer.removeServer(INSTANCE_KEY)  # stale socket from a crash
    server = QLocalServer(app)
    server.listen(INSTANCE_KEY)

    window = MainWindow(start_hidden="--minimized" in sys.argv)

    def on_connection():
        conn = server.nextPendingConnection()
        conn.readyRead.connect(lambda: conn.readAll() and window.show_window())
        conn.disconnected.connect(conn.deleteLater)

    server.newConnection.connect(on_connection)
    signal.signal(signal.SIGINT, lambda *_: window.quit())
    signal.signal(signal.SIGTERM, lambda *_: window.quit())
    QTimer(app, interval=500, timeout=lambda: None).start()  # let Python handle signals
    sys.exit(app.exec())
