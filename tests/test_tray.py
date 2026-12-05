"""Run on Windows with python -m unittest discover -s tests -p test_tray.py."""
import threading
import time
import unittest
import uuid
from unittest.mock import patch, Mock

from syno_bridge import monitor, winsync, gui
from syno_bridge.tray import Tray


class TrayTests(unittest.TestCase):
    def test_exit_during_slow_request(self):
        waiting = threading.Event()
        release = threading.Event()
        finished = []
        client = Mock()

        def slow():
            waiting.set()
            release.wait(15)
            return []

        client.list_tasks.side_effect = slow
        signals = Mock()
        signals.closing.side_effect = lambda: signals.close_all.called
        signals.settings_requested.return_value = False
        root = gui.setup_root()
        tray = Tray()
        name = "Local\\BridgeTest." + uuid.uuid4().hex

        def exercise():
            if not waiting.is_set():
                root.after(50, exercise)
                return
            tray.icon()
            root.after(350, exit_menu)

        def exit_menu():
            finished.append(time.monotonic())
            tray.icon.menu.items[-1](tray.icon)

        root.after(150, exercise)
        root.after(6000, root.destroy)
        try:
            with patch.object(winsync, "signals", return_value=signals), \
                    patch.object(winsync, "MONITOR_MUTEX", name), \
                    patch.object(winsync, "MONITOR_STOP_EVENT", name + ".stop"), \
                    patch.object(gui, "setup_root", return_value=root), \
                    patch.object(gui, "SettingsDialog") as dialog, \
                    patch("syno_bridge.tray.Tray", return_value=tray), \
                    patch.object(monitor, "_load_state", return_value={}), \
                    patch.object(monitor.Monitor, "_make_client", return_value=client), \
                    patch.object(monitor, "load_config", return_value=dict(host="test", username="user")):
                monitor.run(force_monitor=True)
                self.assertTrue(finished)
                self.assertLess(time.monotonic() - finished[0], 2)
                signals.close_all.assert_called_once()
                dialog.assert_called_once_with(root)
                self.assertFalse(winsync.monitor_running())
        finally:
            release.set()
