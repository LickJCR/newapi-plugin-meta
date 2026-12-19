"""Check the single-file site generator without site credentials or network access."""
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DownloadSites(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.target = self.directory / "out" / "plugin.js"

    def generate(self, main="gateway.example.com", site="meta.example.com", *options):
        return subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/configure_downloads.py"), main, site, *options],
            cwd=self.directory, capture_output=True, text=True, timeout=10)

    def test_only_setting_and_build_metadata_differ(self):
        res = self.generate()
        self.assertEqual(res.returncode, 0, res.stderr)
        built = self.target.read_bytes()
        self.assertIn(hashlib.sha256(built).hexdigest(), res.stdout)
        text = built.decode()
        self.assertRegex(text, r'version: "2\.1\.1\+site\.[0-9a-f]{12}"')
        self.assertIn('{"primary":"gateway.example.com","compat":"meta.example.com"}', text)
        unbound = re.sub(r'\+site\.[0-9a-f]{12}', '', text)
        unbound = re.sub(r'const DOWNLOAD_SITES = .*?;', 'const DOWNLOAD_SITES = null;', unbound)
        self.assertEqual(unbound, (ROOT / "plugin.js").read_text())

    def test_stable_and_exclusive(self):
        self.assertEqual(self.generate().returncode, 0)
        initial = self.target.read_bytes()
        self.assertNotEqual(self.generate(site="two.example.com").returncode, 0)
        self.assertEqual(initial, self.target.read_bytes())
        names = ["GATEWAY.EXAMPLE.COM", "META.EXAMPLE.COM"]
        self.assertEqual(self.generate(*names, "-o", "same.js").returncode, 0)
        self.assertEqual(initial, (self.directory / "same.js").read_bytes())
        self.assertEqual(self.generate(names[0], "other.example.com", "-o", "other.js").returncode, 0)
        self.assertNotEqual(initial, (self.directory / "other.js").read_bytes())

    def test_only_distinct_hostnames(self):
        for invalid in ("", "gateway.example.com", "GATEWAY.example.COM", "api.meta.ai",
                        "https://site.example.org", "site.example:80", "invalid@site.example.org",
                        "127.0.0.1", "*.example.com", 'evil.com";', "a.b\nx.y", "a.b/a"):
            with self.subTest(invalid=invalid):
                self.assertNotEqual(self.generate(site=invalid).returncode, 0)
                self.assertFalse(self.target.exists())
        self.assertNotEqual(self.generate(main="API.META.AI").returncode, 0)


if __name__ == "__main__":
    unittest.main()
