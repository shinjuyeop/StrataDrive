"""Check the live requirements index, not historical snapshots or acceptance."""
import csv
from functools import lru_cache
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[3]
PLAN = ROOT / "docs/test-plan"


@lru_cache(maxsize=None)
def source(path):
    return path.read_text()


class TraceabilityTests(unittest.TestCase):
    def test_live_component_links(self):
        spec = (ROOT / "docs/requirements/system-requirements.md").read_text()
        declared = set(re.findall(r"^(?:\| |\*\*)((?:SYS|M14)-[A-Z]+-\d{3})(?: \||\*\*)", spec, re.M))
        matrix = (PLAN / "requirements-traceability.md").read_text()
        self.assertEqual({i for i in declared if i.startswith("SYS-")},
                         set(re.findall(r"^\| (SYS-[A-Z]+-\d{3}) \|", matrix, re.M)))
        seen, covered, stages = set(), set(), set()
        with (PLAN / "component-traceability.csv").open(newline="") as stream:
            for row in csv.DictReader(stream):
                ident = row["id"]
                with self.subTest(component=ident):
                    self.assertNotIn(None, row)
                    self.assertTrue(all(v and v.strip() for v in row.values()))
                    self.assertNotIn(ident, seen)
                    seen.add(ident)
                    stage = re.match(r"C-M(\d+)", ident)
                    self.assertIsNotNone(stage)
                    stages.add(int(stage[1]))
                    covered.update(row["requirements"].split(";"))
                    for entry in row["implementation"].split(";"):
                        name, _, symbol = entry.partition("#")
                        path = ROOT / name
                        self.assertTrue(path.is_file(), name)
                        if symbol:
                            # Inline C++ members and Python methods have separate
                            # class and method declarations. This is a lexical check.
                            code = source(path)
                            if symbol not in code:
                                for token in re.split(r"::|\.", symbol):
                                    self.assertRegex(code, rf"\b{re.escape(token)}\b", entry)
                    results = []
                    for evidence in row["evidence"].split(";"):
                        base = ROOT if evidence.startswith(("docs/", "deploy/")) else PLAN / "evidence"
                        path = base / evidence
                        self.assertTrue(path.is_file(), evidence)
                        results.append(path)
                    if stage[1] == "14":
                        for run in row["test"].split(";"):
                            self.assertTrue(any(f'"{run}"' in source(p) for p in results), run)
        self.assertEqual(covered, declared)
        self.assertFalse(set(range(1, 15)) - stages)
