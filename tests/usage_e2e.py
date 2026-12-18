"""Disposable internal Docker only. Exercise both settlement and the client's actual log."""
import base64
from decimal import Decimal

from qa import ROOT, K, M, V, URL, creds, json, login, option, requests, sql, time


assert sql("SELECT version FROM task_plugins WHERE active AND enabled AND key='" + K + "'") == V
assert sql("SELECT base_url FROM channels WHERE status=1") == 'https://api.meta.ai'
assert sql("SELECT count(*) FROM tasks WHERE status NOT IN ('SUCCESS','FAILURE')") == '0'
login()
http = requests.Session()
http.trust_env = False
http.headers.update({'Host': 'qa.test', 'Authorization': 'Bearer sk-' + creds['token']})
hold = ROOT / 'state-meta' / 'hold-usage'
clip = 'data:video/mp4;base64,' + base64.b64encode(
    (ROOT / 'tests/samples/sample.mp4').read_bytes()).decode()


def client(path, payload=None):
    res = http.request('POST' if payload else 'GET', URL + path, json=payload,
                       allow_redirects=False, timeout=30)
    assert res.status_code == 200, (path.split('/')[1:3], res.status_code)
    assert all(k.encode() not in res.content for k in
               [creds['token'], 'private-upstream-message', 'fixture-ui-meta-13'])
    return res.json()


def balances():
    row = sql("SELECT -quota,used_quota,(SELECT -remain_quota FROM tokens WHERE name='primary'),"
              "(SELECT used_quota FROM tokens WHERE name='primary'),"
              "(SELECT used_quota FROM channels WHERE id=1) FROM users WHERE id=1")
    return tuple(int(s) for s in row.split('|'))


def expect_delta(before, expected):
    for _ in range(25):
        diff = tuple(a - b for a, b in zip(balances(), before))
        if diff == (expected,) * len(diff):
            return
        time.sleep(1)
    raise AssertionError((expected, diff))


# Synthetic differences are deliberate. The simulator holds the jobs while
# each group price changes. Each job must keep its own submission snapshot.
# prompt, requested output, has input clip, actual billed seconds, returned usage
cases = [
    ('text', 4, False, 4, (4, 0)),
    ('lower', 10, True, 6.5, (4, 2.5)),
    ('higher', 4, True, 10.5, (6, 4.5)),
    ('zero', 4, True, 4, (4, 0)),
    ('only', 4, False, 5, (5, 0)),
    ('invalid', 4, True, 8, (None, None)),
    ('keep', 10, False, 10, (None, 0)),
    ('failure', 4, False, 0, None),
]
jobs = {}
before = balances()
hold.touch(exist_ok=False)
try:
    for ratio in (0.8, 1.0, 1.2):
        option('GroupRatio', {'default': ratio, 'vip': 1, 'svip': 1})
        time.sleep(6)
        for name, duration, has_clip, final, returned in cases:
            body = dict(model=M, prompt='usage-' + name, duration=duration)
            if has_clip:
                body['reference_videos'] = [dict(video_url=clip)]
            result = client('/v1/videos', body)
            assert result['status'] == 'queued'
            tid = result['id']
            assert tid.startswith('task_') and tid not in jobs
            unit = Decimal(str(ratio)) * 40000
            precharge = int(unit * (duration + 4 * has_clip))
            jobs[tid] = (name, ratio, precharge, int(unit * Decimal(str(final))), returned)
        print('Submitted batch at ratio', ratio, flush=True)
    rows = dict(r.split('|') for r in sql("SELECT task_id,quota FROM tasks").splitlines())
    for tid, (name, ratio, pre, _, _) in jobs.items():
        assert int(rows[tid]) == pre, (name, ratio, rows[tid], pre)
    expect_delta(before, sum(job[2] for job in jobs.values()))
    print('PASS all reservations in task, user, token and channel balances', flush=True)
finally:
    try:
        option('GroupRatio', {'default': 1, 'vip': 1, 'svip': 1})
    finally:
        hold.unlink(missing_ok=True)

for _ in range(120):
    if sql("SELECT count(*) FROM tasks WHERE status NOT IN ('SUCCESS','FAILURE')") == '0':
        break
    time.sleep(2)
else:
    raise AssertionError('task timeout')
expected = sum(job[3] for job in jobs.values())
expect_delta(before, expected)
time.sleep(2)
rows = dict(r.split('|') for r in sql("SELECT task_id,quota FROM tasks").splitlines())
logs = client('/api/log/token')['data']
for tid, (name, ratio, pre, final, returned) in jobs.items():
    data = client('/v1/videos/' + tid)
    assert data['status'] == ('failed' if name == 'failure' else 'completed')
    if returned is None:
        assert 'usage' not in data
    else:
        facts = dict(input_images=0)
        for key, n in zip(('output_video_seconds', 'input_video_seconds'), returned):
            if n is not None:
                facts[key] = n
        assert data.get('usage') == facts, (name, data.get('usage'), facts)
    if name == 'only':
        assert data.get('seconds') == '5'
    assert int(rows[tid]) == final, (name, ratio, rows[tid], final)
    charges = []
    for log in logs:
        other = log['other'] or '{}'
        if isinstance(other, str):
            other = json.loads(other)
        if other.get('task_id') != tid or log['type'] not in (2, 6):
            continue
        charges.append(log['quota'] if log['type'] == 2 else -log['quota'])
    expected_rows = [pre] if final == pre else [pre, final - pre]
    assert sorted(charges) == sorted(expected_rows), (name, ratio, charges, expected_rows)
    print('PASS', name, 'ratio', ratio, 'precharge', pre, 'net', final, 'client log', charges)
expect_delta(before, expected)
print('PASS', len(jobs), 'jobs including frozen group rates, task quotas, user and token balances,'
      ' channel totals and customer logs. Net quota', expected)
