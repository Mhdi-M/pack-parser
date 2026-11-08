import json
import tempfile
import unittest
from pathlib import Path

from packparser.ui.agent import (
    AgentContext,
    as_dict,
    compare,
    default_user_name,
    field_at,
    match_where,
)


class FakeBox:
    def __init__(self, object_id: int, distance: float, type_name: str = "VehicleFull"):
        self.object_id = object_id
        self.distance = distance
        self.type_name = type_name
        self.label = f"{type_name} #{object_id}"


class FakePack:
    """Just enough of Pack for the agent condition helpers."""

    def __init__(self):
        self.frames = [None] * 5
        self.path = Path("fake.pack")
        self.times = [0.0, 0.1, 0.2, 0.3, 0.4]
        self.speeds = [0.0, 10.0, 20.0, 15.0, 5.0]
        self.distances = [30.0, 12.0, 4.5, 2.0, 9.0]
        self.aeb = [False, False, True, True, False]
        self.channel = [1.0, 2.0, 3.0, 4.0, 5.0]

    def frame_times(self):
        return self.times

    def ego_at(self, index):
        return {"speed_kph": self.speeds[index], "speed_mps": self.speeds[index] / 3.6}

    def objects_at(self, index):
        return [
            FakeBox(7, self.distances[index]),
            FakeBox(9, self.distances[index] + 5.0, "VehicleRear"),
        ]

    def events_at(self, index):
        return {"AEB": self.aeb[index], "FCW": False, "LDW": False}

    def decode_channel(self, index, name):
        if name != "odometry":
            return None
        return {"speed": self.channel[index]}


