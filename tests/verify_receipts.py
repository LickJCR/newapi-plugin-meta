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

# Production 2.3.4 records contain only counters and public client error codes.
# The truncated attempt consumed tokens. It cannot count as a usable chat result.
with (root / 'evidence/live-234.csv').open(encoding='utf-8') as f:
    rows = list(csv.DictReader(f))
cases = {(r['model'], r['case']): r for r in rows}
assert len(cases) == len(rows) == 15
assert set(cases) == (
    {(m, 'chat') for m in rates}
    | {(m, c) for m in images for c in ('gen', 'edit')}
    | {(video, 'http_edit'), (video, 'http_extend')}
    | {('muse-ember-1.1', c) for c in ('short_limit', 'route_default', 'route_vip')}
)
for row in rows:
    assert charge(row) == int(row['charged_quota'])
    assert row['stream'] == '0' and row['entry'] in ('main', 'compat')
    assert row['search_queries'] == row['search_actions'] == '0'
    if row['model'] == video:
        assert row['path'] == 'videos'
        assert row['input_seconds'] == row['output_seconds'] == '4'
        assert int(row['reserved_quota']) == (30 + 4) * 40000
        assert int(row['reserved_quota']) - charge(row) == int(row['returned_quota']) == 1040000
    else:
        assert row['reserved_quota'] == row['returned_quota'] == ''
        if row['model'] in images:
            assert row['path'] == ('images/edits' if row['case'] == 'edit' else 'images/generations')
            assert row['images'] == '1'
        else:
            assert row['path'] == 'chat/completions'
assert cases['muse-ember-1.1', 'short_limit']['output_tokens'] == '64'
assert cases['muse-ember-1.1', 'route_default']['entry'] == 'main'
assert cases['muse-ember-1.1', 'route_vip']['entry'] == 'compat'
total = sum(charge(row) for row in rows)
assert total == 662208
with (root / 'evidence/errors-live-234.csv').open(encoding='utf-8') as f:
    failed = list(csv.DictReader(f))
assert len(failed) == 5
assert {(r['entry'], r['case']) for r in failed} == {
    ('main', 'billing'), ('compat', 'billing'), ('compat', 'invalid_media'),
    ('main', 'tiny_image'), ('compat', 'mismatch'),
}
for row in failed:
    billing = row['case'] == 'billing'
    assert row['http_status'] == ('402' if billing else '400')
    assert row['net_quota'] == '0' and row['retryable'] == 'false'
    assert row['channel_kind'] == ('original' if billing else 'new')
    assert row['billing_notice'] == ('true' if billing else 'false')
    assert row['shape'] == ('top' if row['entry'] == 'main' else 'nested')
    assert row['code'] == ('billing_not_configured' if billing else (
        'invalid_request' if row['case'] == 'invalid_media' else 'invalid_value'))
print('PASS 234, 9 models, 15 charges, 2 adjustments, 5 rejections, net', total, 'USD', total/units)

# Separate run. Only accepted jobs have a reservation and a terminal task record.
with (root / 'evidence/video-http-refund-234.csv').open(encoding='utf-8') as f:
    jobs = list(csv.DictReader(f))
expected_fetches = {
    ('main', 'edit'): 3, ('compat', 'extend'): 1,
    ('main', 'audio_copy_extend'): 2, ('compat', 'audio_copy_extend'): 2,
}
assert len(jobs) == len(expected_fetches)
assert {(r['entry'], r['case']) for r in jobs} == set(expected_fetches)
for job in jobs:
    assert int(job['http_get_200']) == expected_fetches[job['entry'], job['case']]
    assert job['redirects'] == '0' and job['created'] == 'queued'
    assert int(job['elapsed_s']) > 0 and job['return_count'] == '1'
    reserve = int(job['reserved_quota'])
    assert reserve == (30 + 4) * 40000
    if job['case'] == 'audio_copy_extend':
        assert job['final'] == 'failed' and job['error'] == 'invalid_request'
        assert job['input_s'] == job['output_s'] == ''
        assert job['serial_reads'] == job['concurrent_reads'] == '10'
        net = 0
    else:
        assert job['final'] == 'completed' and not job['error']
        assert job['input_s'] == job['output_s'] == '4'
        net = (int(job['input_s']) + int(job['output_s'])) * 40000
    assert reserve - int(job['returned_quota']) == net
    assert int(job['net_quota']) == int(job['net_after_reads']) == net
net_total = sum(int(job['net_quota']) for job in jobs)
assert net_total == 640000
print('PASS 234 HTTP, 2 successes, 2 full refunds, 40 repeat reads, net', net_total, 'USD', net_total/units)

# v2.3.5 used the normal site price and a group multiplier of 1.
with (root / 'evidence/live-235.csv').open(encoding='utf-8') as f:
    rows = list(csv.DictReader(f))
