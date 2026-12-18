# Start here to understand automated testing. Python finds the test cases in tests/, runs them,
# then writes a readable transcript and a machine-readable summary in reports/. A failed check
# makes the command exit with a failure code.

"""Run all checks and write a verification report beside the source code."""

from pathlib import Path
from datetime import datetime, timezone
import argparse
import fnmatch
from functools import partial
import io
import hashlib
import json
import sys
import unittest
import time
import textwrap
import xml.etree.ElementTree as ET
from setup_program import ensure_dependencies


TEST_GROUPS = {
    "unit": ("test_unit_*.py",),
    "integration": ("test_diagram_contracts_and_storage.py", "test_parking_policy_rules.py",
                    "test_parking_workflows.py", "test_term_license_visitor_rules.py",
                    "test_uml_method_execution.py"),
    "system": ("test_console_recovery.py", "test_documentation_workflows.py"),
    "acceptance": ("test_acceptance_plans.py",),
    "all": ("test*.py",),
}

# Examples: python run_automated_tests.py --group unit
#           python run_automated_tests.py --group acceptance
# With no arguments every level runs as the regression suite.


GROUP_CODES = {"unit": "U", "integration": "I", "system": "S", "acceptance": "AT"}


def test_group(test):
    module = test.__class__.__module__.rsplit(".", 1)[-1] + ".py"
    return next((group for group, patterns in TEST_GROUPS.items()
                 if group != "all" and any(fnmatch.fnmatch(module, pattern) for pattern in patterns)),
                "integration")


class LiveReportStream:
    """Display progress immediately while retaining the same text for the result file."""

    def __init__(self, capture, console):
        self.capture = capture
        self.console = console

    def write(self, value):
        self.capture.write(value)
        self.console.write(value)

    def flush(self):
        self.capture.flush()
        self.console.flush()


class CompactTestResult(unittest.TextTestResult):
    def __init__(self, stream, descriptions, verbosity, labels, counts):
        super().__init__(stream, descriptions, verbosity)
        self.labels = labels
        self.counts = counts
        self.previous_group = None

    def startTest(self, test):
        group = self.labels[test.id()][3]
        if group != self.previous_group:
            self.stream.writeln("\n" + "-" * 78)
            self.stream.writeln(f"  {group.upper()} | {self.counts[group]} tests")
            self.stream.writeln("-" * 78)
            self.previous_group = group
        super().startTest(test)

    def getDescription(self, test):
        label = self.labels.get(test.id())
        if label is None:
            return str(test)
        index, code, title, _ = label
        short_title = textwrap.shorten(title, width=49, placeholder="...")
        return f"[{index:03d}/{len(self.labels):03d}] {code:<5} {short_title:<49}"


def test_cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from test_cases(test)
        else:
            yield test


