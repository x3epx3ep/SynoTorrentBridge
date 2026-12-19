"""Release documentation checks run by the Windows unittest discovery step."""
from pathlib import Path
import re
import unittest

from syno_bridge import GITHUB_REPO, __version__

ROOT = Path(__file__).resolve().parents[1]
RELEASES = f"https://github.com/{GITHUB_REPO}/releases"


class ReleaseDocumentation(unittest.TestCase):
    def test_readmes_follow_latest(self):
        for name in ("README.md", "README.ru.md"):
            with self.subTest(name=name):
                guide = (ROOT / name).read_text(encoding="utf-8")
                self.assertNotRegex(guide, r"(?<![\w.])v?\d+\.\d+\.\d+\b")
                for suffix in ("", "/download/SynoTorrentBridge.exe", "/download/SHA256SUMS.txt"):
                    self.assertIn(f"]({RELEASES}/latest{suffix})", guide)
                for image in re.findall(r'(docs/[\w.-]+\.png)', guide):
                    self.assertTrue((ROOT / image).is_file(), image)

    def test_changelog_starts_with_package_version(self):
        log = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        first = next(line for line in log.splitlines() if line.startswith("## "))
        self.assertTrue(first.startswith(f"## [{__version__}]({RELEASES}/tag/v{__version__})"), first)
