# These cases deliberately interrupt a command after it changes a profile. One interruption
# comes from the command itself, the other from replacing the saved file. The next command and a
# fresh reload reveal whether a partial change escaped.

"""Exercise recovery through the normal console dispatch and real state file."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scps import console_controller as console
from scps.storage import ProgramStore


class ConsoleRecoveryTests(unittest.TestCase):
    def exercise_failure(self, fail_save):
        original_replace = Path.replace
        failure_pending = False
        observed = []

        # Fail a single commit to verify rollback and a successful subsequent save.
        def replace(path, target):
            nonlocal failure_pending
            # Interrupt exactly one save. Later saves use the normal file operation so the test
            # can verify recovery.
            if failure_pending:
                failure_pending = False
                raise OSError("simulated disk failure")
            return original_replace(path, target)

        def actions(system, user):
            def change():
                nonlocal failure_pending
                user.full_name = "Partial change"
                # Choose where the interruption happens. Both paths have already changed the in-
                # memory name, which makes an incomplete rollback visible.
                if fail_save:
                    failure_pending = True
                else:
                    raise RuntimeError("simulated action failure")

            def inspect():
                observed.append(user.full_name)
                user.full_name = "Recovered member"

            return [("Change", change), ("Inspect and save", inspect)]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(console, "member_actions", actions), patch.object(
                console, "prompt", side_effect=["student", "2", "3", "0", "quit"]
            ), patch.object(console, "read_password", return_value="Campus-demo-2026"), patch.object(
                console, "display"
            ), patch.object(Path, "replace", replace):
                console.run(root)

            self.assertEqual(observed, ["Mariam Hassan"])
            system, _ = ProgramStore(root / "state.json").load()
            student = system.find(system.users, "student", "university_id")
            self.assertEqual(student.full_name, "Recovered member")
            if not fail_save:
                self.assertIn("simulated action failure", (root / "errors.log").read_text())

    def test_action_exception_rolls_back_and_next_command_commits(self):
        self.exercise_failure(False)

    def test_failed_atomic_replace_rolls_back_and_retry_commits(self):
        self.exercise_failure(True)
