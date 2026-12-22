"""Offline tests for the tray and both update entry points."""
import gc
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from syno_bridge import config, gui, monitor, release_ui as ui, updater
from syno_bridge.tray import Tray


def click(win, name):
    def widgets(parent):
        for child in parent.winfo_children():
            yield child
            yield from widgets(child)
    next(b for b in widgets(win) if b.winfo_class() == "Button" and b["text"] == name).invoke()


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        for attr, value in (("APP_DIR", folder), ("CONFIG_PATH", folder / "config.json")):
            p = patch.object(config, attr, value)
            p.start()
            self.addCleanup(p.stop)
        self.root = gui.setup_root()
        self.addCleanup(self.destroy_ui)
        self.center = ui.release_ui(self.root)
        self.release = {"tag": "v9.0.0", "notes": "## Новости\n- Новый пункт",
                        "sha256": "a"*64, "url": "https://example.invalid/app", "size": 123}

    def destroy_ui(self):
        # Finalize Tk objects on the GUI thread before the next tray test.
        self.root.destroy()
        del self.center, self.root
        gc.collect()

    @classmethod
    def tearDownClass(cls):
        gc.collect()

    def test_launch_only_with_nas_address(self):
        cfg = dict(host="nas.example.com", port=5001, https=True, username="demo", password_enc="secret")
        self.assertEqual(monitor.station_url(cfg),
                         "https://nas.example.com:5001/?launchApp=SYNO.SDS.DownloadStation.Application")
        for bad in ["", "user:pass@nas", "test/a", "nas?token"]:
            with self.assertRaises(ValueError):
                monitor.station_url(dict(cfg, host=bad))

    def test_tray_commands(self):
        tray = Tray()
        for item in tray.icon.menu.items:
            if item.text in ("Открыть Download Station", "Проверить подключение",
                             "Проверить обновления", "О программе"):
                item(tray.icon)
        self.assertEqual([tray.actions.get_nowait() for _ in range(4)],
                         ["station", "check", "updates", "about"])

    def test_notes_from_github(self):
        data = dict(tag_name="v9.0.0", body=self.release["notes"], assets=[
            dict(name="SynoTorrentBridge.exe", browser_download_url="https://example.invalid")])
        with patch.object(updater.tls, "urlopen", return_value=io.BytesIO(json.dumps(data).encode())):
            self.assertEqual(ui.notes_text(updater.check_latest()["notes"]), "Новости\n•  Новый пункт")

    def test_about_is_local_and_unique(self):
        with patch.object(updater, "check_latest") as fetch:
            self.center.about()
            first = self.center.info_win
            self.center.about()
            self.assertIs(first, self.center.info_win)
            self.assertIn("ещё не", self.center.checked["text"])
            fetch.assert_not_called()

    def test_later_skip_manual_and_next_release(self):
        with patch.object(ui, "run_bg", side_effect=lambda root, fn, ok, err: ok(self.release)):
            self.center.check(False)
            click(self.center.offer_win, "Напомнить позже")
            self.assertNotIn("skip_release", config.load_config())
            self.center.check(False)
            click(self.center.offer_win, "Пропустить версию")
            cfg = config.load_config()
            self.assertTrue(cfg["last_release_check"])
            self.assertFalse(ui.should_offer("v9.0.0", False, cfg))
            self.assertTrue(ui.should_offer("v9.0.1", False, cfg))
            self.center.check(False)
            self.assertFalse(self.center.offer_win.winfo_exists())
            self.center.check(True)
            self.assertTrue(self.center.offer_win.winfo_exists())
            with patch.object(self.center, "install") as install:
                click(self.center.offer_win, "Обновить")
                install.assert_called_once_with(self.release)

    def test_check_does_not_repeat_or_clear_date_on_failure(self):
        ui.remember(last_release_check="yesterday")
        with patch.object(ui, "run_bg") as bg, patch.object(ui.messagebox, "showerror") as err:
            self.center.check(False)
            self.center.check(True)
            bg.assert_called_once()
            bg.call_args.args[-1](TimeoutError())
            err.assert_called_once()
            self.assertFalse(self.center.busy)
            self.assertEqual(config.load_config()["last_release_check"], "yesterday")

    def test_installed_update_handoff(self):
        with patch.object(ui.sys, "frozen", True, create=True), \
                patch.object(ui.registry_win, "installed", return_value=True), \
                patch.object(ui.updater, "download") as download, \
                patch.object(ui.subprocess, "Popen") as start, \
                patch.object(ui.winsync, "signals") as signals, \
                patch.object(ui, "run_bg", side_effect=lambda root, fn, ok, err: ok(fn())):
            self.center.install(self.release)
            dst = download.call_args.args[1]
            download.assert_called_once_with(self.release["url"], dst, sha256="a"*64, size=123)
            start.assert_called_once()
            self.assertEqual(start.call_args.args[0], [dst, "/SILENT", "/NORESTART", "/UPDATE=1"])
            self.assertEqual(start.call_args.kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            signals.return_value.close_all.assert_called_once()
