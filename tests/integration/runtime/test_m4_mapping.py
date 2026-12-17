"""The two M4 exporters share test suites, but publish different component sets."""
import csv
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from check_m4_async import PROFILES, ROOT, component_results


def archived_cases(stage):
    file = ROOT / "docs/test-plan/evidence" / stage / "component_results.csv"
    with file.open(newline="") as stream:
        return [(row["id"], row["test"]) for row in csv.DictReader(stream)]


class MappingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.raw = Path(tmp.name)
        self.cases = archived_cases("m4_faults")
        for profile in PROFILES:
            (self.raw / profile).mkdir()
            self.write_suite(profile, self.cases)

    def write_suite(self, profile, cases, extra=None):
        suite = ET.Element("testsuite")
        for _, name in cases:
            ET.SubElement(suite, "testcase", name=name)
        if extra:
            ET.SubElement(ET.SubElement(suite, "testcase", name="Other.Unrelated"), extra)
        ET.ElementTree(suite).write(self.raw / profile / "unit.xml")

    def test_export_sets_match_archived_ids_and_tests(self):
        for stage in ("m4_async", "m4_faults"):
            faults = stage == "m4_faults"
            rows, counts = component_results(self.raw, include_faults=faults)
            self.assertEqual([(r["id"], r["test"]) for r in rows], archived_cases(stage))
            self.assertEqual(counts, dict.fromkeys(PROFILES, len(self.cases)))
            for row in rows:
                for profile in PROFILES:
                    self.assertEqual(row.get(profile), "PASS" if faults else None)

    def test_missing_fault_test_fails_only_the_fault_export(self):
        self.write_suite("sanitized", self.cases[:-1])
        component_results(self.raw)
        with self.assertRaisesRegex(ValueError, "missing successful test: sanitized"):
            component_results(self.raw, include_faults=True)

    def test_duplicate_name_cannot_hide_failure(self):
        path = self.raw / "normal/unit.xml"
        suite = ET.parse(path)
        first = suite.find("testcase")
        ET.SubElement(first, "failure")
        ET.SubElement(suite.getroot(), "testcase", name=first.attrib["name"])
        suite.write(path)
        with self.assertRaisesRegex(ValueError, "duplicate test"):
            component_results(self.raw)

    def test_unrelated_failure_or_skip_still_blocks_both_exports(self):
        for result in ("failure", "skipped", "error"):
            self.write_suite("normal", self.cases, result)
            for faults in (True, False):
                with self.assertRaisesRegex(ValueError, "failed/unexecuted"):
                    component_results(self.raw, include_faults=faults)

    def test_notrun_status_attribute_blocks_both_exports(self):
        path = self.raw / "normal/unit.xml"
        suite = ET.parse(path)
        ET.SubElement(suite.getroot(), "testcase", name="Other.Disabled", status="notrun")
        suite.write(path)
        for faults in (True, False):
            with self.assertRaisesRegex(ValueError, "failed/unexecuted"):
                component_results(self.raw, include_faults=faults)