class ConditionTests(unittest.TestCase):
    def setUp(self):
        self.pack = FakePack()

    def test_compare(self):
        self.assertTrue(compare(3.0, ">=", 3.0))
        self.assertFalse(compare(3.0, ">", 3.0))
        self.assertTrue(compare(3.0, "==", 3.0))
        self.assertTrue(compare(3.0, "!=", 4.0))
        self.assertTrue(compare(2.0, "<=", 3.0))

    def test_field_at(self):
        message = {"a": {"b": [{"c": 7}]}}
        self.assertEqual(field_at(message, "a.b.0.c"), 7)
        self.assertIsNone(field_at(message, "a.b.1.c"))
        self.assertIsNone(field_at(message, "x.y"))

    def test_as_dict(self):
        self.assertEqual(as_dict('{"speed_kph": 20}'), {"speed_kph": 20})
        self.assertEqual(as_dict({"a": 1}), {"a": 1})
        self.assertEqual(as_dict("nope"), {})
        self.assertEqual(as_dict(None), {})

    def test_speed_condition(self):
        matched, measured = match_where(self.pack, 2, {"speed_kph": 20})
        self.assertTrue(matched)
        self.assertAlmostEqual(measured["speed_kph"], 20.0)
        self.assertFalse(match_where(self.pack, 1, {"speed_kph": 20})[0])

    def test_speed_range(self):
        hits = [i for i in range(5) if match_where(self.pack, i, {"speed_kph_min": 15})[0]]
        self.assertEqual(hits, [2, 3])
        hits = [i for i in range(5) if match_where(self.pack, i, {"speed_kph_max": 5})[0]]
        self.assertEqual(hits, [0, 4])

    def test_distance_condition(self):
        matched, measured = match_where(self.pack, 2, {"distance_m": 4.5}, tolerance=0.2)
        self.assertTrue(matched)
        self.assertAlmostEqual(measured["distance_m"], 4.5)
        self.assertFalse(match_where(self.pack, 2, {"distance_m": 3}, tolerance=0.5)[0])
        self.assertTrue(match_where(self.pack, 3, {"distance_m_max": 3})[0])

    def test_distance_filters(self):
        hits = [
            i for i in range(5)
            if match_where(self.pack, i, {"object_id": 7, "distance_m_max": 5})[0]
        ]
        self.assertEqual(hits, [2, 3])
        hits = [
            i for i in range(5)
            if match_where(self.pack, i, {"class": "VehicleRear", "distance_m_max": 10})[0]
        ]
        self.assertEqual(hits, [2, 3])

    def test_event_flags(self):
        hits = [i for i in range(5) if match_where(self.pack, i, {"aeb": True})[0]]
        self.assertEqual(hits, [2, 3])
        self.assertFalse(match_where(self.pack, 0, {"aeb": True})[0])

    def test_channel_condition(self):
        where = {"channel": "odometry", "field": "speed", "op": ">=", "value": 3}
        hits = [i for i in range(5) if match_where(self.pack, i, where)[0]]
        self.assertEqual(hits, [2, 3, 4])


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.context = AgentContext()
        self.context.pack = FakePack()
        self.shown = []
        self.context.on_show_frame = self.shown.append

    def test_goto_index_and_time(self):
        result = json.loads(self.context.execute("goto_frame", {"index": 3}))
        self.assertEqual(result["shown"], 3)
        result = json.loads(self.context.execute("goto_frame", {"time_s": 0.21}))
        self.assertEqual(result["shown"], 2)

    def test_goto_event(self):
        result = json.loads(self.context.execute("goto_frame", {"event": "AEB"}))
        self.assertEqual(result["shown"], 2)
        self.assertEqual(result["event_total"], 2)
        self.assertEqual(result["source"], "pack")

    def test_mf4_event_windows_are_used_when_loaded(self):
        self.context.mf4 = object()
        self.context.on_event_frames = lambda kind: [4] if kind == "AEB" else []
        result = json.loads(self.context.execute("goto_frame", {"event": "AEB"}))
        self.assertEqual(result["shown"], 4)
        self.assertEqual(result["source"], "mf4")
        self.assertEqual(result["event_total"], 1)
        result = json.loads(self.context.execute("find_frames", {"event": "AEB"}))
        self.assertEqual([f["frame"] for f in result["frames"]], [4])
        self.assertEqual(result["source"], "mf4")

    def test_event_without_mf4_window_falls_back_to_pack_flags(self):
        self.context.mf4 = object()
        self.context.on_event_frames = lambda kind: []
        result = json.loads(self.context.execute("goto_frame", {"event": "AEB"}))
        self.assertEqual(result["shown"], 2)
        self.assertEqual(result["source"], "pack")
        self.assertEqual(
            self.context.execute("goto_frame", {"event": "LDW"}),
            "no LDW event in this pack",
        )

    def test_goto_condition(self):
        result = json.loads(self.context.execute("goto_frame", {"where": {"speed_kph": 20}}))
        self.assertEqual(result["shown"], 2)
        self.assertEqual(self.shown[-1], 2)

    def test_goto_nearest_when_no_exact_match(self):
        result = json.loads(
            self.context.execute("goto_frame", {"where": {"distance_m": 3}})
        )
        self.assertEqual(result["shown"], 3)
        self.assertTrue(result["nearest"])
        self.assertAlmostEqual(result["distance_m"], 2.0)

    def test_find_frames(self):
        result = json.loads(self.context.execute("find_frames", {"event": "AEB"}))
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["total"], 2)
        self.assertFalse(result["truncated"])
        self.assertEqual(result["source"], "pack")
        self.assertEqual([f["frame"] for f in result["frames"]], [2, 3])
        result = json.loads(
            self.context.execute("find_frames", {"where": {"speed_kph_min": 15}})
        )
        self.assertEqual([f["frame"] for f in result["frames"]], [2, 3])

    def test_pack_stats(self):
        result = json.loads(self.context.execute("pack_stats", {"metric": "speed_kph"}))
        self.assertEqual(result["count"], 5)
        self.assertEqual(result["max"], 20.0)
        self.assertEqual(result["max_frame"], 2)
        self.assertEqual(result["min"], 0.0)
        result = json.loads(
            self.context.execute(
                "pack_stats", {"metric": "distance_m", "start": 2, "end": 3}
            )
        )
        self.assertAlmostEqual(result["min"], 2.0)
        self.assertEqual(result["min_frame"], 3)

    def test_app_action_and_open_path(self):
        seen = []
        self.context.on_action = lambda action, value: seen.append((action, value)) or "ok"
        self.context.on_open_path = lambda path: f"opened {path}"
        self.assertEqual(self.context.execute("app_action", {"action": "bev"}), "ok")
        self.assertEqual(seen, [("bev", None)])
        self.assertEqual(
            self.context.execute("open_path", {"path": "x.pack"}), "opened x.pack"
        )

    def test_save_text(self):
        folder = Path(tempfile.mkdtemp())
        path = folder / "nested" / "report.md"
        result = json.loads(
            self.context.execute("save_text", {"path": str(path), "text": "# hi\n"})
        )
        self.assertEqual(result["path"], str(path))
        self.assertEqual(path.read_text(encoding="utf-8"), "# hi\n")

    def test_unknown_tool(self):
        self.assertTrue(self.context.execute("nope", {}).startswith("error"))


class IdentityTests(unittest.TestCase):
    def test_default_user_name_from_env(self):
        import os

        original = {k: os.environ.get(k) for k in ("PACKPARSER_USER", "USERNAME", "USER")}
        try:
            for key in original:
                os.environ.pop(key, None)
            os.environ["PACKPARSER_USER"] = "mehdi"
            self.assertEqual(default_user_name(), "Mehdi")
            os.environ["PACKPARSER_USER"] = "Mehdi.Moosaviun"
            self.assertEqual(default_user_name(), "Mehdi.Moosaviun")
        finally:
            for key, value in original.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


if __name__ == "__main__":
    unittest.main()
