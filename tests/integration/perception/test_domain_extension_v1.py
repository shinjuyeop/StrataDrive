from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from prepare_domain_extension_v1 import prepare
from domain_plan_v1 import ASSETS, build
from domain_extension_v1 import build_extension, validate_plan


class DomainExtensionTests(unittest.TestCase):
    def test_append_only_plan_keeps_original_and_disjoint_case_ids(self):
        base = build()
        extra = build_extension()
        self.assertEqual(sum(len(p["cases"]) for p in extra["partitions"].values()), 48)
        original = {c["id"] for p in base["partitions"].values() for c in p["cases"]}
        self.assertTrue(
            original.isdisjoint(
                c["id"] for p in extra["partitions"].values() for c in p["cases"]
            )
        )
        self.assertEqual(base, build())

    def test_extractor_validates_extension_before_using_capture(self):
        plan = build_extension()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            capture = root / "dataset" / "capture.json"
            capture.parent.mkdir()
            for file in (capture, root / "server.json"):
                file.write_text("{}")
            freeze = root / "freeze.json"
            freeze.write_text('{"schema":"invalid"}')
            source = root / "plan.json"
            source.write_text(json.dumps(plan))
            # A valid extension still has to pass the common source freeze.
            with self.assertRaisesRegex(ValueError, "plan not bound"):
                prepare(capture, source, freeze, None, root / "output")
            plan["extension"] = "unknown"
            source.write_text(json.dumps(plan))
            with self.assertRaisesRegex(ValueError, "known extension schema"):
                prepare(capture, source, freeze, None, root / "output")
            self.assertFalse((root / "output").exists())

    def test_extension_rejects_changed_reference(self):
        p = build_extension()
        part = next(iter(p["partitions"].values()))
        part["cases"][1]["camera_pose"]["location"]["x"] += 0.1
        with self.assertRaises(ValueError):
            validate_plan(p)

    def test_extension_rejects_changed_road_pose(self):
        p = build_extension()
        next(iter(p["partitions"].values()))["cases"][0]["actors"][0]["pose"][
            "location"
        ]["z"] += 0.1
        with self.assertRaisesRegex(ValueError, "extension pose/frustum"):
            validate_plan(p)

    def test_each_occlusion_has_one_matching_reference(self):
        for make_plan in (build, build_extension):
            base = make_plan()
            for change in ("duplicate", "weather", "variant_group"):
                with self.subTest(plan=make_plan.__name__, change=change):
                    plan = deepcopy(base)
                    cases = plan["partitions"]["train-14"]["cases"]
                    refs = [c for c in cases if c["stratum"] == "occluded_reference"]
                    if change == "duplicate":
                        # Keep case IDs and total count intact while losing a pair.
                        refs[1].update(deepcopy(refs[0]), id=refs[1]["id"])
                        reason = "one reference per occlusion"
                    else:
                        refs[0][change] = "CloudySunset" if change == "weather" else "other"
                        reason = "occlusion metadata"
                    with self.assertRaisesRegex(ValueError, reason):
                        validate_plan(plan)

    def test_extension_rejects_holdout_leakage_duplicates_and_malformed_references(self):
        base = build_extension()

        mutated = deepcopy(base)
        mutated["quality_holdout_collected"] = True
        with self.assertRaisesRegex(ValueError, "no quality holdout"):
            validate_plan(mutated)

        mutated = deepcopy(base)
        mutated["partitions"]["validation-104"]["cases"][0]["actors"][0][
            "blueprint"
        ] = ASSETS["train"][0][0]
        with self.assertRaisesRegex(ValueError, "split asset"):
            validate_plan(mutated)

        mutated = deepcopy(base)
        mutated["partitions"]["train-14"]["cases"][0]["weather"] = "FoggyNight"
        with self.assertRaisesRegex(ValueError, "weather"):
            validate_plan(mutated)

        mutated = deepcopy(base)
        dup_id = mutated["partitions"]["train-14"]["cases"][0]["id"]
        mutated["partitions"]["train-31"]["cases"][0]["id"] = dup_id
        mutated["partitions"]["train-31"]["cases"][1]["reference_for"] = dup_id
        with self.assertRaisesRegex(ValueError, "duplicate case"):
            validate_plan(mutated)

        mutated = deepcopy(base)
        mutated["partitions"]["train-14"]["cases"][0]["actors"] = []
        with self.assertRaisesRegex(ValueError, "person lateral extension"):
            validate_plan(mutated)

        mutated = deepcopy(base)
        del mutated["partitions"]["train-14"]["cases"][1]["reference_for"]
        with self.assertRaisesRegex(ValueError, "missing occlusion reference"):
            validate_plan(mutated)

        mutated = deepcopy(base)
        mutated["partitions"]["train-14"]["cases"][1]["reference_for"] = "unknown"
        with self.assertRaisesRegex(ValueError, "missing occlusion reference"):
            validate_plan(mutated)
