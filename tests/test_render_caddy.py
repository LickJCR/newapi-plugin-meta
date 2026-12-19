"""Exercise the offline Caddy template renderer without DNS or Docker."""
import importlib.util
from pathlib import Path
import unittest

script = Path(__file__).resolve().parents[1] / "scripts/render_caddy.py"
spec = importlib.util.spec_from_file_location("render_caddy", script)
renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renderer)


class RenderCaddyTest(unittest.TestCase):
    domain = "meta-api.example.com"

    def test_direct_and_docker(self):
        for addr in ("127.0.0.1:18080", "newapi:3000", "[::1]:3000"):
            with self.subTest(addr=addr):
                site = renderer.render(self.domain, addr)
                self.assertNotIn("{$", site)
                self.assertEqual(site.count(self.domain + " {"), 1)
                self.assertIn("reverse_proxy @metaAPI " + addr + " {", site)
                self.assertIn("rewrite @metaCreate /muse/v1/videos", site)

    def test_invalid_domain(self):
        for host in ("https://api.example.com", "*.example.com", "example.com:443",
                     "127.0.0.1", "a..b", "a.b\n}", "a.b#test", "localhost", "a.b/"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                renderer.render(host, "newapi:3000")

    def test_invalid_upstream(self):
        for addr in ("api:0", "newapi", "https://a:3000", "api:65536", "user:pass@host:1",
                     "{host}:3000", "api:3000\nrespond 200", "META-API.example.com:3000",
                     "127.0.0.345:123", "[::1]:443/data", "api:abc", "x y:80"):
            with self.subTest(addr=addr), self.assertRaises(ValueError):
                renderer.render(self.domain, addr)


if __name__ == "__main__":
    unittest.main()
