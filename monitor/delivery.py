from sqlite3 import Connection

from monitor.mix import mix_samples
from monitor.readiness import assess_readiness
from monitor.receipts import append_receipt, find_receipt, last_delivered_frame
from monitor.relay import adopted_direct_origins, build_relay_contribution
from rehearsal.listen_plan import get_frozen_sources
from rehearsal.relay_plan import read_relay_plan, relay_for_seat
from rehearsal.seating import get_seat
from rehearsal.session import StageConflict, read_session


def listen_frame(connection: Connection, session_id, seat, frame) -> dict:
    session = read_session(connection, session_id)
    if session is None:
        raise KeyError('session not found')
    get_seat(connection, session.session_id, seat)
    if type(frame) is not int:
        raise ValueError('frame must be an integer')
    prior = find_receipt(connection, session.session_id, seat, frame)
    if prior is not None:
        return prior.as_result()
    if session.phase != 'active':
        raise StageConflict('new deliveries require an active rehearsal')
    if not session.beats.contains(frame):
        raise ValueError('frame is outside the fixed score interval')

    previous = last_delivered_frame(connection, session.session_id, seat)
    frontier = session.beats.first if previous is None else previous + 1
    if frame < frontier:
        raise RuntimeError('a receipt is missing inside the delivered prefix')
    if frame > frontier:
        return {'status': 'waiting', 'frame': frontier, 'reason': 'earlier_frame'}

    route = relay_for_seat(read_relay_plan(connection, session.session_id), seat)
    relay_frame = frame - route.delay if route is not None else frame
    if route is not None and relay_frame >= session.beats.first:
        upstream_receipt = find_receipt(connection, session.session_id, route.from_seat, relay_frame)
        if upstream_receipt is None:
            # 欠上游实际首执优先报告；普通送声、素材齐备或同值送声均不能充当首执。
            return {
                'status': 'waiting',
                'frame': frame,
                'reason': 'missing_relay',
                'missing_relay': {'from_seat': route.from_seat, 'frame': relay_frame},
            }
    else:
        upstream_receipt = None

    members = get_frozen_sources(connection, session, seat)
    readiness = assess_readiness(connection, session.session_id, frame, members)
    missing = readiness.missing
    if missing:
        return {'status': 'waiting', 'frame': frame, 'reason': 'missing_sources', 'missing': list(missing)}

    direct_origins = [item.as_origin() for item in readiness.evidence]

    if route is None or upstream_receipt is None:
        # 普通场，或延后一帧时谱首只听直送的首帧：沿用原格式。
        value = mix_samples(origin['value'] for origin in direct_origins if origin['kind'] == 'sample')
        receipt = append_receipt(connection, session.session_id, seat, frame, value, direct_origins)
        return receipt.as_result()

    same_frame = route.delay == 0
    contribution = build_relay_contribution(route, upstream_receipt, direct_origins, relay_frame)
    used_origins = adopted_direct_origins(upstream_receipt, direct_origins, relay_frame, same_frame)

    # 转送贡献与采用的直送样值一并按原规则在下游求和并限幅。
    sample_values = [origin['value'] for origin in used_origins if origin['kind'] == 'sample']
    value = mix_samples([contribution.value, *sample_values])
    receipt = append_receipt(
        connection, session.session_id, seat, frame, value, used_origins, contribution.relay,
    )
    return receipt.as_result()
