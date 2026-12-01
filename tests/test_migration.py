import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from rehearsal.database import initialize_database
from tests.test_http import PARTS, running_api, request


_APPLICATION_ID = 0x59514D58
_V1_SCHEMA = (
    '''CREATE TABLE scores (
        score_id INTEGER PRIMARY KEY,
        first_frame TEXT NOT NULL,
        last_frame TEXT NOT NULL,
        parts TEXT NOT NULL
    )''',
    '''CREATE TABLE sessions (
        session_id TEXT PRIMARY KEY NOT NULL,
        phase TEXT NOT NULL CHECK (phase IN ('preparing', 'active', 'closed')),
        score_id INTEGER NOT NULL REFERENCES scores(score_id),
        soundcheck TEXT NOT NULL,
        first_frame TEXT,
        last_frame TEXT,
        CHECK ((phase = 'preparing' AND first_frame IS NULL AND last_frame IS NULL)
            OR (phase <> 'preparing' AND first_frame IS NOT NULL AND last_frame IS NOT NULL))
    )''',
    '''CREATE TABLE seats (
        session_id TEXT NOT NULL,
        seat TEXT NOT NULL,
        part TEXT NOT NULL,
        PRIMARY KEY (session_id, seat)
    )''',
    '''CREATE TABLE listen_sources (
        session_id TEXT NOT NULL,
        seat TEXT NOT NULL,
        position INTEGER NOT NULL CHECK (position >= 0),
        source TEXT NOT NULL CHECK (source <> seat),
        PRIMARY KEY (session_id, seat, position),
        UNIQUE (session_id, seat, source)
    )''',
    '''CREATE TABLE source_frames (
        session_id TEXT NOT NULL,
        source TEXT NOT NULL,
        frame TEXT NOT NULL,
        kind TEXT NOT NULL,
        value TEXT,
        PRIMARY KEY (session_id, source, frame),
        CHECK ((kind = 'sample' AND value IS NOT NULL) OR (kind = 'silence' AND value IS NULL))
    )''',
    '''CREATE TABLE deliveries (
        receipt_id INTEGER PRIMARY KEY,
        session_id TEXT NOT NULL,
        seat TEXT NOT NULL,
        frame TEXT NOT NULL,
        value INTEGER NOT NULL CHECK (value BETWEEN -128 AND 127),
        sources TEXT NOT NULL,
        UNIQUE (session_id, seat, frame)
    )''',
)


def create_v1_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute('PRAGMA foreign_keys = ON')
        for statement in _V1_SCHEMA:
            connection.execute(statement)
        connection.execute(f'PRAGMA application_id = {_APPLICATION_ID}')
        connection.execute('PRAGMA user_version = 1')
        connection.commit()
    finally:
        connection.close()


class SchemaMigrationTests(unittest.TestCase):
    def test_v1_database_is_upgraded_and_keeps_working(self):
        with TemporaryDirectory(prefix='yuqiao-migrate-') as directory:
            database = Path(directory) / 'legacy.sqlite'
            create_v1_database(database)

            initialize_database(database)

            connection = sqlite3.connect(database)
            try:
                self.assertEqual(connection.execute('PRAGMA user_version').fetchone()[0], 2)
                columns = {row[1] for row in connection.execute('PRAGMA table_info(deliveries)')}
                self.assertIn('relay', columns)
                names = {
                    row[0] for row in
                    connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")
                }
                self.assertIn('relay_plans', names)
            finally:
                connection.close()

            with running_api(database) as base:
                def call(route, expected=200, **body):
                    status, reply = request(base, route, body)
                    self.assertEqual(status, expected, reply)
                    return reply

                # 旧库上普通场照常办理。
                score = call('publish', parts=PARTS, first_frame=10, last_frame=11)['score_id']
                seating = {'A': 'lead', 'B': 'harmony', 'C': 'pulse'}
                sources = {'A': ['B'], 'B': [], 'C': []}
                call('listen_plan', session_id='plain', score_id=score,
                     seating=seating, sources=sources)
                call('open', session_id='plain')
                call('send', session_id='plain', source='B', frame=10,
                     conclusion={'kind': 'sample', 'value': 41})
                ordinary = call('listen', session_id='plain', seat='A', frame=10)
                self.assertEqual(ordinary['value'], 41)
                self.assertNotIn('relay', ordinary)

                # 升级后的库同样支持转送场。
                relay_seating = {**seating, 'R': 'lead', 'X': 'pulse'}
                relay_sources = {'A': [], 'B': [], 'C': [], 'R': ['B'], 'X': ['B']}
                call('listen_plan', session_id='relay', score_id=score,
                     seating=relay_seating, sources=relay_sources,
                     relay={'from_seat': 'R', 'to_seat': 'X', 'delay': 0})
                opened = call('open', session_id='relay')
                self.assertIn(opened['relay_policy'], ('heard', 'direct'))
                call('send', session_id='relay', source='B', frame=10,
                     conclusion={'kind': 'sample', 'value': 100})
                up = call('listen', session_id='relay', seat='R', frame=10)
                down = call('listen', session_id='relay', seat='X', frame=10)
                self.assertEqual((up['value'], down['value']), (100, 100))
                self.assertEqual(down['sources'], [])
                self.assertEqual(down['relay']['from_seat'], 'R')


if __name__ == '__main__':
    unittest.main()
