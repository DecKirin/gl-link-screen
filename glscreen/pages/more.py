"""More: the screen itself, GL's screen, and restarting the router."""

import subprocess

from .. import theme as t
from ..app import Page


class More(Page):
    title = "More"
    tab_icon = "ellipsis"
    sources = ("settings", "snapshot")

    def paint(self, p):
        p.large_title("More")
        p.section("This Screen")
        p.group([
            {"icon": "monitor-smartphone", "icon_tint": t.BLUE, "label": "Use GL's Screen",
             "tap": self._gl_screen},
        ])
        p.note("GL-Link's screen comes back from GL-Link on your iPhone or Mac, or by holding "
               "the power button for a second.")
        p.section("Router")
        p.group([
            {"icon": "rotate-ccw", "icon_tint": t.ORANGE, "label": "Restart", "chevron": False,
             "tap": self._restart},
        ])
        fw = ((self.store.get("settings") or {}).get("firmware") or {}).get("version")
        if fw:
            p.note(f"Firmware {fw}. Settings are in GL-Link on your iPhone or Mac.")

    def _gl_screen(self):
        def switch():
            # The package's toggle script stops this screen and starts GL's (on the router only).
            subprocess.Popen(["/usr/share/gl-link-screen/toggle.sh", "off"])
        self.app.confirm("Use GL's Screen?", "GL-Link's screen stops until it's switched back.",
                         "Use GL's", switch)

    def _restart(self):
        self.app.confirm(
            "Restart the Router?",
            "Everything connected loses internet for about a minute.", "Restart",
            lambda: self.app.act("Restarting…", lambda: self.store.client.post("/v1/system/reboot"),
                                 "Restarting: back in about a minute"), destructive=True)
