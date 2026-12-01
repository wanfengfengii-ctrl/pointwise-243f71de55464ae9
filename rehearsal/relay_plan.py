from dataclasses import dataclass
from sqlite3 import Connection

from score.parts import validate_label


# 全服务统一口径：heard 表示保实听（沿用上游首执的实际限幅值，省去重合直送）。
# 另一种可选口径 direct（保直送）由同一实现支持，但本服务公布并固定使用 heard。
RELAY_POLICY = 'heard'
_POLICIES = ('heard', 'direct')
_RELAY_FIELDS = {'from_seat', 'to_seat', 'delay'}


@dataclass(frozen=True)
class RelayRoute:
    session_id: str
    from_seat: str
    to_seat: str
    delay: int

    def as_json(self) -> dict:
        return {'from_seat': self.from_seat, 'to_seat': self.to_seat, 'delay': self.delay}


def validate_relay(relay: object, seating: dict[str, str],
                   sources: dict[str, list[str]]) -> dict[str, object]:
    if not isinstance(relay, dict) or set(relay) != _RELAY_FIELDS:
        raise ValueError('relay must contain exactly from_seat, to_seat and delay')
    from_seat = validate_label(relay['from_seat'], 'relay from_seat')
    to_seat = validate_label(relay['to_seat'], 'relay to_seat')
    delay = relay['delay']
    if type(delay) is not int or delay not in (0, 1):
        raise ValueError('relay delay must be the integer 0 or 1')
    if from_seat not in seating:
        raise ValueError(f'relay from_seat is not a seated member: {from_seat}')
    if to_seat not in seating:
        raise ValueError(f'relay to_seat is not a seated member: {to_seat}')
    if from_seat == to_seat:
        raise ValueError('relay from_seat and to_seat must be different seats')
    if to_seat in sources.get(from_seat, ()):
        raise ValueError(f'upstream seat {from_seat} cannot directly listen to downstream seat {to_seat}')
    return {'from_seat': from_seat, 'to_seat': to_seat, 'delay': delay}


def store_relay_plan(connection: Connection, session_id: str, relay: dict[str, object] | None) -> None:
    connection.execute('DELETE FROM relay_plans WHERE session_id = ?', (session_id,))
    if relay is not None:
        connection.execute(
            '''INSERT INTO relay_plans (session_id, from_seat, to_seat, delay)
               VALUES (?, ?, ?, ?)''',
            (session_id, relay['from_seat'], relay['to_seat'], relay['delay']),
        )


def read_relay_plan(connection: Connection, session_id: str) -> RelayRoute | None:
    row = connection.execute(
        'SELECT session_id, from_seat, to_seat, delay FROM relay_plans WHERE session_id = ?',
        (session_id,),
    ).fetchone()
    if row is None:
        return None
    return RelayRoute(row['session_id'], row['from_seat'], row['to_seat'], int(row['delay']))


def relay_for_seat(route: RelayRoute | None, seat: str) -> RelayRoute | None:
    if route is not None and route.to_seat == seat:
        return route
    return None
