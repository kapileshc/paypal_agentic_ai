"""Confirmation text must approve only the proposal displayed to the user."""
import sqlite3
import unittest
from unittest.mock import patch
from paypal_agent.orchestration.chat_capabilities import chat_capabilities
from paypal_agent.interfaces.chat import chat_reply, describe

from paypal_agent.interfaces.chat import turn


class ConfirmationTests(unittest.TestCase):
    def test_confirmation_variants_and_stale_approval(self):
        for phrase in ("yes, send it", "yes send it", "  YES,   SEND IT! ", "send", "yes send it ?"):
            with self.subTest(phrase=phrase), sqlite3.connect(":memory:") as db:
                db.execute("CREATE TABLE requests (id TEXT PRIMARY KEY, summary TEXT)")
                def ask(text, previous=None):
                    previous = previous or {}
                    with db:
                        return turn(db, {"question": text, "requestId": previous.get("requestId"),
                                         "approval": previous.get("approval")})
                question = "Send a $50 invoice to buyer@example.test USD"
                def prepare(db, question, mode):
                    binding = next(b for b in chat_capabilities(db, mode) if b.tool.name == "invoice.prepare")
                    state = binding.handle({"amount": "50", "recipient": "buyer@example.test", "currency": "USD"},
                                           question, {})["conversation"]
                    return {**chat_reply(state), "message": describe(state)}
                with patch("paypal_agent.interfaces.chat.plan_turn", side_effect=prepare):
                    start = ask(question)
                self.assertEqual(ask(phrase, start)["status"], "awaiting_input")
                review = ask("Design review", start)
                self.assertEqual(ask("don't send it", review)["status"], "awaiting_confirmation")
                edit = ask("change amount to 75", review)
                self.assertEqual(ask(phrase, review)["status"], "awaiting_confirmation")
                done = ask(phrase, edit)
                self.assertEqual((done["status"], done["providerStatus"]), ("completed", "SENT"))
