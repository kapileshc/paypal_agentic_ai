"""Exercise the restart boundary using the public CLI and a temporary database."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ResumeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "requests.sqlite3"

    def cli(self, *args):
        result = subprocess.run(
            [sys.executable, "-m", "paypal_agent.interfaces.cli", "--db", str(self.db), *args],
            cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            check=True, text=True, capture_output=True,
        )
        return json.loads(result.stdout)

    def test_retry_after_invalid_input_and_resume_across_processes(self):
        pending = self.cli("ask", "invoice status")
        request_id = pending["request_id"]
        invalid = self.cli("resume", request_id, "../other")
        self.assertEqual(invalid["status"], "awaiting_input")
        result = self.cli("resume", request_id, "INV-DEMO-001")
        self.assertEqual(result["result"]["status"], "DRAFT")
        self.assertEqual(result["request_id"], request_id)
        saved = self.cli("status", request_id)
        self.assertEqual(saved["status"], "completed")
        repeat = self.cli("resume", request_id, "unknown")
        self.assertEqual(repeat["status"], "completed")
        self.assertNotIn("result", repeat)
        self.assertEqual(saved, self.cli("status", request_id))

    def test_unknown_request(self):
        self.assertEqual(self.cli("resume", "missing", "INV-DEMO-001")["status"], "unknown_request")
