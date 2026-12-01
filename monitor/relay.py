from dataclasses import dataclass

from monitor.mix import mix_samples
from monitor.receipts import DeliveryReceipt
from rehearsal.relay_plan import RELAY_POLICY, RelayRoute


@dataclass(frozen=True)
class RelayContribution:
    value: int
    relay: dict


def _identity(session_id: str, source: str, frame: int) -> tuple[str, str, int]:
    # 原声身份为场次、来源席、原帧。
    return session_id, source, frame


def build_relay_contribution(route: RelayRoute, upstream: DeliveryReceipt,
                             direct_origins: list[dict], relay_frame: int) -> RelayContribution:
    overlap_keys = set()
    if route.delay == 0:
        # 同帧转送才可能重合：上游首执原声与下游直送都属于第 relay_frame 帧。
        for origin in upstream.sources:
            overlap_keys.add(_identity(upstream.session_id, origin['source'], relay_frame))

    overlaps = []
    if overlap_keys:
        # 重合按同场、同来源席、同原帧认定，顺序沿用直送清单以便结果确定。
        for origin in direct_origins:
            identity = _identity(upstream.session_id, origin['source'], relay_frame)
            if identity in overlap_keys:
                overlaps.append({
                    'session_id': upstream.session_id,
                    'source': origin['source'],
                    'frame': relay_frame,
                    'kept_by': 'relay' if RELAY_POLICY == 'heard' else 'direct',
                })
    overlap_identities = {
        _identity(item['session_id'], item['source'], item['frame']) for item in overlaps
    }

    if RELAY_POLICY == 'heard':
        # 保实听：转送贡献直接沿用上游首执的实际限幅值。
        relay_value = upstream.value
    else:
        # 保直送：从上游首执中留下的非重合原声重新混音并限幅。
        retained_samples = (
            origin['value']
            for origin in upstream.sources
            if origin['kind'] == 'sample'
            and _identity(upstream.session_id, origin['source'], relay_frame) not in overlap_identities
        )
        relay_value = mix_samples(retained_samples)

    relay = {
        'from_seat': route.from_seat,
        'frame': relay_frame,
        'receipt_id': upstream.receipt_id,
        'value': relay_value,
        'overlaps': overlaps,
    }
    return RelayContribution(relay_value, relay)


def adopted_direct_origins(upstream: DeliveryReceipt, direct_origins: list[dict],
                           relay_frame: int, same_frame: bool) -> list[dict]:
    if RELAY_POLICY != 'heard' or not same_frame:
        return list(direct_origins)
    overlap_keys = {
        _identity(upstream.session_id, origin['source'], relay_frame)
        for origin in upstream.sources
    }
    return [
        origin for origin in direct_origins
        if _identity(upstream.session_id, origin['source'], relay_frame) not in overlap_keys
    ]
