"""Offline regression tests for installer and selection. Run with unittest discover."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from syno_bridge import config, registry_win as rw, updater
from syno_bridge.bencode import TorrentFile, TorrentMeta
from syno_bridge.gui import AddTorrentDialog
from syno_bridge.syno_api import SynoClient


class RegressionTests(unittest.TestCase):
    def test_paths(self):
        dialog = object.__new__(AddTorrentDialog)
        dialog.client = Mock()
        dialog.meta = TorrentMeta("Show", [TorrentFile("A/01.mkv", 1), TorrentFile("B/01.mkv", 1)])
        rows = [dict(name=f.path, size=1, id=i, index=i) for i, f in enumerate(dialog.meta.files)]
        dialog.client.list_bt_files.return_value = rows
        self.assertEqual(dialog._skip_by_names("task", ["B/01.mkv"]), 1)
        dialog.client.set_files_skip.assert_called_once_with("task", [1], skip=True)
        for row in rows:
            row["name"] = "Show/" + row["name"]
        self.assertEqual(dialog._pending_indexes(rows, {"B/01.mkv"}), [1])
        rows[1]["size"] = 2
        self.assertIsNone(dialog._pending_indexes(rows, {"B/01.mkv"}))
        self.assertIsNone(dialog._pending_indexes([rows[0]] * 2, {"A/01.mkv"}))

    def test_different_hash(self):
        client = object.__new__(SynoClient)
        uri = "magnet:?xt=urn%3Abtih%3A" + "b"*40
        client.list_tasks = Mock(return_value=[dict(id="other", title="Show",
                                 additional={"detail": {"uri": uri}})])
        self.assertEqual(client.find_new_task(set(), "a"*40, "Show"), "")
        self.assertEqual(client.find_new_task(set(), "b"*40, "Show"), "other")

    def test_stale_window(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(config, "APP_DIR", Path(tmp)), \
                patch.object(config, "CONFIG_PATH", Path(tmp) / "config.json"):
            a, b = config.load_config(), config.load_config()
            a["host"] = "new"
            config.remember_destination(a, "movies")
            config.save_config(a)
            config.remember_destination(b, "music")
            config.save_config(b)
            data = config.load_config()
            self.assertEqual(data["host"], "new")
            self.assertEqual(data["recent_destinations"], ["music", "movies"])

    def test_missing_digest(self):
        with patch.object(updater.tls, "urlopen") as request, self.assertRaises(OSError):
            updater.download("https://example.invalid", "unused")
        request.assert_not_called()

    def test_installed_asset(self):
        names = ["SynoTorrentBridge.exe", "SynoTorrentBridge-Setup-9.0.0.exe"]
        payload = json.dumps(dict(tag_name="v9.0.0", assets=[
            dict(name=n, browser_download_url="https://example.invalid/" + n) for n in names])).encode()
        for i in (0, 1):
            with patch.object(rw, "installed", return_value=bool(i)), \
                    patch.object(updater.tls, "urlopen", return_value=io.BytesIO(payload)):
                self.assertEqual(updater.check_latest()["name"], names[i])

    def test_setup_lifecycle(self):
        import sys
        import uuid
        from contextlib import ExitStack
        from syno_bridge import __main__ as app
        base = "Software\\SynoBridgeTests-" + uuid.uuid4().hex
        with ExitStack() as stack:
            for key in ("CLASSES", "BACKUP_KEY", "REGISTERED_APPS", "UNINSTALL_KEY", "RUN_KEY"):
                stack.enter_context(patch.object(rw, key, base + "\\" + key))
            stack.enter_context(patch.object(app, "_setup_logging"))
            stack.enter_context(patch("syno_bridge.dpi.enable"))
            stack.enter_context(patch("syno_bridge.winsync.stop_monitor"))
            stack.enter_context(patch.object(rw, "installed", return_value=True))
            stack.enter_context(patch.object(sys, "executable", r"C:\Bridge\SynoTorrentBridge.exe"))
            try:
                rw._set(rw.HKCU, rw.RUN_KEY, "test", "")
                rw._set(rw.HKCU, rw.UNINSTALL_KEY, "DisplayName", "Legacy")
                rw._set(rw.HKCU, rw.CLASSES + r"\magnet\shell\open\command", "", "previous")
                self.assertEqual(app.main(["--setup-configure", "associate", "monitor"]), 0)
                self.assertTrue(rw.is_registered())
                self.assertTrue(rw.is_autostart())
                self.assertIsNone(rw._get(rw.HKCU, rw.UNINSTALL_KEY, "DisplayName"))
                self.assertIsNotNone(rw._get(rw.HKCU, rw.REGISTERED_APPS, "SynoTorrentBridge"))
                self.assertEqual(app.main(["--setup-configure", "preserve"]), 0)
                self.assertTrue(rw.is_registered())
                self.assertEqual(app.main(["--setup-remove"]), 0)
                self.assertEqual(rw.registered_command(), "previous")
                self.assertFalse(rw.is_autostart())
                self.assertIsNone(rw._get(rw.HKCU, rw.REGISTERED_APPS, "SynoTorrentBridge"))
            finally:
                rw._delete_tree(rw.HKCU, base)

    def test_keep_new_handler(self):
        with patch.object(rw, "_restore", return_value="old"), \
                patch.object(rw, "_get", return_value='"another.exe" "%1"'), \
                patch.object(rw, "_set") as write, patch.object(rw, "_del_value"), \
                patch.object(rw, "_delete_tree"), patch.object(rw, "_key_empty", return_value=False):
            rw.unregister()
            write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
