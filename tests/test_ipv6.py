"""No network, Docker, keys, root or scheduled jobs. Run with unittest discover."""
import copy
import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location(
    "meta_ipv6", Path(__file__).resolve().parents[1] / "deploy/meta_ipv6.py")
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
A = "2606:4700:4700::1111"
B = "2606:4700:4700::1001"
ORIGINAL = (b"127.0.0.1\tlocalhost\n192.0.2.2\tapi.example.invalid\n"
            b"# api.meta.ai is not an address\n192.0.2.3 not-api.meta.ai\n")


class Hosts(unittest.TestCase):
    def test_round_trip_and_repeat(self):
        once = v.render(ORIGINAL, A)
        self.assertEqual(v.render(once, A), once)
        twice = v.render(once, B)
        self.assertEqual(v.find_records(twice)[0], B)
        self.assertNotIn(A.encode(), twice)
        self.assertEqual(v.render(twice, None), ORIGINAL)
        self.assertEqual(v.render(ORIGINAL, None), ORIGINAL)

    def test_reject_unmanaged_alias_duplicate_and_comments(self):
        for extra in ["127.0.0.1 api.meta.ai", "127.0.0.1 other API.META.AI.",
                      A + " api.meta.ai # extra " + v.TAG,
                      A + " api.meta.ai alias " + v.TAG,
                      A + " api.meta.ai " + v.TAG + "\n" + B + " api.meta.ai " + v.TAG]:
            with self.subTest(extra=extra), self.assertRaises(v.Failure):
                v.render(ORIGINAL + (extra + "\n").encode(), A)

    def test_reject_invalid_hosts(self):
        for invalid in [b"", b"wrong-format", b"bad\0\n", b"x" * v.MAX_HOSTS + b"\n"]:
            with self.assertRaises(v.Failure):
                v.render(invalid, A)

    def test_legacy_is_opt_in(self):
        old = ORIGINAL + f"{A} api.meta.ai {v.LEGACY}\n".encode()
        with self.assertRaises(v.Failure):
            v.render(old, B)
        self.assertEqual(v.render(old, B, True), v.render(ORIGINAL, B))

    def test_standalone_replacement_denied(self):
        c = {"Id": "first", "Config": {"Labels": {}}}
        self.assertNotEqual(v.identity(c), v.identity(dict(c, Id="second")))

    def test_compose_identity(self):
        labels = {"com.docker.compose." + k: k for k in
                  ["project", "service", "project.working_dir"]}
        c = {"Id": "first", "Config": {"Labels": labels}}
        first = v.identity(c)
        self.assertEqual(first, v.identity(dict(c, Id="second")))
        labels["com.docker.compose.service"] = "foreign"
        self.assertNotEqual(first, v.identity(c))

    def test_no_cron_injection(self):
        self.assertEqual(len(v.ident("app-newapi_1.0")), 16)
        for value in ("", "../name", "-option", "c\n* * *", "$(id)", "a b", "foo%p"):
            with self.assertRaises(v.Failure):
                v.ident(value)


