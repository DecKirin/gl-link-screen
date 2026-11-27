"""Sleep, wake, brightness and the passcode, as GL's own screen does them.

- **GL's settings rule** (uci `gl_screen.generic`, set in GL's web UI): `AUTO_LOCK_TIME`
  (seconds without a touch before the screen goes dark), `ALWAYS_ON`, `BRIGHTNESS`,
  `ENABLE_PASSCODE` and `PASSCODE`.
- **Dark is off:** the backlight's power gate (`bl_power`, as GL's screen leaves it asleep) and
  the panel's own sleep (`fb0/blank`); nothing is drawn and the router isn't polled.
- **GL's platform script** sets brightness and the CPU's performance mode, as GL's screen calls
  it (`/etc/gl_screen/platform.sh set_brightness|set_performance|screen_active`).
- **The power key** (`/dev/input/event1`, `pmic_pwrkey`): a tap sleeps or wakes; held a
  second, it offers GL's screen. A tap is classified on release after the contact bounce has
  settled (bursts up to ~200 ms were measured on the Mudi by gl-e5800-dashboard).
- **The `gl_screen` ubus object:** while GL's screen is stopped, GL's low-power monitor and web
  UI still find one: `reload` re-reads the settings, `usb_otg` wakes the screen.
"""

import os
import queue
import struct
import subprocess
import sys
import threading
import time

PLATFORM = "/etc/gl_screen/platform.sh"
BACKLIGHT = "/sys/class/backlight/soc:backlight"
FB_BLANK = "/sys/class/graphics/fb0/blank"
KEY_POWER = 116
EVENT = struct.Struct("qqHHi")
SETTLE = 0.22          # quiet after a release before a tap counts
HOLD = 1.0             # held this long: a hold
HOLD_MAX = 2.5         # longer is the hardware's own power-off; left alone

DEFAULTS = {"AUTO_LOCK_TIME": "60", "ALWAYS_ON": "0", "BRIGHTNESS": "100",
            "ENABLE_PASSCODE": "0", "PASSCODE": ""}


def read_settings():
    """GL's screen settings, from uci; GL's defaults where unset or unreadable."""
    out = dict(DEFAULTS)
    try:
        text = subprocess.run(["uci", "-q", "show", "gl_screen.generic"], capture_output=True,
                              text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return out
    for line in text.splitlines():
        key, _, value = line.partition("=")
        name = key.rsplit(".", 1)[-1]
        if name in DEFAULTS:
            out[name] = value.strip().strip("'").strip('"')
    return out


class Settings:
    def __init__(self):
        self.load()

    def load(self):
        s = read_settings()
        try:
            self.timeout = max(5, int(s["AUTO_LOCK_TIME"]))
        except ValueError:
            self.timeout = 60
        self.always_on = s["ALWAYS_ON"] == "1"
        try:
            self.brightness = max(0, min(100, int(s["BRIGHTNESS"])))
        except ValueError:
            self.brightness = 100
        self.passcode = s["PASSCODE"] if s["ENABLE_PASSCODE"] == "1" and s["PASSCODE"] else None


def _write(path, value):
    try:
        with open(path, "w") as f:
            f.write(str(value))
    except OSError:
        pass


def _platform(*args):
    if os.path.exists(PLATFORM):
        subprocess.Popen([PLATFORM, *map(str, args)], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)


class Display:
    """The panel's power, as GL's screen switches it."""

    def __init__(self):
        self.on = True

    def wake(self, brightness):
        _write(FB_BLANK, 0)
        _write(os.path.join(BACKLIGHT, "bl_power"), 0)
        _platform("set_brightness", brightness)
        _platform("set_performance", 1)
        _platform("screen_active")
        self.on = True

    def sleep(self):
        _write(os.path.join(BACKLIGHT, "bl_power"), 1)
        _write(FB_BLANK, 1)
        _platform("set_performance", 0)
        self.on = False


class PowerKey:
    """`events` gets "tap" and "hold"."""

    def __init__(self, path="/dev/input/event1"):
        self.path = path
        self.events = queue.Queue()
        threading.Thread(target=self._run, name="power-key", daemon=True).start()

    def _run(self):
        try:
            f = open(self.path, "rb", buffering=0)
        except OSError as e:
            print(f"power key: {e}", file=sys.stderr)
            return
        pressed_at = None      # the first press of a burst
        released_at = None     # the last release of a burst
        held = False
        os.set_blocking(f.fileno(), False)
        while True:
            data = f.read(EVENT.size)
            now = time.monotonic()
            if data and len(data) == EVENT.size:
                _, _, typ, code, val = EVENT.unpack(data)
                if typ == 1 and code == KEY_POWER:
                    if val == 1:
                        if pressed_at is None or (released_at and now - released_at > SETTLE):
                            pressed_at, held = now, False
                        released_at = None
                    elif val == 0:
                        released_at = now
                continue
            if pressed_at is not None and released_at is None and not held \
                    and now - pressed_at >= HOLD:
                held = True
                self.events.put("hold")
            if pressed_at is not None and released_at is not None and now - released_at >= SETTLE:
                length = released_at - pressed_at
                if not held and length < HOLD:
                    self.events.put("tap")
                pressed_at = released_at = None
                held = False
            time.sleep(0.02)


class GlScreenObject:
    """Answers on ubus as `gl_screen` while GL's screen is stopped. Needs python3-ubus; without
    it (the lab, or before it's installed), GL's monitor just finds no screen, as now."""

    def __init__(self, on_reload, on_wake):
        self.on_reload = on_reload
        self.on_wake = on_wake
        threading.Thread(target=self._run, name="ubus", daemon=True).start()

    def _run(self):
        try:
            import ubus  # python3-ubus
        except ImportError:
            return
        while True:
            try:
                self._serve(ubus)
            except Exception as e:  # a lost ubus connection mustn't take the screen down
                print(f"gl_screen object: {e}; trying again in 30 s", file=sys.stderr)
            try:
                ubus.disconnect()
            except Exception:
                pass
            time.sleep(30)

    def _serve(self, ubus):
        ubus.connect()

        def set_(handler, data):
            method = (data or {}).get("method")
            if method == "reload":
                self.on_reload()
            elif method == "usb_otg":
                self.on_wake()
            else:
                print(f"gl_screen: ignored {method!r}", file=sys.stderr)
            handler.reply({})

        # GL's own screen may still hold the name for a moment as it stops: retried.
        ubus.add("gl_screen", {"set": {"method": set_,
                                       "signature": {"method": ubus.BLOBMSG_TYPE_STRING}}})
        print("gl_screen object: answering on ubus", file=sys.stderr, flush=True)
        while True:
            ubus.loop(1000)
