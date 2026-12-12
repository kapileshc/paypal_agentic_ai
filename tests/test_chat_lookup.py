import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from paypal_agent.interfaces.chat import turn
from paypal_agent.adapters.invoice_contracts import SEARCH_NAME
from paypal_agent.discovery.tool_index import ToolIndex


class ChatLookupTests(unittest.TestCase):
    def test_natural_language_lookup_uses_retrieved_tool_and_selected_provider(self):
        question = "hey i want to get the invoice of 20 $ USD"
        model = Mock(embedding_model="unit-test", dimensions=2)
        model.embed.side_effect = lambda texts: [[1., 0.] if "20" in t or SEARCH_NAME in t else [0., 1.] for t in texts]
        model.decide.side_effect = [{"tool": SEARCH_NAME, "amount": "20", "currency": "USD"}, {"next_subgoal": None}]
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE requests (id TEXT PRIMARY KEY, summary TEXT)")
            with patch("paypal_agent.orchestration.model_workflow.Models", return_value=model), patch(
                "paypal_agent.orchestration.model_workflow.ToolIndex", side_effect=lambda *args: ToolIndex(*args, directory=folder)
            ), patch("paypal_agent.interfaces.chat.sandbox_token", return_value="dummy"), patch(
                "paypal_agent.adapters.invoices.Sandbox.search_amount", return_value={"items": [], "page": 1}
            ) as search:
                reply = turn(db, {"question": question, "mode": "sandbox"})
        search.assert_called_once_with("20.00", "USD")
        self.assertEqual(reply["source"], "PayPal sandbox")
        self.assertEqual(reply["planner"], "Groq")
        self.assertIn("No invoices matched 20.00 USD", reply["message"])
