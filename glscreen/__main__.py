"""python3 -m glscreen [--preview DIR]

On the router: draws on /dev/fb0 and reads /dev/input/event0, with data from gllinkd on its
loopback. --preview renders each page to PNGs from the same live data, without the hardware.
"""

import argparse
import os
import sys
import time

from . import theme as t
from .api import Client, Store
from .app import App, run
from .pages.cellular import Cellular, Slot
from .pages.internet import Internet
from .pages.messages import Messages, Thread, conversations
from .pages.more import More
from .pages.overview import Overview
from .pages.router import Router

TABS = [Overview, Cellular, Router, Messages, More]


def main():
    ap = argparse.ArgumentParser(prog="glscreen")
    ap.add_argument("--api", default=os.environ.get("GLSCREEN_API", "https://127.0.0.1:9443"))
    ap.add_argument("--token-file", default="/etc/gl-link/screen.token")
    ap.add_argument("--cert", default="/etc/gl-link/tls/cert.pem")
    ap.add_argument("--fb", default="/dev/fb0")
    ap.add_argument("--touch", default="/dev/input/event0")
    ap.add_argument("--preview", metavar="DIR")
    args = ap.parse_args()
    try:
        with open(args.token_file) as f:
            token = f.read().strip()
    except OSError as e:
        sys.exit(f"glscreen: no token ({e}). Pair the screen: gllinkd devices local screen")
    client = Client(args.api, token, args.cert if args.api.startswith("https") else None)
    store = Store(client)
    app = App(store, TABS)
    if args.preview:
        preview(app, store, args.preview)
        return
    from .hw import Panel, Touch
    run(app, Panel(args.fb), Touch(args.touch))


def preview(app, store, out):
    """Each page, a pushed page, an alert and the spinner, as PNGs at 2x."""
    os.makedirs(out, exist_ok=True)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not all(store.get(k) is not None for k in ("snapshot", "wan", "sms")):
        time.sleep(0.3)

    def shot(name):
        app.step(time.monotonic())
        app.frame().resize((t.W * 2, t.H * 2)).save(os.path.join(out, f"{name}.png"))

    for i, cls in enumerate(TABS):
        app.tab = i
        shot(f"{i + 1}-{cls.title.lower()}")
    app.tab = 0
    app.stacks[0].append(Internet(app))
    shot("6-internet")
    app.stacks[0][1:] = [Slot(app, "sim1")]
    shot("7-sim")
    app.stacks[0][1:] = []
    convs = conversations(store.get("sms"))
    if convs:
        app.tab = 3
        app.stacks[3].append(Thread(app, convs[0]["last"].get("peer")))
        shot("8-thread")
        app.stacks[3][1:] = []
    app.tab = 1
    app.confirm("Use eSIM?", "Cellular data drops for a few seconds while the modem switches.",
                "Switch", None)
    shot("9-alert")
    app.dialog = None
    app.busy = {"label": "Switching SIM…", "start": time.monotonic() - 0.3}
    shot("10-busy")


if __name__ == "__main__":
    main()
