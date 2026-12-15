"""Audio side, through pactl (PipeWire's pipewire-pulse or PulseAudio):

- ChatMix: two virtual outputs ("Arctis Game" / "Arctis Chat") looped into the headset,
  balanced by the app's slider.
- Auto-switch: move the default output/mic to the headset when it powers on and back when
  it powers off (the dongle's sound card stays present either way, so PipeWire can't tell).
"""

import json
import os
import subprocess

GAME = "arctis_game"
CHAT = "arctis_chat"
DESCRIPTIONS = {GAME: "Arctis Game", CHAT: "Arctis Chat"}
HEADSET_PRODUCT_IDS = ("0x2232", "0x2253")


_ENV = {**os.environ, "LC_ALL": "C"}  # localized descriptions break pactl's JSON output


def _pactl(*args):
    return subprocess.run(["pactl", *args], capture_output=True, text=True, check=True, env=_ENV).stdout


def _json(*args):
    return json.loads(_pactl("-f", "json", *args) or "[]")


def _modules():
    """[(index, name, argument)] — the JSON module list has no index, so parse the short form."""
    out = []
    for line in _pactl("list", "short", "modules").splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            out.append((parts[0], parts[1], parts[2] if len(parts) > 2 else ""))
    return out


def _is_headset(node):
    props = node.get("properties", {})
    return ((props.get("device.vendor.id") == "0x1038" and props.get("device.product.id") in HEADSET_PRODUCT_IDS)
            or "Arctis_Nova_5" in node["name"])


def find_headset_sink():
    return next((s["name"] for s in _json("list", "sinks") if _is_headset(s)), None)


def find_headset_source():
    return next((s["name"] for s in _json("list", "sources")
                 if _is_headset(s) and not s["name"].endswith(".monitor")), None)


def switch_to_headset(output):
    """Make `output` (headset sink or Arctis Game) and the headset mic the defaults.
    Returns the previous (sink, source) defaults that aren't the headset, to restore later."""
    mine = {find_headset_sink(), GAME, CHAT}
    prev_sink = _pactl("get-default-sink").strip()
    prev_source = _pactl("get-default-source").strip()
    mic = find_headset_source()
    _pactl("set-default-sink", output)
    if mic:
        _pactl("set-default-source", mic)
    return (None if prev_sink in mine else prev_sink,
            None if prev_source == mic or prev_source.startswith(("arctis_game", "arctis_chat")) else prev_source)


def _usable(kind, exclude):
    """Names of real, plugged-in devices (no monitors, no unavailable ports such as unplugged HDMI)."""
    names = []
    for node in _json("list", kind):
        if node["name"] in exclude or node["name"].endswith(".monitor"):
            continue
        ports = node.get("ports") or []
        active = next((p for p in ports if p["name"] == node.get("active_port")), ports[0] if ports else None)
        if active and active.get("availability") == "not available":
            continue
        names.append(node["name"])
    return names


def switch_away(prev_sink, prev_source):
    """Headset powered off: restore the remembered defaults (or any other usable device)."""
    headset, mic = find_headset_sink(), find_headset_source()
    for kind, current, mine, prev in (("sinks", "get-default-sink", {headset, GAME, CHAT}, prev_sink),
                                      ("sources", "get-default-source", {mic}, prev_source)):
        if None in mine or _pactl(current).strip() not in mine:
            continue
        others = _usable(kind, mine)
        target = prev if prev in others else (others[0] if others else None)
        if target:
            _pactl(current.replace("get", "set"), target)


class ChatMix:
    def __init__(self):
        self.mix = (100, 100)
        self._loopbacks = {}  # channel -> loopback module index

    def _ours(self):
        """{'sink': {channel: idx}, 'loop': {channel: (idx, target_sink)}} for modules we created."""
        found = {"sink": {}, "loop": {}}
        for idx, name, arg in _modules():
            args = dict(a.split("=", 1) for a in arg.split() if "=" in a)
            for ch in (GAME, CHAT):
                if name == "module-null-sink" and args.get("sink_name") == ch:
                    found["sink"][ch] = idx
                elif name == "module-loopback" and args.get("source") == ch + ".monitor":
                    found["loop"][ch] = (idx, args.get("sink"))
        return found

    def ensure(self):
        """Create/repair the virtual outputs. Returns True if active."""
        headset = find_headset_sink()
        if headset is None:
            self.teardown()
            return False
        ours = self._ours()
        created = False
        for ch in (GAME, CHAT):
            if ch not in ours["sink"]:
                _pactl("load-module", "module-null-sink", f"sink_name={ch}",
                       f"sink_properties='device.description=\"{DESCRIPTIONS[ch]}\"'")
                created = True
            loop = ours["loop"].get(ch)
            if loop and loop[1] != headset:
                _pactl("unload-module", loop[0])
                loop = None
            if loop is None:
                idx = _pactl("load-module", "module-loopback", f"source={ch}.monitor", f"sink={headset}",
                             "latency_msec=20", "source_dont_move=true", "sink_dont_move=true").strip()
                self._loopbacks[ch] = idx
                created = True
            else:
                self._loopbacks[ch] = loop[0]
        if created:
            if _pactl("get-default-sink").strip() == headset:
                _pactl("set-default-sink", GAME)
            self.apply(*self.mix)
        return True

    def apply(self, game, chat):
        """Set the loopback volumes from the dial (0-100 each)."""
        self.mix = (game, chat)
        if not self._loopbacks:
            return
        owner = {idx: ch for ch, idx in self._loopbacks.items()}
        levels = {GAME: game, CHAT: chat}
        for si in _json("list", "sink-inputs"):
            ch = owner.get(str(si.get("owner_module")))
            if ch:
                _pactl("set-sink-input-volume", str(si["index"]), f"{levels[ch]}%")

    def teardown(self):
        ours = self._ours()
        if not ours["sink"] and not ours["loop"]:
            return
        headset = find_headset_sink()
        if headset and _pactl("get-default-sink").strip() in (GAME, CHAT):
            _pactl("set-default-sink", headset)
        for idx, _ in ours["loop"].values():
            _pactl("unload-module", idx)
        for idx in ours["sink"].values():
            _pactl("unload-module", idx)
        self._loopbacks.clear()
