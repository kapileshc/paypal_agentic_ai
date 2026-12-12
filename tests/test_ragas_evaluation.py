import unittest
from importlib.util import find_spec

from paypal_agent.adapters.invoice_contracts import BASE_NAME


@unittest.skipUnless(find_spec("ragas"), "Requires the ragas extra")
class LocalRagasTests(unittest.IsolatedAsyncioTestCase):
    async def test_wrong_argument_and_unexpected_dispatch(self):
        from paypal_agent.evaluations.ragas_evaluation import score
        first = {"kind": "operation", "question": "Check invoice A",
                 "expected_tool": BASE_NAME + "_invoice_id", "expected_calls": ["A"],
                 "observed_calls": ["B"], "expected_status": "completed",
                 "result": {"status": "completed"}}
        second = {**first, "question": "Remove invoice B", "expected_tool": None,
                  "expected_calls": [], "expected_status": "unsupported"}
        report = await score([first, second])
        self.assertEqual(report["mean_tool_call_f1"], 0)
        self.assertEqual(report["correct_no_call_cases"], 0)
        self.assertFalse(report["cases"][1]["status_correct"])
