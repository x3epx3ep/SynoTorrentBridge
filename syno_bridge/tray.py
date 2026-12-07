"""Windows notification area. Tk widgets are owned by the main thread."""
import logging
import queue
import sys
import threading
from pathlib import Path

import pystray
from PIL import Image

from . import __version__, winsync

log = logging.getLogger("tray")


class Tray:
    def __init__(self):
        self.actions = queue.SimpleQueue()
        self.status = "Запуск…"
        item = pystray.MenuItem
        menu = pystray.Menu(
            item(f"SynoTorrentBridge {__version__}", None, enabled=False),
            item(lambda _: self.status, None, enabled=False),
            pystray.Menu.SEPARATOR,
            item("Настройки…", lambda: self.actions.put("settings"), default=True),
            item("Открыть Download Station", lambda: self.actions.put("station")),
            item("Проверить подключение", lambda: self.actions.put("check")),
            pystray.Menu.SEPARATOR,
            item("Проверить обновления", lambda: self.actions.put("updates")),
            item("О программе", lambda: self.actions.put("about")),
            pystray.Menu.SEPARATOR,
            item("Выйти из программы", lambda: winsync.signals().close_all()))
        folder = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
        with Image.open(folder / "icon.ico") as image:
            picture = image.convert("RGBA")
        self.icon = pystray.Icon("SynoTorrentBridge", picture, "SynoTorrentBridge", menu)
        self.ready = threading.Event()

    def start(self):
        def show(icon):
            icon.visible = True
            self.ready.set()
        self.icon.run_detached(show)
        if not self.ready.wait(5):
            self.icon.stop()
            raise RuntimeError("Не удалось показать значок SynoTorrentBridge в трее")
        log.info("Значок в трее активен")

    def update(self, text):
        if text != self.status:
            self.status = text
            self.icon.title = "SynoTorrentBridge · " + text
            self.icon.update_menu()

    def stop(self):
        self.icon.stop()
