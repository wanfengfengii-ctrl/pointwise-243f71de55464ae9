import json
from dataclasses import dataclass
from sqlite3 import Connection, Row


@dataclass(frozen=True)
class DeliveryReceipt:
    receipt_id: int
    session_id: str
    seat: str
    frame: int
    value: int
    sources: list[dict]
    relay: dict | None = None

    def as_result(self) -> dict:
        result = {
            'status': 'delivered',
            'receipt_id': self.receipt_id,
            'session_id': self.session_id,
            'seat': self.seat,
            'frame': self.frame,
            'value': self.value,
            'sources': self.sources,
        }
        if self.relay is not None:
            result['relay'] = self.relay
        return result


def _from_row(row: Row) -> DeliveryReceipt:
    relay_raw = row['relay'] if 'relay' in row.keys() else None
    return DeliveryReceipt(
        row['receipt_id'], row['session_id'], row['seat'], int(row['frame']),
        row['value'], json.loads(row['sources']),
        None if relay_raw is None else json.loads(relay_raw),
    )


def find_receipt(connection: Connection, session_id: str, seat: str, frame: int) -> DeliveryReceipt | None:
    row = connection.execute(
        'SELECT * FROM deliveries WHERE session_id = ? AND seat = ? AND frame = ?',
        (session_id, seat, str(frame)),
    ).fetchone()
    return None if row is None else _from_row(row)


def append_receipt(connection: Connection, session_id: str, seat: str, frame: int,
                   value: int, sources: list[dict], relay: dict | None = None) -> DeliveryReceipt:
    cursor = connection.execute(
        'INSERT INTO deliveries (session_id, seat, frame, value, sources, relay) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (session_id, seat, str(frame), value, json.dumps(sources),
         None if relay is None else json.dumps(relay)),
    )
    return DeliveryReceipt(cursor.lastrowid, session_id, seat, frame, value, sources, relay)


def last_delivered_frame(connection: Connection, session_id: str, seat: str) -> int | None:
    row = connection.execute(
        '''SELECT frame FROM deliveries WHERE session_id = ? AND seat = ?
           ORDER BY receipt_id DESC LIMIT 1''',
        (session_id, seat),
    ).fetchone()
    return None if row is None else int(row['frame'])


def list_session_receipts(connection: Connection, session_id: str) -> list[DeliveryReceipt]:
    rows = connection.execute(
        'SELECT * FROM deliveries WHERE session_id = ? ORDER BY receipt_id', (session_id,),
    )
    return [_from_row(row) for row in rows]
