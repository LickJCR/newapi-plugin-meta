"""Emit CLI fixtures for the stock rc.47 and rc.53 task engines."""
import json

cases = []
model = 'muse-video-2.0'
state = dict(inputSeconds=8, outputSeconds=10)
good = dict(output_video_seconds=4, input_video_seconds=0, input_images=1)


def settle(name, usage, expect, seconds='10', stored=state, status='SUCCESS', action='video_edit'):
    facts = {} if expect is None else dict(seconds=expect[0], input_video_seconds=expect[1])
    cases.append(dict(name=name, hook='extractUsageOnComplete',
                      args=[dict(state=stored, action=action), dict(status=status),
                            dict(seconds=seconds, usage=usage)], expected=facts))


settle('zero overrides estimate', good, (4, 0))
settle('trusted pair without state', good, (4, 0), None, {})
settle('fractional input and numeric strings', dict(output_video_seconds='5',
       input_video_seconds='1.125'), (5, 1.125))
settle('full input boundary', dict(output_video_seconds=30, input_video_seconds=30), (30, 30))
settle('partial output only', dict(output_video_seconds=7), (7, 8))
settle('partial input only', dict(input_video_seconds=3), (10, 3))
settle('missing output retains reservation', dict(input_video_seconds=3), None, None)
settle('missing input and estimate', dict(output_video_seconds=7), None, stored={})
settle('no final values', None, None, None)
settle('old response', None, (10, 8))
settle('untrusted money ignored', dict(cost=888, amount=500, quota=1, discount=0), (10, 8))
for idx, val in enumerate([None, False, True, {}, [5], '', ' 4', '1e1', '0x10',
                           'Infinity', 'NaN', '5 USD', -1, 31]):
    settle('reject bad usage ' + str(idx), dict(output_video_seconds=val,
           input_video_seconds=val), (10, 8))
for bad in (0, 3, 4.5):
    settle('invalid output ' + str(bad), dict(output_video_seconds=bad, input_video_seconds=3), (10, 3))
for status in ('FAILURE', 'QUEUED', 'IN_PROGRESS'):
    settle('ignore ' + status, good, None, status=status)
for action in ('muse_upload', 'muse_check'):
    settle('ignore ' + action, good, None, action=action)
for idx, (data, expected) in enumerate([
        (dict(seconds='10', usage=dict(good, price=100, api_key='fixture', nested={'id': 6})),
         dict(seconds='10', usage=good)),
        (dict(usage=good), dict(seconds='4', usage=good)),
        (dict(seconds='6', usage=dict(input_images=21, output_video_seconds=33)),
         dict(seconds='6')),
        (dict(seconds='4', usage=dict(input_video_seconds=0, input_images=0)),
         dict(seconds='4', usage=dict(input_video_seconds=0, input_images=0))),
        (dict(seconds='4', usage=[]), dict(seconds='4'))]):
    cases.append(dict(name='public usage allowlist ' + str(idx), hook='protocols',
                      path=['openai_video', 'render'], args=[{}, dict(status='SUCCESS', data=data)],
                      expected=dict(expected,type="video")))
cases.append(dict(name='never trust client usage', hook='protocols',
                  path=['openai_video', 'decodeRequest'],
                  args=[dict(model=model, body=dict(kind='json', value=dict(
                      model=model, prompt='Synthetic', duration=10, usage=good)))],
                  expectedError='usage'))
print(json.dumps(dict(cases=cases)))
