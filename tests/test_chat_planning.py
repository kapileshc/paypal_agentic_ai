"""Chat extension discovery, validation, history, clarification and proposal handoff."""
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import Mock, patch

from paypal_agent.interfaces.chat import turn
from paypal_agent.orchestration.chat_capabilities import chat_capabilities
from paypal_agent.orchestration.model_workflow import Capability
from paypal_agent.catalog.registry import Tool
from paypal_agent.discovery.tool_index import ToolIndex


class ChatPlanningTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE requests (id TEXT PRIMARY KEY, summary TEXT NOT NULL)")
        directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.model = Mock(embedding_model="test", dimensions=2)
        self.target = None
        self.model.embed.side_effect = lambda texts: [
            [1., 0.] if self.target in text or len(texts) == 1 else [0., 1.] for text in texts]
        self.stack.enter_context(patch("paypal_agent.orchestration.model_workflow.Models", return_value=self.model))
        self.stack.enter_context(patch("paypal_agent.orchestration.model_workflow.ToolIndex",
                                      side_effect=lambda *args: ToolIndex(*args, directory=directory)))
        self.stack.enter_context(patch("paypal_agent.interfaces.chat.sandbox_token", side_effect=AssertionError("unexpected OAuth")))

    def ask(self, question, target, arguments, previous=None):
        self.target = target or "?"
        self.model.decide.return_value = {"tool": target, "arguments": arguments}
        if target is None:
            self.model.decide.return_value["clarification"] = "Do you want to look up an invoice or prepare one?"
        with self.db:
            return turn(self.db, {"question": question, "requestId": previous, "mode": "sandbox"})

    def test_clarification_to_preparation_and_history(self):
        ambiguous = self.ask("Help me with billing", None, {})
        prepared = self.ask("Please bill my client 45 USD for design", "invoice.prepare",
                            {"amount": "45", "currency": "USD", "item": "design",
                             "recipient": "invented@example.test"}, ambiguous["requestId"])
        self.assertEqual(prepared["status"], "awaiting_input")
        self.assertEqual(prepared["proposal"], {"amount": "45.00", "currency": "USD", "item": "design"})
        history = self.ask("What happened with my last request?", "system.search", {"target": "history"})
        self.assertIn("awaiting input", history["message"])

    def test_invoice_chat_resumes_after_reopening_database(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chat.sqlite3"
            self.target = "invoice.prepare"
            self.model.decide.return_value = {"tool": self.target, "arguments": {"amount": 50, "recipient": ""}}
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE requests (id TEXT PRIMARY KEY, summary TEXT NOT NULL)")
                state = turn(db, {"question": "Send a $50 invoice"})
                self.assertEqual(state["tool"], "invoice.prepare")
                self.assertEqual(state["status"], "awaiting_input")
                self.assertEqual(state["proposal"]["amount"], "50.00")
                for answer in ("buyer@example.test", "USD", "Design review"):
                    state = turn(db, {"question": answer, "requestId": state["requestId"]})
                self.assertEqual(state["status"], "awaiting_confirmation")
            with closing(sqlite3.connect(path)) as db, db:
                confirmation = {"question": "Yes, send it", "requestId": state["requestId"],
                                "approval": state["approval"]}
                sent = turn(db, confirmation)
                self.assertEqual(sent["status"], "completed")
                self.assertEqual(sent["providerStatus"], "SENT")
                self.assertTrue(sent["invoiceId"].startswith("DEMO-"))
                replay = turn(db, confirmation)
                self.assertEqual(replay["invoiceId"], sent["invoiceId"])
        self.model.decide.assert_called_once()

    def test_extension_discovery_without_router_change(self):
        handler = Mock(return_value={"status":"completed", "message":"Warehouse open", "source":"Test registry"})
        inventory = Capability(Tool("warehouse.hours", "Get warehouse opening hours", frozenset({"system:read"})),
                               {"type":"object", "properties":{}, "additionalProperties":False}, handler)
        private = Capability(Tool("warehouse.admin", "Warehouse admin", frozenset({"admin"})), inventory.schema, handler)
        with patch("paypal_agent.orchestration.chat_capabilities.chat_capabilities",
                   side_effect=lambda db, mode: [*chat_capabilities(db, mode), inventory, private]):
            listing = self.ask("Which warehouse capabilities are available?", "system.search",
                               {"target":"capabilities", "query":"warehouse"})
            self.assertIn("warehouse.hours", listing["message"])
            self.assertNotIn("warehouse.admin", listing["message"])
            reply = self.ask("When does the warehouse open?", "warehouse.hours", {})
            self.assertEqual(reply["message"], "Warehouse open")
            self.assertIn("warehouse.hours", reply["candidates"])
            self.assertEqual(self.ask("Warehouse admin", "warehouse.admin", {})["status"], "unsupported")
            bad = self.ask("Warehouse hours", "warehouse.hours", {"extra":True})
            self.assertEqual(bad["status"], "needs_clarification")
            handler.assert_called_once()
