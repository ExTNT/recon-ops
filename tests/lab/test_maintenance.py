"""Exercise the guest transaction preflight with a real lock in a private directory."""
import fcntl
from pathlib import Path
import subprocess
import tempfile
import unittest


class MaintenanceWaitTest(unittest.TestCase):
    def setUp(self):
        guest = Path(__file__).with_name("guest.sh").read_text()
        start = guest.index("change_when_free() (")
        end = guest.index("\n)", start) + 2
        self.script = "set -euo pipefail\n" + guest[start:end].replace("/run/", "./")
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def invoke(self, action):
        result = subprocess.run(["bash", "-c", self.script + "\n" + action],
                                cwd=self.folder.name, capture_output=True, text=True, timeout=6)
        self.assertFalse(list(Path(self.folder.name).glob("recon-lab-lock.*")))
        return result

    def test_busy_lock_cannot_enter_the_operation(self):
        # Shorten only the wait in this copy. The holder stays alive throughout.
        self.script = self.script.replace("SECONDS + 1200", "SECONDS + 1").replace("-w 420 ", "-w 1 ")
        with open(Path(self.folder.name) / "recon-ops.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            result = self.invoke("change_when_free touch entered")
            self.assertFalse((Path(self.folder.name) / "entered").exists())
            self.assertEqual(result.returncode, 3, result)
            self.assertIn("maintenance lock", result.stderr)

    def test_only_an_exact_preflight_refusal_can_retry(self):
        for code, message in [(3, "unfinished replacement"), (1, "another operation in progress"),
                              (3, "another operation in progress after change")]:
            with self.subTest(code=code, message=message):
                result = self.invoke(f"""change_when_free bash -c 'echo called >&2
                    echo BLOCKED {message} >&2
                    exit {code}'""")
                self.assertEqual(result.returncode, code)
                self.assertEqual(result.stderr.count("called"), 1)
                self.assertNotIn("Waiting", result.stdout)

    def test_repeated_preflight_contention_is_bounded(self):
        result = self.invoke("""change_when_free bash -c '
            echo BLOCKED another operation in progress >&2
            exit 3'""")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stderr.count("BLOCKED another operation in progress"), 5)

    def test_change_can_still_run_after_contention(self):
        result = self.invoke("""change_when_free bash -c '
            if ! test -e refused; then
                touch refused
                echo BLOCKED another operation in progress >&2
                exit 3
            fi
            echo committed'""")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout.count("committed"), 1)