assert len(rows) == 4
assert {(r['entry'], r['case']) for r in rows} == {
    ('main', 'generate'), ('compat', 'extend'), ('main', 'chat'), ('compat', 'chat')
}
for row in rows:
    debit, refund, net = (int(row[k]) for k in ('debited_quota', 'refund_quota', 'net_quota'))
    assert charge(row) == net == debit - refund
    assert refund == (1040000 if row['case'] == 'extend' else 0)
    if row['case'] != 'chat':
        assert row['model'] == video and row['output_seconds'] == '4'
        assert debit == (34 if row['case'] == 'extend' else 4) * 40000
    else:
        assert row['model'] == 'muse-ember-1.1'
total = sum(charge(row) for row in rows)
assert total == 480038
print('PASS 235, both domains, 2 videos, 2 chats, 1 adjustment, net', total, 'USD', total/units)

# The image rate is per delivered image. Logged tokens are diagnostic, and
# do not contribute to this site's image price.
with (root / 'evidence/live-237.csv').open(encoding='utf-8') as f:
    rows = list(csv.DictReader(f))
assert len(rows) == 8
assert {(r['entry'], r['model'], r['case']) for r in rows} == {
    (entry, model, case) for entry in ('main', 'compat')
    for model in images for case in ('generate', 'edit')
}
total = 0
for row in rows:
    expected = {'jpg': 'JPEG', 'png': 'PNG'}[row['output_format'].lower()]
    assert row['decoded_format'] == expected
    assert min(int(row[k]) for k in ('width', 'height', 'bytes', 'input_tokens', 'output_tokens')) > 0
    assert Decimal(row['elapsed_seconds']) > 0 and row['images'] == '1'
    priced = dict(row, cached_tokens='0', search_queries='0', input_seconds='0', output_seconds='0')
    assert charge(priced) == int(row['charged_quota']) == 5000
    total += int(row['charged_quota'])
assert total == 40000
print('PASS 237, both domains, both image models, 4 generations, 4 edits, net', total, 'USD', total/units)

# 2.3.8. Successful responses only. A rejected edit had a separate error log
# and no debit. The token's balance and all twelve debits were cross-checked.
with (root / 'evidence/live-238.csv').open(encoding='utf-8') as f:
    rows = list(csv.DictReader(f))
assert len(rows) == 12
assert {r['model'] for r in rows if r['case'] == 'chat'} == set(rates)
assert {(r['entry'], r['model'], r['case']) for r in rows if r['model'] in images} == {
    ('main', 'muse-image-1.0', 'generate'), ('compat', 'muse-image-1.0', 'edit'),
    ('compat', 'muse-image-2.0', 'generate'), ('main', 'muse-image-2.0', 'edit')
}
assert {r['entry'] for r in rows if r['model'] == video} == {'main', 'compat'}
for row in rows:
    assert row['entry'] in ('main', 'compat')
    assert row['search_queries'] == row['search_actions'] == '0'
    assert charge(row) == int(row['charged_quota'])
    if row['model'] in rates:
        assert row['path'] == 'chat/completions'
        assert row['stream'] == ('1' if row['entry'] == 'compat' else '0')
    else:
        assert int(row['bytes']) > 0 and row['stream'] == '0'
        if row['model'] in images:
            assert row['path'] == {'generate': 'images/generations', 'edit': 'images/edits'}[row['case']]
            assert row['images'] == '1'
        else:
            assert row['case'] == 'video' and row['path'] == 'videos'
            assert (row['input_seconds'], row['output_seconds'], row['range_both_entries']) == ('0', '4', '1')
total = sum(charge(row) for row in rows)
assert total == 342968 == 1200000 - 857032
print('PASS 238, 9 models, 12 debits, both domains, net', total, 'USD', total/units)

# 2.3.13. Both receipts are billable after completion. Record actual transfers
# separately so a missing comparison is never counted as two identical files.
with (root / 'evidence/live-2313.csv').open(encoding='utf-8') as f:
    current = list(csv.DictReader(f))
assert len(current) == 12
assert sorted((r['case'], r['model'], r['path'], r['entry'], r['stream']) for r in current) == sorted(
    (r['case'], r['model'], r['path'], r['entry'], r['stream']) for r in rows
)
for row in current:
    assert charge(row) == int(row['charged_quota'])
    assert row['search_queries'] == row['search_actions'] == '0'
    if row['model'] in images:
        assert int(row['bytes']) > 0 and row['images'] == '1'
    if row['model'] == video:
        assert row['output_seconds'] == '4' and row['input_seconds'] == '0'
        assert row['range_both_entries'] == row['full_main'] == '1'
        assert row['full_compat'] == ('1' if row['entry'] == 'main' else '0')
    else:
        assert row['range_both_entries'] == row['full_main'] == row['full_compat'] == '0'
assert sum(int(r['bytes']) for r in current if r['model'] == video) == 9990759
for entry, remaining in [('main', 678853), ('compat', 678761)]:
    assert sum(charge(r) for r in current if r['entry'] == entry) == 850000 - remaining
total = sum(charge(r) for r in current)
assert total == 342386 == 2000000 - 1657614
print('PASS 2313, 9 models, 12 debits, 2 keys, 3 full transfers, net', total, 'USD', total/units)
