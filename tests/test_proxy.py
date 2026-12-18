"""Offline proxy policy tests. No SSH, Docker, TLS generation or root privileges."""
from argparse import ArgumentParser, Namespace
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock


def module(file):
    path = Path(__file__).resolve().parents[1] / 'deploy' / 'proxy' / (file + '.py')
    spec = importlib.util.spec_from_file_location(file, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


p = module('proxy')
t = module('tunnel')
client = module('check-client')
ENTRY = '2606:4700:4700::1111'
EXIT = '2001:4860:4860::8888'


def config(**kwargs):
    return p.settings(Namespace(**dict(dict(listen_ip='192.0.2.11', allow_ip='10.0.0.11',
                                            port=11081, source6=ENTRY, dns=None,
                                            nft_chain=None, device=None), **kwargs)))


class ProxyPolicy(TestCase):
    def setUp(self):
        self.c = config(nft_chain='site:input', device='eth0')
        self.g = p.gost('192.0.2.11', 11081, '10.0.0.11', ENTRY, 'example', 'fixture', self.c['dns'])
        self.pair = dict(entry=ENTRY, exit=EXIT, port=11082, dns=['1.1.1.1'])
        self.auth = {'username': 'node', 'password': 'fixture'}

    def test_no_wildcards_or_client_ranges(self):
        for args in [dict(listen_ip='0.0.0.0'), dict(allow_ip='10.0.0.0/24'),
                     dict(allow_ip='127.0.0.1'), dict(allow_ip='::'), dict(allow_ip='224.0.0.1'),
                     dict(listen_ip='10.0.0.11'), dict(port=22), dict(port=65536)]:
            with self.subTest(args=args), self.assertRaises((ValueError, p.Error)):
                config(**args)

    def test_only_native_ipv6(self):
        for value in ('::ffff:8.8.8.8', '::1', '2002:0808:0808::1', 'fe80::1%eth0',
                      'fd51::1', '::', 'ff02::1', '8.8.8.8', '2001:db8::1'):
            with self.subTest(value=value), self.assertRaises((ValueError, p.Error)):
                config(source6=value)

    def test_source_requires_explicit_choice(self):
        parser = ArgumentParser()
        p.source_options(parser)
        for argv in [[], ["--any-ip", "--allow-ip", "10.0.0.1"]]:
            with self.subTest(argv=argv), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                parser.parse_args(argv)
        for v in ["*", "", None, "0.0.0.0/0"]:
            with self.subTest(v=v), self.assertRaises((ValueError, p.Error)):
                config(allow_ip=v)
        self.assertEqual(config(allow_ip=None, any_ip=True)["client"], p.ANY_CLIENT)

    def test_any_ip_keeps_password_target_and_exit_restrictions(self):
        direct = p.gost(self.c['bind'], 11081, p.ANY_CLIENT, ENTRY, 'example', 'fixture', self.c['dns'])
        for cfg in (direct, t.entry_spec(direct, self.pair, self.auth)):
            self.assertNotIn('admissions', cfg)
            svc = cfg['services'][0]
            self.assertNotIn('admission', svc)
            self.assertEqual(svc['handler']['auth'], dict(username='example', password='fixture'))
            self.assertEqual(svc['handler']['metadata'], dict(udp=False, bind=False))
            self.assertEqual(svc['bypass'], 'meta')
            self.assertEqual(cfg['bypasses'], [dict(name='meta', whitelist=True, matchers=['api.meta.ai:443'])])
        self.assertEqual(t.exit_spec(self.pair, self.auth)['admissions'][0]['matchers'], [ENTRY])
        for addr, pwd in [(EXIT, 'fixture'), (self.c['bind'], '')]:
            with self.assertRaises(p.Error):
                p.gost(addr, 11081, p.ANY_CLIENT, ENTRY, 'example', pwd, self.c['dns'])

    def test_replace_only_the_owned_rule(self):
        new = dict(self.c, client=p.ANY_CLIENT)
        self.assertNotIn('saddr', p.fw_rule(new))
        self.assertIn('iifname "eth0" ip daddr 192.0.2.11 tcp dport 11081', p.fw_rule(new))
        raw = 'hook input\n' + p.fw_rule(self.c) + ' # handle 27'
        with mock.patch.object(p, 'run', return_value=raw) as run:
            p.firewall(self.c, 'replace', new)
            self.assertEqual(run.call_count, 3)
            self.assertIn('-c', run.call_args_list[1].args)
            self.assertEqual(run.call_args.kwargs['stdin'].decode(),
                             'replace rule inet site input handle 27 ' + p.fw_rule(new) + '\n')
        for listing, target in [(raw, dict(new, port=11080)), ('hook input', new), (raw + '\n' + raw, new)]:
            with mock.patch.object(p, 'run', return_value=listing) as run, self.assertRaises(p.Error):
                p.firewall(self.c, 'replace', target)
            self.assertEqual(run.call_count, 1)

    def test_source_switch_idempotence_and_rollback(self):
        for linked in (False, True):
            with self.subTest(linked=linked), TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
                home = Path(tmp)
                entry = home / 'tunnel'
                state = home / 'state.json'
                url = 'socks5h://example:fixture@192.0.2.11:11081'
                (home / 'proxy.url').write_text(url)
                (home / 'gost.json').write_text(json.dumps(self.g))
                for file in ('proxy.py', 'check-client.py'):
                    (home / file).write_text('previous program')
                def hashes(root):
                    return {str(x.relative_to(root)): t.digest(x) for x in root.rglob('*')
                            if x.is_file() and x.name not in ('state.json', 'manifest.json')}
                state.write_text(json.dumps(dict(config=self.c, hashes=hashes(home))))
                if linked:
                    (entry / 'tls').mkdir(parents=True)
                    (entry / 'tls/gost.json').write_text(json.dumps(t.entry_spec(self.g, self.pair, self.auth)))
                    (entry / 'manifest.json').write_text(json.dumps(dict(config=self.pair, hashes=hashes(entry))))
                def saved():
                    rec = json.loads(state.read_bytes())
                    for path, digest in rec['hashes'].items():
                        self.assertEqual(t.digest(home / path), digest)
                    return rec['config']
                def read(folder):
                    rec = json.loads((folder / 'manifest.json').read_bytes())
                    self.assertEqual(hashes(folder), rec['hashes'])
                    return rec['config']
                public = Namespace(any_ip=True, allow_ip=None)
                single = Namespace(any_ip=False, allow_ip=self.c['client'])
                with mock.patch.multiple(t, HOME=home, ENTRY=entry, read=read, run=mock.Mock(return_value=''),
                                         check_link=mock.Mock(), up=mock.DEFAULT) as deps, \
                     mock.patch.dict(t.base, STATE=state, saved=saved, check=mock.Mock(), firewall=mock.Mock()), \
                     mock.patch.object(t.os, 'fchown'):
                    snapshot = hashes(home)
                    before = state.read_bytes()
                    t.base['firewall'].side_effect = p.Error('test firewall failure')
                    with self.assertRaises(p.Error):
                        t.set_source(public)
                    self.assertEqual(hashes(home), snapshot)
                    self.assertEqual(state.read_bytes(), before)
                    t.base['firewall'].side_effect = None
                    deps['up'].reset_mock()
                    t.set_source(public)
                    t.set_source(public)
                    deps['up'].assert_called_once_with(t.LINK_CMD if linked else t.base['COMPOSE'])
                    self.assertEqual(saved()['client'], p.ANY_CLIENT)
                    t.set_source(single)
                    self.assertEqual(saved(), self.c)
                    self.assertEqual((home / 'proxy.url').read_text(), url)
                    self.assertEqual(json.loads((home / 'gost.json').read_bytes()), self.g)

    def test_acl_and_dns(self):
        for cfg, ip, src in [(self.g, '10.0.0.11', ENTRY),
                             (t.exit_spec(self.pair, self.auth), ENTRY, EXIT)]:
            self.assertEqual(cfg['admissions'], [dict(name='trusted', whitelist=True, matchers=[ip])])
            self.assertEqual(cfg['bypasses'], [dict(name='meta', whitelist=True, matchers=['api.meta.ai:443'])])
            svc = cfg['services'][0]
            self.assertEqual((svc['interface'], svc['resolver'], svc['bypass']), (src, 'v6', 'meta'))
            self.assertEqual(svc['handler']['metadata'], {'udp': False, 'bind': False})
            self.assertTrue(svc['handler']['auth']['password'])
            self.assertEqual({s['only'] for s in cfg['resolvers'][0]['nameservers']}, {'ipv6'})

    def test_chain_requires_verified_peer_and_has_no_second_choice(self):
        before = json.dumps(self.g)
        g = t.entry_spec(self.g, self.pair, self.auth)
        self.assertEqual(json.dumps(self.g), before)
        self.assertNotIn('resolvers', g)
        self.assertEqual(g['services'][0]['handler']['chain'], 'secure-exit')
        self.assertEqual(g['services'][0]['handler']['auth']['username'], 'example')
        chain, = g['chains']
        hop, = chain['hops']
        node, = hop['nodes']
        self.assertEqual(node['addr'], '[' + EXIT + ']:11082')
        self.assertTrue(node['dialer']['tls']['secure'])
        self.assertEqual(node['dialer']['tls']['serverName'], t.PEER)
        self.assertEqual(node['connector']['auth'], self.auth)
        self.assertEqual(node['dialer']['type'], 'tls')
        srv = t.exit_spec(self.pair, self.auth)['services'][0]
        self.assertEqual(srv['addr'], '[' + EXIT + ']:11082')
        self.assertEqual(srv['listener']['type'], 'tls')
        for peer in (srv['listener'], node['dialer']):
            self.assertTrue(all(peer['tls'][k] for k in ('certFile', 'keyFile', 'caFile')))

    def test_firewall_opt_in(self):
        with mock.patch.object(p, 'run') as run:
            for action in ('preflight', 'sync', 'remove'):
                p.firewall(config(), action)
            run.assert_not_called()

    def test_firewall_scoped_idempotent(self):
        rule = p.fw_rule(self.c)
        self.assertIn('ip saddr 10.0.0.11 ip daddr 192.0.2.11 tcp dport 11081', rule)
        raw = 'hook input\n' + rule.replace('counter', 'counter packets 21 bytes 30') + ' # handle 18'
        with mock.patch.object(p, 'run', return_value=raw) as run:
            p.firewall(self.c, 'sync')
            self.assertEqual(run.call_count, 1)
            p.firewall(self.c, 'remove')
            run.assert_called_with('nft', 'delete', 'rule', 'inet', 'site', 'input', 'handle', '18')

    def test_conflicting_firewall_rule_preserved(self):
        with mock.patch.object(p, 'run', return_value='hook input\n' + p.fw_rule(self.c).replace(
                '11081', '11080') + ' # handle 9') as run:
            with self.assertRaises(p.Error):
                p.firewall(self.c, 'remove')
            self.assertEqual(run.call_count, 1)

    def test_reject_invalid_chain_or_nic(self):
        for table, nic in (('bad;rule:input', 'eth0'), ('table:input', '*'), (None, 'eth0'),
                           ('x:y', None), ('x:y', 'eth0"')):
            with self.assertRaises(p.Error):
                config(nft_chain=table, device=nic)

    def test_wrong_container_never_removed(self):
        with mock.patch.object(p, 'run', return_value=json.dumps([{'Config': {'Labels': {}}}])) as run:
            with self.assertRaises(p.Error):
                p.owned_container(self.c)
            self.assertEqual(run.call_count, 1)

    def test_no_secrets_in_compose(self):
        s = (p.HERE / 'compose.yaml').read_text()
        self.assertIn(p.IMAGE, s)
        self.assertIn('read_only: true', s)
        self.assertIn('cap_drop: [ALL]', s)
        self.assertNotIn('password', s + t.overlay())
        self.assertNotIn('privileged: true', s)

    def test_url_parser(self):
        prefix = 'socks5h://'
        endpoint = '192.0.2.11:11081'
        good = prefix + 'demo:fixture@' + endpoint
        self.assertEqual(client.parse(good).hostname, '192.0.2.11')
        for line in (prefix + endpoint, good + '/path', good.replace('5h', '5'),
                     prefix + 'demo:fixture@invalid.example:11081', good + '?key=abc'):
            with self.assertRaises(ValueError):
                client.parse(line)

    def test_uninstall_refuses_active_link(self):
        with mock.patch.object(p, 'HOME') as home, mock.patch.object(p, 'run') as run:
            (home / 'tunnel').exists.return_value = True
            with self.assertRaises(p.Error):
                p.remove(self.c)
            run.assert_not_called()
