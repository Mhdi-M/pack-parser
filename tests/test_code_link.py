"""Read-only code-link and stop-distance tests (no Qt required)."""

import subprocess
import tempfile
import unittest
from pathlib import Path

from packparser.code_link import connect_code
from packparser.stop_distance import stop_target_distance


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )


class CodeLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        _git(cls.root, "init")
        _git(cls.root, "config", "user.email", "test@example.invalid")
        _git(cls.root, "config", "user.name", "Test")
        (cls.root / "aeb.c").write_text(
            "bool aeb_trigger(AebInput *in) {\n"
            "  if (in->ttc_s < 1.2 && in->aeb_enable) return true;\n"
            "  return false;\n"
            "}\n"
            "bool aeb_inhibit(AebInput *in) {\n"
            "  if (in->driver_brake > 0.2) return false;\n"
            "  return true;\n"
            "}\n",
            encoding="utf-8",
        )
        (cls.root / "notes.md").write_text("AEB trigger notes\n", encoding="utf-8")
        _git(cls.root, "add", ".")
        _git(cls.root, "commit", "-m", "initial")
        _git(cls.root, "tag", "v1.0")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_versions_include_working_tree_branch_and_tag(self):
        project = connect_code(self.root)
        self.assertTrue(project.is_git)
        refs = {version.ref for version in project.versions()}
        self.assertIn("", refs)
        self.assertTrue(any(ref for ref in refs if ref))
        self.assertTrue(any(version.kind == "branch" for version in project.versions()))
        commits = [version for version in project.versions() if version.kind == "commit"]
        self.assertTrue(commits)
        self.assertTrue(commits[0].date)
        self.assertIn("initial", commits[0].subject)

    def test_quoted_path_and_remote_url_message(self):
        project = connect_code(f'"{self.root}"')
        self.assertTrue(project.is_git)
        with self.assertRaises(ValueError) as caught:
            connect_code("https://gitlab.example.com/group/repo")
        self.assertIn("GitLab tab", str(caught.exception))

    def test_remote_url_credentials_are_redacted(self):
        _git(
            self.root,
            "remote",
            "add",
            "origin",
            "https://user:secret-token@gitlab.example.invalid/group/repo.git",
        )
        try:
            project = connect_code(self.root)
            self.assertNotIn("secret-token", project.origin_url)
            self.assertNotIn("user:", project.origin_url)
            self.assertIn("gitlab.example.invalid/group/repo.git", project.origin_url)
        finally:
            _git(self.root, "remote", "remove", "origin")

    def test_search_read_and_ref_without_checkout(self):
        project = connect_code(self.root, "HEAD")
        hits = project.search("aeb_trigger")
        self.assertTrue(hits)
        self.assertTrue(any("aeb.c" in hit.path for hit in hits))
        text = project.read_file("aeb.c")
        self.assertIn("aeb_trigger", text)
        with self.assertRaises(ValueError):
            project.read_file("../outside.c")

    def test_evidence_maps_code_to_mf4_signals(self):
        class FakeMF4:
            def signal_names(self):
                return [
                    "sm_req_safety_decision.aeb_trigger_request",
                    "sm_req_safety_decision.aeb_inhibit_driver_brake",
                ]

            def signal(self, name):
                if "inhibit" in name:
                    return ([0.0, 1.0, 2.0], [0.0, 0.0, 0.0])
                return ([0.0, 1.0, 2.0], [0.0, 1.0, 1.0])

        project = connect_code(self.root, "HEAD")
        evidence = project.evidence("AEB", FakeMF4(), 1.0, 1.2)
        self.assertEqual("AEB", evidence["kind"])
        self.assertTrue(evidence["hits"])
        self.assertTrue(evidence["triggers"])
        self.assertTrue(evidence["inhibits"])
        self.assertTrue(evidence["signals"])
        self.assertTrue(evidence["conditions"])
        self.assertTrue(evidence["thresholds"])
        roles = {item.get("role") for item in evidence["conditions"]}
        self.assertIn("trigger", roles)
        self.assertIn("inhibit", roles)
        self.assertTrue(any(item.get("operator") for item in evidence["conditions"]))
        self.assertTrue(any(item.get("path") for item in evidence["thresholds"]))
        self.assertTrue(any(hit.get("context") for hit in evidence["hits"]))
        self.assertIn("sm_req_safety_decision.aeb_trigger_request",
                      evidence["active_triggers"])
        self.assertTrue(evidence["verdict"])
        conclusion = evidence["conclusion"]
        self.assertEqual("triggered", conclusion["status"])
        self.assertIn("AEB triggered", conclusion["headline"])
        self.assertEqual([], conclusion["missing"])
        self.assertTrue(conclusion["conditions_comparable"])
        self.assertEqual("HEAD", evidence["ref"])

    def test_evidence_without_mf4_is_not_reported_as_a_pass(self):
        project = connect_code(self.root, "HEAD")
        evidence = project.evidence("AEB", None)
        self.assertEqual("inconclusive", evidence["conclusion"]["status"])
        self.assertIn("Not enough data to conclude", evidence["conclusion"]["headline"])
        self.assertTrue(
            any("No MF4" in item for item in evidence["conclusion"]["missing"])
        )

    def test_with_ref_reads_another_version_without_checkout(self):
        project = connect_code(self.root, "HEAD")
        older = project.with_ref("v1.0")
        self.assertEqual("v1.0", older.ref)
        self.assertIn("aeb_trigger", older.read_file("aeb.c"))

    def test_unknown_ref_is_rejected(self):
        with self.assertRaises(ValueError):
            connect_code(self.root, "no-such-branch")


