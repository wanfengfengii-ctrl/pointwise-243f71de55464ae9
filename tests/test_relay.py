from tests.test_http import ApiCase, PARTS, request
from rehearsal.relay_plan import RELAY_POLICY


SEATING = {'B': 'lead', 'C': 'harmony', 'D': 'pulse', 'R': 'lead', 'X': 'pulse'}
SOURCES = {'B': [], 'C': [], 'D': [], 'R': ['B', 'C'], 'X': ['B', 'D']}
ROUTE = {'from_seat': 'R', 'to_seat': 'X', 'delay': 0}


class RelaySetupTests(ApiCase):
    def plan(self, session, *, sources=None, relay=None):
        if not hasattr(self, '_score_id'):
            self._score_id = self.publish(first=10, last=12)['score_id']
        body = dict(session_id=session, score_id=self._score_id,
                    seating=SEATING, sources=SOURCES if sources is None else sources)
        if relay is not None:
            body['relay'] = relay
        return body

    def test_relay_plan_publishes_route_and_policy(self):
        checked = self.api('listen_plan', **self.plan('relay', relay=ROUTE))
        self.assertEqual(checked['relay'], ROUTE)
        self.assertEqual(checked['relay_policy'], RELAY_POLICY)
        self.assertIn(RELAY_POLICY, ('heard', 'direct'))
        opened = self.api('open', session_id='relay')
        self.assertEqual(opened['relay'], ROUTE)
        self.assertEqual(opened['relay_policy'], RELAY_POLICY)
        self.assertEqual(opened['sources'], SOURCES)

    def test_plain_plan_has_no_relay_fields(self):
        checked = self.api('listen_plan', **self.plan('plain'))
        self.assertNotIn('relay', checked)
        self.assertNotIn('relay_policy', checked)
        opened = self.api('open', session_id='plain')
        self.assertNotIn('relay', opened)

    def test_invalid_relay_keeps_previous_valid_plan(self):
        first = self.api('listen_plan', **self.plan('draft', relay=ROUTE))
        for bad in (
            {'from_seat': 'R', 'to_seat': 'X', 'delay': 2},
            {'from_seat': 'R', 'to_seat': 'X', 'delay': True},
            {'from_seat': 'R', 'to_seat': 'R', 'delay': 0},
            {'from_seat': 'R', 'to_seat': 'Z', 'delay': 0},
            {'from_seat': 'Z', 'to_seat': 'X', 'delay': 0},
            {'from_seat': 'R', 'to_seat': 'X'},
            {'from_seat': 'R', 'to_seat': 'X', 'delay': 0, 'extra': 1},
        ):
            with self.subTest(bad=bad):
                self.api('listen_plan', 400, **self.plan('draft', relay=bad))
        self.assertEqual(self.api('open', session_id='draft'), {**first, 'status': 'active'})

    def test_upstream_cannot_directly_listen_downstream(self):
        sources = {**SOURCES, 'R': ['B', 'C', 'X']}
        reply = self.api('listen_plan', 400, **self.plan('loop', sources=sources, relay=ROUTE))
        self.assertIn('cannot directly listen', reply['message'])

    def test_omitting_relay_replaces_with_plain_plan(self):
        self.api('listen_plan', **self.plan('swap', relay=ROUTE))
        plain = self.api('listen_plan', **self.plan('swap'))
        self.assertNotIn('relay', plain)
        self.assertEqual(self.api('open', session_id='swap').get('relay'), None)

    def test_plan_change_after_open_conflicts(self):
        self.api('listen_plan', **self.plan('fixed', relay=ROUTE))
        self.api('open', session_id='fixed')
        self.api('listen_plan', 409, **self.plan('fixed', relay={**ROUTE, 'delay': 1}))