class Network(unittest.TestCase):
    def test_only_global_unicast(self):
        self.assertTrue(v.valid_ip(A))
        for addr in ("::", "::1", "10.2.0.1", "fe80::1", "fd00::1", "ff02::1",
                     "::ffff:1.1.1.1", "2001:db8::1", "2002:0a00:0001::1",
                     A + "%device", A + "\nexample", "prefix"):
            self.assertFalse(v.valid_ip(addr), addr)

    @mock.patch.object(v, "cmd")
    def test_dns_unique_responses_and_empty(self, run):
        run.return_value = f"::1 {A} {A} {B} fd00::1".encode()
        self.assertEqual(v.resolve(), [A, B])
        run.return_value = None
        with self.assertRaises(v.Failure):
            v.resolve()

    @mock.patch.object(v, "cmd")
    def test_tls_only_success_for_intended_peer(self, run):
        for reply in (None, b"", b"403", f"302 {A}".encode(), f"200 {B}".encode()):
            run.return_value = reply
            self.assertFalse(v.tls(A, 1024))
        run.return_value = f"200 {A}".encode()
        self.assertTrue(v.tls(A, 1024))
        args = run.call_args.args[0]
        self.assertEqual(args[:5], ["nsenter", "-t", "1024", "-n", "--"])
        self.assertIn(f"api.meta.ai:443:[{A}]", args)
        self.assertEqual(args[-1], "https://api.meta.ai/v1/status")
        self.assertFalse({"-k", "--insecure", "-L", "-H"}.intersection(args))

    def test_expiry(self):
        self.assertEqual(v.current(20, {A: 20}, B), {B: 20 + v.GRACE})
        self.assertEqual(v.current(20, {A: 21, "fd00::1": 40}, B), {A: 21, B: 20 + v.GRACE})

    def setUp(self):
        self.m = v.Manager.__new__(v.Manager)
        self.m.cid = "mine"
        self.m.pid = 123
        self.m.gw, self.m.dev = "fd00::1", "eth9"
        self.m.data = {"network": "owned", "nid": "id", "owner": "tag"}
        self.m.name = "demo"

    def test_remove_only_our_v6_default(self):
        self.m.routes = lambda: [
            {"dst": "default", "dev": "eth0", "gateway": self.m.gw},
            {"dst": "default", "dev": "eth9", "gateway": "fd00::2"},
            {"dst": "default", "dev": "eth9", "gateway": self.m.gw}]
        self.m.ns = mock.Mock()
        self.m.drop_default()
        self.m.ns.assert_called_once_with("-6", "route", "del", "default", "via",
                                          "fd00::1", "dev", "eth9")

    def test_no_duplicate_or_takeover_of_route(self):
        self.m.ns = mock.Mock()
        self.m.routes = lambda: [{"dst": A, "gateway": self.m.gw, "dev": self.m.dev}]
        self.assertFalse(self.m.pin(A))
        self.m.routes = lambda: [{"dst": A, "gateway": "other", "dev": "eth3"}]
        with self.assertRaises(v.Failure):
            self.m.pin(A)
        self.m.ns.assert_not_called()

    def test_network_ownership_is_required(self):
        net = {"Name": "owned", "Id": "id", "Labels": {v.LABEL: "tag"}, "Driver": "bridge",
               "EnableIPv6": True, "EnableIPv4": False, "Internal": False,
               "Containers": {"mine": {}}}
        self.m.check_owner(net)
        for change in [{"Name": "unmanaged"}, {"Id": "different"}, {"Labels": {}},
                       {"Containers": {"other": {}}}, {"EnableIPv4": True}]:
            with self.assertRaises(v.Failure):
                self.m.check_owner({**net, **change})

    @mock.patch.object(v, "resolve", return_value=[B])
    @mock.patch.object(v, "tls", return_value=False)
    def test_failed_verification_keeps_previous_mapping(self, tls, resolve):
        m = self.m
        m.data.update(selected=A, leases={A: 200})
        saved = copy.deepcopy(m.data)
        m.ensure_network = mock.Mock()
        m.pin = mock.Mock(side_effect=lambda ip: ip == B)
        m.routes = lambda *_: [{"dst": B, "dev": m.dev, "gateway": m.gw}]
        m.read = lambda: v.render(ORIGINAL, A)
        m.write = mock.Mock()
        m.rt = mock.Mock()
        with self.assertRaises(v.Failure):
            m.update()
        self.assertEqual(m.data, saved)
        m.write.assert_not_called()
        m.rt.assert_called_once_with("del", B + "/128")

    @mock.patch.object(v, "cmd", side_effect=subprocess.TimeoutExpired(["secret"], 1))
    def test_resolver_timeout_is_not_success(self, run):
        with self.assertRaises(subprocess.TimeoutExpired):
            v.resolve()


if __name__ == "__main__":
    unittest.main()
