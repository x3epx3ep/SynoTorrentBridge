"""Offline regressions for authorisation, task ownership and interrupted operations."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from syno_bridge import bencode, config, gui, monitor, selection, updater
from syno_bridge.syno_api import LoginRefused, SynoClient, SynoError


def sync(parent, fn, ok, err):
    try:
        result = fn()
    except Exception as exc:
        err(exc)
    else:
        ok(result)


class Stability(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        for mod, key, value in [(config, "APP_DIR", self.folder),
                                (config, "CONFIG_PATH", self.folder / "config.json"),
                                (monitor, "APP_DIR", self.folder),
                                (monitor, "STATE_PATH", self.folder / "monitor.json"),
                                (gui, "run_bg", sync)]:
            p = patch.object(mod, key, value)
            p.start()
            self.addCleanup(p.stop)

    def dialog(self):
        d = object.__new__(gui.AddTorrentDialog)
        d.win, d.root, d.client = Mock(), Mock(), Mock()
        d._creating = d._closing = d._closed = False
        d._dialog = d._temporary = None
        d._busy, d._idle, d._finish_ok = Mock(), Mock(), Mock()
        d.torrent_bytes, d.torrent_filename = b"t", "demo.torrent"
        d.meta = bencode.TorrentMeta("Show", [bencode.TorrentFile("A", 1, True),
                                               bencode.TorrentFile("B", 2, False)], 3)
        d._selection = frozenset(["A"])
        return d

    def test_trial_profile(self):
        cfg = config.load_config()
        cfg.update(host="old", username="user", device_id="previous")
        config.save_config(cfg)
        w = object.__new__(gui.SettingsDialog)
        w.cfg, w._tested, w._test_id, w._pass_unchanged = cfg, None, 0, True
        w.on_verified = None
        w.lbl_status = Mock()
        for field, val in dict(host="new", user="user", port="5001", https=True,
                               verify=True, **{"pass": ""}).items():
            setattr(w, "v_"+field, Mock(get=Mock(return_value=val)))
        with patch.object(gui, "make_client", return_value=Mock(device_id="trusted")),                 patch.object(gui, "close_session_async"):
            w._test()
        self.assertEqual(config.load_config()["host"], "old")
        config.save_config(w._collect())
        self.assertEqual(config.load_config()["device_id"], "trusted")
        w.v_host.get.return_value = "third"
        self.assertEqual(w._collect()["device_id"], "")

    def test_refusal(self):
        for code in (400, 401, 402, 403, 404, 406):
            c = SynoClient("test", 5001, True)
            c.api_info = {"SYNO.API.Auth": {"maxVersion": 7}}
            c._request = Mock(side_effect=SynoError("test", code))
            with self.assertRaises(LoginRefused) as caught:
                c.login()
            m = monitor.Monitor(None, {})
            with patch.object(monitor, "show_toast") as toast:
                for _ in range(3):
                    if m.may_poll(False):
                        m.refusal(caught.exception)
                toast.assert_called_once()
                self.assertFalse(m.may_poll(False))
                self.assertTrue(m.may_poll(True))
                self.assertIsNone(m.refusal(SynoError("task error", code)))
                self.assertIsNone(m.refusal(TimeoutError()))
                self.assertTrue(m.may_poll(False))

    def test_otp_once(self):
        c = SynoClient("test", 5001, True, otp_code="123456")
        c.api_info = {"SYNO.API.Auth": {"maxVersion": 7}}
        c._request = Mock(return_value={"sid": "demo", "did": "trusted"})
        c.login()
        c.sid = None
        c.ensure()
        self.assertNotIn("otp_code", c._request.call_args.kwargs["post"])
        self.assertEqual(c._request.call_args.kwargs["post"]["device_id"], "trusted")

    def test_cancel_during_poll(self):
        for method in ("_poll_files", "_poll_pending"):
            d, w = self.dialog(), Mock(cancelled=False)
            d._temporary = Mock()
            cleanup = d._temporary
            d._unwant_then_dialog, d._show_pending_dialog = Mock(), Mock()
            def late(parent, fn, ok, err):
                w.cancelled = True
                ok([dict(name="file", id=1)])
            with patch.object(gui, "run_bg", late), patch.object(gui, "close_session_async",
                    side_effect=lambda client, action: action()):
                getattr(d, method)(w, {"task_id": "T"}, "video", time.time())
                d._cancel()
            cleanup.assert_called_once()
            d._unwant_then_dialog.assert_not_called()
            d._show_pending_dialog.assert_not_called()

    def test_exit_during_create(self):
        for ids in [("list", ""), ("", "task")]:
            d = self.dialog()
            d.magnet_uri = "magnet:?"
            def create(uri, dest):
                d.shutdown()
                return ids
            d.client.create_url_or_list.side_effect = create
            with patch.object(gui, "WaitDialog"), patch.object(gui, "close_session_async",
                    side_effect=lambda client, action: action()):
                d._magnet_flow("video")
            if ids[0]:
                d.client.pending_delete.assert_called_once_with("list")
            else:
                d.client.delete_task.assert_called_once_with("task")

    def test_ownership(self):
        c = object.__new__(SynoClient)
        c.list_tasks = Mock(return_value=[dict(id="other", title="Show")])
        self.assertEqual(c.find_new_task(set(), "a"*40, "Show"), "")

    def test_immediate_task(self):
        d = self.dialog()
        c = d.client = object.__new__(SynoClient)
        c.ensure = Mock()
        c.api_info = {"SYNO.DownloadStation2.Task": {"path": "entry.cgi"}}
        c._upload = Mock(return_value={"task_id": ["T1"]})
        d._apply_skip = Mock(return_value=1)
        d._create_torrent_flow("video", d.meta.files[1:])
        c._upload.assert_called_once()
        d._apply_skip.assert_called_once_with("T1", d.meta.files[1:])

    def test_incomplete(self):
        self.assertIsNone(self.dialog()._pending_indexes([dict(name="A", size=1, index=0)], {"A"}))

    def test_nas_names(self):
        for name, expected in [("x:y?.a", "x_y_.a"), ('a*"<>|\\b', "a______b"), (" lead.a", "lead.a"),
                               ("trail.", "trail"), ("dir. /in.a", "dir/in.a"), ("CON.a", "_CON.a"),
                               ("double//z.a", "double/z.a"), (".hid", ".hid"), ("Contact.a", "Contact.a")]:
            self.assertEqual(bencode.nas_path(name), expected)
            self.assertEqual(bencode.nas_path(expected), expected)

    def test_renamed_and_empty_files(self):
        d = self.dialog()
        d.meta = bencode.TorrentMeta("Шоу: 1", [bencode.TorrentFile("a?.mkv", 5), bencode.TorrentFile("b.srt", 2),
                                                bencode.TorrentFile("empty.txt", 0)], 7)
        rows = [dict(name="Шоу_ 1/a_.mkv", size=5, index=0), dict(name="Шоу_ 1/b.srt", size=2, index=1)]
        self.assertEqual(d._pending_indexes(rows, {"a?.mkv", "empty.txt"}), [0])
        self.assertIsNone(d._pending_indexes(rows[:1], {"a?.mkv"}))
        d.meta.files.append(bencode.TorrentFile("a:.mkv", 5))
        self.assertIsNone(d._pending_indexes(rows, {"a?.mkv"}))

    def test_exit_after_confirmation(self):
        d = self.dialog()
        d._temporary = Mock()
        cleanup = d._temporary
        d._finish_ok = lambda *a, **k: d.shutdown()
        with patch.object(gui, "MagnetFilesDialog", return_value=Mock(done=True, failed=False)):
            d._show_magnet_file_dialog([], "task", "video")
        cleanup.assert_not_called()
        d.client.delete_task.assert_not_called()
        d.root.destroy.assert_called_once()

    def test_exit_after_timeout(self):
        d = self.dialog()
        d._temporary = Mock()
        cleanup = d._temporary
        with patch.object(gui.messagebox, "showwarning", side_effect=lambda *a, **k: d.shutdown()):
            d._poll_files(Mock(cancelled=False), {"task_id": "T"}, "video", 0)
        cleanup.assert_not_called()

    def test_snapshot(self):
        d = self.dialog()
        d.client.create_file_or_list.return_value = ("list", "")
        d.client.get_pending_files.return_value = [dict(name="A", size=1, index=7),
                                                  dict(name="B", size=2, index=9)]
        d.meta.files[0].selected = False
        d._create_torrent_flow("video", d.meta.files[1:])
        d.client.pending_download_selected.assert_called_once_with("list", "video", [7])

    def test_cleanup_scope(self):
        exe = self.folder / "demo.exe"
        with patch.object(updater.tempfile, "gettempdir", return_value=str(self.folder)):
            for suffix in (".old", ".old-notes", ".older", ".synobridge-backup-mine"):
                user = Path(str(exe)+suffix)
                user.touch()
                updater.cleanup_leftovers(str(exe))
                self.assertTrue(user.exists())

    def test_failed_selection(self):
        d = self.dialog()
        with patch.object(gui, "MagnetFilesDialog", return_value=Mock(done=True, failed=True)),                 patch.object(gui, "close_session_async"):
            d._show_magnet_file_dialog([], "task", "video")
        d._finish_ok.assert_not_called()
        d.client.delete_task.assert_not_called()

    def test_profile(self):
        with patch.object(monitor, "show_toast") as toast:
            monitor.Monitor(None, dict(host="one")).accept([dict(id=1, status=2)])
            monitor.Monitor(None, dict(host="two")).accept([dict(id=1, status=5)])
            toast.assert_not_called()

    def test_logout(self):
        m = monitor.Monitor(None, {})
        m.client = Mock()
        m.close(wait=True)
        m.client.logout.assert_called_once_with(timeout=2)

    def test_config_corrupt(self):
        config.CONFIG_PATH.write_bytes(b"{bad")
        with self.assertRaises(OSError):
            config.save_config(config.load_config())
        self.assertEqual(config.CONFIG_PATH.read_bytes(), b"{bad")
        self.assertEqual((self.folder / "config.json.damaged").read_bytes(), b"{bad")

    def test_partial_download(self):
        self.assertNotEqual(updater.temp_target(), updater.temp_target())
        path = self.folder / "partial.exe"
        with patch.object(updater.tls, "urlopen") as url:
            url.return_value.__enter__.return_value.read.side_effect = [b"demo", TimeoutError()]
            with self.assertRaises(TimeoutError):
                updater.download("https://example.invalid/demo", str(path), sha256="0"*64)
        self.assertFalse(path.exists())

    def test_seasons(self):
        for name in ("Windows 10x64", "Galaxy S24", "1920x1080"):
            self.assertIsNone(selection.season_number(name))
        for name in ("1-6 сезоны", "Seasons 1-6", "Сезоны 1-6", "Show.Seasons.1-6", "Show_Seasons_1-6_1080p", "S01E02", "1x02"):
            self.assertEqual(selection.season_number(name), 1)

    def test_display_name(self):
        self.assertEqual(bencode.magnet_display_name("magnet:?dn=Mix%2520Demo"), "Mix%20Demo")