class RelayListenTests(ApiCase):
    def setUp(self):
        super().setUp()
        score = self.publish(first=10, last=12)
        self.api(
            'listen_plan', session_id='relay', score_id=score['score_id'],
            seating=SEATING, sources=SOURCES, relay=ROUTE,
        )
        self.api('open', session_id='relay')

    def send(self, source, frame, value):
        super().send(source, frame, value, session='relay')

    def listen(self, seat, frame, expected=200):
        return super().listen(seat, frame, expected, session='relay')

    def test_relay_takes_precedence_over_missing_direct(self):
        self.send('B', 10, 100)
        self.send('C', 10, 80)
        self.send('R', 10, 127)
        # D 直送未交，但先报上游首执欠执。
        waiting = self.listen('X', 10, 202)
        self.assertEqual(waiting, {
            'status': 'waiting', 'frame': 10, 'reason': 'missing_relay',
            'missing_relay': {'from_seat': 'R', 'frame': 10},
        })
        self.assertNotIn('receipt_id', waiting)
        up = self.listen('R', 10)
        # 上游首执齐备后，只剩直送欠齐时沿用 missing_sources。
        self.assertEqual(self.listen('X', 10, 202), {
            'status': 'waiting', 'frame': 10, 'reason': 'missing_sources', 'missing': ['D'],
        })
        self.send('D', 10, -100)
        down = self.listen('X', 10)
        self.assertEqual(down['value'], 27)
        self.assertEqual(down['sources'], [{'source': 'D', 'kind': 'sample', 'value': -100}])
        self.assertEqual(down['relay'], {
            'from_seat': 'R', 'frame': 10, 'receipt_id': up['receipt_id'],
            'value': 127,
            'overlaps': [{'session_id': 'relay', 'source': 'B', 'frame': 10, 'kept_by': 'relay'}],
        })
        # 复领命中原件。
        self.assertEqual(self.listen('X', 10), down)

    def test_cannot_skip_to_later_frame(self):
        self.send('B', 11, 1)
        self.send('D', 11, 2)
        waiting = self.listen('X', 11, 202)
        self.assertEqual(waiting, {'status': 'waiting', 'frame': 10, 'reason': 'earlier_frame'})

    def test_send_alone_is_not_an_upstream_receipt(self):
        for source, value in (('B', 100), ('C', 80), ('D', -100), ('R', 127)):
            self.send(source, 10, value)
        waiting = self.listen('X', 10, 202)
        self.assertEqual(waiting['reason'], 'missing_relay')
        up = self.listen('R', 10)
        down = self.listen('X', 10)
        self.assertEqual((up['value'], down['value']), (127, 27))

    def test_delayed_first_frame_is_direct_only(self):
        score = self.publish(first=10, last=12)
        late_sources = {**SOURCES, 'X': ['B', 'D', 'C']}
        self.api(
            'listen_plan', session_id='late', score_id=score['score_id'],
            seating=SEATING, sources=late_sources, relay={**ROUTE, 'delay': 1},
        )
        self.api('open', session_id='late')
        for source, value in (('B', 100), ('C', 80), ('D', -100)):
            super().send(source, 10, value, session='late')
        first = self.api('listen', 200, session_id='late', seat='X', frame=10)
        self.assertEqual(first['value'], 80)
        self.assertNotIn('relay', first)
        # 首帧直送落账后再请后帧：仍欠上游第 10 帧首执。
        waiting = self.api('listen', 202, session_id='late', seat='X', frame=11)
        self.assertEqual(waiting['missing_relay'], {'from_seat': 'R', 'frame': 10})

    def test_closeout_replays_relay_receipt(self):
        for source, value in (('B', 100), ('C', 80), ('D', -100)):
            self.send(source, 10, value)
        up = self.listen('R', 10)
        down = self.listen('X', 10)
        closeout = self.api('finish', session_id='relay')['closeout_id']
        report = self.api('report', closeout_id=closeout, seat='X')['seats']['X']
        self.assertEqual(report['deliveries'], [down])
        self.assertEqual(report['coverage']['remaining'], [
            {'first_frame': 11, 'last_frame': 12},
        ])
        self.assertEqual(report['deliveries'][0]['relay']['receipt_id'], up['receipt_id'])
        # 收场后旧件继续可领，新领取停止。
        self.assertEqual(self.listen('X', 10), down)
        self.listen('X', 11, 409)
