"""Offline checks for grouped selection and NAS destinations."""
import gc
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from syno_bridge import config, gui
from syno_bridge.bencode import TorrentMeta, TorrentFile
from syno_bridge.favorites import FavoriteEditor
from syno_bridge.selection import favorite, infer_category, season_number, suggest


def torrent(*names):
    return TorrentMeta("Show", [TorrentFile(n, 100, True) for n in names], 100 * len(names))


SERIES = favorite("Сериалы", "/video/Series/", "series", [])
OTHER = favorite("Другое", "downloads", "", [])
EPISODES = ("Show.S02E01.mkv", "Show.S01E02.mkv", "Show.S02E02.mkv", "Show.S01E01.mkv")


class Rules(unittest.TestCase):
    def test_seasons(self):
        for text in ("Season 2", "Сезон 02", "2-й сезон", "A_2x03", "A.S02E01.mkv"):
            self.assertEqual(season_number(text), 2)
        self.assertIsNone(season_number("Film.1920x1080.mkv"))

    def test_destinations(self):
        for name, kind in [("Film.2023.1080p.mkv", "movies"), ("S01/E1.mp4", "series"),
                           ("song.flac", "music"), ("app.msi", "software"), ("book.pdf", "")]:
            self.assertEqual(infer_category(torrent(name)), kind)
        meta = TorrentMeta("Show S03", [], 0)
        cfg = dict(favorites=[SERIES])
        self.assertEqual(suggest(meta, cfg)["path"], "video/Series")
        self.assertIsNone(suggest(torrent("unknown.txt"), cfg))
        self.assertIsNone(suggest(meta, dict(cfg, auto_destination=False)))

    def test_validation(self):
        for name, path, category in [("сериалы", "test", ""), ("New", "a/../b", ""),
                                     ("New", "test", "series"), ("", "test", "")]:
            with self.assertRaises(ValueError):
                favorite(name, path, category, [SERIES])


class TreeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        for attr, value in (("APP_DIR", folder), ("CONFIG_PATH", folder / "config.json")):
            p = patch.object(config, attr, value)
            p.start()
            self.addCleanup(p.stop)
        config.save_config(dict(favorites=[SERIES, OTHER], last_destination="old"))
        self.root = gui.setup_root()
        self.addCleanup(self.close)

    def close(self):
        self.root.destroy()
        del self.root
        gc.collect()

    def test_torrent_indexes(self):
        dlg = gui.AddTorrentDialog(self.root, Mock(), torrent(*EPISODES))
        panel = dlg.panel
        panel.set_visible(False)
        panel.toggle(panel.groups[(("season", "Сезон 2"),)])
        panel.only_video()
        rows = [dict(name="Show/" + n, index=i+31) for i, n in enumerate(EPISODES)]
        self.assertEqual(dlg._pending_indexes(rows, dlg._selected_paths()), [31, 33])
        self.assertEqual([f.path for f in dlg.meta.files], list(EPISODES))

    def test_magnet_ids(self):
        client = Mock()
        dlg = gui.MagnetFilesDialog(self.root, client, torrent(*EPISODES), "task",
                                    [dict(id=i) for i in (88, 7, 55, 4)], "video")
        dlg.panel.toggle(dlg.panel.groups[(("season", "Сезон 1"),)])
        with patch.object(gui, "run_bg", lambda win, fn, done, err: done(fn())):
            dlg._ok()
        client.set_files_skip.assert_called_once_with("task", [7, 4], skip=True)

    def test_recursive_and_search(self):
        dlg = gui.AddTorrentDialog(self.root, Mock(), torrent("A/a.mkv", "A/sub/a.srt", "B/a.mkv"))
        p = dlg.panel
        self.root.update()
        key = (("dir", "A"),)
        group = p.groups[key]
        x, y, w, h = p.tree.bbox(group, "#0")
        y += h // 2
        arrow = next(i for i in range(x, x+w) if "indicator" in p.tree.identify_element(i, y))
        for event in ("<Button-1>", "<ButtonRelease-1>"):
            p.tree.event_generate(event, x=arrow, y=y)
        self.root.update()
        self.assertTrue(p.tree.item(group, "open"))
        self.assertTrue(all(f.selected for f in p.files))
        p.toggle(group)
        self.assertEqual([f.selected for f in p.files], [False, False, True])
        p.v_search.set("SRT")
        p.toggle(p.groups[key])
        p.v_search.set("missing")
        self.assertFalse(p.groups)
        p.v_search.set("")
        self.assertEqual(p.tree.set(p.groups[key], "sel"), "▣")
        self.assertEqual([f.selected for f in p.files], [False, True, True])
        self.assertIn("2 из 3", p.lbl["text"])

    def test_edit_and_override(self):
        dlg = gui.AddTorrentDialog(self.root, Mock(), torrent(*EPISODES))
        self.assertEqual(dlg.v_dest.get(), SERIES["path"])
        def change():
            editor = next(c for c in dlg.win.winfo_children() if isinstance(c, FavoriteEditor))
            editor.move(1)
            editor.auto.set(False)
            editor.save()
        self.root.after(30, change)
        dlg._favorites()
        self.assertEqual(dlg.v_dest.get(), "old")
        self.assertEqual(config.load_config()["favorites"], [OTHER, SERIES])
        dlg.quick_buttons[0][1].invoke()
        self.root.after(30, change)
        dlg._favorites()
        self.assertEqual(dlg.v_dest.get(), OTHER["path"])
