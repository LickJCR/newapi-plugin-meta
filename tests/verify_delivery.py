"""Check the sanitized comparison, with no network or credentials."""
import csv
from pathlib import Path
from statistics import median

EVIDENCE = Path(__file__).parent / 'evidence'


def load(name):
    with (EVIDENCE / name).open(encoding='ascii') as f:
        return list(csv.DictReader(f))


def verify():
    data = load('delivery-routes.csv')
    logs = load('delivery-logs.csv')
    assert len(logs) == 15
    assert {(x['release'], x['service']) for x in logs} == {
        (p, c) for p in ['before', 'interim', 'interim_smoke', 'after', 'after_smoke'] for c in ['newapi', 'caddy', 'resources']
    }
    assert all(int(x['lines']) >= 0 and int(x['fatal']) == 0 for x in logs)
    for rec in logs:
        if int(rec['cancel']) or int(rec['error5']):
            print('log event', rec['release'], rec['service'], rec['cancel'], 'cancel,',
                  rec['error5'], '5xx')
    interim = load('delivery-interim.csv')
    assert len(interim) == 52
    assert all(x['release'] == 'interim' and int(x['origin_body']) == 0 for x in interim)
    assert sum(int(x['paced']) for x in interim) > 0
    assert {(x['route'], x['site'], x['mode'], x['run']) for x in interim} == {
        (x['route'], x['site'], x['mode'], x['run']) for x in data if x['release'] == 'before'
    }
    print('interim scrub TX', sum(int(x['resource_tx']) for x in interim if x['mode'] == 'scrub'))
    ping = load('delivery-pings.csv')
    assert len(ping) == 48
    for phase in ('before', 'after'):
        for route in ('A', 'B'):
            for site in ('main', 'compat'):
                readings = [float(x['ping_ms']) for x in ping if x['route'] == route
                            and x['site'] == site and x['release'] == phase]
                assert len(readings) == 6 and min(readings) > 0
    frames = load('delivery-ten.csv')
    assert len(frames) == 80
    for phase in ('before', 'after'):
        group = [x for x in frames if x['release'] == phase]
        assert len(group) == 40
        for sample in (x for x in data if x['release'] == phase and x['mode'] == 'ten'):
            run = [x for x in group if (x['route'], x['site']) == (sample['route'], sample['site'])]
            assert [int(x['step']) for x in run] == list(range(1, 11))
            assert all(0 < float(x['position_s']) < 10 and int(x['seek_ms']) > 0 for x in run)
            assert run[0]['seek_ms'] == sample['seek_ms']
        print(phase, 'ten, median of 40 positions', median(int(x['seek_ms']) for x in group))
    rows = {}
    for row in data:
        tag = tuple(row[k] for k in ('release', 'route', 'site', 'mode'))
        trial = int(row['run'])
        case = rows.setdefault(tag, {})
        assert trial not in case
        case[trial] = sample = {k: int(v) for k, v in row.items()
                                if k not in {'release', 'route', 'site', 'mode', 'run'}}
        if tag[3] == 'first':
            assert sample['buffered'] == 0
        assert sample['frames'] == (10 if tag[3] == 'ten' else 1)
        assert sample['redirects'] == (1 if tag[0] == 'before' else 0)
        assert sample['origin_body'] == 0 and sample['resource_tx'] > 0
        assert 0 <= sample['protected_stops'] <= sample['protected_reads']
        assert sample['seek_ms'] > 0 and sample['browser_bytes'] > 0
        parts = [sample[k] for k in ('dispatch_ms', 'headers_ms', 'body_to_seeked_ms', 'paint_ms')]
        if parts != [-1]*4:
            assert sum(parts) == sample['seek_ms']
        if tag[0] == 'before':
            assert not sample['paced'] and not sample['head_reused']
    assert len(rows) == 24
    for p in ('before', 'after'):
        for m in ('first', 'scrub', 'ten'):
            combined = []
            for route in ('A', 'B'):
                for site in ('main', 'compat'):
                    case = rows[p, route, site, m]
                    assert sorted(case) == list(range(1, 2 if m == 'ten' else 7))
                    combined.extend(case.values())
                    if m != 'ten':
                        print(p, route, site, m, median(x['seek_ms'] for x in case.values()))
            if m == 'scrub' and p == 'after':
                assert sum(x['head_reused'] for x in combined) > 0
                assert sum(x['fast_starts'] for x in combined) > 0
                assert not any(x['paced'] for x in combined)
            if m == 'scrub':
                cold = [x['seek_ms'] for x in combined if not x['buffered']]
                print('unbuffered releases', len(cold), 'median', median(cold))
            print('total TX/edge/browser',
                  *(sum(x[k] for x in combined) for k in ('resource_tx', 'edge_bytes', 'browser_bytes')),
                  'protected/stopped', *(sum(x[k] for x in combined) for k in
                                         ('protected_reads', 'protected_stops')))
            print(p, m, len(combined), 'first target ms, TX, edge and browser bytes',
                  *(median(x[k] for x in combined) for k in
                    ('seek_ms', 'resource_tx', 'edge_bytes', 'browser_bytes')),
                  'HEAD', sum(x['head_checks'] for x in combined))
    print('PASS', len(data), 'runs,', sum(int(x['frames']) for x in data), 'target frames')


if __name__ == '__main__':
    verify()
