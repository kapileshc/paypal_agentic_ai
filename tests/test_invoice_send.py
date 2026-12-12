import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

from paypal_agent.interfaces.cli import main


class InvoiceSendTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = str(Path(folder.name) / "local.db")

    def cli(self, *args):
        with patch("sys.argv", ["cli", "--db", self.db, *args]), redirect_stdout(io.StringIO()) as out:
            main()
        return json.loads(out.getvalue())

    def propose(self):
        state = self.cli("ask", "send an invoice for $50")
        self.assertEqual(set(state["missing"]), {"currency", "recipient", "item"})
        return self.cli("details", state["request_id"], "--currency", "USD", "--recipient",
                        "buyer@example.test", "--item", "Design review")

    @patch.dict(os.environ, PAYPAL_SANDBOX_ACCESS_TOKEN="test-token")
    @patch("paypal_agent.adapters.invoices.build_opener")
    @patch("paypal_agent.adapters.invoice_send.build_opener")
    def test_approval_create_send_readback(self, post, get):
        proposal = self.propose()
        key = proposal["request_id"]
        edited = self.cli("details", key, "--amount", "55")
        self.cli("confirm", key, proposal["approval"])
        post.assert_not_called()
        create, send = MagicMock(), MagicMock()
        for response, code, body in ((create, 201, b'{"id":"INV-123"}'), (send, 202, b'{}')):
            response.__enter__.return_value.status = code
            response.__enter__.return_value.read.return_value = body
        post.return_value.open.side_effect = [create, send]
        get.return_value.open.return_value.__enter__.return_value.read.return_value = b'{"id":"INV-123","status":"SENT"}'
        result = self.cli("confirm", key, edited["approval"])
        self.assertEqual((result["status"], result["provider_status"]), ("completed", "SENT"))
        first, second = [call.args[0] for call in post.return_value.open.call_args_list]
        self.assertEqual(json.loads(first.data)["items"][0]["unit_amount"]["value"], "55.00")
        self.assertTrue(second.full_url.endswith("/INV-123/send"))
        self.cli("confirm", key, edited["approval"])
        self.assertEqual(post.return_value.open.call_count, 2)

    @patch.dict(os.environ, PAYPAL_SANDBOX_ACCESS_TOKEN="test-token")
    @patch("paypal_agent.adapters.invoice_send.InvoiceWriter.read")
    @patch("paypal_agent.adapters.invoice_send.InvoiceWriter.send", side_effect=TimeoutError)
    @patch("paypal_agent.adapters.invoice_send.InvoiceWriter.create", return_value="INV-123")
    def test_timeout_reconciled_by_read(self, create, send, read):
        proposal = self.propose()
        key = proposal["request_id"]
        self.assertEqual(self.cli("confirm", key, proposal["approval"])["status"], "reconciling")
        read.return_value = {"id": "INV-123", "status": "DRAFT"}
        self.assertEqual(self.cli("verify", key)["status"], "reconciling")
        read.return_value["status"] = "SENT"
        self.assertEqual(self.cli("verify", key)["status"], "completed")
        create.assert_called_once()
        send.assert_called_once()
