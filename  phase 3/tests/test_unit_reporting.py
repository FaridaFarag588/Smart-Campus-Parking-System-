"""Verify that the grading report faithfully records failing and skipped checks."""

import fnmatch
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET

from run_automated_tests import TEST_GROUPS, test_cases, write_junit_report


class JUnitReportUnitTests(unittest.TestCase):
    def export(self, case_class):
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(case_class)
        cases = list(test_cases(suite))
        result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "junit.xml"
            write_junit_report(path, cases, result, 0.125, "unit")
            return ET.parse(path).getroot(), result

    def test_pass_failure_error_and_skip_are_distinct_in_xml(self):
        class Examples(unittest.TestCase):
            def test_success(self):
                self.assertEqual(2, 1 + 1)

            def test_failure(self):
                self.fail("Deliberate report fixture")

            def test_error(self):
                raise RuntimeError("Deliberate report fixture")

            @unittest.skip("Deliberate skip fixture")
            def test_skip(self):
                pass

        report, result = self.export(Examples)
        self.assertFalse(result.wasSuccessful())
        self.assertEqual(("4", "1", "1", "1"),
                         tuple(report.get(key) for key in ("tests", "failures", "errors", "skipped")))
        self.assertEqual(1, len(report.findall("testcase/failure")))
        self.assertEqual(1, len(report.findall("testcase/error")))
        self.assertEqual(1, len(report.findall("testcase/skipped")))

    def test_failed_parameterized_rows_are_reported_without_a_false_parent_pass(self):
        class Examples(unittest.TestCase):
            def test_rows(self):
                for value in (1, 2):
                    with self.subTest(value=value):
                        self.assertEqual(0, value)

        report, result = self.export(Examples)
        self.assertFalse(result.wasSuccessful())
        self.assertEqual("2", report.get("tests"))
        self.assertEqual("2", report.get("failures"))
        self.assertTrue(all(node.find("failure") is not None for node in report.findall("testcase")))

    def test_unexpected_success_is_exported_as_failure(self):
        class Examples(unittest.TestCase):
            @unittest.expectedFailure
            def test_unexpected_success(self):
                self.assertTrue(True)

        report, result = self.export(Examples)
        self.assertFalse(result.wasSuccessful())
        self.assertEqual("1", report.get("failures"))
        self.assertIsNotNone(report.find("testcase/failure"))

    def test_every_test_module_belongs_to_exactly_one_level(self):
        test_directory = Path(__file__).resolve().parent
        for path in test_directory.glob("test*.py"):
            groups = [group for group, patterns in TEST_GROUPS.items() if group != "all"
                      and any(fnmatch.fnmatch(path.name, pattern) for pattern in patterns)]
            with self.subTest(module=path.name):
                self.assertEqual(1, len(groups))
