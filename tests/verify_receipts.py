"""Recalculate the redacted site and Caddy receipts. Offline, no API keys."""
import csv
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

root = Path(__file__).resolve().parent
rates = {
    'muse-spark-1.3': ('1.25', '0.15', '4.25'),
    'muse-spark-1.2': ('1.25', '0.15', '4.25'),
    'muse-spark-1.1': ('1.25', '0.15', '4.25'),
    'muse-ember-1.1': ('0.07', '0.002', '0.35'),
    'muse-ember-1.0': ('0.10', '0.004', '0.50'),
    'muse-wonder-1.0': ('4', '0.20', '20'),
}
images = {'muse-image-1.0', 'muse-image-2.0'}
video = 'muse-video-2.0'
units = Decimal(500000)
if not __debug__:
    raise RuntimeError('Run with Python assertions enabled')


def charge(row):
    m = row['model']
    p, cr, c, q, n, vi, vo = [int(row[k]) for k in (
        'input_tokens', 'cached_tokens', 'output_tokens', 'search_queries',
        'images', 'input_seconds', 'output_seconds')]
    assert 0 <= cr <= p and min(c, q, n, vi, vo) >= 0
    if m in rates:
        assert p and c and not (n or vi or vo)
        rate = rates[m]
        if m == 'muse-ember-1.0' and p > 200000:
            rate = ('0.30', '0.012', '1.50')
        i, cache, o = map(Decimal, rate)
        amount = ((p-cr)*i + cr*cache + c*o)/1000000 + Decimal('0.0025')*q
    elif m in images:
        assert n and not (vi or vo or q)
        amount = n*Decimal('0.01')
    else:
        assert m == video and vo and not (p or c or q or n)
        amount = (vi + vo)*Decimal('0.08')
    return int((amount*units).to_integral_value(rounding=ROUND_HALF_UP))


for version in ('205', '210', 'caddy-210', 'resources-230'):
    with (root/f'evidence/live-{version}.csv').open(encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == len({(r['model'], r['case']) for r in rows})
    for row in rows:
        assert charge(row) == int(row['charged_quota']), (row['model'], row['case'])
    if version == 'resources-230':
        assert len(rows) == 2
        assert all(r['model'] == video and r['path'] == 'videos' and
                   r['stream'] == r['search_actions'] == '0' for r in rows)
        assert {r['case']: (r['input_seconds'], r['output_seconds']) for r in rows} == {
            'account_text': ('0', '4'), 'token_file_edit': ('4', '4')}
        total = sum(charge(row) for row in rows)
        assert total == 480000
        print('PASS', version, len(rows), 'sanitized successful receipts,', total, 'quota, USD', total/units)
        continue
    assert {r['model'] for r in rows} == set(rates) | images | {video}
    if version == 'caddy-210':
        assert len(rows) == 9
        for row in rows:
            model = row['model']
            if model == video:
                expected = 'videos'
                assert (row['input_seconds'], row['output_seconds']) == ('0', '10')
            elif model in images:
                expected = 'images/generations'
                assert row['images'] == '1'
            else:
                expected = ('chat/completions' if model in ('muse-spark-1.2', 'muse-spark-1.3')
                            else 'responses')
            assert row['path'] == expected and row['stream'] == '0'
            assert row['search_queries'] == row['search_actions'] == '0'
        total = sum(charge(row) for row in rows)
        assert total == 447604
        print('PASS', version, len(rows), 'sanitized successful receipts,', total, 'quota, USD', total/units)
        continue
    for m in rates:
        seen = {(r['path'], r['stream']) for r in rows if r['model'] == m}
        cases = {r['case'] for r in rows if r['model'] == m}
        assert {'chat', 'chats', 'resp', 'resps', 'msg', 'msgs',
                'fun', 'funs', 'return', 'returns', 'web', 'webs'} <= cases
        assert all((path, s) in seen for path in ['chat/completions', 'responses', 'messages']
                   for s in ['0', '1'])
    for m in images:
        cases = {r['case'] for r in rows if r['model'] == m}
        assert {'gen', 'gens', 'edit', 'edits'} <= cases
        if m == 'muse-image-1.0':
            assert {'imresp', 'imresps'} <= cases
    if version == '210':
        videos = {row['case']: row for row in rows if row['model'] == video}
        assert set(videos) == {'https_edit', 'https_extend'}
        for r in videos.values():
            assert charge(r) == 320000
            assert (30 + 4) * 40000 - charge(r) == 1040000
    total = sum(charge(row) for row in rows)
    print('PASS', version, len(rows), 'sanitized successful receipts,', total, 'quota, USD', total/units)

# A synchronous rejection does not prove that a job was created or refunded.
# Keep this evidence out of the completed-request price calculations above.
with (root / 'evidence/site-233-billing-errors.csv').open(encoding='utf-8') as f:
    denied = list(csv.DictReader(f))
expected = {(model, 'chat'): 'chat/completions' for model in rates}
for model in images:
    expected[model, 'generate'] = 'images/generations'
    expected[model, 'inline_edit'] = 'images/edits'
expected[video, 'http_edit'] = expected[video, 'http_extend'] = 'videos'
assert len(denied) == len(expected) == 12
assert {(r['model'], r['operation']): r['path'] for r in denied} == expected
assert {r['entry'] for r in denied} == {'main', 'compat'}
for r in denied:
    code = {'http_edit': 'fail_to_fetch_task', 'http_extend': 'invalid_request'}.get(
        r['operation'], 'billing_not_configured')
    assert r['client_code'] == code
    assert r['http_status'] == '402' and r['net_quota'] == '0'
print('PASS 233 rejection log only, 9 models, 12 HTTP 402 responses, net quota 0')
