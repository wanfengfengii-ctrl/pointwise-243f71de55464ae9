import argparse
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.test_http import PARTS, request
from tests.test_restart import cli_server


SEATING = {"B": "lead", "C": "harmony", "D": "pulse", "R": "lead", "X": "pulse"}
SOURCES = {"B": [], "C": [], "D": [], "R": ["B", "C"], "X": ["B", "D"]}
ROUTE = {"from_seat": "R", "to_seat": "X", "delay": 0}


class Scenario(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory(prefix="yuqiao-relay-"))
        self.database = Path(directory) / "rehearsal.sqlite"

    def call(self, route, expected=200, **body):
        status, reply = request(self.base, route, body)
        self.assertEqual(status, expected, reply)
        return reply

    def plan(self, session, sources=SOURCES, **options):
        score = self.call("publish", parts=PARTS, first_frame=10, last_frame=12)
        return dict(session_id=session, score_id=score["score_id"], seating=SEATING,
                    sources=sources, **options)

    def send(self, session, source, frame, value):
        conclusion = {"kind": "silence"} if value is None else {"kind": "sample", "value": value}
        self.call("send", session_id=session, source=source, frame=frame, conclusion=conclusion)

    def listen(self, session, seat, frame, expected=200):
        return self.call("listen", expected, session_id=session, seat=seat, frame=frame)


class BaselineExample(Scenario):
    def test_ordinary_and_scalar_forwarding(self):
        with cli_server(self.database) as self.base:
            for session, scalar in (("plain", False), ("forwarded", True)):
                with self.subTest(session=session):
                    sources = {**SOURCES, "X": ["B", "D", "R"]} if scalar else SOURCES
                    self.call("listen_plan", **self.plan(session, sources))
                    self.call("open", session_id=session)
                    self.send(session, "B", 10, 100)
                    self.send(session, "C", 10, 80)
                    self.send(session, "D", 10, -100)
                    if scalar:
                        self.send(session, "R", 10, 127)
                    down = self.listen(session, "X", 10)
                    up = self.listen(session, "R", 10)
                    self.assertEqual(up["value"], 127)
                    self.assertEqual(down["value"], 127 if scalar else 0)
                    self.assertLess(down["receipt_id"], up["receipt_id"])
                    closeout = self.call("finish", session_id=session)["closeout_id"]
                    report = self.call("report", closeout_id=closeout, seat="X")
                    self.assertEqual(report["seats"]["X"]["deliveries"], [down])
                    print(json.dumps({"case": session, "upstream": up, "downstream": down}), flush=True)


class RelayExamples(Scenario):
    def check_overlap(self, down, up, policy, sample, other):
        frame = up["frame"]
        heard = policy == "heard"
        expected = {10: {"heard": (27, 127), "direct": (80, 80)},
                    11: {"heard": (-3, 127), "direct": (37, 127)}}
        value, relayed = expected[frame][policy]
        sources = [] if heard else [{"source": "B", "kind": "sample", "value": sample}]
        sources.append({"source": "D", "kind": "sample", "value": other})
        self.assertEqual(down["value"], value)
        self.assertEqual(down["sources"], sources)
        self.assertEqual(down["relay"], {
            "from_seat": "R", "frame": frame, "receipt_id": up["receipt_id"], "value": relayed,
            "overlaps": [{"session_id": "same", "source": "B", "frame": frame,
                          "kept_by": "relay" if heard else "direct"}],
        })

    def test_same_frame(self):
        with cli_server(self.database) as self.base:
            plan = self.plan("same", relay=ROUTE)
            checked = self.call("listen_plan", **plan)
            self.assertEqual(checked["relay"], ROUTE)
            policy = checked["relay_policy"]
            self.assertIn(policy, ("heard", "direct"))
            self.call("listen_plan", 400, **{**plan, "relay": {**ROUTE, "delay": True}})
            opened = self.call("open", session_id="same")
            self.assertEqual(opened["relay"], ROUTE)
            self.assertEqual(opened["relay_policy"], policy)
            self.call("listen_plan", 409, **{**plan, "relay": {**ROUTE, "delay": 1}})
            for source, value in (("B", 100), ("C", 80), ("D", -100), ("R", 127)):
                self.send("same", source, 10, value)
            waiting = self.listen("same", "X", 10, 202)
            self.assertEqual(waiting, {"status": "waiting", "frame": 10, "reason": "missing_relay",
                                       "missing_relay": {"from_seat": "R", "frame": 10}})
            up = self.listen("same", "R", 10)
            self.assertEqual(up["value"], 127)
            first = self.listen("same", "X", 10)
            self.check_overlap(first, up, policy, 100, -100)

        with cli_server(self.database) as self.base:
            self.assertEqual(self.listen("same", "X", 10), first)
            for source, value in (("B", 40), ("C", 180), ("D", -130)):
                self.send("same", source, 11, value)
            up = self.listen("same", "R", 11)
            self.assertEqual(up["value"], 127)
            second = self.listen("same", "X", 11)
            self.check_overlap(second, up, policy, 40, -130)
            closeout = self.call("finish", session_id="same")["closeout_id"]
            report = self.call("report", closeout_id=closeout, seat="X")["seats"]["X"]
            self.assertEqual(report["deliveries"], [first, second])
            self.assertEqual(report["coverage"]["remaining"], [{"first_frame": 12, "last_frame": 12}])
            self.assertEqual(self.listen("same", "X", 11), second)
            print(json.dumps({"policy": policy, "same_frame": report}), flush=True)

    def test_delayed_frame(self):
        with cli_server(self.database) as self.base:
            sources = {**SOURCES, "X": ["B", "D", "C"]}
            self.call("listen_plan", **self.plan("late", sources, relay={**ROUTE, "delay": 1}))
            self.call("open", session_id="late")
            for frame, values in ((10, {"B": 100, "C": 80, "D": -100}),
                                  (11, {"B": -100, "C": None, "D": 0})):
                for source, value in values.items():
                    self.send("late", source, frame, value)
            self.assertEqual(self.listen("late", "X", 11, 202)["reason"], "earlier_frame")
            first = self.listen("late", "X", 10)
            self.assertEqual(first["value"], 80)
            self.assertNotIn("relay", first)
            self.assertEqual(self.listen("late", "X", 11, 202)["missing_relay"],
                             {"from_seat": "R", "frame": 10})
            up = self.listen("late", "R", 10)
            self.assertEqual(self.listen("late", "R", 11)["value"], -100)
            down = self.listen("late", "X", 11)
            self.assertEqual(down["value"], 27)
            self.assertEqual(down["sources"], [
                {"source": "B", "kind": "sample", "value": -100},
                {"source": "D", "kind": "sample", "value": 0},
                {"source": "C", "kind": "silence"},
            ])
            self.assertEqual(down["relay"], {"from_seat": "R", "frame": 10,
                                             "receipt_id": up["receipt_id"], "value": 127, "overlaps": []})
            print(json.dumps({"one_frame_late": down}), flush=True)


def main():
    parser = argparse.ArgumentParser(description="Replay the rehearsal relay examples")
    parser.add_argument("mode", choices=("baseline", "relay"))
    mode = parser.parse_args().mode
    case = BaselineExample if mode == "baseline" else RelayExamples
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(case)
    return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
