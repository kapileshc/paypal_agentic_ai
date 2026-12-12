import json
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

from paypal_agent.adapters.invoices import Fixtures, Sandbox
from paypal_agent.adapters.invoice_contracts import READ_SCOPE
from paypal_agent.orchestration.workflow import run


class WorkflowTests(unittest.TestCase):
    operations = json.loads((Path(__file__).resolve().parents[1] / "catalog/paypal_tools.json").read_bytes())["operations"]

    def ask(self, query, scopes=(READ_SCOPE,)):
        return run(query, self.operations, frozenset(scopes), Fixtures())

    def test_read_workflows(self):
        self.assertEqual(self.ask("list my invoices")["result"]["items"], [Fixtures.invoice])
        self.assertEqual(self.ask("invoice status INV-DEMO-001")["result"], Fixtures.invoice)
        self.assertEqual(self.ask("invoice status")["status"], "awaiting_input")
        self.assertEqual(self.ask("invoice status unknown")["status"], "failed")

    def test_access_and_unsupported_actions(self):
        self.assertEqual(self.ask("list invoices", ())["status"], "denied")
        self.assertEqual(self.ask("cancel invoice INV-DEMO-001")["status"], "unsupported")
        self.assertEqual(run("list invoices", [], frozenset({READ_SCOPE}), Fixtures())["status"], "unsupported")

    @patch("paypal_agent.adapters.invoices.build_opener")
    def test_sandbox_request(self, builder):
        response = MagicMock()
        response.read.return_value = b'{"id":"INV-123","status":"PAID","customer":"example"}'
        builder.return_value.open.return_value.__enter__.return_value = response
        self.assertEqual(Sandbox("test").read("INV-123"), {"id": "INV-123", "status": "PAID"})
        request = builder.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api-m.sandbox.paypal.com/v2/invoicing/invoices/INV-123")
        with self.assertRaises(ValueError):
            Sandbox("test").read("../other")
        self.assertEqual(builder.call_count, 1)
