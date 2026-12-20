"""Run on a fresh internal network with the pinned stock rc.47 image only."""
from qa import K, M, api, gateway, json, login, session, sql, URL, time
assert ':v1.0.0-rc.47@sha256:' in gateway['Config']['Image']
assert not sql("SELECT id FROM channels")
login()
channel = dict(type=61, base_url='https://api.meta.ai', key='fixture-ui-meta-13',
               name='Meta', models=M, group='default', status=1, auto_ban=0,
               setting=json.dumps({'task_plugin_key': K}))
api('POST', 'channel/', {'mode': 'single', 'channel': channel})
assert api('GET', 'channel/fetch_models/1') == [M, 'muse-image-2.0', 'muse-image-1.0']
r = session.get(URL + '/api/channel/test/1', headers={'Host': 'qa.test', 'Origin': 'https://qa.test',
                                                       'X-Forwarded-Proto': 'https'}, timeout=20)
assert not r.json()['success'] and 'not supported' in r.json()['message'], r.status_code
assert sql('SELECT count(*) FROM tasks') == '0'
print("rc.47 saved video model and host test-button limitation confirmed")
time.sleep(7)
