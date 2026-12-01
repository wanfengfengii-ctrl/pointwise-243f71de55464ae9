import unittest
from unittest.mock import patch

from monitor.relay import adopted_direct_origins, build_relay_contribution
from monitor.receipts import DeliveryReceipt
from rehearsal.relay_plan import RelayRoute


def _receipt(receipt_id=7, value=127, sources=None):
    if sources is None:
        sources = [
            {'source': 'B', 'kind': 'sample', 'value': 100},
            {'source': 'C', 'kind': 'sample', 'value': 80},
        ]
    return DeliveryReceipt(receipt_id, 'class', 'R', 10, value, sources)


ROUTE = RelayRoute('class', 'R', 'X', 0)
DIRECT = [
    {'source': 'B', 'kind': 'sample', 'value': 100},
    {'source': 'D', 'kind': 'sample', 'value': -100},
]


class RelayPolicyTests(unittest.TestCase):
    def test_heard_policy_keeps_upstream_clamped_value(self):
        contribution = build_relay_contribution(ROUTE, _receipt(), DIRECT, 10)
        self.assertEqual(contribution.value, 127)
        self.assertEqual(contribution.relay, {
            'from_seat': 'R', 'frame': 10, 'receipt_id': 7, 'value': 127,
            'overlaps': [{'session_id': 'class', 'source': 'B', 'frame': 10, 'kept_by': 'relay'}],
        })
        used = adopted_direct_origins(_receipt(), DIRECT, 10, same_frame=True)
        self.assertEqual(used, [{'source': 'D', 'kind': 'sample', 'value': -100}])

    def test_direct_policy_re_mixes_non_overlapping_origins(self):
        with patch('monitor.relay.RELAY_POLICY', 'direct'):
            contribution = build_relay_contribution(ROUTE, _receipt(), DIRECT, 10)
        # 非重合原声只剩 C=80，重新混音限幅后为 80。
        self.assertEqual(contribution.value, 80)
        self.assertEqual(contribution.relay['value'], 80)
        self.assertEqual(contribution.relay['overlaps'], [
            {'session_id': 'class', 'source': 'B', 'frame': 10, 'kept_by': 'direct'},
        ])
        with patch('monitor.relay.RELAY_POLICY', 'direct'):
            used = adopted_direct_origins(_receipt(), DIRECT, 10, same_frame=True)
        self.assertEqual(used, DIRECT)

    def test_delayed_route_has_no_overlap(self):
        late = RelayRoute('class', 'R', 'X', 1)
        contribution = build_relay_contribution(late, _receipt(), DIRECT, 10)
        self.assertEqual(contribution.value, 127)
        self.assertEqual(contribution.relay['overlaps'], [])
        used = adopted_direct_origins(_receipt(), DIRECT, 10, same_frame=False)
        self.assertEqual(used, DIRECT)

    def test_silence_and_zero_keep_their_identity(self):
        upstream = _receipt(sources=[
            {'source': 'B', 'kind': 'silence'},
            {'source': 'C', 'kind': 'sample', 'value': 0},
        ])
        direct = [{'source': 'B', 'kind': 'silence'}]
        with patch('monitor.relay.RELAY_POLICY', 'direct'):
            contribution = build_relay_contribution(ROUTE, upstream, direct, 10)
        # 静音与零样值都不计入求和，保留项的和仍为 0。
        self.assertEqual(contribution.value, 0)
        self.assertEqual(contribution.relay['overlaps'], [
            {'session_id': 'class', 'source': 'B', 'frame': 10, 'kept_by': 'direct'},
        ])

    def test_direct_policy_clamps_re_mixed_contribution(self):
        upstream = _receipt(sources=[
            {'source': 'B', 'kind': 'sample', 'value': 100},
            {'source': 'C', 'kind': 'sample', 'value': 80},
        ])
        # 无重合时全部上游原声参与重混：100+80=180 截到 127。
        with patch('monitor.relay.RELAY_POLICY', 'direct'):
            contribution = build_relay_contribution(ROUTE, upstream, [], 10)
        self.assertEqual(contribution.value, 127)


if __name__ == '__main__':
    unittest.main()