class FakeBox:
    def __init__(self, distance_cm: int, lateral_cm: int = 0, length_m: float = 0.5):
        self.object_id = 7
        self.uid = 7
        self.type_id = 2
        self.type_name = "Pedestrian"
        self.label = "Pedestrian #7"
        self.channel = "ped_result"
        self.conf = 0.9
        self.length = length_m
        self.width = 0.5
        self.dist_x = distance_cm / 100.0
        self.dist_y = lateral_cm / 100.0

    @property
    def distance(self):
        return (self.dist_x ** 2 + self.dist_y ** 2) ** 0.5

    def outline(self):
        hx, hy = self.length / 2, self.width / 2
        return [
            (self.dist_x + hx, self.dist_y + hy),
            (self.dist_x + hx, self.dist_y - hy),
            (self.dist_x - hx, self.dist_y - hy),
            (self.dist_x - hx, self.dist_y + hy),
        ]


class FakePack:
    def __init__(self, speeds, distances):
        self.frames = [None] * len(speeds)
        self.times = [i * 0.1 for i in range(len(speeds))]
        self.speeds = speeds
        self.distances = distances

    def frame_times(self):
        return self.times

    def ego_at(self, index):
        return {"speed_kph": self.speeds[index]}

    def objects_at(self, index):
        distance = self.distances[index]
        if distance is None:
            return []
        return [FakeBox(distance)]


class StopDistanceTests(unittest.TestCase):
    def test_stop_distance_in_cm_and_no_contact(self):
        pack = FakePack([40.0, 30.0, 10.0, 0.0, 0.0], [3000, 2000, 900, 300, 300])
        result = stop_target_distance(pack)
        self.assertTrue(result["found"])
        self.assertEqual(3, result["stop_frame"])
        self.assertEqual(300, result["distance_cm"])
        self.assertEqual(275, result["stop_distance_cm"])
        self.assertEqual("Pedestrian #7", result["target"]["label"])
        self.assertFalse(result["likely_impact"])

    def test_contact_is_flagged(self):
        pack = FakePack([40.0, 20.0, 0.0], [2000, 400, 30])
        result = stop_target_distance(pack)
        self.assertTrue(result["found"])
        self.assertTrue(result["likely_impact"])
        self.assertLessEqual(result["distance_cm"], 70)

    def test_no_stop_returns_reason(self):
        pack = FakePack([10.0, 10.0, 10.0], [1000, 1000, 1000])
        result = stop_target_distance(pack)
        self.assertFalse(result["found"])
        self.assertIn("no stop", result["reason"])

    def test_no_target_returns_reason(self):
        pack = FakePack([40.0, 10.0, 0.0], [None, None, None])
        result = stop_target_distance(pack)
        self.assertFalse(result["found"])
        self.assertIn("no forward target", result["reason"])


if __name__ == "__main__":
    unittest.main()
