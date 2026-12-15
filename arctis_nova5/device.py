"""Raw hidraw driver for the SteelSeries Arctis Nova 5 / 5X wireless base station.

Protocol taken from HeadsetControl (lib/devices/steelseries_arctis_nova_5.hpp).
Every packet is 64 bytes on interface 3 (usage page 0xFFC0). Byte 0 of a write is
the HID report id (0x00), the command starts at byte 1.
"""

import glob
import os
from dataclasses import dataclass

VENDOR_ID = 0x1038
PRODUCTS = {0x2232: "Arctis Nova 5", 0x2253: "Arctis Nova 5X"}
HID_INTERFACE = 3
MSG_SIZE = 64

EQ_BANDS = (32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
EQ_PRESETS = {
    "Flat": (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    "Bass Boost": (3.5, 5.5, 4, 1, -1.5, -1.5, -1, -1, -1, -1),
    "Focus": (-5, -3.5, -1, -3.5, -2.5, 4, 6, -3.5, 0, 0),
    "Smiley": (3, 3.5, 1.5, -1.5, -4, -4, -2.5, 1.5, 3, 4),
}
SIDETONE_MAX = 10       # 11 discrete levels, 0 = off
MIC_VOLUME_MAX = 15     # 16 discrete levels
MIC_LED_LEVELS = (0x00, 0x01, 0x04, 0x0A)  # off, low, medium, high


@dataclass
class Status:
    connected: bool     # headset powered on and linked to the dongle
    battery: int        # percent
    charging: bool
    game: int           # ChatMix dial, 0-100
    chat: int           # ChatMix dial, 0-100


def find_hidraw():
    """Return (/dev/hidrawN, product_id) for the base station control interface, or None."""
    for entry in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            with open(os.path.join(entry, "device", "uevent")) as f:
                uevent = dict(line.strip().split("=", 1) for line in f if "=" in line)
        except OSError:
            continue
        try:
            _bus, vid, pid = (int(x, 16) for x in uevent.get("HID_ID", "").split(":"))
        except ValueError:
            continue
        if vid != VENDOR_ID or pid not in PRODUCTS:
            continue
        # .../1-2:1.3/0003:1038:2232.0007  -> USB interface number is after the last '.'
        usb_iface = os.path.basename(os.path.dirname(os.path.realpath(os.path.join(entry, "device"))))
        if usb_iface.rsplit(".", 1)[-1] == str(HID_INTERFACE):
            return "/dev/" + os.path.basename(entry), pid
    return None


class Headset:
    def __init__(self, path, product_id):
        self.path = path
        self.name = PRODUCTS[product_id]
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    # -- low level ---------------------------------------------------------
    def _write(self, *payload):
        os.write(self.fd, bytes((0x00, *payload)).ljust(MSG_SIZE, b"\0"))

    def _save(self):
        """Persist the current settings to the headset's flash."""
        self._write(0x09)
        self._write(0x35, 0x01)

    def read_reports(self):
        """Drain all pending input reports (non-blocking)."""
        reports = []
        while True:
            try:
                data = os.read(self.fd, 128)
            except BlockingIOError:
                return reports
            if not data:
                return reports
            reports.append(data)

    # -- queries (answers arrive as input reports, see parse_report) -------
    def request_status(self):
        self._write(0xB0)

    def request_settings(self):
        self._write(0x20)

    @staticmethod
    def parse_report(data):
        """Return ('status', Status) / ('sidetone', int) / None."""
        if len(data) >= 7 and data[0] == 0xB0:
            return "status", Status(
                connected=data[1] != 0x02,
                battery=max(0, min(100, data[3])),
                charging=data[4] == 0x01,
                game=data[5],
                chat=data[6],
            )
        if len(data) > 62 and data[0] == 0x20 and data[62] <= SIDETONE_MAX:
            return "sidetone", data[62]
        return None

    # -- settings ----------------------------------------------------------
    def set_sidetone(self, level):
        self._write(0x39, max(0, min(SIDETONE_MAX, level)))
        self._save()

    def set_mic_volume(self, level):
        self._write(0x37, max(0, min(MIC_VOLUME_MAX, level)))
        self._save()

    def set_mic_led(self, index):
        self._write(0xAE, MIC_LED_LEVELS[index])
        self._save()

    def set_volume_limiter(self, enabled):
        self._write(0x27, 1 if enabled else 0)
        self._save()

    def set_auto_off(self, minutes):
        self._write(0xA3, max(0, min(255, minutes)))

    def set_equalizer(self, gains):
        """gains: 10 values in dB, -10..+10 in 0.5 steps."""
        payload = [0x33]
        for i, (freq, gain) in enumerate(zip(EQ_BANDS, gains)):
            raw = int(round(20 + max(-10.0, min(10.0, gain)) * 2))
            flag = 0x01  # peaking
            if raw != 20 and i == 0:
                flag = 0x04  # low shelf
            elif raw != 20 and i == len(EQ_BANDS) - 1:
                flag = 0x05  # high shelf
            payload += [freq & 0xFF, freq >> 8, flag, raw, 0x86, 0x05]  # Q = 1.414
        self._write(*payload)
        self._save()