def write_junit_report(path, cases, result, elapsed, group):
    """Export unittest results in the JUnit XML format used by test viewers."""
    suite = ET.Element("testsuite", name="SCPS " + group, tests=str(result.testsRun),
                       failures=str(len(result.failures) + len(result.unexpectedSuccesses)),
                       errors=str(len(result.errors)),
                       skipped=str(len(result.skipped) + len(result.expectedFailures)),
                       time=f"{elapsed:.6f}")
    nodes = {}
    for test in cases:
        classname, _, name = test.id().rpartition(".")
        nodes[test.id()] = ET.SubElement(suite, "testcase", classname=classname, name=name)
    # A failed subTest has its own result ID. Give it a separate case so its
    # parameter values and traceback remain visible in JUnit-compatible viewers.
    for kind, failures in (("failure", result.failures), ("error", result.errors)):
        for test, traceback in failures:
            parent = getattr(test, "test_case", None)
            if parent is not None and parent.id() in nodes:
                suite.remove(nodes.pop(parent.id()))
            node = nodes.get(test.id())
            if node is None:
                classname, _, name = test.id().rpartition(".")
                node = ET.SubElement(suite, "testcase", classname=classname, name=name)
                nodes[test.id()] = node
            ET.SubElement(node, kind).text = traceback
    for test, reason in result.skipped:
        node = nodes.get(test.id())
        if node is None:
            parent = getattr(test, "test_case", None)
            if parent is not None and parent.id() in nodes:
                suite.remove(nodes.pop(parent.id()))
            classname, _, name = test.id().rpartition(".")
            node = ET.SubElement(suite, "testcase", classname=classname, name=name)
            nodes[test.id()] = node
        ET.SubElement(node, "skipped", message=reason)
    for test, traceback in result.expectedFailures:
        ET.SubElement(nodes[test.id()], "skipped", message="Expected failure").text = traceback
    for test in result.unexpectedSuccesses:
        ET.SubElement(nodes[test.id()], "failure", message="Unexpected success")
    # Count exported cases, including individually reported failed subtests.
    suite.set("tests", str(len(nodes)))
    ET.indent(suite)
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", choices=TEST_GROUPS, default="all",
                        help="Run a testing level, or all levels for regression testing.")
    args = parser.parse_args()
    print("\n" + "=" * 78, flush=True)
    print("  SMART CAMPUS PARKING | AUTOMATED TESTING", flush=True)
    print("=" * 78, flush=True)
    print("Preparing tests. Please keep this window open.", flush=True)
    ensure_dependencies()
    root = Path(__file__).resolve().parent
    report_dir = root / "reports"
    report_dir.mkdir(exist_ok=True)
    # Discover every test module so new acceptance cases run automatically.
    loader = unittest.TestLoader()
    suite = unittest.TestSuite(loader.discover(str(root / "tests"), pattern=pattern)
                               for pattern in TEST_GROUPS[args.group])
    cases = list(test_cases(suite))
    if not cases:
        parser.error("No tests were discovered. Check the test module and method names.")
    groups = list(GROUP_CODES)
    cases.sort(key=lambda test: (groups.index(test_group(test)), test.id()))
    suite = unittest.TestSuite(cases)
    counts = {group: 0 for group in groups}
    labels = {}
    for index, test in enumerate(cases, 1):
        group = test_group(test)
        counts[group] += 1
        code = f"{GROUP_CODES[group]}-{counts[group]:02d}"
        title = getattr(test, "_testMethodName", test.id()).removeprefix("test_")
        if group == "acceptance" and title.startswith("AT_"):
            parts = title.split("_", 2)
            code = "AT-" + parts[1]
            title = parts[2]
        labels[test.id()] = (index, code, title.replace("_", " ").capitalize(), group)
    print(f"Tests to run      {len(cases)}", flush=True)
    print("U = Unit | I = Integration | S = System | AT = Acceptance", flush=True)
    print("ok = passed | FAIL = failed check | ERROR = execution error", flush=True)
    print("A running test appears immediately. Its result follows when it finishes.", flush=True)
    output = io.StringIO()
    stream = LiveReportStream(output, sys.stdout)
    started = time.perf_counter()
    result = unittest.TextTestRunner(
        stream=stream, verbosity=2, buffer=True,
        resultclass=partial(CompactTestResult, labels=labels, counts=counts),
    ).run(suite)
    elapsed = time.perf_counter() - started
    report = output.getvalue()
    suffix = "" if args.group == "all" else "-" + args.group
    (report_dir / ("tests" + suffix + ".txt")).write_text(report, encoding="utf-8")
    write_junit_report(report_dir / ("junit" + suffix + ".xml"), cases, result, elapsed, args.group)
    summary = {
        "python": sys.version.split()[0],
        "group": args.group,
        "duration_seconds": elapsed,
        "tested_at": datetime.now(timezone.utc).isoformat(),
        "tests": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "successful": result.wasSuccessful(),
    }
    # Record the exact source versions associated with this result.
    source_paths = [
        p
        for p in root.rglob("*.py")
        if ".packages" not in p.parts and "__pycache__" not in p.parts
    ]
    summary["source_sha256"] = {
        str(p.relative_to(root)).replace(chr(92), "/"): hashlib.sha256(
            p.read_bytes()
        ).hexdigest()
        for p in sorted(source_paths)
    }
    summary["policies_sha256"] = hashlib.sha256(
        (root / "policies.json").read_bytes() if (root / "policies.json").exists() else (root / "scps" / "policy.py").read_bytes()
    ).hexdigest()
    path = report_dir / ("verification-python-" + summary["python"] + suffix + ".json")
    path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    result_dir = root / "output"
    result_dir.mkdir(exist_ok=True)
    result_path = result_dir / ("automated_testing_result" + suffix + ".txt")
    status = "PASS" if result.wasSuccessful() else "FAIL"
    result_text = "\n".join([
        "=" * 78,
        "Smart Campus Parking Automated Testing Result",
        "=" * 78,
        "Status: " + status,
        "Tested at: " + summary["tested_at"],
        "Group: " + args.group,
        "Python: " + summary["python"],
        f"Tests run: {result.testsRun}",
        f"Failures: {len(result.failures)}",
        f"Errors: {len(result.errors)}",
        f"Skipped: {len(result.skipped)}",
        f"Unexpected successes: {len(result.unexpectedSuccesses)}",
        f"Duration: {elapsed:.3f} seconds",
        "",
        "Detailed results",
        report,
        "=" * 78,
        "Full test references",
        "=" * 78,
        *[f"{labels[test.id()][1]} | {test.id()}" for test in cases],
    ])
    result_path.write_text(result_text, encoding="utf-8")
    print("\n" + "=" * 78)
    print("  RESULT SUMMARY")
    print("=" * 78)
    print(f"  Result       {status}")
    print(f"  Tests run    {result.testsRun}")
    print(f"  Failures     {len(result.failures)}")
    print(f"  Errors       {len(result.errors)}")
    print(f"  Skipped      {len(result.skipped)}")
    print(f"  Time         {elapsed:.2f} seconds")
    print("-" * 78)
    print("  Result file saved to:")
    print("  " + str(result_path.resolve()))
    print("=" * 78, flush=True)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
